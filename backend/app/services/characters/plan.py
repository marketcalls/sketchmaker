"""StoryPlan of a character story (docs/CHARACTERS.md): normalized on every write.

Pure functions, no database and no network, so they are tested offline
(backend/tests_characters/test_stories.py).

    normalize_plan(raw, cast, *, previous=None)
        Coerces types, caps lengths and the shot count, keeps stable shot ids
        (s1, s2...; a new id never reuses one handed out before, tracked by
        ``next_id``), clamps durations, derives ``characters`` from the
        @handles in the prompt (unknown handles are dropped), keeps only looks
        and a line speaker that belong to the characters tagged in that shot.

    carry_server_fields(old, new)
        Copies the server owned shot fields (job_id, clip, narration_audio)
        from the stored plan by shot id. Whatever the model or the browser
        sent for them is replaced, so neither can point a shot at a video, a
        job or an audio file.

    The stored ``clip`` of a shot is the fallback while it is made again: the
    finished clip of its previous job ({video_id, url, thumbnail_url,
    duration, job_id}). merge_jobs shows the new job's clip once it is done,
    and the fallback when the new take fails, so a failed remake never costs
    the story a clip it had.

``cast`` is a list of dicts as built by director.load_cast:
{id, handle, name, looks: [{id, name, kind}], ...}. Only ready looks are
listed there, so a look id outside that list is never kept.
"""

from __future__ import annotations

import copy
import re

from app.services.characters import catalog

SHOT_ID_RE = re.compile(r"^s([1-9]\d{0,3})$")
SERVER_FIELDS = ("job_id", "clip", "narration_audio")
MAX_SHOT_NUMBER = 9999

TITLE_MAX = 120
PROMPT_MAX = 1200
NARRATION_MAX = 600
LOGLINE_MAX = 400
SETTING_MAX = 800
STYLE_MAX = 400
NOTES_MAX = 4000
URL_MAX = 2000

# Job statuses (character_job.status).
UNFINISHED = ("queued", "submitted", "finishing")
FAILED = ("failed", "cancelled")


# ---------------------------------------------------------------------------
# Small coercions
# ---------------------------------------------------------------------------

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
EN_DASH, EM_DASH = chr(0x2013), chr(0x2014)
_RANGE_DASH = re.compile(r"(?<=\d)\s*[" + EN_DASH + EM_DASH + r"]\s*(?=\d)")
_DASH = re.compile(r"\s*[" + EN_DASH + EM_DASH + r"]\s*")


def undash(text: str) -> str:
    """House style: no em or en dashes in text people read ("2 to 3", else a comma)."""
    text = _RANGE_DASH.sub(" to ", text)
    return _DASH.sub(", ", text)


def clean_text(value, limit: int, *, multiline: bool = False) -> str:
    """A string from anything, control characters removed, capped at ``limit``."""
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return ""
    text = _CONTROL.sub("", str(value))
    if multiline:
        lines = [" ".join(line.split()) for line in text.replace("\r\n", "\n").split("\n")]
        text = "\n".join(lines).strip()
        text = re.sub(r"\n{3,}", "\n\n", text)
    else:
        text = " ".join(text.split())
    return undash(text)[:limit].strip()


def to_int(value, default: int | None = None) -> int | None:
    """An int from an int, a whole float or a numeric string; ``default`` otherwise."""
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value)) if value == value and abs(value) < 1e9 else default
    if isinstance(value, str):
        text = value.strip().lower().removesuffix("s").strip()
        try:
            return int(round(float(text)))
        except ValueError:
            return default
    return default


def clamp_duration(value) -> int:
    seconds = to_int(value, catalog.DEFAULT_VIDEO_SECONDS)
    return max(catalog.VIDEO_MIN_SECONDS, min(catalog.VIDEO_MAX_SECONDS, seconds))


def _positive_int(value) -> int | None:
    number = to_int(value)
    return number if number is not None and number > 0 else None


def _float(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, 3) if number == number and 0 <= number < 1e6 else None


def _url(value) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:URL_MAX] if value else None


def mention_handles(text: str) -> list[str]:
    """The @handles of ``text``, lowercased, unique, in order."""
    out: list[str] = []
    for match in catalog.MENTION_RE.finditer(text or ""):
        handle = match.group(1).lower()
        if handle not in out:
            out.append(handle)
    return out


def word_count(text: str) -> int:
    return len((text or "").split())


def words_allowed(seconds: int) -> int:
    """Spoken words a clip of ``seconds`` can hold."""
    return int(seconds * catalog.WORDS_PER_SECOND)


def seconds_needed(words: int) -> int:
    """Whole seconds ``words`` spoken words need (at least the shortest clip)."""
    needed = -(-words // catalog.WORDS_PER_SECOND) if words else 0
    return max(catalog.VIDEO_MIN_SECONDS, int(needed))


# ---------------------------------------------------------------------------
# Cast lookups
# ---------------------------------------------------------------------------

class CastIndex:
    """Lookups over the story cast: handle to id, id to entry, ready look ids."""

    def __init__(self, cast: list[dict] | None):
        self.entries: dict[int, dict] = {}
        self.by_handle: dict[str, int] = {}
        self.looks: dict[int, set[int]] = {}
        self.elements: dict[int, str] = {}
        for entry in cast or []:
            if not isinstance(entry, dict):
                continue
            cid = _positive_int(entry.get("id"))
            if cid is None:
                continue
            self.entries[cid] = entry
            self.elements[cid] = catalog.element_of(entry)
            handle = str(entry.get("handle") or "").lower()
            if handle:
                self.by_handle[handle] = cid
            ids = set()
            for look in entry.get("looks") or []:
                lid = _positive_int(look.get("id") if isinstance(look, dict) else look)
                if lid is not None:
                    ids.add(lid)
            self.looks[cid] = ids

    def resolve(self, key) -> int | None:
        """A cast character id from an id, a handle or an @handle."""
        if isinstance(key, str):
            text = key.strip()
            if text.startswith("@"):
                text = text[1:]
            if text.lower() in self.by_handle:
                return self.by_handle[text.lower()]
        cid = _positive_int(key)
        return cid if cid in self.entries else None

    def handle(self, cid: int) -> str:
        return str((self.entries.get(cid) or {}).get("handle") or "")

    def element(self, cid: int) -> str:
        """character, location or prop (a missing entry reads as a character)."""
        return self.elements.get(cid, catalog.DEFAULT_ELEMENT)

    def name(self, cid: int) -> str:
        entry = self.entries.get(cid) or {}
        return str(entry.get("name") or entry.get("handle") or f"character {cid}")


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------

def empty_plan() -> dict:
    return {"logline": "", "setting": "", "style": "", "notes": "", "shots": [], "next_id": 1}


def shot_number(shot_id) -> int | None:
    match = SHOT_ID_RE.match(str(shot_id or ""))
    return int(match.group(1)) if match else None


def next_id_of(plan: dict | None) -> int:
    """The smallest shot number never handed out by ``plan``."""
    if not isinstance(plan, dict):
        return 1
    highest = 0
    for shot in plan.get("shots") or []:
        if isinstance(shot, dict):
            highest = max(highest, shot_number(shot.get("id")) or 0)
    stored = to_int(plan.get("next_id"), 1) or 1
    return max(1, min(MAX_SHOT_NUMBER + 1, max(stored, highest + 1)))


def _clip(value) -> dict | None:
    if not isinstance(value, dict):
        return None
    out = {
        "video_id": _positive_int(value.get("video_id")),
        "url": _url(value.get("url")),
        "thumbnail_url": _url(value.get("thumbnail_url")),
        "duration": _float(value.get("duration")),
    }
    return out if out["video_id"] or out["url"] else None


def _audio(value) -> dict | None:
    if not isinstance(value, dict):
        return None
    out = {
        "asset_id": _positive_int(value.get("asset_id")),
        "url": _url(value.get("url")),
        "duration": _float(value.get("duration")),
        "text": clean_text(value.get("text"), NARRATION_MAX),
    }
    return out if out["asset_id"] else None


def normalize_shot(raw: dict, index: CastIndex) -> dict:
    """One shot in canonical form (the id is set by the caller)."""
    prompt = clean_text(raw.get("prompt"), PROMPT_MAX)
    # Everything tagged in the shot (characters, its location, props), in tag
    # order and within what one video holds of each.
    limits = catalog.tag_limits("video")
    counts = {e: 0 for e in catalog.ELEMENTS}
    characters: list[int] = []
    for handle in mention_handles(prompt):
        cid = index.by_handle.get(handle)
        if cid is None or cid in characters:
            continue
        element = index.element(cid)
        if counts[element] >= limits[element]:
            continue
        counts[element] += 1
        characters.append(cid)

    looks: dict[str, int] = {}
    raw_looks = raw.get("looks")
    if isinstance(raw_looks, dict):
        for key, value in raw_looks.items():
            cid = index.resolve(key)
            lid = _positive_int(value)
            if cid in characters and lid is not None and lid in index.looks.get(cid, set()):
                looks[str(cid)] = lid

    line = None
    raw_line = raw.get("line")
    if isinstance(raw_line, dict):
        speaker = raw_line.get("character_id")
        if speaker is None:
            speaker = raw_line.get("handle")
        cid = index.resolve(speaker)
        text = clean_text(raw_line.get("text"), catalog.LINE_MAX)
        # Only a character speaks; a line given to a location or prop is dropped.
        if cid in characters and index.element(cid) == "character" and text:
            line = {"character_id": cid, "text": text}

    return {
        "id": "",
        "title": clean_text(raw.get("title"), TITLE_MAX),
        "prompt": prompt,
        "duration": clamp_duration(raw.get("duration")),
        "characters": characters,
        "looks": looks,
        "line": line,
        "narration": clean_text(raw.get("narration"), NARRATION_MAX),
        "job_id": _positive_int(raw.get("job_id")),
        "clip": _clip(raw.get("clip")),
        "narration_audio": _audio(raw.get("narration_audio")),
    }


def normalize_plan(raw, cast, *, previous: dict | None = None) -> dict:
    """The canonical StoryPlan of ``raw`` for this cast.

    ``previous`` (the stored plan) keeps ids stable: an id from it is kept, a
    new valid id at or above its ``next_id`` is kept, and anything else (a
    missing, malformed, duplicate or recycled id) gets a fresh number.
    """
    raw = raw if isinstance(raw, dict) else {}
    index = CastIndex(cast)
    plan = {
        "logline": clean_text(raw.get("logline"), LOGLINE_MAX),
        "setting": clean_text(raw.get("setting"), SETTING_MAX),
        "style": clean_text(raw.get("style"), STYLE_MAX),
        "notes": clean_text(raw.get("notes"), NOTES_MAX, multiline=True),
        "shots": [],
        "next_id": 1,
    }

    known: set[str] = set()
    floor = 0
    if isinstance(previous, dict):
        floor = next_id_of(previous)
        known = {str(s.get("id")) for s in previous.get("shots") or [] if isinstance(s, dict) and s.get("id")}

    raw_shots = [s for s in (raw.get("shots") or []) if isinstance(s, dict)] if isinstance(
        raw.get("shots"), list) else []
    shots: list[dict] = []
    used: set[str] = set()
    for raw_shot in raw_shots[:catalog.MAX_STORY_SHOTS]:
        shot = normalize_shot(raw_shot, index)
        sid = str(raw_shot.get("id") or "")
        number = shot_number(sid)
        keep = number is not None and sid not in used and (
            previous is None or sid in known or number >= floor)
        if keep:
            shot["id"] = sid
            used.add(sid)
        shots.append(shot)

    counter = max(1, floor, to_int(raw.get("next_id"), 1) or 1,
                  max((shot_number(s) or 0 for s in used), default=0) + 1)
    counter = min(counter, MAX_SHOT_NUMBER + 1)
    for shot in shots:
        if shot["id"]:
            continue
        while f"s{counter}" in used or f"s{counter}" in known:
            counter += 1
        shot["id"] = f"s{counter}"
        used.add(shot["id"])
        counter += 1
    plan["shots"] = shots
    plan["next_id"] = next_id_of({"shots": shots, "next_id": counter})
    return plan


def carry_server_fields(old: dict | None, new: dict) -> dict:
    """``new`` with job_id, clip and narration_audio taken from ``old`` by shot
    id (None for a shot ``old`` does not have). Also keeps ``next_id`` from
    going backwards. Mutates and returns ``new``."""
    old_shots: dict[str, dict] = {}
    if isinstance(old, dict):
        for shot in old.get("shots") or []:
            if isinstance(shot, dict) and shot.get("id"):
                old_shots[str(shot["id"])] = shot
    for shot in new.get("shots") or []:
        previous = old_shots.get(str(shot.get("id")))
        for field in SERVER_FIELDS:
            shot[field] = copy.deepcopy(previous.get(field)) if previous else None
    new["next_id"] = max(next_id_of(new), next_id_of(old) if isinstance(old, dict) else 1)
    return new


def find_shot(plan: dict | None, shot_id: str) -> tuple[int, dict] | None:
    for i, shot in enumerate((plan or {}).get("shots") or []):
        if isinstance(shot, dict) and shot.get("id") == shot_id:
            return i, shot
    return None


def total_seconds(plan: dict | None) -> int:
    return sum(int(s.get("duration") or 0) for s in (plan or {}).get("shots") or [] if isinstance(s, dict))


# ---------------------------------------------------------------------------
# Jobs merged into the plan at read time
# ---------------------------------------------------------------------------

def fallback_clip(shot: dict, job: dict | None) -> dict | None:
    """The clip a shot keeps while it is made again: the finished clip of its
    current job (with that job's id), else the fallback it already had."""
    clip = clip_from_job(job)
    if clip is not None:
        return {**clip, "job_id": job.get("id")}
    stored = shot.get("clip") if isinstance(shot.get("clip"), dict) else None
    if stored and (stored.get("video_id") or stored.get("url")):
        return copy.deepcopy(stored)
    return None


def clip_from_job(job: dict | None) -> dict | None:
    """The finished clip of a video job ({id, status, result, ...} as a dict)."""
    if not job or job.get("status") != "done":
        return None
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    clip = {
        "video_id": _positive_int(result.get("video_id")),
        "url": _url(result.get("url")),
        "thumbnail_url": _url(result.get("thumbnail_url")),
        "duration": _float(result.get("duration")),
    }
    return clip if clip["video_id"] or clip["url"] else None


def _stored_clip(shot: dict) -> dict | None:
    stored = shot.get("clip") if isinstance(shot.get("clip"), dict) else None
    return dict(stored) if stored and (stored.get("video_id") or stored.get("url")) else None


def shot_state(shot: dict, job: dict | None) -> tuple[str, dict | None, str | None]:
    """(status, clip, error) of a shot: draft, producing, done or failed. A
    new take that failed falls back to the stored clip (status done, with the
    reason in ``error``)."""
    stored = _stored_clip(shot)
    if job is not None:
        status = job.get("status")
        if status in UNFINISHED:
            return "producing", None, None
        if status == "done":
            clip = clip_from_job(job)
            if clip is not None:
                return "done", clip, None
            if stored is not None:
                return "done", stored, "The new take could not be read. The previous clip is kept."
            return "failed", None, "The clip could not be read. Make this shot again."
        if status in FAILED:
            reason = job.get("error") or "This shot could not be made."
            if stored is not None:
                return "done", stored, f"The new take did not work. {reason} The previous clip is kept."
            return "failed", None, job.get("error") or "This shot could not be made. Make it again."
    if stored is not None:
        return "done", stored, None
    return "draft", None, None


def merge_jobs(plan: dict | None, jobs: dict[int, dict]) -> dict:
    """A copy of ``plan`` with each shot's job merged in: ``status``, ``clip``,
    ``error`` and ``clip_outdated`` (the clip was made from another prompt or
    length than the shot has now)."""
    out = copy.deepcopy(plan) if isinstance(plan, dict) else empty_plan()
    for shot in out.get("shots") or []:
        job = jobs.get(shot.get("job_id")) if shot.get("job_id") else None
        status, clip, error = shot_state(shot, job)
        shot["status"] = status
        shot["clip"] = clip
        shot["error"] = error
        # The job that made the clip shown: the shot's job, or the one behind
        # the fallback clip.
        maker = job if clip is not None and clip_from_job(job) is not None else (
            jobs.get(clip.get("job_id")) if clip and clip.get("job_id") else None)
        outdated = False
        if clip and maker:
            made_from = maker.get("prompt")
            inputs = maker.get("inputs") if isinstance(maker.get("inputs"), dict) else {}
            made_duration = to_int(inputs.get("duration"))
            outdated = (made_from is not None and made_from != shot.get("prompt")) or (
                made_duration is not None and made_duration != shot.get("duration"))
        shot["clip_outdated"] = bool(outdated)
    return out


def story_status(merged_plan: dict, *, stitching: bool, output: dict | None) -> str:
    """draft, producing, ready (every shot has a clip), stitching or done."""
    if stitching:
        return "stitching"
    shots = merged_plan.get("shots") or []
    if any(s.get("status") == "producing" for s in shots):
        return "producing"
    if shots and all(s.get("status") == "done" for s in shots):
        used = [s["clip"].get("video_id") for s in shots if s.get("clip")]
        if isinstance(output, dict) and output.get("video_id") and output.get("clips") == used:
            return "done"
        return "ready"
    return "draft"
