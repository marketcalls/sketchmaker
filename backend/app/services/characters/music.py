"""Story music: one instrumental track for a character story, mixed under the
voices when the story is joined (docs/CHARACTERS.md, "Music").

A story's music (CharacterStory.music) is always a My Assets audio file:

  composed   A CharacterJob of kind "music" (jobs.py runs it like every other
             provider request: estimated, submitted, polled, recorded in
             usage_log when it lands). ElevenLabs Music composes one
             instrumental track to the story's length, its sections changing
             at shot cuts (opening, development, peak, ending); the ending
             follows the format (a micro drama ends suspended, an ad lands).
             The track is saved to My Assets (source "music", the user's
             counted videos/ folder) and becomes the story's music.
  picked     Any audio file the user already has in My Assets (free).

  plan_music(db, user_id, request)  The jobs.py plan of a music job: request
                                    {kind: "music", story_id, mood}. Spends nothing.
  store_music(db, job, result, trash)  jobs.STORERS["music"].
  story_timing(db, story)           (seconds, shot cut times) of the story now.
  music_view(db, story, seconds)    The story view's "music".
  use_asset(db, story, asset_id)    A My Assets audio file as the music (no commit).
  join_music(db, story)             What a join mixes in, or InvalidRequest.
  active_music_job / latest_music_job  The story's music jobs.

The writers' rule holds here too: the plan names a sound (instruments, tempo,
key, arrangement), never an artist, composer, film or brand.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.database import apply_row_lock
from app.models.characters import CharacterJob, CharacterStory
from app.services import pricing as pr
from app.services.faceless.errors import InvalidRequest, NotFound

from . import catalog

logger = logging.getLogger(__name__)

SECTION_MIN_SECONDS = 3.0     # the provider's shortest section
SECTION_MAX_SECONDS = 120.0   # and its longest
# Section boundaries move to a shot cut this close (or 8 percent of the track).
SNAP_SECONDS = 2.5
MUSIC_PRICE_LABEL = "Music (ElevenLabs Music)"

# The arc every track follows, as fractions of its length. The ending's
# styles come from the story format.
ARC: list[tuple[str, float, list[str], list[str]]] = [
    ("opening", 0.20, ["sparse arrangement", "quiet introduction of the main theme"], ["full drums", "loud"]),
    ("development", 0.45, ["the theme develops", "gradually building movement and tension"], []),
    ("peak", 0.23, ["fullest arrangement", "emotional peak of the piece"], []),
    ("ending", 0.12, [], []),
]
ENDINGS: dict[str, list[str]] = {
    "micro_drama": ["ends on a suspended, unresolved chord", "a short cliffhanger sting at the very end"],
    "ad": ["confident resolved ending", "a clean final hit"],
}
DEFAULT_ENDING = ["resolves gently", "a clear final cadence"]
GLOBAL_STYLES = ["instrumental film score", "underscore that leaves room for dialogue"]
NO_VOICE_STYLES = ["vocals", "singing", "lyrics"]


def mood_of(mood_id: str | None) -> dict | None:
    return next((m for m in catalog.MUSIC_MOODS if m["id"] == mood_id), None)


def mood_label(mood_id: str | None) -> str | None:
    mood = mood_of(mood_id)
    return mood["label"] if mood else None


def default_mood(story: CharacterStory) -> str:
    return catalog.DEFAULT_MUSIC_MOOD.get(story.format or "", "documentary")


# ---------------------------------------------------------------------------
# Timing and the composition plan
# ---------------------------------------------------------------------------

def _clip_length(shot: dict) -> float:
    """The length of the shot's clip, 0 when it has none."""
    clip = shot.get("clip") if isinstance(shot.get("clip"), dict) else None
    try:
        return max(0.0, float((clip or {}).get("duration") or 0))
    except (TypeError, ValueError):
        return 0.0


def story_timing(db: Session, story: CharacterStory, merged: dict | None = None) -> tuple[float, list[float]]:
    """(Length in seconds, shot cut times) of the story as it would be joined
    now: a shot's clip length where it has a clip, else its planned length."""
    from . import stitch

    plan = merged if merged is not None else stitch.merged_plan(db, story)
    t = 0.0
    cuts: list[float] = []
    for shot in plan.get("shots") or []:
        if not isinstance(shot, dict):
            continue
        length = _clip_length(shot)
        if not length:
            try:
                length = float(shot.get("duration") or 0)
            except (TypeError, ValueError):
                length = 0.0
        if length <= 0:
            continue
        if t > 0:
            cuts.append(round(t, 3))
        t += length
    return round(t, 2), cuts


def sections(length: float, cuts: list[float], story_format: str | None) -> list[dict]:
    """Composition plan sections for a track of ``length`` seconds: the ARC
    with its boundaries moved to the nearest shot cut, each 3 to 120 s, the
    durations adding up to the track exactly."""
    arc = [(name, frac, list(pos), list(neg)) for name, frac, pos, neg in ARC]
    arc[-1][2].extend(ENDINGS.get(story_format or "", DEFAULT_ENDING))
    tolerance = max(SNAP_SECONDS, length * 0.08)
    bounds: list[float] = []
    acc = 0.0
    for _, frac, _, _ in arc[:-1]:
        acc += frac * length
        near = min(cuts, key=lambda c: abs(c - acc)) if cuts else acc
        bounds.append(near if abs(near - acc) <= tolerance else acc)
    edges = [0.0] + sorted(bounds) + [length]
    raw = [[spec, max(0.0, b - a)] for spec, a, b in zip(arc, edges[:-1], edges[1:])]
    merged: list[list] = []
    for spec, seconds in raw:
        if merged and seconds < SECTION_MIN_SECONDS:
            # A short section joins the one before it; a short ending keeps
            # its styles there (the track still has to end the right way).
            prev = merged[-1]
            if spec[0] == "ending":
                prev[0] = (prev[0][0], prev[0][1], prev[0][2] + spec[2], prev[0][3])
            prev[1] += seconds
        elif merged and merged[-1][1] < SECTION_MIN_SECONDS:
            # A short section before this one is taken into it.
            merged[-1] = [spec, merged[-1][1] + seconds]
        else:
            merged.append([spec, seconds])
    out: list[dict] = []
    for (name, _, pos, neg), seconds in merged:
        parts = max(1, math.ceil(seconds / SECTION_MAX_SECONDS))
        for k in range(parts):
            out.append({
                "section_name": name if parts == 1 else f"{name} part {k + 1}",
                "seconds": seconds / parts,
                "positive_local_styles": pos,
                "negative_local_styles": neg,
                "lines": [],
            })
    total_ms = int(round(length * 1000))
    used = 0
    for i, sec in enumerate(out):
        ms = total_ms - used if i == len(out) - 1 else int(round(sec["seconds"] * 1000))
        sec.pop("seconds")
        sec["duration_ms"] = max(3000, min(120000, ms))
        used += sec["duration_ms"]
    return out


def composition_plan(mood_id: str, length: float, cuts: list[float], story_format: str | None) -> dict:
    mood = mood_of(mood_id) or {}
    positive = list(mood.get("positive") or []) + GLOBAL_STYLES
    negative = list(mood.get("negative") or [])
    negative += [s for s in NO_VOICE_STYLES if s not in negative]
    return {"positive_global_styles": positive, "negative_global_styles": negative,
            "sections": sections(length, cuts, story_format)}


# ---------------------------------------------------------------------------
# The music job's plan (jobs._plan dispatches "music" here)
# ---------------------------------------------------------------------------

def plan_music(db: Session, user_id: int, request: dict) -> dict:
    from app.services import assets

    from . import jobs as jobs_lib

    story_id = jobs_lib._int(request.get("story_id"), "Choose the story to make music for.", code="story")
    story = db.query(CharacterStory).filter(CharacterStory.id == story_id,
                                            CharacterStory.user_id == user_id).first()
    if story is None:
        raise NotFound("Story not found.", code="not_found")
    mood_id = str(request.get("mood") or default_mood(story)).strip().lower()
    mood = mood_of(mood_id)
    if mood is None:
        raise InvalidRequest("Choose one of the music moods.", code="unknown_mood")
    from . import stitch

    merged = stitch.merged_plan(db, story)
    seconds, cuts = story_timing(db, story, merged)
    if seconds <= 0:
        raise InvalidRequest("This story has no shots yet. Plan them with the director first, then make its "
                             "music.", code="no_shots")
    if seconds < catalog.MUSIC_MIN_SECONDS:
        raise InvalidRequest(f"The story is {seconds:g} s long. Music needs at least "
                             f"{catalog.MUSIC_MIN_SECONDS} s of story.", code="too_short")
    length = round(min(float(catalog.MUSIC_MAX_SECONDS), seconds), 1)
    try:
        assets.check_room(db, user_id)
    except assets.AssetError as exc:
        raise InvalidRequest(f"{exc} The music is saved there.", code="assets_full")

    plan = composition_plan(mood_id, length, cuts, story.format)
    arguments = {"composition_plan": plan, "respect_sections_durations": True, "output_format": "mp3_44100_128"}
    minutes = pr.music_minutes(length)
    unit = pr.usd_for(pr.ELEVEN_MUSIC_KEY)
    usd = pr.music_usd(length)
    notes = [
        f"One instrumental {mood['label'].lower()} track of {length:g} s, composed to the story's length with its "
        "changes on shot cuts, saved in My Assets.",
        "Billed per started minute of music.",
    ]
    if any(not _clip_length(s) for s in merged.get("shots") or [] if isinstance(s, dict)):
        notes.append("Some shots have no clip yet, so their planned lengths are used. If the clips come out "
                     "longer or shorter, make the music again to fit them exactly.")
    lines = [jobs_lib._line(MUSIC_PRICE_LABEL, pr.ELEVEN_MUSIC_KEY, "minute", minutes, unit, usd)]
    quote = jobs_lib._quote_of(lines, notes, [])
    summary = (f"{mood['label']} music, {length:g} s: " + ", ".join(plan["positive_global_styles"]) + ". Sections: "
               + ", ".join(f"{s['section_name']} {s['duration_ms'] / 1000:g} s" for s in plan["sections"]) + ".")
    return {
        "kind": "music", "character": None, "chars": [], "endpoint": catalog.MUSIC_ENDPOINT,
        "arguments": arguments, "final_prompt": summary, "prompt": f"Music for {story.title or 'a story'}"[:2000],
        "model": catalog.MUSIC_ENDPOINT, "price_keys": [pr.ELEVEN_MUSIC_KEY],
        "inputs": {"story_id": story.id, "mood": mood_id, "seconds": length, "story_seconds": seconds,
                   "sections": [s["section_name"] for s in plan["sections"]]},
        "quote": quote, "voice": None, "look": None,
    }


# ---------------------------------------------------------------------------
# Storing the track (the caller holds the job's finishing claim)
# ---------------------------------------------------------------------------

def _audio_file(result: dict) -> dict:
    file = (result or {}).get("audio")
    if isinstance(file, list):
        file = file[0] if file else None
    if isinstance(file, str):
        file = {"url": file}
    if not isinstance(file, dict) or not file.get("url"):
        raise ValueError("The provider returned no audio")
    return file


def store_music(db: Session, job: CharacterJob, result: dict, trash: list[dict]) -> None:
    from app.services import assets
    from app.services.faceless import media

    from . import jobs as jobs_lib

    file = _audio_file(result)
    content = jobs_lib._download(file, media.RESULT_AUDIO_MAX_BYTES, "audio")
    ext = media.ext_from_result(file, ".mp3")
    content_type = "audio/mpeg" if ext == ".mp3" else media.content_type_for(ext)
    try:
        info = assets._audio(content, ext, content_type)
    except assets.AssetError as exc:
        raise ValueError(f"The music could not be read: {exc}")
    inputs = dict(job.inputs or {})
    mood_id = inputs.get("mood")
    story = db.query(CharacterStory).filter(CharacterStory.id == job.story_id,
                                            CharacterStory.user_id == job.user_id).first() if job.story_id else None
    title = (story.title if story is not None else None) or "Story"
    name = assets.clean_name(f"{title}: music ({mood_label(mood_id) or 'instrumental'})", "Story music")
    try:
        assets.check_room(db, job.user_id)
    except assets.AssetError as exc:
        raise jobs_lib._Refused(f"{exc} Then make the music again.")
    asset = jobs_lib._run(assets.store(
        db, job.user_id, info, name, source="music", commit=False,
        extra={"provider": "ElevenLabs Music via fal.ai", "endpoint": job.endpoint, "mood": mood_id,
               "story_id": job.story_id, "job_id": job.id, "instrumental": True,
               "note": "AI-generated music made for this account. Keep this receipt with the video."},
    ))
    trash.append({"file": asset.filename, "storage": asset.storage_type})

    locked = jobs_lib._lock_finishing(db, job.id)
    duration = round(float(info.get("duration") or 0), 3)
    if locked.story_id:
        story = apply_row_lock(db.query(CharacterStory).filter(
            CharacterStory.id == locked.story_id, CharacterStory.user_id == locked.user_id).populate_existing()).first()
        if story is not None:
            story.music = {"asset_id": asset.id, "name": asset.name, "duration": duration, "mood": mood_id,
                           "source": "composed", "seconds": inputs.get("story_seconds"), "job_id": locked.id,
                           "made_at": datetime.utcnow().isoformat()}
            flag_modified(story, "music")
            story.updated_at = datetime.utcnow()
    jobs_lib.record_landed(db, locked, jobs_lib._job_usd(locked), units=pr.music_minutes(duration), unit="minute",
                           detail={"asset_id": asset.id})
    jobs_lib._done(locked, {"asset_id": asset.id, "url": assets.url_of(asset), "duration": duration})
    db.commit()
    trash.clear()
    logger.info(f"Character job {job.id}: music asset {asset.id} ({duration:.1f} s) stored")


# ---------------------------------------------------------------------------
# Story side: view, pick from My Assets, join
# ---------------------------------------------------------------------------

def _asset(db: Session, user_id: int, asset_id):
    from app.models.asset import UserAsset

    try:
        aid = int(asset_id)
    except (TypeError, ValueError):
        return None
    return db.query(UserAsset).filter(UserAsset.id == aid, UserAsset.user_id == user_id,
                                      UserAsset.kind == "audio").first()


def music_view(db: Session, story: CharacterStory, seconds: float | None = None) -> dict | None:
    """{asset_id, name, url, duration, mood, mood_label, source, made_at,
    missing, fits, story_seconds} of the story's music, or None."""
    from app.services import assets

    stored = story.music if isinstance(story.music, dict) else None
    if not stored or not stored.get("asset_id"):
        return None
    asset = _asset(db, story.user_id, stored.get("asset_id"))
    if seconds is None:
        seconds, _ = story_timing(db, story)
    duration = float((asset.duration_seconds if asset is not None else None) or stored.get("duration") or 0)
    return {
        "asset_id": stored.get("asset_id"),
        "name": asset.name if asset is not None else stored.get("name"),
        "url": assets.url_of(asset) if asset is not None else None,
        "duration": round(duration, 2) if duration else None,
        "mood": stored.get("mood"),
        "mood_label": mood_label(stored.get("mood")),
        "source": stored.get("source") or "asset",
        "made_at": stored.get("made_at"),
        # Deleted from My Assets since it was chosen.
        "missing": asset is None,
        # Its length still matches the story (within the slack).
        "fits": bool(duration) and abs(duration - float(seconds or 0)) <= catalog.MUSIC_FIT_SLACK_SECONDS,
        "story_seconds": seconds,
    }


def use_asset(db: Session, story: CharacterStory, asset_id) -> None:
    """Make a My Assets audio file the story's music. No commit."""
    asset = _asset(db, story.user_id, asset_id)
    if asset is None:
        raise NotFound("That audio file is not in your My Assets.", code="asset")
    duration = float(asset.duration_seconds or 0)
    if duration < 3:
        raise InvalidRequest("Pick a track of at least 3 seconds for the music.", code="too_short")
    story.music = {"asset_id": asset.id, "name": asset.name, "duration": round(duration, 3), "mood": None,
                   "source": "asset", "seconds": None, "job_id": None, "made_at": datetime.utcnow().isoformat()}
    flag_modified(story, "music")
    story.updated_at = datetime.utcnow()


def join_music(db: Session, story: CharacterStory) -> dict:
    """{asset_id, url, duration, name} of the music a join mixes in. Raises
    InvalidRequest when the story has none or it was deleted from My Assets."""
    from app.services import assets

    stored = story.music if isinstance(story.music, dict) else None
    if not stored or not stored.get("asset_id"):
        raise InvalidRequest("This story has no music yet. Make music for it or pick a track from My Assets, "
                             "or join it without music.", code="no_music")
    asset = _asset(db, story.user_id, stored.get("asset_id"))
    if asset is None:
        raise InvalidRequest("The story's music is no longer in My Assets. Make music again, pick another "
                             "track, or join without music.", code="music_missing")
    return {"asset_id": asset.id, "url": assets.url_of(asset), "duration": float(asset.duration_seconds or 0),
            "name": asset.name}


def _music_jobs(db: Session, story: CharacterStory):
    return db.query(CharacterJob).filter(CharacterJob.story_id == story.id, CharacterJob.user_id == story.user_id,
                                         CharacterJob.kind == "music")


def active_music_job(db: Session, story: CharacterStory) -> CharacterJob | None:
    from . import plan as plan_lib

    return _music_jobs(db, story).filter(CharacterJob.status.in_(plan_lib.UNFINISHED)) \
        .order_by(CharacterJob.id.desc()).first()


def latest_music_job(db: Session, story: CharacterStory) -> CharacterJob | None:
    return _music_jobs(db, story).order_by(CharacterJob.id.desc()).first()
