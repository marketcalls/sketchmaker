"""Identity text of /characters: handles, "Write it for me" and the character bible.

A character's identity is one editable text block (docs/CHARACTERS.md):

    Identity: apparent age range, build, skin, face, eyes, brows, lips, nose, hair.
    Markers: thin gold round glasses; freckles across the nose; ...
    Wardrobe: head to toe, with colors and materials.

write_identity drafts that block from a short idea with the configured LLM
(free; the router rate limits it). apply_description turns whatever the user
saved into ``char.bible`` (storyscript.CharacterBible as JSON), so Faceless
Studio, Story Room and the /characters prompts all read the same identity:

    canonical_description    the Identity section (also stored as "identity")
    distinguishing_features  the Markers section (also stored as "markers")
    outfit                   the Wardrobe section (also stored as "wardrobe")
    likeness_clause          one paragraph an image model reads before a scene
    style_notes              the label of the character's art style

A description without that layout is described by
storyscript.characters.describe_character (the LLM when one is configured,
the text itself otherwise). The user's own text is kept in ``char.notes``.

Locations and props use the same three sections under their own labels
(DESCRIPTION_LABELS): "Place: / Details: / Light:" and "Object: / Details: /
Materials:". Every label is read for every element, their free text is kept
as it is (no describe_character, which describes people), and they have
writers of their own (persona.LOCATION_DESIGNER_SYSTEM and
PROP_DESIGNER_SYSTEM). Nothing here commits.
"""

from __future__ import annotations

import logging
import re

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.models.faceless import FacelessCharacter
from app.services.faceless.errors import Blocked, Conflict, InvalidRequest, Unavailable, UpstreamError
from app.services.storyscript import llm, policy
from app.services.storyscript.characters import _clean_clause, _heuristic_flags, _merge_flags, describe_character
from app.services.storyscript.errors import InvalidLLMOutput, LLMCallFailed, LLMNotConfigured, StoryScriptError
from app.services.storyscript.models import CharacterBible, SafetyFlag

from . import catalog, persona

logger = logging.getLogger(__name__)

WRITER_FEATURE = "characters_identity"
WRITER_TEMPERATURE = 0.7
WRITER_MAX_TOKENS = 1500
IDEA_MAX = 1000
NAME_MAX = 120
MARKERS_MIN = 3
MARKERS_MAX = 6          # what the writer returns
BIBLE_MARKERS_MAX = 8    # what a saved description may hold
MARKER_MAX_CHARS = 120

# Notes of the flags _heuristic_flags derives from text. They are recomputed
# from the current description on every save, so an edit can clear them;
# flags from elsewhere (a vision bible of uploaded photos) are kept.
_TEXT_FLAG_NOTES = ("The notes describe", "Name or notes match")
# A possible minor stays flagged once any source has said so: leaving the age
# out of a later description must not unblock a real child.
STICKY_FLAGS = ("possible_minor",)


# ---------------------------------------------------------------------------
# Handles (the @tag in prompts)
# ---------------------------------------------------------------------------

def clean_handle(raw: str | None) -> str:
    """A typed handle ("@Zara_K") normalized ("zara_k"); InvalidRequest when it is not valid."""
    value = (raw or "").strip()
    if value.startswith("@"):
        value = value[1:]
    value = value.lower()
    if not catalog.HANDLE_RE.match(value):
        raise InvalidRequest(
            "A handle is 2 to 30 characters long and uses only lowercase letters, digits and "
            "underscores, for example zara_k.",
            code="invalid_handle",
        )
    return value


def user_handles(db: Session, user_id: int, exclude_id: int | None = None) -> set[str]:
    """Every handle the user's characters already use."""
    query = db.query(FacelessCharacter.handle).filter(
        FacelessCharacter.user_id == user_id, FacelessCharacter.handle.isnot(None))
    if exclude_id is not None:
        query = query.filter(FacelessCharacter.id != exclude_id)
    return {h for (h,) in query.all() if h}


def handle_taken(db: Session, user_id: int, handle: str, exclude_id: int | None = None) -> bool:
    query = db.query(FacelessCharacter.id).filter(
        FacelessCharacter.user_id == user_id, FacelessCharacter.handle == handle)
    if exclude_id is not None:
        query = query.filter(FacelessCharacter.id != exclude_id)
    return query.first() is not None


def suggest_handle(name: str, taken: set[str]) -> str:
    """catalog.handle_from_name(name), or with _2, _3 and so on when that is taken."""
    base = catalog.handle_from_name(name)
    if not catalog.HANDLE_RE.match(base):
        base = "character"
    if base not in taken:
        return base
    for n in range(2, 100_000):
        suffix = f"_{n}"
        candidate = base[: 30 - len(suffix)].rstrip("_") + suffix
        if candidate not in taken:
            return candidate
    raise Conflict("Pick a handle for this character yourself.", code="handle_taken")


def free_handle(db: Session, user_id: int, name: str, exclude_id: int | None = None) -> str:
    """A handle made from the name that none of the user's other characters uses."""
    return suggest_handle(name, user_handles(db, user_id, exclude_id))


# ---------------------------------------------------------------------------
# The description layout
# ---------------------------------------------------------------------------

_LABELS = {
    "identity": "identity",
    "place": "identity",
    "object": "identity",
    "identity markers": "markers",
    "signature details": "markers",
    "markers": "markers",
    "details": "markers",
    "distinguishing features": "markers",
    "features": "markers",
    "wardrobe": "wardrobe",
    "outfit": "wardrobe",
    "light": "wardrobe",
    "materials": "wardrobe",
}
_SECTION_RE = re.compile(
    r"^[ \t>*#_]*(identity markers|signature details|distinguishing features|identity|place|object|markers|"
    r"details|features|wardrobe|outfit|light|materials)"
    r"[ \t*_]*:[ \t*_]*",
    re.I | re.M,
)
# The labels compose_description writes, per element (identity, markers, wardrobe).
DESCRIPTION_LABELS: dict[str, tuple[str, str, str]] = {
    "character": ("Identity", "Markers", "Wardrobe"),
    "location": ("Place", "Details", "Light"),
    "prop": ("Object", "Details", "Materials"),
}
_BULLET_RE = re.compile(r"^(?:[-*+\u2022]|\d{1,2}[.)])\s+")
_AGE_RE = re.compile(
    r"\b(?:early|mid|late)[ -]?(?:teens|twenties|thirties|forties|fifties|sixties|seventies|eighties|nineties)\b"
    r"|\b(?:about|around|roughly)?\s*\d{1,2}\s*(?:-year-old|years? old)\b",
    re.I,
)


def _one_line(text: str | None) -> str:
    return " ".join(str(text or "").split())


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return (cut or text[:limit]).rstrip(" ,;")


def split_markers(text: str | None, limit: int = BIBLE_MARKERS_MAX) -> list[str]:
    """The items of a Markers section: one per line or bullet, else separated
    by semicolons, else by commas. Trimmed, unique, at most ``limit``."""
    text = (text or "").strip()
    if not text:
        return []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) > 1 or any(_BULLET_RE.match(ln) for ln in lines):
        items = [part for ln in lines for part in _BULLET_RE.sub("", ln).split(";")]
    elif ";" in text:
        items = text.split(";")
    else:
        items = text.split(",")
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        value = _clip(_one_line(item).strip(" .,;:"), MARKER_MAX_CHARS)
        if value and value.lower() not in seen:
            seen.add(value.lower())
            out.append(value)
    return out[:limit]


def parse_description(text: str | None) -> dict | None:
    """{identity, markers, wardrobe} when the text uses the "Identity: /
    Markers: / Wardrobe:" layout or a location's or prop's labels (an
    Identity, Place or Object section is required), else None."""
    text = text or ""
    matches = list(_SECTION_RE.finditer(text))
    if not matches:
        return None
    sections: dict[str, str] = {}
    for i, m in enumerate(matches):
        key = _LABELS[m.group(1).lower()]
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end():end].strip()
        sections[key] = f"{sections[key]}\n{body}".strip() if key in sections else body
    identity = _one_line(sections.get("identity"))
    if not identity:
        return None
    preamble = _one_line(text[: matches[0].start()])
    if preamble:
        identity = f"{preamble} {identity}"
    return {
        "identity": identity,
        "markers": split_markers(sections.get("markers")),
        "wardrobe": _one_line(sections.get("wardrobe")),
    }


def compose_description(identity: str, markers: list[str], wardrobe: str, element: str | None = None) -> str:
    """The editable text block: "Identity: ...\\nMarkers: a; b\\nWardrobe: ..."
    (a location's or prop's labels for those elements)."""
    first, second, third = DESCRIPTION_LABELS.get(element or "", DESCRIPTION_LABELS["character"])
    lines = [f"{first}: {_one_line(identity)}"]
    if markers:
        lines.append(f"{second}: " + "; ".join(_one_line(m) for m in markers if _one_line(m)))
    if wardrobe:
        lines.append(f"{third}: {_one_line(wardrobe)}")
    return "\n".join(lines)[: catalog.DESCRIPTION_MAX]


def _sentence(text: str) -> str:
    text = _one_line(text).rstrip(" ,;:")
    return text if not text or text[-1] in ".!?" else text + "."


def _wearing(wardrobe: str) -> str:
    if re.match(r"(?i)(?:wear|wears|wearing|dressed|clad|in)\b", wardrobe):
        return wardrobe
    if re.match(r"(?:A|An|The)\b", wardrobe):
        wardrobe = wardrobe[0].lower() + wardrobe[1:]
    return "Wearing " + wardrobe


def _text_flags(name: str, text: str, element: str | None) -> list[SafetyFlag]:
    """The flags derived from a name and a description. A location or prop
    shows no person, so its text never marks a possible minor ("a children's
    classroom"); its photos are still checked (safety.check_photos)."""
    flags = _heuristic_flags(name, text)
    if (element or catalog.DEFAULT_ELEMENT) != catalog.DEFAULT_ELEMENT:
        flags = [f for f in flags if f.kind != "possible_minor"]
    return flags


def bible_from_parts(name: str, parts: dict, *, style_label: str, species: str = "human",
                     element: str | None = None) -> CharacterBible:
    """A CharacterBible from the three sections, without any model call.

    For a location or prop the sections are the place or object, its
    signature details and its light or materials; species is the element."""
    element = element if element in catalog.ELEMENTS else catalog.DEFAULT_ELEMENT
    identity = _one_line(parts.get("identity"))
    markers = [m for m in (parts.get("markers") or []) if m][:BIBLE_MARKERS_MAX]
    wardrobe = _one_line(parts.get("wardrobe"))
    pieces = [_sentence(identity)]
    if element == "character":
        if markers:
            pieces.append(_sentence("Identity markers: " + ", ".join(markers)))
        if wardrobe:
            pieces.append(_sentence(_wearing(wardrobe)))
    else:
        if markers:
            pieces.append(_sentence("Signature details: " + ", ".join(markers)))
        if wardrobe:
            pieces.append(_sentence(("Light: " if element == "location" else "Materials and finish: ") + wardrobe))
    clause = _clean_clause(name, " ".join(p for p in pieces if p))
    age = _AGE_RE.search(identity) if element == "character" else None
    text = " ".join([identity, " ".join(markers), wardrobe])
    return CharacterBible(
        name=name,
        canonical_description=identity,
        outfit=wardrobe,
        distinguishing_features=markers,
        likeness_clause=clause or f"{name}.",
        style_notes=style_label,
        age_range=_one_line(age.group(0)) if age else "",
        species=element if element != "character" else ((species or "human").strip().lower() or "human"),
        safety_flags=_text_flags(name, text, element),
        source="notes",
        model=None,
    )


def _stored_flags(raw) -> list[SafetyFlag]:
    out = []
    for item in raw or []:
        try:
            out.append(SafetyFlag.model_validate(item))
        except Exception:
            continue
    return out


def merge_flags(char: FacelessCharacter, new_flags: list[SafetyFlag]) -> None:
    """char.safety_flags plus ``new_flags`` (the highest confidence per kind).
    Flags derived from an earlier description are dropped first: the new text
    replaces them. A possible minor (STICKY_FLAGS) is never dropped."""
    kept = [f for f in _stored_flags(char.safety_flags)
            if f.kind in STICKY_FLAGS or not (f.note or "").startswith(_TEXT_FLAG_NOTES)]
    char.safety_flags = [f.model_dump(mode="json") for f in _merge_flags(kept, list(new_flags or []))]


async def apply_description(db: Session, char: FacelessCharacter, description: str, *, user_id: int) -> None:
    """Save the user's description as char.notes and write char.bible from it.

    Free for the user. The "Identity / Markers / Wardrobe" layout is parsed
    directly; free text goes through describe_character, which falls back to
    the text itself when no model is configured or the call fails. A
    location's or prop's free text is used as it is (describe_character
    describes people). An empty description clears the notes and a bible that
    came from text. No commit.
    """
    text = (description or "").strip()
    if len(text) > catalog.DESCRIPTION_MAX:
        raise InvalidRequest(
            f"The description is {len(text):,} characters. Keep it under {catalog.DESCRIPTION_MAX:,}.",
            code="too_long",
        )
    char.notes = text or None
    label = catalog.style_label(char.art_style)
    if not text:
        if char.bible and (char.bible or {}).get("source") != "vision":
            char.bible = None
        merge_flags(char, [])
        return
    element = catalog.element_of(char)
    parts = parse_description(text)
    if parts is None and element != catalog.DEFAULT_ELEMENT:
        parts = {"identity": text, "markers": [], "wardrobe": ""}
    if parts is not None:
        bible = bible_from_parts(char.name, parts, style_label=label, species=char.species or "human",
                                 element=element)
    else:
        try:
            bible = await describe_character(db, name=char.name, image_urls=[], notes=text, user_id=user_id)
        except Exception:
            # describe_character already falls back on model errors; this is
            # anything else (a settings row it could not read). The text alone
            # still makes a usable bible.
            logger.exception(f"Character {char.id}: describing the description failed; using the text as it is")
            bible = bible_from_parts(char.name, {"identity": text, "markers": [], "wardrobe": ""},
                                     style_label=label, species=char.species or "human")
        bible = bible.model_copy(update={"style_notes": label})
    data = bible.model_dump(mode="json")
    # The /characters names of the three sections, read first by
    # prompts.identity_parts; Faceless Studio reads the CharacterBible names.
    data.update(identity=bible.canonical_description, markers=list(bible.distinguishing_features),
                wardrobe=bible.outfit)
    char.bible = data
    merge_flags(char, bible.safety_flags)


def sync_style(char: FacelessCharacter) -> None:
    """Keep bible.style_notes on the character's art style label."""
    if char.bible:
        bible = dict(char.bible)
        bible["style_notes"] = catalog.style_label(char.art_style)
        char.bible = bible


_FEMALE_RE = re.compile(r"\b(?:female|woman|women|girl|feminine|she|her|lady|mother|grandmother|aunt)\b", re.I)
_MALE_RE = re.compile(r"\b(?:male|man|men|boy|masculine|he|his|him|gentleman|father|grandfather|uncle)\b", re.I)
_NEUTRAL_RE = re.compile(r"\b(?:neutral|non-?binary|androgynous)\b", re.I)
_YOUNG_RE = re.compile(r"\b(?:young|youthful|teens?|teenage|twenties|20s)\b", re.I)
_OLDER_RE = re.compile(r"\b(?:older|elderly|old|senior|fifties|sixties|seventies|eighties|50s|60s|70s)\b", re.I)
_MIDDLE_RE = re.compile(r"\b(?:middle[ -]aged|forties|40s)\b", re.I)


def voice_from_hint(hint: str | None) -> str | None:
    """An ElevenLabs stock voice (faceless catalog VOICES) that fits the
    writer's voice hint ("female, early thirties, warm Indian English
    accent"), or None when the hint does not say whose voice it is."""
    text = _one_line(hint)
    if not text:
        return None
    found = [(m.start(), kind) for kind, rx in (("female", _FEMALE_RE), ("male", _MALE_RE), ("neutral", _NEUTRAL_RE))
             for m in [rx.search(text)] if m]
    if not found:
        return None
    gender = min(found)[1]
    if gender == "neutral":
        return "River"
    british = re.search(r"\b(?:british|english accent|london|scottish)\b", text, re.I) is not None
    if gender == "female":
        if british:
            return "Lily"
        if _YOUNG_RE.search(text):
            return "Jessica"
        if _OLDER_RE.search(text) or _MIDDLE_RE.search(text):
            return "Aria"
        return "Matilda"
    if british:
        return "George"
    if re.search(r"\baustralian\b", text, re.I):
        return "Charlie"
    if _YOUNG_RE.search(text):
        return "Will"
    if _OLDER_RE.search(text):
        return "Bill"
    if _MIDDLE_RE.search(text):
        return "Eric"
    return "Chris"


def _text_derived(flag: SafetyFlag) -> bool:
    return flag.kind not in STICKY_FLAGS and (flag.note or "").startswith(_TEXT_FLAG_NOTES)


def refresh_text_flags(char: FacelessCharacter) -> None:
    """Recompute the flags derived from the name and the description (after a
    rename), on the character and in its bible: a renamed character is no
    longer flagged for the old name. A possible minor stays (STICKY_FLAGS)."""
    fresh = _text_flags(char.name, char.notes or "", catalog.element_of(char))
    merge_flags(char, fresh)
    if char.bible:
        bible = dict(char.bible)
        kept = [f for f in _stored_flags(bible.get("safety_flags")) if not _text_derived(f)]
        bible["safety_flags"] = [f.model_dump(mode="json") for f in _merge_flags(kept, fresh)]
        char.bible = bible


def rename(char: FacelessCharacter, old_name: str | None) -> None:
    """Carry a new display name into the bible (its name and the start of the
    likeness clause) and recompute the flags the old name set."""
    if char.bible:
        bible = dict(char.bible)
        bible["name"] = char.name
        clause = bible.get("likeness_clause") or ""
        if old_name and clause.startswith(old_name):
            bible["likeness_clause"] = char.name + clause[len(old_name):]
        char.bible = bible
    refresh_text_flags(char)


# ---------------------------------------------------------------------------
# "Write it for me"
# ---------------------------------------------------------------------------

# The character designer persona (characters/persona.py, with what must
# survive a rewrite and how it was measured), and the writers of locations
# and props.
WRITER_SYSTEM = persona.CHARACTER_DESIGNER_SYSTEM
WRITER_SYSTEMS = {
    "character": persona.CHARACTER_DESIGNER_SYSTEM,
    "location": persona.LOCATION_DESIGNER_SYSTEM,
    "prop": persona.PROP_DESIGNER_SYSTEM,
}
IDEA_EXAMPLES = {
    "character": "a calm botanist in her thirties who restores old greenhouses",
    "location": "a cramped Mumbai chawl kitchen at dawn",
    "prop": "a dented brass pocket watch that belonged to a grandfather",
}


class _Written(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = Field(default="", max_length=NAME_MAX)
    identity: str = Field(min_length=30, max_length=2000)
    markers: list[str] = Field(default_factory=list, max_length=12)
    wardrobe: str = Field(min_length=10, max_length=1500)
    voice_hint: str = Field(default="", max_length=400)


def originality_hits(text: str) -> list[str]:
    """Names of copyrighted characters or public figures found in the text."""
    hits = policy.find("copyright", text) + policy.find("public", text)
    out: list[str] = []
    for h in hits:
        if h not in out:
            out.append(h)
    return out


def _writer_problems(obj: _Written, *, need_name: bool) -> list[str]:
    problems = []
    if len(split_markers("\n".join(obj.markers), MARKERS_MAX + 4)) < MARKERS_MIN:
        problems.append(f"markers must list {MARKERS_MIN} to {MARKERS_MAX} short items")
    if need_name and not _one_line(obj.name):
        problems.append("name is required: suggest an original name")
    hits = originality_hits(" ".join([obj.name, obj.identity, " ".join(obj.markers), obj.wardrobe]))
    if hits:
        problems.append("remove every name of a real person or a known character: " + ", ".join(hits))
    brands = policy.find("brand", " ".join([obj.identity, " ".join(obj.markers), obj.wardrobe]))
    if brands:
        problems.append("remove brand names: " + ", ".join(brands))
    return problems


async def write_identity(db: Session, user_id: int, *, idea: str, name: str | None,
                         art_style: str | None, element: str | None = None) -> dict:
    """Draft an identity from a short idea.

    Returns {name, identity, markers: [str], wardrobe, voice_hint, description,
    safety_flags}. ``description`` is the editable block that create and
    update take. Refuses ideas that name a real person or a known character.
    ``element`` picks the writer: a character (default), a location or a prop;
    the last two return an empty voice_hint and their own labels.
    Raises Unavailable (503) when no model can be reached, UpstreamError (502)
    when its reply stays unusable.
    """
    element = element or catalog.DEFAULT_ELEMENT
    if element not in catalog.ELEMENTS:
        raise InvalidRequest("Pick a character, a location or a prop.", code="unknown_element")
    word = catalog.element_word(element)
    idea_text = _one_line(idea)
    if len(idea_text) < 3:
        raise InvalidRequest(f"Describe the {word} in a few words first, for example: {IDEA_EXAMPLES[element]}.",
                             code="idea_required")
    if len(idea_text) > IDEA_MAX:
        raise InvalidRequest(f"Keep the idea under {IDEA_MAX:,} characters.", code="too_long")
    given = _one_line(name)[:NAME_MAX]
    if art_style and art_style not in catalog.STYLES:
        raise InvalidRequest("Pick one of the art styles in the list.", code="unknown_style")
    hits = originality_hits(f"{given} {idea_text}")
    if hits:
        raise Blocked(
            f"Write it for me makes original {catalog.ELEMENTS[element]['plural'].lower()} only, and "
            f"\"{hits[0]}\" looks like a real person or a well known character. Describe the look you want "
            "without that name.",
            code="not_original",
        )
    label = catalog.style_label(art_style)
    prompt = (
        f"IDEA: {idea_text}\n"
        f"NAME: {given if given else 'no name was given: suggest one'}\n"
        f"ART STYLE (for your information only, never write style words): {label}"
    )
    try:
        raw, _used = await llm.complete_json(
            db, system=WRITER_SYSTEMS[element], prompt=prompt, schema=_Written, feature=WRITER_FEATURE,
            validate=lambda obj: _writer_problems(obj, need_name=not given),
            max_tokens=WRITER_MAX_TOKENS, temperature=WRITER_TEMPERATURE, user_id=user_id,
        )
    except LLMNotConfigured:
        logger.warning("characters write_identity: no LLM is configured")
        raise Unavailable("The writing assistant is not set up yet. Write the description yourself for now.",
                          code="llm_not_configured")
    except LLMCallFailed as exc:
        logger.warning(f"characters write_identity: the LLM call failed: {exc}")
        raise Unavailable("The writing assistant is not reachable right now. Try again in a minute, or write "
                          "the description yourself.", code="llm_call_failed")
    except InvalidLLMOutput as exc:
        logger.warning(f"characters write_identity: unusable LLM output: {exc.last_error[:300]}")
        raise UpstreamError("The writing assistant did not return a usable description. Try again.",
                            code="invalid_llm_output")
    except StoryScriptError as exc:
        logger.warning(f"characters write_identity failed: {type(exc).__name__}")
        raise Unavailable("The writing assistant is not available right now. Try again later.",
                          code="llm_call_failed")

    final_name = given or _clip(_one_line(raw.name), NAME_MAX)
    identity = _one_line(raw.identity)
    markers = split_markers("\n".join(raw.markers), MARKERS_MAX)
    wardrobe = _one_line(raw.wardrobe)
    flags = _merge_flags(_text_flags(given, idea_text, element),
                         _text_flags(final_name, " ".join([identity, " ".join(markers), wardrobe]), element))
    return {
        "name": final_name,
        "identity": identity,
        "markers": markers,
        "wardrobe": wardrobe,
        "voice_hint": _clip(_one_line(raw.voice_hint), 200) if element == "character" else "",
        "description": compose_description(identity, markers, wardrobe, element),
        "safety_flags": [f.model_dump(mode="json") for f in flags],
    }
