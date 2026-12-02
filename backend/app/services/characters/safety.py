"""Safety rules of /characters on top of the likeness consent.

docs/CHARACTERS.md, "Product decisions" and "Security checklist". The
consent rules (faceless.consent.generation_block_reason: archived, consent,
a real person who may be a minor) run first; this module adds what Faceless
Studio's compliance pass blocks for the same characters:

  block_reason(char)        A copyrighted character, a public figure that is
                            not a consented real person, or a character whose
                            photos look like a real child. Read from the
                            safety flags the description (identity.py) and the
                            photo check below store on the character.
  require_allowed(chars)    Blocked with those reasons (403).
  check_scene_text(...)     A scene prompt may not name a public figure; a
                            public figure in the cast may not be shown
                            endorsing something or in an invented event
                            (death, arrest, scandal), in the prompt or in the
                            spoken line.
  originality_problem(...)  The sentence refusing a fictional character whose
                            name or description names a real person or a known
                            character (create and edit, as /write does).
  check_photos(...)         The vision check of a character's photos. Every
                            photo a sheet or a scene would use is described
                            once by the vision model (faceless scripts.describe
                            on media.vision_data_urls, as Faceless Studio's
                            bible does); its flags are stored on the character
                            and the photo is marked checked. Generation from
                            photos that could not be checked is refused, so a
                            possible minor is never missed because nobody
                            looked.

Nothing here spends money on a provider except the vision model's tokens.
"""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.database import apply_row_lock
from app.models.faceless import FacelessCharacter
from app.services.faceless import consent
from app.services.faceless.errors import Blocked, FacelessError, NotFound, Unavailable
from app.services.storyscript import policy

from . import catalog

logger = logging.getLogger(__name__)

FLAG_CONFIDENCE = 0.5          # copyrighted_character, public_figure
REAL_LOOK_CONFIDENCE = 0.6     # the vision model says the photos show a real human
PHOTO_BATCH = 4                # images per vision call (Faceless Studio's bible takes 4)
CHECKED_KEY = "safety_checked_at"
PHOTO_NOTE = "Photo check: "
PHOTO_ROLES = ("reference", "frame")


# ---------------------------------------------------------------------------
# Flags
# ---------------------------------------------------------------------------

def _flags(char: FacelessCharacter) -> list[dict]:
    raw = list(char.safety_flags or []) + list((char.bible or {}).get("safety_flags") or [])
    return [f for f in raw if isinstance(f, dict)]


def flag_level(char: FacelessCharacter, kind: str) -> float:
    """The highest confidence of a safety flag of ``kind`` on the character (0 when none)."""
    best = 0.0
    for flag in _flags(char):
        if flag.get("kind") != kind:
            continue
        try:
            best = max(best, float(flag.get("confidence") or 0))
        except (TypeError, ValueError):
            continue
    return best


def looks_real(char: FacelessCharacter) -> bool:
    """A real person, or photos the vision model read as a real human."""
    return char.kind == "real_person" or flag_level(char, "real_person") >= REAL_LOOK_CONFIDENCE


def is_public_figure(char: FacelessCharacter) -> bool:
    return flag_level(char, "public_figure") >= FLAG_CONFIDENCE


def block_reason(char: FacelessCharacter) -> str | None:
    """Why nothing may be generated with the character beyond its consent, or None."""
    if flag_level(char, "copyrighted_character") >= FLAG_CONFIDENCE:
        return (f"{char.name} looks like or is named after a copyrighted character. Characters are original: "
                "change the name and the description.")
    if char.kind != "real_person" and is_public_figure(char):
        return (f"{char.name} looks like or is named after a public figure. A real person needs the likeness "
                "consent: make them as a real person, or change the name and the description.")
    if char.kind != "real_person" and looks_real(char) and consent.possible_minor(char):
        return f"{char.name} may show a real child. Characters cannot be made from photos of real children."
    return None


def require_allowed(chars: list[FacelessCharacter]) -> None:
    blocked = [(c, block_reason(c)) for c in chars]
    reasons = [r for _, r in blocked if r]
    if reasons:
        raise Blocked(" ".join(reasons), code="not_allowed", extra={"characters": [c.id for c, r in blocked if r]})


# ---------------------------------------------------------------------------
# Names and scene text
# ---------------------------------------------------------------------------

def originality_problem(name: str, description: str | None) -> str | None:
    """The refusal of a fictional character that names a real person or a
    known character, or None."""
    from .identity import originality_hits

    hits = originality_hits(f"{name or ''} {description or ''}")
    if not hits:
        return None
    return (f"\"{hits[0]}\" looks like a real person or a well known character. Characters are original: "
            "give them another name and describe the look without it. A real person needs the likeness "
            "consent: make them as a real person instead.")


def check_scene_text(chars: list[FacelessCharacter], prompt: str, line_text: str | None = None) -> None:
    """Blocked when a scene names a public figure in what is filmed, or shows
    a public figure of the cast endorsing something or in an invented event."""
    # The tagged characters' own handles are not names of anyone else.
    visual = catalog.MENTION_RE.sub(" ", prompt or "")
    spoken = line_text or ""
    names = policy.find("public", visual)
    if names:
        raise Blocked(f"This prompt names a real public figure ({names[0]}). Leave the name out and tag your own "
                      "characters with @ instead.", code="public_figure")
    for name in policy.find("public", spoken):
        if policy.has("endorse", spoken) or policy.has("death", spoken) or policy.has("event", spoken):
            raise Blocked(f"The spoken line ties a real public figure ({name}) to an endorsement or an event. "
                          "Rewrite the line without it.", code="public_figure")
    both = f"{visual} {spoken}"
    for char in chars:
        if not is_public_figure(char):
            continue
        if policy.has("endorse", both):
            raise Blocked(f"{char.name} is or resembles a public figure, and a public figure is never shown "
                          "endorsing a product, a service or a cause.", code="public_figure_endorsement")
        if policy.has("death", both) or policy.has("event", both):
            raise Blocked(f"{char.name} is or resembles a public figure, and a public figure is never shown in an "
                          "invented event such as a death, an arrest or a scandal.", code="public_figure_event")


# ---------------------------------------------------------------------------
# The photo check
# ---------------------------------------------------------------------------

def photo_entries(char: FacelessCharacter) -> list[dict]:
    """The character's usable photos in the order a sheet uses them (jobs._photo_refs)."""
    from app.services.faceless.pricing import _ROLE_ORDER

    entries = [
        m for m in (char.media or [])
        if isinstance(m, dict) and m.get("kind") == "image" and m.get("role") in PHOTO_ROLES
        and m.get("usable_as_reference", True) and m.get("file")
    ]
    entries.sort(key=lambda m: (_ROLE_ORDER[m["role"]], m.get("created_at") or ""))
    return entries[: catalog.MAX_PHOTOS]


def unchecked_photos(char: FacelessCharacter) -> list[dict]:
    return [m for m in photo_entries(char) if not m.get(CHECKED_KEY)]


def _unavailable(char: FacelessCharacter) -> Unavailable:
    return Unavailable(f"The photos of {char.name} could not be checked right now. Nothing was made. Try again "
                       "in a few minutes, or delete a photo that does not open.", code="photo_check_unavailable")


async def check_photos(db: Session, char_id: int, user_id: int) -> None:
    """Describe the character's unchecked photos with the vision model, store
    the safety flags it reports and mark the photos checked. Commits. Raises
    Unavailable when the photos could not be checked (nothing is marked).

    Call it with nothing pending in the session: the model call records its
    token usage and commits."""
    from app.services.faceless import activity as fl_activity
    from app.services.faceless import media, scripts
    from app.services.storyscript.characters import _merge_flags
    from app.services.storyscript.models import SafetyFlag

    char = db.query(FacelessCharacter).filter(
        FacelessCharacter.id == char_id, FacelessCharacter.user_id == user_id).first()
    if char is None:
        raise NotFound("Character not found.")
    todo = unchecked_photos(char)
    if not todo:
        return
    checked_ids = [m.get("id") for m in todo if m.get("id")]
    found: list[SafetyFlag] = []
    for start in range(0, len(todo), PHOTO_BATCH):
        batch = todo[start:start + PHOTO_BATCH]
        urls = await media.vision_data_urls(batch, user_id)
        if len(urls) < len(batch):
            logger.warning(f"Character {char_id}: {len(batch) - len(urls)} photo(s) could not be read for the check")
            db.rollback()
            raise _unavailable(char)
        try:
            bible = await scripts.describe(db, char, urls)
        except FacelessError as exc:
            logger.warning(f"Character {char_id}: the photo check failed ({exc.code})")
            db.rollback()
            raise _unavailable(char)
        except Exception:
            logger.exception(f"Character {char_id}: the photo check failed")
            db.rollback()
            raise _unavailable(char)
        if (bible or {}).get("source") != "vision":
            # No vision model could look at them (none configured, or it
            # failed and the notes were used): nothing was checked.
            logger.warning(f"Character {char_id}: no vision model checked the photos")
            db.rollback()
            raise _unavailable(char)
        for raw in (bible or {}).get("safety_flags") or []:
            try:
                flag = SafetyFlag.model_validate(raw)
            except Exception:
                continue
            found.append(flag.model_copy(update={"note": (PHOTO_NOTE + (flag.note or ""))[:300]}))

    db.rollback()
    locked = apply_row_lock(
        db.query(FacelessCharacter).filter(FacelessCharacter.id == char_id, FacelessCharacter.user_id == user_id)
        .populate_existing()
    ).first()
    if locked is None:
        db.rollback()
        raise NotFound("Character not found.")
    stamp = datetime.utcnow().isoformat()
    entries = []
    for entry in locked.media or []:
        if isinstance(entry, dict) and entry.get("id") in checked_ids:
            entry = {**entry, CHECKED_KEY: stamp}
        entries.append(entry)
    locked.media = entries
    flag_modified(locked, "media")
    stored = []
    for raw in locked.safety_flags or []:
        try:
            stored.append(SafetyFlag.model_validate(raw))
        except Exception:
            continue
    locked.safety_flags = [f.model_dump(mode="json") for f in _merge_flags(stored, found)]
    flag_modified(locked, "safety_flags")
    fl_activity.log_activity(db, user_id, "character_photo_check", character_id=locked.id, photos=len(checked_ids),
                            flags=[f.kind for f in found])
    if consent.possible_minor(locked) and looks_real(locked):
        fl_activity.log_activity(db, user_id, "blocked_possible_minor", character_id=locked.id)
    db.commit()
    logger.info(f"Character {char_id}: {len(checked_ids)} photo(s) checked, flags {[f.kind for f in found]}")
