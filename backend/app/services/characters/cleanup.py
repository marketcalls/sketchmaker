"""Removing a character's looks and their stored files (docs/CHARACTERS.md, "Storage").

One character library is shared by /api/characters and Faceless Studio, so
both delete paths and both consent revocations use this: a deleted character
or a withdrawn consent must not leave sheets in storage (they count against
disk space and, for a real person, keep their likeness).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.characters import CharacterLook
from app.models.faceless import FacelessCharacter


def take_looks(db: Session, char: FacelessCharacter, *, keep_pending: bool = False) -> list[dict]:
    """Delete the character's look rows without committing and return their
    stored files, for the caller to delete once it has committed.

    ``keep_pending`` leaves looks that are still being made to their jobs: a
    job that finishes after consent was withdrawn stores nothing
    (jobs._consent_withdrawn). Clears primary_look_id when that look goes.
    """
    files: list[dict] = []
    looks = db.query(CharacterLook).filter(
        CharacterLook.character_id == char.id, CharacterLook.user_id == char.user_id).all()
    for look in looks:
        if keep_pending and look.status == "pending":
            continue
        entry = look.image if isinstance(look.image, dict) else None
        if entry and entry.get("file"):
            files.append(entry)
        if char.primary_look_id == look.id:
            char.primary_look_id = None
        db.delete(look)
    return files


def active_job_ids(db: Session, char: FacelessCharacter) -> list[int]:
    """Ids of the unfinished /characters jobs that use the character."""
    from app.services.characters import jobs

    return [job.id for job in jobs.active_jobs_for_character(db, char.id)]
