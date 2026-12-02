"""Joining a character story: one video from the finished shot clips.

quote_stitch(db, story, music=False)  The estimate of joining (render:minute
                                     on the joined length, local work, so
                                     $0 today; music changes nothing: the
                                     track was made already, or is the user's
                                     own from My Assets).
create_stitch_job(db, user, story, *, idempotency_key, expected_usd,
                  music=False, music_level="medium")
                                     Checks every shot has a finished clip
                                     (and a voiced narration where it has
                                     narration), refuses an estimate the user
                                     did not confirm (409 quote_required
                                     without expected_usd), keeps to the same
                                     per user limits as every other job (the
                                     hourly rate and MAX_ACTIVE_JOBS) and
                                     queues a CharacterJob of kind "stitch".
                                     The clips (and the music track) are
                                     snapshotted into job.inputs, so the
                                     render joins exactly what was confirmed.
tick()                               Scheduler entry (in-process scheduler,
                                     never raises): takes the system-wide
                                     render slot (skips the tick when another
                                     render holds it), claims one queued stitch
                                     job with an atomic UPDATE queued ->
                                     finishing, copies the clips and narration
                                     into a private work folder, renders a
                                     720p Timeline (clip sound kept, so lip
                                     synced lines play; narration on top at
                                     each shot's start; with music, the track
                                     under everything, ducked where a line or
                                     the narration is spoken), stores a gallery Video
                                     (video_type "character_story") with a
                                     thumbnail and sets story.output. Any
                                     failure stores a sentence. A failure that
                                     cannot be written right then (the
                                     database busy) leaves the job finishing
                                     with the failure noted in its inputs; the
                                     next tick closes it before anything else.

Also the read-side helpers the stories router shares: the jobs of a plan,
the plan with each shot's job merged in, and the story's unfinished jobs.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time
import uuid
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.characters import CharacterJob, CharacterStory
from app.services.characters import catalog
from app.services.characters import plan as plan_lib
from app.services.faceless.errors import Conflict, InvalidRequest

logger = logging.getLogger(__name__)

VIDEO_TYPE = "character_story"
VIDEO_MODEL = "characters-stitch"
USAGE_ACTION = "character_stitch"
WORK_PREFIX = "character_stitch_"
FPS = 30
TRANSITION_SECONDS = 0.25
MAX_ATTEMPTS = 2
PROGRESS_EVERY_SECONDS = 2.0
CLIP_MAX_BYTES = 200 * 1024 * 1024
AUDIO_MAX_BYTES = 25 * 1024 * 1024
MUSIC_MAX_BYTES = 80 * 1024 * 1024
# The music mix (render engine leveling, as Faceless Studio): voices (lines
# and narration) to -16 LUFS, the music 13 LU under them while ducked, 9 dB
# down under speech, so it opens to about -20 LUFS between lines.
VOICE_LUFS = -16.0
MUSIC_UNDER_VOICE_LU = 13.0
MUSIC_DUCK_DB = -9.0
MUSIC_FADE_IN = 0.4
MUSIC_FADE_OUT = 1.5
# Wall clock budget of one join; past it the render stops and fails.
BUDGET_BASE_SECONDS = 10 * 60
BUDGET_PER_VIDEO_SECOND = 8.0
DISK_MARGIN_BYTES = 512 * 1024 * 1024
# inputs key of a join whose failure could not be written at once.
FAIL_PENDING = "_fail_pending"


class StitchStopped(RuntimeError):
    """A join stopped for a reason whose message is written for the user."""


# ---------------------------------------------------------------------------
# Read side: jobs of a story merged into its plan
# ---------------------------------------------------------------------------

def job_dict(job: CharacterJob) -> dict:
    return {"id": job.id, "kind": job.kind, "status": job.status, "result": job.result, "error": job.error,
            "prompt": job.prompt, "inputs": job.inputs}


def plan_jobs(db: Session, story: CharacterStory) -> dict[int, dict]:
    """{job_id: job dict} of the jobs the plan's shots point at, and of the jobs
    behind their fallback clips (the story owner's only)."""
    ids = set()
    for shot in (story.plan or {}).get("shots") or []:
        if not isinstance(shot, dict):
            continue
        ids.add(shot.get("job_id"))
        if isinstance(shot.get("clip"), dict):
            ids.add(shot["clip"].get("job_id"))
    ids = {i for i in ids if isinstance(i, int) and not isinstance(i, bool)}
    if not ids:
        return {}
    rows = db.query(CharacterJob).filter(CharacterJob.id.in_(ids), CharacterJob.user_id == story.user_id).all()
    return {j.id: job_dict(j) for j in rows}


def merged_plan(db: Session, story: CharacterStory, jobs: dict[int, dict] | None = None) -> dict:
    return plan_lib.merge_jobs(story.plan, plan_jobs(db, story) if jobs is None else jobs)


def active_stitch(db: Session, story: CharacterStory) -> CharacterJob | None:
    return (db.query(CharacterJob)
            .filter(CharacterJob.story_id == story.id, CharacterJob.user_id == story.user_id,
                    CharacterJob.kind == "stitch", CharacterJob.status.in_(plan_lib.UNFINISHED))
            .order_by(CharacterJob.id.desc()).first())


def latest_stitch(db: Session, story: CharacterStory) -> CharacterJob | None:
    return (db.query(CharacterJob)
            .filter(CharacterJob.story_id == story.id, CharacterJob.user_id == story.user_id,
                    CharacterJob.kind == "stitch")
            .order_by(CharacterJob.id.desc()).first())


def unfinished_jobs(db: Session, story: CharacterStory) -> list[CharacterJob]:
    """Every unfinished job of the story (shots and joins)."""
    return (db.query(CharacterJob)
            .filter(CharacterJob.story_id == story.id, CharacterJob.user_id == story.user_id,
                    CharacterJob.status.in_(plan_lib.UNFINISHED)).all())


# ---------------------------------------------------------------------------
# Quote and job
# ---------------------------------------------------------------------------

def frame_size(aspect: str | None) -> tuple[int, int]:
    """(width, height) with STITCH_WIDTH_SHORT_SIDE on the short side, even numbers."""
    short = catalog.STITCH_WIDTH_SHORT_SIDE
    try:
        a, b = (int(x) for x in str(aspect or catalog.DEFAULT_ASPECT).split(":"))
    except ValueError:
        a, b = 9, 16
    if a <= 0 or b <= 0:
        a, b = 9, 16
    if a == b:
        return short, short
    long_side = int(round(short * max(a, b) / min(a, b)))
    long_side += long_side % 2
    return (short, long_side) if a < b else (long_side, short)


def stitch_items(db: Session, story: CharacterStory, jobs: dict[int, dict] | None = None) -> list[dict]:
    """The snapshot a join renders: one entry per shot in order. Raises
    InvalidRequest (a sentence naming the shot) unless every shot has a
    finished clip and every narration has its voice."""
    merged = merged_plan(db, story, jobs)
    shots = merged.get("shots") or []
    if not shots:
        raise InvalidRequest("This story has no shots yet. Plan them with the director first.", code="no_shots")
    items = []
    for n, shot in enumerate(shots, 1):
        name = f"Shot {n}" + (f" ({shot['title']})" if shot.get("title") else "")
        if shot.get("status") == "producing":
            raise InvalidRequest(f"{name} is still being filmed. Join the story when every clip is ready.",
                                 code="not_ready")
        clip = shot.get("clip")
        if shot.get("status") != "done" or not clip:
            raise InvalidRequest(f"{name} has no finished clip yet. Make it first, then join the story.",
                                 code="not_ready")
        narration = (shot.get("narration") or "").strip()
        audio = shot.get("narration_audio") if isinstance(shot.get("narration_audio"), dict) else None
        if narration and not (audio and audio.get("asset_id") and (audio.get("text") or "") == narration):
            raise InvalidRequest(f"The narration of {name.lower()} has no voice yet. Press Make shots to voice it, "
                                 "then join the story.", code="narration_missing")
        line = shot.get("line") if isinstance(shot.get("line"), dict) else None
        items.append({
            "shot_id": shot.get("id"),
            "title": shot.get("title") or "",
            "video_id": clip.get("video_id"),
            "url": clip.get("url"),
            "duration": float(clip.get("duration") or shot.get("duration") or 0),
            "narration": {"asset_id": audio["asset_id"], "url": audio.get("url"), "duration": audio.get("duration")}
            if narration else None,
            "narration_text": narration,
            "line_text": (line or {}).get("text") or "",
        })
    return items


def _quote(db: Session, seconds: float, music: dict | None = None) -> dict:
    from app.services import pricing as pr

    minutes = pr.render_minutes(seconds)
    unit = pr.usd_for(pr.RENDER_MINUTE_KEY)
    usd = pr.render_usd(seconds)
    assumptions = [f"The joined video is about {int(round(seconds))} seconds. Joining runs on this machine.",
                   "Joining keeps each clip's sound and adds the narration."]
    if music:
        length = float(music.get("duration") or 0)
        assumptions.append(f"Music: {music.get('name') or 'your track'} ({length:.0f} s), under the clips and "
                           "quieter wherever a line or the narration is spoken.")
        if length + catalog.MUSIC_FIT_SLACK_SECONDS < seconds:
            assumptions.append(f"The music ends {seconds - length:.0f} s before the story does. Make the music "
                               "again to cover the whole story.")
        elif length - catalog.MUSIC_FIT_SLACK_SECONDS > seconds:
            assumptions.append(f"The music is {length - seconds:.0f} s longer than the story, so it fades out "
                               "before its own ending. Make the music again to end with the story.")
    return {
        "estimated_usd": usd,
        "breakdown": [{"label": "Joining the story", "key": pr.RENDER_MINUTE_KEY, "unit": "minute",
                       "units": minutes, "unit_usd": unit, "usd": usd}],
        "assumptions": assumptions,
        "characters": [],
        "seconds": round(seconds, 2),
        "music": bool(music),
    }


def quote_stitch(db: Session, story: CharacterStory, music: bool = False) -> dict:
    """The estimate of joining the story now (raises InvalidRequest when it cannot be joined)."""
    from . import music as music_lib

    items = stitch_items(db, story)
    track = music_lib.join_music(db, story) if music else None
    return _quote(db, sum(i["duration"] for i in items), track)


def _by_key(db: Session, user_id: int, key: str) -> CharacterJob | None:
    return db.query(CharacterJob).filter(CharacterJob.user_id == user_id,
                                         CharacterJob.idempotency_key == key).first()


def create_stitch_job(db: Session, user, story: CharacterStory, *, idempotency_key: str,
                      expected_usd: float | None, music: bool = False,
                      music_level: str = catalog.DEFAULT_MUSIC_LEVEL) -> CharacterJob:
    """Queue the join. A repeated idempotency_key returns the job it made.
    ``music`` mixes the story's music (characters/music.py) under the clips at
    ``music_level``."""
    from app.services.characters import jobs as jobs_lib
    from app.services.characters import music as music_lib
    from app.services.faceless import activity as fl_activity

    key = (idempotency_key or "").strip()[:80]
    if not key:
        raise InvalidRequest("Missing idempotency key. Reload the page and try again.", code="idempotency_key")
    existing = _by_key(db, user.id, key)
    if existing is not None:
        if existing.kind != "stitch" or existing.story_id != story.id:
            raise Conflict("That request key was already used. Reload the page and try again.",
                           code="idempotency_key")
        return existing
    if active_stitch(db, story) is not None:
        raise Conflict("This story is already being joined. It will be ready in a few minutes.", code="stitching")

    if music_level not in catalog.MUSIC_LEVELS:
        raise InvalidRequest("Choose a music level: low, medium or high.", code="music_level")
    items = stitch_items(db, story)
    seconds = sum(i["duration"] for i in items)
    track = music_lib.join_music(db, story) if music else None
    quote = _quote(db, seconds, track)
    if expected_usd is None:
        raise Conflict("Review the estimate and confirm it to continue.", code="quote_required",
                       extra={"quote": quote})
    if abs(float(expected_usd) - quote["estimated_usd"]) > 0.00005:
        raise Conflict(f"The estimate of joining this story is now {jobs_lib.usd_text(quote['estimated_usd'])}. "
                       "Check it and try again.", code="price_changed", extra={"quote": quote})
    # The same limits as every other character job: joins count toward the
    # hourly rate and the unfinished jobs a user may have.
    fl_activity.check_rate(db, user.id, jobs_lib.RATE_KIND, catalog.JOBS_PER_HOUR, label="generations")
    active = jobs_lib._active_count(db, user.id)
    if active >= catalog.MAX_ACTIVE_JOBS:
        raise jobs_lib._too_many(active)

    width, height = frame_size(story.aspect)
    job = CharacterJob(
        user_id=user.id, kind="stitch", status="queued", story_id=story.id,
        prompt=(story.title or "")[:2000], final_prompt=None, endpoint="render",
        inputs={"aspect": story.aspect, "width": width, "height": height, "seconds": round(seconds, 2),
                "shots": items,
                "music": {**track, "level": music_level} if track else None},
        quote=quote, estimated_usd=float(quote["estimated_usd"]), usd_spent=0.0, attempts=0, idempotency_key=key,
    )
    try:
        db.add(job)
        db.flush()
        # The flush took SQLite's one write lock: two requests cannot both
        # pass the limit.
        active = jobs_lib._active_count(db, user.id, exclude_id=job.id)
        if active >= catalog.MAX_ACTIVE_JOBS:
            raise jobs_lib._too_many(active)
        fl_activity.log_activity(db, user.id, jobs_lib.RATE_KIND, job_id=job.id, job_kind="stitch",
                                 story_id=story.id, seconds=round(seconds, 2), shots=len(items),
                                 music_asset_id=track["asset_id"] if track else None)
        story.status = "stitching"
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = _by_key(db, user.id, key)
        if existing is not None:
            return existing
        raise
    except Exception:
        db.rollback()
        raise
    db.refresh(job)
    return job


# ---------------------------------------------------------------------------
# Timeline
# ---------------------------------------------------------------------------

def build_timeline(aspect: str | None, items: list[dict], music: dict | None = None) -> dict:
    """The render Timeline (dict) for local clips in order.

    ``items``: [{"path", "duration", "narration": local path | None,
    "speech": bool}]. Clips lie back to back; each after the first crossfades
    in over 0.25 s while the previous one keeps playing underneath. Clip
    sound is kept at 0 dB (lip synced lines and native sound); narration
    starts with its shot.

    ``music``: {"path", "gain_db"} or None. The track runs from the start
    under everything, fading in and out. The voices (the narration, and the
    sound of a clip with a spoken line) are leveled to VOICE_LUFS and the
    music sits under them, ducked where they are audible. A clip without a
    line keeps its own sound as it is (role sfx: its ambience neither ducks
    the music nor is raised to voice level). Without music the timeline is
    exactly what joins made before music existed.
    """
    width, height = frame_size(aspect)
    clips: list[dict] = []
    audio: list[dict] = []
    t = 0.0
    for i, item in enumerate(items):
        duration = round(float(item["duration"]), 3)
        first = i == 0
        clip = {
            "start": round(t, 3), "duration": duration, "kind": "video", "src": item["path"], "fit": "cover",
            "transition_in": "cut" if first else "crossfade",
            "transition_duration": 0.0 if first else TRANSITION_SECONDS,
            "video_audio_gain_db": 0.0, "loop_video": False, "hold": "freeze", "speed": 1.0, "grade": False,
        }
        if music:
            clip["video_audio_role"] = "voice" if item.get("speech") else "sfx"
        clips.append(clip)
        if item.get("narration"):
            audio.append({"src": item["narration"], "start": round(t, 3), "role": "voice", "gain_db": 0.0})
        t += duration
    output = {"loudness_lufs": -14, "crf": 20, "preset": "veryfast", "threads": 2}
    if music:
        audio.append({"src": music["path"], "start": 0.0, "role": "music",
                      "gain_db": float(music.get("gain_db") or 0), "fade_in": MUSIC_FADE_IN,
                      "fade_out": MUSIC_FADE_OUT, "duck_under_voice": True, "duck_db": MUSIC_DUCK_DB})
        output.update({"voice_lufs": VOICE_LUFS, "music_under_voice_lu": MUSIC_UNDER_VOICE_LU})
    return {
        "width": width, "height": height, "fps": FPS, "duration": round(t, 3), "background": "#000000",
        "clips": clips, "overlays": [], "audio": audio, "output": output,
    }


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------

def work_root() -> str | None:
    from app.services.faceless.render_job import work_root as faceless_root

    return faceless_root()


def _sweep_workdirs() -> None:
    """Remove work folders of a join whose process died (called with the slot held)."""
    root = work_root() or tempfile.gettempdir()
    try:
        names = [n for n in os.listdir(root) if n.startswith(WORK_PREFIX)]
    except OSError:
        return
    for name in names:
        shutil.rmtree(os.path.join(root, name), ignore_errors=True)


def tick() -> None:
    """Scheduler entry: join at most one queued story. Never raises."""
    try:
        from app.database import SessionLocal

        db = SessionLocal()
    except Exception:
        logger.exception("Character stitch tick could not open a session")
        return
    try:
        _tick(db)
    except Exception:
        logger.exception("Character stitch tick failed")
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        db.close()


def _tick(db: Session) -> int | None:
    from app.services.render_queue import render_slot

    waiting = db.query(CharacterJob.id).filter(
        CharacterJob.kind == "stitch", CharacterJob.status.in_(plan_lib.UNFINISHED)).first()
    db.rollback()
    if waiting is None:
        return None
    with render_slot("characters") as acquired:
        if not acquired:
            return None  # another render (any studio) holds the slot
        _sweep_workdirs()
        _recover_orphans(db)
        job_id = _claim(db)
        if job_id is None:
            return None
        execute(db, job_id)
        return job_id


def _recover_orphans(db: Session) -> None:
    """With the slot held no join is rendering, so a stitch job still marked
    finishing (or submitted, where a stale claim release may have put it)
    lost its process: requeued once, then failed."""
    for job in db.query(CharacterJob).filter(CharacterJob.kind == "stitch",
                                             CharacterJob.status.in_(("submitted", "finishing"))).all():
        pending = (job.inputs or {}).get(FAIL_PENDING) if isinstance(job.inputs, dict) else None
        if isinstance(pending, dict):
            # A join whose failure could not be written: fail it now, never
            # render it again.
            job_id = job.id
            db.rollback()
            _fail(db, job_id, str(pending.get("message") or "The story could not be joined."),
                  reason=str(pending.get("reason") or "stitch failed"))
        elif int(job.attempts or 0) >= MAX_ATTEMPTS:
            job_id = job.id
            db.rollback()
            _fail(db, job_id, "Joining the story stopped responding.", reason="stitch stopped responding")
        else:
            logger.warning(f"Character stitch {job.id} was orphaned (process died); requeued")
            job.status = "queued"
            db.commit()


def _claim(db: Session) -> int | None:
    row = (db.query(CharacterJob.id)
           .filter(CharacterJob.kind == "stitch", CharacterJob.status == "queued")
           .order_by(CharacterJob.created_at, CharacterJob.id).first())
    if row is None:
        db.rollback()
        return None
    now = datetime.utcnow()
    claimed = db.query(CharacterJob).filter(CharacterJob.id == row.id, CharacterJob.status == "queued").update(
        {CharacterJob.status: "finishing", CharacterJob.checked_at: now, CharacterJob.submitted_at: now,
         CharacterJob.completed_at: now, CharacterJob.attempts: CharacterJob.attempts + 1},
        synchronize_session=False)
    db.commit()
    return row.id if claimed == 1 else None


def _fail(db: Session, job_id: int, message: str, *, reason: str) -> None:
    """Mark the job failed with ``message``, in one commit. When that cannot
    be written (the database busy), the job stays unfinished with the failure
    noted in its inputs (FAIL_PENDING) and _recover_orphans retries this on
    the next tick."""
    job = db.query(CharacterJob).filter(CharacterJob.id == job_id).populate_existing().first()
    if job is None:
        return
    if job.status in ("done", "failed", "cancelled"):
        db.rollback()
        return
    try:
        job.status = "failed"
        job.error = message[:1000]
        job.result = None
        job.completed_at = datetime.utcnow()
        if job.story_id:
            story = db.query(CharacterStory).filter(CharacterStory.id == job.story_id).first()
            if story is not None and story.status == "stitching":
                story.status = "ready"
        db.commit()
    except Exception:
        db.rollback()
        logger.exception(f"Character stitch {job_id}: the failure could not be written; the next tick retries it")
        _note_failure(db, job_id, message, reason)
        return
    _notify(db, job.user_id, "failed", None, message)


def _note_failure(db: Session, job_id: int, message: str, reason: str) -> None:
    """Keep a failed join unfinished (finishing) with its failure in inputs,
    for _recover_orphans to close it later."""
    try:
        job = db.query(CharacterJob).filter(CharacterJob.id == job_id).populate_existing().first()
        if job is None or job.status in ("done", "failed", "cancelled"):
            db.rollback()
            return
        inputs = dict(job.inputs or {})
        inputs[FAIL_PENDING] = {"message": message[:1000], "reason": reason[:200]}
        job.inputs = inputs
        job.status = "finishing"
        job.result = None
        db.commit()
    except Exception:
        # Still unfinished either way: the orphan recovery picks it up, and
        # past MAX_ATTEMPTS it is failed.
        db.rollback()
        logger.exception(f"Character stitch {job_id}: the failure could not be noted")


def _read_stored(db: Session, user_id: int, *, video_id=None, asset_id=None) -> bytes | None:
    """Bytes of the user's own gallery video or My Assets file, from storage."""
    from app.services.faceless import media
    from app.services.storage_service import storage_service

    try:
        if video_id:
            from app.models.content import Video

            video = db.query(Video).filter(Video.id == int(video_id), Video.user_id == user_id).first()
            db.rollback()
            if video is not None:
                return media.run_async(storage_service.get_file_bytes(video.filename, "videos", user_id=user_id))
        if asset_id:
            from app.services import assets

            asset = assets.owned(db, user_id, int(asset_id))
            filename, storage = asset.filename, asset.storage_type
            db.rollback()
            return media.run_async(storage_service.get_file_bytes(filename, storage, user_id=user_id))
    except Exception as exc:
        db.rollback()
        logger.warning(f"Character stitch: stored file read failed ({type(exc).__name__}: {exc})")
    return None


def _fetch(url: str | None, max_bytes: int) -> bytes | None:
    """A stored file by its URL: an own /static file is read from disk, any
    other address goes through the SSRF-safe fetcher."""
    if not url:
        return None
    from app.services.storage_service import read_local_media
    from app.services.url_fetch import fetch_bytes

    try:
        local = read_local_media(url)
        if local is not None:
            if local.stat().st_size > max_bytes:
                return None
            return local.read_bytes()
        if not str(url).startswith(("http://", "https://")):
            return None
        return fetch_bytes(url, max_bytes=max_bytes, timeout=120)
    except Exception as exc:
        logger.warning(f"Character stitch: download failed ({type(exc).__name__}: {exc})")
        return None


def _save(content: bytes, path: str, reserve: int) -> str:
    if shutil.disk_usage(os.path.dirname(path)).free < len(content) + reserve:
        raise StitchStopped("The story could not be joined right now. Please try again in a few minutes")
    with open(path, "wb") as fh:
        fh.write(content)
    return path


def execute(db: Session, job_id: int) -> None:
    from app.models.content import Video
    from app.render import RenderCancelled, measure_media, render_timeline
    from app.services.faceless import media

    job = db.query(CharacterJob).filter(CharacterJob.id == job_id).first()
    if job is None:
        return
    user_id = job.user_id
    story = None
    if job.story_id:
        story = db.query(CharacterStory).filter(CharacterStory.id == job.story_id,
                                                CharacterStory.user_id == user_id).first()
    if story is None:
        db.rollback()
        _fail(db, job_id, "The story was deleted before it could be joined.", reason="story deleted")
        return
    inputs = dict(job.inputs or {})
    shots = list(inputs.get("shots") or [])
    music = inputs.get("music") if isinstance(inputs.get("music"), dict) else None
    aspect = inputs.get("aspect") or story.aspect
    seconds = float(inputs.get("seconds") or 0) or 60.0
    db.rollback()

    try:
        workdir = tempfile.mkdtemp(prefix=f"{WORK_PREFIX}{job_id}_", dir=work_root())
    except OSError as exc:
        logger.error(f"Character stitch {job_id} could not make its work folder: {exc}")
        _fail(db, job_id, "The story could not be joined right now (no work space).", reason="no work space")
        return
    budget = BUDGET_BASE_SECONDS + BUDGET_PER_VIDEO_SECOND * seconds
    reserve = DISK_MARGIN_BYTES + int(1_000_000 * seconds)
    started = time.monotonic()
    state = {"last": 0.0, "timeout": False}
    stored_files: list[dict] = []

    def cancelled() -> bool:
        if time.monotonic() - started > budget:
            state["timeout"] = True
        return state["timeout"]

    def progress(fraction: float) -> None:
        """Progress and heartbeat. completed_at holds the claim time of a
        finishing job (jobs.py convention); keeping it fresh stops the stale
        claim release of jobs.tick from taking a long render back."""
        now = time.monotonic()
        if now - state["last"] < PROGRESS_EVERY_SECONDS and fraction < 1.0:
            return
        state["last"] = now
        stamp = datetime.utcnow()
        try:
            db.query(CharacterJob).filter(CharacterJob.id == job_id, CharacterJob.status == "finishing").update(
                {CharacterJob.result: {"progress": int(max(0.0, min(1.0, float(fraction))) * 95)},
                 CharacterJob.checked_at: stamp, CharacterJob.completed_at: stamp}, synchronize_session=False)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.warning(f"Character stitch {job_id}: progress update failed: {exc}")

    try:
        if not shots:
            raise StitchStopped("This story has no clips to join")
        src = os.path.join(workdir, "src")
        os.makedirs(src, exist_ok=True)
        items = []
        for n, shot in enumerate(shots, 1):
            content = _read_stored(db, user_id, video_id=shot.get("video_id")) or _fetch(shot.get("url"),
                                                                                         CLIP_MAX_BYTES)
            if not content:
                raise StitchStopped(f"The clip of shot {n} is missing. Make that shot again, then join the story")
            path = _save(content, os.path.join(src, f"clip_{n}.mp4"), reserve)
            del content
            try:
                length = float(measure_media(path).get("duration") or 0)
            except Exception as exc:
                logger.warning(f"Character stitch {job_id}: clip {n} could not be measured: {exc}")
                length = 0.0
            if length < 0.2:
                raise StitchStopped(f"The clip of shot {n} could not be read. Make that shot again, then join "
                                    "the story")
            narration_path = None
            narration = shot.get("narration") if isinstance(shot.get("narration"), dict) else None
            if narration:
                audio = _read_stored(db, user_id, asset_id=narration.get("asset_id")) or _fetch(
                    narration.get("url"), AUDIO_MAX_BYTES)
                if not audio:
                    raise StitchStopped(f"The narration of shot {n} is missing. Press Make shots to voice it "
                                        "again, then join the story")
                narration_path = _save(audio, os.path.join(src, f"narration_{n}.mp3"), reserve)
            items.append({"path": path, "duration": length, "narration": narration_path,
                          "speech": bool((shot.get("line_text") or "").strip())})
            state["last"] = 0.0
            progress(0.0)
        music_track = None
        if music:
            track = _read_stored(db, user_id, asset_id=music.get("asset_id")) or _fetch(music.get("url"),
                                                                                       MUSIC_MAX_BYTES)
            if not track:
                raise StitchStopped("The story's music is missing from My Assets. Make music again or pick "
                                    "another track, then join the story")
            music_track = {"path": _save(track, os.path.join(src, "music.mp3"), reserve),
                           "gain_db": catalog.MUSIC_LEVELS.get(str(music.get("level") or ""), 0.0)}
            del track
        if cancelled():
            raise RenderCancelled("join timed out")

        timeline = build_timeline(aspect, items, music_track)
        out_path = os.path.join(workdir, f"out_{uuid.uuid4().hex}.mp4")
        result = render_timeline(timeline, out_path, workdir=os.path.join(workdir, "engine"),
                                 progress=progress, cancel=cancelled)
        thumb = media.video_thumbnail(result.path, at_seconds=min(1.5, max(0.1, result.duration / 3)))
        stored = media.run_async(media.store_file(result.path, user_id=user_id, storage="videos",
                                                  prefix="character_story", ext=".mp4", content_type="video/mp4"))
        stored_files.append(stored)
        thumb_stored = None
        if thumb:
            thumb_stored = media.run_async(media.store_bytes(thumb, user_id=user_id, storage="thumbnails",
                                                             prefix="character_story_thumb", ext=".jpg",
                                                             content_type="image/jpeg"))
            stored_files.append(thumb_stored)

        job = db.query(CharacterJob).filter(CharacterJob.id == job_id).populate_existing().first()
        story = db.query(CharacterStory).filter(CharacterStory.id == job.story_id).populate_existing().first() \
            if job is not None and job.story_id else None
        if job is None or story is None:
            raise StitchStopped("The story was deleted while it was being joined")
        spoken = [s.get("line_text") or "" for s in shots] + [s.get("narration_text") or "" for s in shots]
        transcript = " ".join(" ".join(spoken).split())
        video = Video(
            filename=stored["file"],
            thumbnail_filename=thumb_stored["file"] if thumb_stored else None,
            prompt=(story.title or "")[:2000],
            transcript=transcript[:20000] or None,
            video_type=VIDEO_TYPE,
            has_subtitles=0,
            duration_seconds=round(float(result.duration), 3),
            width=result.width,
            height=result.height,
            fps=FPS,
            model=VIDEO_MODEL,
            file_size_bytes=int(result.size_bytes),
            user_id=user_id,
        )
        db.add(video)
        db.flush()
        url = video.get_url()
        thumbnail_url = video.get_thumbnail_url() if thumb_stored else None
        job.result = {"video_id": video.id, "url": url, "thumbnail_url": thumbnail_url, "width": video.width,
                      "height": video.height, "duration": video.duration_seconds}
        job.status = "done"
        job.error = None
        job.completed_at = datetime.utcnow()
        story.output = {"video_id": video.id, "url": url, "thumbnail_url": thumbnail_url,
                        "duration": video.duration_seconds, "job_id": job.id,
                        "clips": [s.get("video_id") for s in shots], "made_at": datetime.utcnow().isoformat()}
        story.status = "done"
        story.updated_at = datetime.utcnow()
        db.commit()
        _notify(db, user_id, "completed", video.id)
        logger.info(f"Character stitch {job_id} done: video {video.id}, {result.duration:.1f} s")
    except RenderCancelled:
        db.rollback()
        _discard(stored_files, user_id)
        logger.error(f"Character stitch {job_id} exceeded its {budget:.0f} s budget and was stopped")
        _fail(db, job_id, "Joining the story took too long and was stopped.", reason="stitch timed out")
    except Exception as exc:
        db.rollback()
        _discard(stored_files, user_id)
        if isinstance(exc, StitchStopped):
            logger.warning(f"Character stitch {job_id} stopped: {exc}")
            shown = str(exc)
        else:
            logger.exception(f"Character stitch {job_id} failed")
            shown = "The story could not be joined. Please try again"
        _fail(db, job_id, f"{shown}.", reason="stitch failed")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _discard(files: list[dict], user_id: int) -> None:
    """Delete files stored for a join that then failed (they would count
    against the user's storage with nothing pointing at them)."""
    if not files:
        return
    from app.services.faceless import media

    for entry in files:
        try:
            media.run_async(media.delete_stored(entry, user_id))
        except Exception as exc:
            logger.warning(f"Character stitch: could not delete an unused file: {exc}")


def _notify(db: Session, user_id: int, status: str, video_id: int | None, error: str | None = None) -> None:
    try:
        from app.services.alert_service import send_job_completion_notification

        send_job_completion_notification(db=db, user_id=user_id, job_type="video", status=status,
                                         result_id=video_id, error_message=error)
    except Exception as exc:
        db.rollback()
        logger.warning(f"Character stitch notification failed: {exc}")
