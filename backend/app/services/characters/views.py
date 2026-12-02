"""Response shapes of /api/characters (docs/CHARACTERS.md, "API").

Character = the Faceless Studio character view (one shared library) plus
            {handle, art_style, art_style_label, description, voice: {provider,
            voice_id, language, language_label, label}, primary_look_id, looks:
            [Look], sheet_url, photo_count}
Look      = {id, name, kind, change, status, url, width, height, is_primary,
            job_id, error, created_at, updated_at}
            (error: what the job that made a failed look says)

Look images of a real person live in private storage: their URL is the
owner-checked route GET /api/characters/{id}/looks/{look_id}/file, never a
/static path.
"""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.models.characters import CharacterJob, CharacterLook
from app.models.faceless import FacelessCharacter
from app.services.faceless import media
from app.services.faceless import views as faceless_views

from . import catalog

logger = logging.getLogger(__name__)

# Character media that counts as a reference photo (an upload, or a frame
# Faceless Studio extracted from an uploaded video).
PHOTO_ROLES = ("reference", "frame")


def _iso(value):
    return value.isoformat() if value else None


def is_photo(entry: dict | None) -> bool:
    return bool(entry) and entry.get("kind") == "image" and entry.get("role") in PHOTO_ROLES


def photo_count(char: FacelessCharacter) -> int:
    return sum(1 for m in char.media or [] if is_photo(m))


def effective_style(char: FacelessCharacter) -> str:
    """The character's art style id; characters made elsewhere default to photoreal."""
    return char.art_style if char.art_style in catalog.STYLES else catalog.DEFAULT_STYLE


def look_file_route(char_id: int, look_id: int) -> str:
    """Same origin path, as faceless/media.py builds for private media."""
    return f"/api/characters/{int(char_id)}/looks/{int(look_id)}/file"


def look_url(look: CharacterLook, char: FacelessCharacter) -> str | None:
    """URL the owner's browser loads for a look sheet: the /static path for a
    fictional character, the owner-checked file route for a real person. None
    while the look has no stored image."""
    entry = look.image or {}
    if not entry.get("file") or not entry.get("storage"):
        return None
    if not media.is_private(entry):
        try:
            return media.public_url(entry, char.user_id)
        except Exception as exc:
            logger.warning(f"Look {look.id}: no public URL ({type(exc).__name__})")
            return None
    return look_file_route(char.id, look.id)


def look_view(look: CharacterLook, char: FacelessCharacter, job: dict | None = None) -> dict:
    """``job``: {error} of the job that made a failed look."""
    entry = look.image or {}
    failed = look.status == "failed"
    return {
        "id": look.id,
        "name": look.name,
        "kind": look.kind,
        "change": look.change,
        "status": look.status,
        "url": look_url(look, char) if look.status == "ready" else None,
        "width": entry.get("width"),
        "height": entry.get("height"),
        "is_primary": bool(char.primary_look_id) and look.id == char.primary_look_id,
        "job_id": look.job_id,
        "error": (job or {}).get("error") if failed else None,
        "created_at": _iso(look.created_at),
        "updated_at": _iso(look.updated_at),
    }


def failed_look_jobs(db: Session, looks: list[CharacterLook]) -> dict[int, dict]:
    """{job_id: {error}} of the jobs behind failed looks."""
    ids = {lk.job_id for lk in looks if lk.status == "failed" and lk.job_id}
    if not ids:
        return {}
    rows = db.query(CharacterJob.id, CharacterJob.user_id, CharacterJob.error).filter(
        CharacterJob.id.in_(ids)).all()
    owners = {lk.job_id: lk.user_id for lk in looks if lk.job_id}
    return {jid: {"error": error} for jid, uid, error in rows if owners.get(jid) == uid}


def voice_view(char: FacelessCharacter) -> dict:
    provider = char.voice_provider or "elevenlabs"
    voice_id = char.voice_id or None
    label = None
    language = char.voice_language if provider == "sarvam" else None
    language_label = None
    if voice_id:
        if provider == "sarvam":
            from app.services import sarvam_tts

            label = sarvam_tts.voice_label(voice_id)
            if language and language in sarvam_tts.LANGUAGES:
                language_label = sarvam_tts.LANGUAGES[language][1]
        else:
            label = voice_id
    return {"provider": provider, "voice_id": voice_id, "language": language, "language_label": language_label,
            "label": label}


def sheet_look(char: FacelessCharacter, looks: list[CharacterLook]) -> CharacterLook | None:
    """The look a tag without a chosen look uses: the primary look when it is
    ready, else the first ready base look."""
    ready = [lk for lk in looks if lk.status == "ready"]
    primary = next((lk for lk in ready if lk.id == char.primary_look_id), None)
    return primary or next((lk for lk in ready if lk.kind == "base"), None)


def _sorted(looks) -> list[CharacterLook]:
    return sorted(looks or [], key=lambda lk: (lk.created_at is None, lk.created_at or 0, lk.id or 0))


def load_looks(db: Session, char_ids: list[int]) -> dict[int, list[CharacterLook]]:
    out: dict[int, list[CharacterLook]] = {cid: [] for cid in char_ids}
    if not char_ids:
        return out
    for look in db.query(CharacterLook).filter(CharacterLook.character_id.in_(char_ids)).all():
        out.setdefault(look.character_id, []).append(look)
    return {cid: _sorted(rows) for cid, rows in out.items()}


def character_view(db: Session, char: FacelessCharacter, *, looks: list[CharacterLook] | None = None) -> dict:
    """The Character JSON of docs/CHARACTERS.md."""
    if looks is None:
        looks = load_looks(db, [char.id]).get(char.id, [])
    else:
        looks = _sorted(looks)
    base = faceless_views.character_view(char)
    if base.get("can_generate"):
        # The /characters rules on top of the consent (known names, real children).
        from .safety import block_reason

        reason = block_reason(char)
        if reason:
            base.update(can_generate=False, block_reason=reason)
    sheet = sheet_look(char, looks)
    jobs = failed_look_jobs(db, looks)
    style = effective_style(char)
    element = catalog.element_of(char)
    base.update({
        "handle": char.handle,
        "element": element,
        "element_label": catalog.element_label(element),
        "art_style": style,
        "art_style_label": catalog.style_label(style),
        "description": char.notes,
        "voice": voice_view(char),
        "primary_look_id": char.primary_look_id,
        "looks": [look_view(lk, char, jobs.get(lk.job_id)) for lk in looks],
        "sheet_url": look_url(sheet, char) if sheet else None,
        "sheet_look_id": sheet.id if sheet else None,
        "photo_count": photo_count(char),
    })
    return base


def character_views(db: Session, chars: list[FacelessCharacter]) -> list[dict]:
    """character_view for a page of characters, with one query for all their looks."""
    looks = load_looks(db, [c.id for c in chars])
    return [character_view(db, c, looks=looks.get(c.id, [])) for c in chars]
