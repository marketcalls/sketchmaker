"""Character stories API (/api/characters/stories). Contract: docs/CHARACTERS.md.

  GET    ""                     {stories: [StorySummary]} ?archived=false
  POST   ""                     {idea, format, aspect, target_seconds, cast_ids, title?} -> Story
                                (no model call; the idea is kept in plan.notes)
  GET    /{id}                  Story
  PATCH  /{id}                  {title?, is_archived?, narrator?: {provider, voice, language?}} -> Story
  DELETE /{id}                  {deleted: true} (409 while a job of the story is unfinished)
  POST   /{id}/messages         {message} -> {reply, tools_used, story}
                                409 busy, 503 the director failed (the plan is unchanged)
  PUT    /{id}/plan             {plan, expected_version} -> Story (free; 409 code version_conflict)
  POST   /{id}/quote            {step: shots | stitch | music, shot_ids?, music?, mood?} -> Quote
                                (400 with the reason)
  POST   /{id}/produce          {shot_ids?, video_model?, resolution?, expected_usd, idempotency_key}
                                -> {jobs, story, warnings}
  POST   /{id}/music            {mood, expected_usd, idempotency_key} -> Job (kind "music": an
                                instrumental track composed to the story, saved in My Assets and set
                                as the story's music when ready)
  PUT    /{id}/music            {asset_id} -> Story (a My Assets audio file as the music; free)
  DELETE /{id}/music            -> Story (no music; the file stays in My Assets)
  POST   /{id}/stitch           {expected_usd, idempotency_key, music?, music_level?} -> Job

Story = {id, title, format, format_label, aspect, target_seconds, cast_ids, cast: [Character],
  plan: StoryPlan with each shot's job merged in (status draft | producing | done | failed, clip,
  error, clip_outdated), plan_version, total_seconds, messages, narrator, narrator_label, status
  (draft | producing | ready | stitching | done), output, stitch_job, music, music_job,
  music_moods, music_mood_default, video_models, video_model_default, video_resolution_default, busy,
  turns_used, usd_spent, is_archived, created_at, updated_at}

Errors are FacelessError JSON {detail, code, ...}. One director turn, plan edit or
produce runs at a time per story (busy_until, 409 code "busy"). The steps that
spend money (produce, music, stitch) start only on the estimate the user saw:
without expected_usd they answer 409 quote_required with the current quote.
Director turns are language model calls, logged in llm_usage by the director.
"""

import copy
import logging
from datetime import datetime, timedelta
from typing import Literal, Optional

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.database import apply_row_lock
from app.dependencies import CurrentUser, DbSession
from app.middleware.rate_limiter import limiter
from app.models.characters import CharacterJob, CharacterLook, CharacterStory
from app.models.faceless import FacelessCharacter
from app.services import pricing as pr
from app.services.characters import catalog, director, stitch
from app.services.characters import music as music_lib
from app.services.characters import plan as plan_lib
from app.services.faceless.errors import (
    Conflict, FacelessError, InvalidRequest, NotFound, Unavailable,
)

logger = logging.getLogger(__name__)

router = APIRouter()

POST_LIMIT = "30/minute"
MAX_STORIES = 300
MAX_MESSAGES = 40
DEFAULT_TITLE = director.DEFAULT_TITLE
# A director turn (main and backup model at most) holds the story this long;
# past it the turn is treated as dead and the story takes a new one.
TURN_SECONDS = 600
PRODUCE_SECONDS = 300
PRODUCE_RESOLUTION = "480p"  # a produce call without video_model (H3 Max, older pages)
VideoModel = Literal["seedance-2.5", "h3-max"]
VideoResolution = Literal["480p", "720p", "768p", "1080p"]


# ---------------------------------------------------------------------------
# Bodies
# ---------------------------------------------------------------------------

class StoryCreate(BaseModel):
    idea: str = Field("", max_length=20_000)
    format: str = Field("micro_drama", max_length=40)
    aspect: str = Field(catalog.DEFAULT_ASPECT, max_length=10)
    target_seconds: int = 30
    cast_ids: list[int] = Field(default_factory=list, max_length=50)
    title: Optional[str] = Field(None, max_length=200)


class NarratorIn(BaseModel):
    provider: str = Field(..., max_length=20)
    voice: str = Field(..., max_length=80)
    language: Optional[str] = Field(None, max_length=20)


class StoryPatch(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    is_archived: Optional[bool] = None
    narrator: Optional[NarratorIn] = None


class MessageIn(BaseModel):
    message: str = Field(..., max_length=20_000)


class PlanIn(BaseModel):
    plan: dict
    expected_version: int


class QuoteIn(BaseModel):
    step: Literal["shots", "stitch", "music"] = "shots"
    shot_ids: Optional[list[str]] = Field(None, max_length=catalog.MAX_STORY_SHOTS)
    # stitch: join with the story's music.
    music: bool = False
    # music: the mood of the track to compose.
    mood: Optional[str] = Field(None, max_length=40)
    # shots: the video model and resolution (catalog.VIDEO_MODELS).
    video_model: Optional[VideoModel] = None
    resolution: Optional[VideoResolution] = None


class ProduceIn(BaseModel):
    shot_ids: Optional[list[str]] = Field(None, max_length=catalog.MAX_STORY_SHOTS)
    video_model: Optional[VideoModel] = None
    resolution: Optional[VideoResolution] = None
    expected_usd: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    # The job key of each shot is "<key>:<shot id>" (80 characters at most).
    idempotency_key: str = Field(..., min_length=8, max_length=60)


class StitchIn(BaseModel):
    expected_usd: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    idempotency_key: str = Field(..., min_length=8, max_length=80)
    music: bool = False
    music_level: Literal["low", "medium", "high"] = catalog.DEFAULT_MUSIC_LEVEL


class MusicIn(BaseModel):
    mood: str = Field(..., max_length=40)
    expected_usd: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    idempotency_key: str = Field(..., min_length=8, max_length=80)


class MusicAssetIn(BaseModel):
    asset_id: int = Field(..., gt=0)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _jobs():
    from app.services.characters import jobs as jobs_lib

    return jobs_lib


def _story(db, user, story_id: int, lock: bool = False) -> CharacterStory:
    query = db.query(CharacterStory).filter(CharacterStory.id == story_id, CharacterStory.user_id == user.id)
    if lock:
        query = apply_row_lock(query.populate_existing())
    story = query.first()
    if story is None:
        raise NotFound("Story not found.", code="not_found")
    return story


def _busy(story: CharacterStory) -> bool:
    return bool(story.busy_until and story.busy_until > datetime.utcnow())


def _not_busy(story: CharacterStory) -> None:
    if _busy(story):
        raise Conflict("The director is still working on this story. Wait a moment, then try again.", code="busy")


def _claim(db, user, story_id: int, seconds: int) -> CharacterStory:
    """Mark the story busy: one turn, plan edit or produce at a time."""
    story = _story(db, user, story_id, lock=True)
    _not_busy(story)
    story.busy_until = datetime.utcnow() + timedelta(seconds=seconds)
    db.commit()
    return story


def _release(db, story_id: int) -> None:
    """Clear the busy marker (the work finished, failed or was cancelled)."""
    try:
        db.rollback()
        story = apply_row_lock(
            db.query(CharacterStory).filter(CharacterStory.id == story_id).populate_existing()).first()
        if story is not None and story.busy_until is not None:
            story.busy_until = None
            db.commit()
    except Exception:
        db.rollback()
        logger.exception(f"Character story {story_id}: could not clear the busy marker")


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _narrator(story: CharacterStory) -> dict:
    narrator = story.narrator if isinstance(story.narrator, dict) and story.narrator.get("voice") else None
    return dict(narrator) if narrator else director.default_narrator()


def _voice_options(db) -> dict:
    from app.services import assets

    try:
        return director.voice_options(assets.voice_catalog(db))
    except Exception:
        logger.exception("Character stories: the voice catalog could not be read")
        return director.voice_options({"providers": []})


def _cast_view(db, story: CharacterStory) -> list[dict]:
    ids = [i for i in (story.cast_ids or []) if isinstance(i, int)]
    if not ids:
        return []
    rows = {c.id: c for c in db.query(FacelessCharacter).filter(
        FacelessCharacter.user_id == story.user_id, FacelessCharacter.id.in_(ids)).all()}
    try:
        from app.services.characters import views
    except ImportError:
        views = None
    out = []
    for cid in ids:
        char = rows.get(cid)
        if char is None:
            continue
        if views is not None:
            try:
                out.append(views.character_view(db, char))
                continue
            except Exception:
                logger.exception(f"Character stories: character {cid} could not be shown in full")
        element = catalog.element_of(char)
        out.append({"id": char.id, "name": char.name, "handle": char.handle, "art_style": char.art_style,
                    "element": element, "element_label": catalog.element_label(element), "sheet_url": None})
    return out


def _output_view(db, story: CharacterStory) -> dict | None:
    output = story.output if isinstance(story.output, dict) else None
    if not output or not output.get("video_id"):
        return None
    from app.models.content import Video

    exists = db.query(Video.id).filter(Video.id == output["video_id"], Video.user_id == story.user_id).first()
    if exists is None:
        return None  # deleted from the gallery
    return {k: output.get(k) for k in ("video_id", "url", "thumbnail_url", "duration")}


def _story_view(db, story: CharacterStory) -> dict:
    jobs = stitch.plan_jobs(db, story)
    merged = plan_lib.merge_jobs(story.plan, jobs)
    stitch_job = stitch.latest_stitch(db, story)
    stitching = stitch_job is not None and stitch_job.status in plan_lib.UNFINISHED
    narrator = _narrator(story)
    stitch_view = None
    if stitch_job is not None:
        try:
            stitch_view = _jobs().job_view(db, stitch_job)
        except Exception:
            logger.exception(f"Character story {story.id}: the join job could not be shown")
    music_view = music_job_view = None
    try:
        seconds, _ = music_lib.story_timing(db, story, merged)
        music_view = music_lib.music_view(db, story, seconds)
        music_job = music_lib.latest_music_job(db, story)
        if music_job is not None:
            music_job_view = _jobs().job_view(db, music_job)
    except Exception:
        logger.exception(f"Character story {story.id}: the music could not be shown")
    return {
        "id": story.id,
        "title": story.title,
        "format": story.format,
        "format_label": catalog.STORY_FORMATS.get(story.format, story.format),
        "aspect": story.aspect,
        "target_seconds": story.target_seconds,
        "cast_ids": list(story.cast_ids or []),
        "cast": _cast_view(db, story),
        "plan": merged,
        "plan_version": int(story.plan_version or 0),
        "total_seconds": plan_lib.total_seconds(merged),
        "messages": list(story.messages or []),
        "narrator": narrator,
        "narrator_label": director.narrator_label(narrator, _voice_options(db)),
        "status": plan_lib.story_status(merged, stitching=stitching, output=story.output),
        "output": _output_view(db, story),
        "stitch_job": stitch_view,
        "music": music_view,
        "music_job": music_job_view,
        "music_moods": [{"id": m["id"], "label": m["label"]} for m in catalog.MUSIC_MOODS],
        "music_mood_default": music_lib.default_mood(story),
        # The video models shots can be filmed with; the page starts on the default.
        "video_models": [{"id": mid, "label": m["label"], "resolutions": list(m["resolutions"]),
                          "min_seconds": m["min_seconds"]} for mid, m in catalog.VIDEO_MODELS.items()],
        "video_model_default": catalog.STORY_VIDEO_MODEL,
        "video_resolution_default": catalog.STORY_VIDEO_RESOLUTION,
        "busy": _busy(story),
        "turns_used": int(story.turns_used or 0),
        "usd_spent": round(float(story.usd_spent or 0), pr.USD_DECIMALS),
        "is_archived": bool(story.is_archived),
        "created_at": _iso(story.created_at),
        "updated_at": _iso(story.updated_at),
    }


def _cast_for_create(db, user_id: int, raw_ids: list[int]) -> list[int]:
    ids: list[int] = []
    for value in raw_ids or []:
        if isinstance(value, int) and value > 0 and value not in ids:
            ids.append(value)
    if not ids:
        raise InvalidRequest("Pick at least one character for the cast.", code="cast")
    if len(ids) > catalog.MAX_STORY_CAST + catalog.MAX_STORY_SETS:
        raise InvalidRequest(f"A story can have at most {catalog.MAX_STORY_CAST} characters and "
                             f"{catalog.MAX_STORY_SETS} locations and props. Remove some.", code="cast")
    chars = {c.id: c for c in db.query(FacelessCharacter).filter(
        FacelessCharacter.user_id == user_id, FacelessCharacter.id.in_(ids)).all()}
    if len(chars) != len(ids):
        raise NotFound("A character in this cast is not in your library.", code="cast")
    # Up to MAX_STORY_CAST characters (at least one) and MAX_STORY_SETS
    # locations and props together.
    people = [cid for cid in ids if catalog.element_of(chars[cid]) == "character"]
    sets = len(ids) - len(people)
    if not people:
        raise InvalidRequest("Pick at least one character for the cast: locations and props cannot act on "
                             "their own.", code="cast")
    if len(people) > catalog.MAX_STORY_CAST:
        raise InvalidRequest(f"A story can have at most {catalog.MAX_STORY_CAST} characters. Remove some.",
                             code="cast")
    if sets > catalog.MAX_STORY_SETS:
        raise InvalidRequest(f"A story can have at most {catalog.MAX_STORY_SETS} locations and props together. "
                             "Remove some.", code="cast")
    ready = {row.character_id for row in db.query(CharacterLook.character_id).filter(
        CharacterLook.user_id == user_id, CharacterLook.character_id.in_(ids),
        CharacterLook.status == "ready").all()}
    for cid in ids:
        char = chars[cid]
        if char.is_archived:
            raise InvalidRequest(f"{char.name} is archived. Restore them before casting them.", code="cast")
        if not char.handle:
            raise InvalidRequest(f"{char.name} has no @handle yet. Give them one first.", code="cast")
        if cid not in ready:
            word = catalog.element_word(catalog.element_of(char))
            raise InvalidRequest(f"{char.name} has no finished {word} sheet yet. Make the sheet first.",
                                 code="no_sheet")
    return ids


def _quote_required(quote: dict | None) -> Conflict:
    """A request that spends money without expected_usd: nothing is started."""
    return Conflict("Review the estimate and confirm it to continue.", code="quote_required",
                    extra={"quote": quote} if quote else {})


def _refuse_price(what: str, usd: float, quote: dict | None = None) -> Conflict:
    return Conflict(f"The estimate of {what} is now {_jobs().usd_text(usd)}. Check it and try again.",
                    code="price_changed", extra={"quote": quote} if quote else {"estimated_usd": usd})


def _same_usd(a, b) -> bool:
    return abs(round(float(a or 0), pr.USD_DECIMALS) - round(float(b or 0), pr.USD_DECIMALS)) \
        <= 10 ** -pr.USD_DECIMALS / 2


# ---------------------------------------------------------------------------
# Stories
# ---------------------------------------------------------------------------

@router.get("")
async def list_stories(current_user: CurrentUser, db: DbSession, archived: bool = False):
    stories = (db.query(CharacterStory)
               .filter(CharacterStory.user_id == current_user.id, CharacterStory.is_archived == archived)
               .order_by(CharacterStory.updated_at.desc(), CharacterStory.id.desc()).limit(MAX_STORIES).all())
    job_ids = {s.get("job_id") for story in stories for s in (story.plan or {}).get("shots") or []
               if isinstance(s, dict) and isinstance(s.get("job_id"), int)}
    jobs = {}
    if job_ids:
        jobs = {j.id: stitch.job_dict(j) for j in db.query(CharacterJob).filter(
            CharacterJob.id.in_(job_ids), CharacterJob.user_id == current_user.id).all()}
    story_ids = [s.id for s in stories]
    stitching = set()
    if story_ids:
        stitching = {row.story_id for row in db.query(CharacterJob.story_id).filter(
            CharacterJob.user_id == current_user.id, CharacterJob.story_id.in_(story_ids),
            CharacterJob.kind == "stitch", CharacterJob.status.in_(plan_lib.UNFINISHED)).all()}
    cast_ids = {i for story in stories for i in story.cast_ids or [] if isinstance(i, int)}
    cast = {}
    if cast_ids:
        cast = {c.id: {"id": c.id, "name": c.name, "handle": c.handle, "element": catalog.element_of(c)}
                for c in db.query(FacelessCharacter).filter(
                    FacelessCharacter.user_id == current_user.id, FacelessCharacter.id.in_(cast_ids)).all()}
    out = []
    for story in stories:
        merged = plan_lib.merge_jobs(story.plan, jobs)
        shots = merged.get("shots") or []
        output = story.output if isinstance(story.output, dict) and story.output.get("video_id") else None
        thumb = (output or {}).get("thumbnail_url") or next(
            (s["clip"].get("thumbnail_url") for s in shots if s.get("clip") and s["clip"].get("thumbnail_url")), None)
        out.append({
            "id": story.id,
            "title": story.title,
            "format": story.format,
            "format_label": catalog.STORY_FORMATS.get(story.format, story.format),
            "aspect": story.aspect,
            "target_seconds": story.target_seconds,
            "shot_count": len(shots),
            "shots_done": sum(1 for s in shots if s.get("status") == "done"),
            "total_seconds": plan_lib.total_seconds(merged),
            "status": plan_lib.story_status(merged, stitching=story.id in stitching, output=story.output),
            "thumbnail_url": thumb,
            "output": {k: output.get(k) for k in ("video_id", "url", "thumbnail_url", "duration")} if output else None,
            "cast": [cast[i] for i in story.cast_ids or [] if i in cast],
            "busy": _busy(story),
            "is_archived": bool(story.is_archived),
            "created_at": _iso(story.created_at),
            "updated_at": _iso(story.updated_at),
        })
    return {"stories": out}


@router.post("")
@limiter.limit(POST_LIMIT)
async def create_story(request: Request, body: StoryCreate, current_user: CurrentUser, db: DbSession):
    idea = (body.idea or "").strip()
    if not idea:
        raise InvalidRequest("Write your idea for the story first.", code="idea")
    if len(idea) > catalog.DIRECTOR_MESSAGE_MAX:
        raise InvalidRequest(f"The idea is {len(idea):,} characters. Keep it under "
                             f"{catalog.DIRECTOR_MESSAGE_MAX:,}.", code="idea")
    if body.format not in catalog.STORY_FORMATS:
        raise InvalidRequest("Pick a format: " + ", ".join(catalog.STORY_FORMATS.values()) + ".", code="format")
    if body.aspect not in catalog.ASPECTS:
        raise InvalidRequest("Pick a frame: " + ", ".join(catalog.ASPECTS) + ".", code="aspect")
    if body.target_seconds not in catalog.STORY_TARGETS:
        raise InvalidRequest("Pick a length: " + ", ".join(f"{s} s" for s in catalog.STORY_TARGETS) + ".",
                             code="target_seconds")
    count = db.query(CharacterStory.id).filter(CharacterStory.user_id == current_user.id).count()
    if count >= MAX_STORIES:
        raise InvalidRequest(f"You can keep at most {MAX_STORIES} stories. Delete some first.", code="limit")
    cast_ids = _cast_for_create(db, current_user.id, body.cast_ids)
    cast = director.load_cast(db, current_user.id, cast_ids)
    plan = plan_lib.normalize_plan({"notes": idea}, cast)
    title = plan_lib.clean_text(body.title, 200) or DEFAULT_TITLE
    story = CharacterStory(
        user_id=current_user.id, title=title, format=body.format, aspect=body.aspect,
        target_seconds=body.target_seconds, cast_ids=cast_ids, plan=plan, plan_version=0, messages=[],
        narrator=director.default_narrator(), status="draft",
        turns_used=0, usd_spent=0, is_archived=False,
    )
    db.add(story)
    db.commit()
    db.refresh(story)
    return _story_view(db, story)


@router.get("/{story_id}")
async def get_story(story_id: int, current_user: CurrentUser, db: DbSession):
    return _story_view(db, _story(db, current_user, story_id))


@router.patch("/{story_id}")
@limiter.limit(POST_LIMIT)
async def update_story(request: Request, story_id: int, body: StoryPatch, current_user: CurrentUser,
                       db: DbSession):
    narrator = None
    if body.narrator is not None:
        narrator, error = director.validate_narrator(_voice_options(db), body.narrator.provider,
                                                     body.narrator.voice, body.narrator.language)
        if error:
            raise InvalidRequest(error, code="narrator")
    story = _story(db, current_user, story_id, lock=True)
    if body.title is not None:
        title = plan_lib.clean_text(body.title, 200)
        if not title:
            raise InvalidRequest("Give the story a title.", code="title")
        story.title = title
    if body.is_archived is not None:
        story.is_archived = bool(body.is_archived)
    if narrator is not None:
        story.narrator = narrator
    story.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(story)
    return _story_view(db, story)


@router.delete("/{story_id}")
@limiter.limit(POST_LIMIT)
async def delete_story(request: Request, story_id: int, current_user: CurrentUser, db: DbSession):
    story = _story(db, current_user, story_id, lock=True)
    _not_busy(story)
    if stitch.unfinished_jobs(db, story):
        raise Conflict("This story still has clips being made. Delete it when they are finished.",
                       code="jobs_running")
    # The jobs and their gallery videos stay; they only stop pointing at the story.
    db.query(CharacterJob).filter(CharacterJob.story_id == story.id, CharacterJob.user_id == current_user.id).update(
        {CharacterJob.story_id: None}, synchronize_session=False)
    db.delete(story)
    db.commit()
    return {"deleted": True}


# ---------------------------------------------------------------------------
# The director turn
# ---------------------------------------------------------------------------

class _StoryGone(Exception):
    pass


def _save_turn(db, user_id: int, story_id: int, text: str, result, cast: list[dict]) -> None:
    """Store the turn (plan, narrator, title, messages) and commit. The
    language model's tokens were logged by the director (llm_usage)."""
    story = apply_row_lock(db.query(CharacterStory).filter(
        CharacterStory.id == story_id, CharacterStory.user_id == user_id).populate_existing()).first()
    if story is None:
        raise _StoryGone()
    stored = story.plan if isinstance(story.plan, dict) else plan_lib.empty_plan()
    plan = plan_lib.normalize_plan(result.plan, cast, previous=stored)
    story.plan = plan_lib.carry_server_fields(stored, plan)
    story.plan_version = int(story.plan_version or 0) + 1
    if result.narrator:
        story.narrator = dict(result.narrator)
    if result.title and (not story.title or story.title == DEFAULT_TITLE):
        story.title = plan_lib.clean_text(result.title, 200) or story.title
    now = datetime.utcnow().isoformat()
    messages = list(story.messages or [])
    messages.append({"role": "user", "content": text, "tools": [], "created_at": now})
    messages.append({"role": "assistant", "content": result.reply, "tools": list(result.labels), "created_at": now})
    story.messages = messages[-MAX_MESSAGES:]
    story.turns_used = int(story.turns_used or 0) + 1
    story.busy_until = None
    story.updated_at = datetime.utcnow()
    db.commit()
    logger.info(f"Character story {story_id}: director turn on {result.provider}/{result.model}, "
                f"plan version {story.plan_version}, tools {list(result.tools)}")


@router.post("/{story_id}/messages")
@limiter.limit(POST_LIMIT)
async def send_message(request: Request, story_id: int, body: MessageIn, current_user: CurrentUser,
                       db: DbSession):
    text = (body.message or "").strip()
    if not text:
        raise InvalidRequest("Write a message for the director first.", code="message")
    if len(text) > catalog.DIRECTOR_MESSAGE_MAX:
        raise InvalidRequest(f"That message is {len(text):,} characters. Keep it under "
                             f"{catalog.DIRECTOR_MESSAGE_MAX:,}.", code="message")
    story = _story(db, current_user, story_id)
    _not_busy(story)
    cast = director.load_cast(db, current_user.id, story.cast_ids)
    if not cast:
        raise InvalidRequest("This story's cast is no longer in your library. Start a new story with your "
                             "characters.", code="cast")

    user_id = current_user.id
    story = _claim(db, current_user, story_id, TURN_SECONDS)
    try:
        merged = stitch.merged_plan(db, story)
        state = {
            "plan": copy.deepcopy(story.plan) if isinstance(story.plan, dict) else plan_lib.empty_plan(),
            "cast": cast,
            "story": {"title": story.title, "format": story.format, "aspect": story.aspect,
                      "target_seconds": story.target_seconds},
            "narrator": _narrator(story),
            "voices": _voice_options(db),
            "shot_status": {s.get("id"): s.get("status") for s in merged.get("shots") or []},
            "title": None,
        }
        recent = list(story.messages or [])
        db.commit()  # nothing is held while the model thinks
        try:
            result = await run_in_threadpool(director.run_turn, state, text, user_id=user_id, recent=recent)
            _save_turn(db, user_id, story_id, text, result, cast)
        except director.DirectorUnavailable as exc:
            raise Unavailable(exc.message, code="director_unavailable")
        except _StoryGone:
            raise NotFound("This story was deleted.", code="not_found")
        except FacelessError:
            raise
        except Exception:
            logger.exception(f"Character story {story_id}: the director turn failed")
            raise Unavailable("The director could not answer right now. Please try again.",
                              code="director_failed")
    finally:
        _release(db, story_id)
    story = _story(db, current_user, story_id)
    return {"reply": result.reply, "tools_used": list(result.labels), "story": _story_view(db, story)}


# ---------------------------------------------------------------------------
# Manual plan edits
# ---------------------------------------------------------------------------

@router.put("/{story_id}/plan")
@limiter.limit(POST_LIMIT)
async def save_plan(request: Request, story_id: int, body: PlanIn, current_user: CurrentUser, db: DbSession):
    story = _story(db, current_user, story_id, lock=True)
    _not_busy(story)
    if body.expected_version != int(story.plan_version or 0):
        raise Conflict("This story changed since you opened it. Reload it and make your edit again.",
                       code="version_conflict")
    cast = director.load_cast(db, current_user.id, story.cast_ids)
    stored = story.plan if isinstance(story.plan, dict) else plan_lib.empty_plan()
    try:
        plan = plan_lib.normalize_plan(body.plan, cast, previous=stored)
    except Exception:
        logger.exception(f"Character story {story_id}: an edited plan could not be read")
        raise InvalidRequest("The shot list could not be saved. Check your edits and try again.", code="plan")
    story.plan = plan_lib.carry_server_fields(stored, plan)
    story.plan_version = int(story.plan_version or 0) + 1
    story.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(story)
    return _story_view(db, story)


# ---------------------------------------------------------------------------
# Quotes and production
# ---------------------------------------------------------------------------

def _shot_label(n: int, shot: dict) -> str:
    return f"Shot {n}" + (f" ({shot['title']})" if shot.get("title") else "")


def _narration_ok(shot: dict) -> bool:
    text = (shot.get("narration") or "").strip()
    audio = shot.get("narration_audio") if isinstance(shot.get("narration_audio"), dict) else None
    return not text or bool(audio and audio.get("asset_id") and (audio.get("text") or "") == text)


def _active_job_count(db, user_id: int) -> int:
    return db.query(CharacterJob.id).filter(CharacterJob.user_id == user_id,
                                            CharacterJob.status.in_(plan_lib.UNFINISHED)).count()


def _targets(db, user, story: CharacterStory, shot_ids: list[str] | None) -> dict:
    """What a produce call makes: {video: [(n, shot)], voice: [(n, shot)], deferred: int}.

    Without shot_ids: every shot without a done clip and without an unfinished
    job. With shot_ids: those shots (made again even when they have a clip).
    Narration is voiced for shots in scope whose narration has no voice yet or
    changed. At most MAX_ACTIVE_JOBS clips are in production at once; the rest
    wait for the next press."""
    merged = stitch.merged_plan(db, story)
    shots = merged.get("shots") or []
    if not shots:
        raise InvalidRequest("This story has no shots yet. Plan them with the director first.", code="no_shots")
    numbered = list(enumerate(shots, 1))
    if shot_ids:
        wanted = {str(s).strip().lower() for s in shot_ids if str(s).strip()}
        known = {s.get("id") for s in shots}
        missing = sorted(wanted - known)
        if missing:
            raise NotFound(f"Shot {missing[0]} is not in this story. Reload it and try again.", code="shot")
        scope = [(n, s) for n, s in numbered if s.get("id") in wanted]
        busy = [(n, s) for n, s in scope if s.get("status") == "producing"]
        if busy:
            n, s = busy[0]
            raise Conflict(f"{_shot_label(n, s)} is still being filmed. Wait for it to finish.", code="producing")
        video = scope
    else:
        scope = numbered
        video = [(n, s) for n, s in numbered if s.get("status") in ("draft", "failed")]
    voice = [(n, s) for n, s in scope if not _narration_ok(s)]

    deferred = 0
    if video:
        slots = max(0, catalog.MAX_ACTIVE_JOBS - _active_job_count(db, user.id))
        if slots == 0 and not voice:
            raise Conflict(f"You have {catalog.MAX_ACTIVE_JOBS} clips being made. Wait for one to finish, then "
                           "try again.", code="too_many_jobs")
        if len(video) > slots:
            deferred = len(video) - slots
            video = video[:slots]
    if not video and not voice:
        raise InvalidRequest("Every shot already has a clip or is being filmed. Pick a shot to film it again.",
                             code="nothing_to_make")
    return {"video": video, "voice": voice, "deferred": deferred}


def _video_choice(video_model: str | None, resolution: str | None) -> tuple[str | None, str]:
    """(video model or None for H3 Max, resolution) of a produce call."""
    if not video_model:
        return None, resolution or PRODUCE_RESOLUTION
    return video_model, resolution or catalog.STORY_VIDEO_RESOLUTION


def _shot_seconds(shot: dict, video_model: str | None) -> int:
    """The clip length a shot is filmed at: its planned length, at least the
    model's shortest clip (Seedance 2.5 makes 4 s and up)."""
    planned = int(shot.get("duration") or catalog.DEFAULT_VIDEO_SECONDS)
    spec = catalog.VIDEO_MODELS.get(video_model or catalog.VIDEO_FAMILY) or {}
    return max(planned, int(spec.get("min_seconds") or catalog.VIDEO_MIN_SECONDS))


def _video_request(story: CharacterStory, shot: dict, video_model: str | None = None,
                   resolution: str | None = None) -> dict:
    model, res = _video_choice(video_model, resolution)
    request = {"kind": "video", "prompt": shot.get("prompt") or "", "aspect": story.aspect,
               "duration": _shot_seconds(shot, model), "resolution": res}
    if model:
        request["video_model"] = model
    looks = {int(k): int(v) for k, v in (shot.get("looks") or {}).items()
             if plan_lib.to_int(k) and plan_lib.to_int(v)}
    if looks:
        request["looks"] = looks
    line = shot.get("line") if isinstance(shot.get("line"), dict) else None
    if line and line.get("text"):
        request["line"] = {"character_id": int(line["character_id"]), "text": line["text"]}
    return request


def _narration_key(narrator: dict) -> str:
    return pr.SARVAM_BULBUL_KEY if narrator.get("provider") == "sarvam" else pr.ELEVEN_V4_KEY


def _shots_quote(db, user, story: CharacterStory, targets: dict, video_model: str | None = None,
                 resolution: str | None = None) -> tuple[dict, list[tuple]]:
    """(Quote, [(n, shot, request, shot quote)]). Every shot is validated by
    jobs.quote first; one invalid shot refuses the whole request, naming it."""
    jobs_lib = _jobs()
    planned = []
    lines: dict[tuple, dict] = {}
    assumptions: list[str] = []
    characters: set[int] = set()
    total = 0.0
    per_shot = []
    for n, shot in targets["video"]:
        request = _video_request(story, shot, video_model, resolution)
        planned_seconds = int(shot.get("duration") or catalog.DEFAULT_VIDEO_SECONDS)
        if request["duration"] > planned_seconds:
            label = catalog.VIDEO_MODELS[request.get("video_model") or catalog.VIDEO_FAMILY]["label"]
            assumptions.append(f"{_shot_label(n, shot)} is planned at {planned_seconds} s; {label} makes clips of "
                               f"{request['duration']} s and up, so it is filmed at {request['duration']} s.")
        try:
            quote = jobs_lib.quote(db, user.id, request)
        except FacelessError as exc:
            raise type(exc)(f"{_shot_label(n, shot)}: {exc.message}", code=exc.code, extra=exc.extra)
        planned.append((n, shot, request, quote))
        usd = round(float(quote.get("estimated_usd") or 0), pr.USD_DECIMALS)
        total += usd
        per_shot.append({"shot_id": shot.get("id"), "position": n, "usd": usd, "kind": "video"})
        characters.update(c for c in quote.get("characters") or [] if isinstance(c, int))
        for line in quote.get("breakdown") or []:
            key = (line.get("key"), line.get("unit_usd"), line.get("unit"))
            if key in lines:
                lines[key]["units"] = round(float(lines[key]["units"] or 0) + float(line.get("units") or 0), 3)
                lines[key]["usd"] = round(float(lines[key]["usd"] or 0) + float(line.get("usd") or 0),
                                          pr.USD_DECIMALS)
            else:
                lines[key] = dict(line)
        for text in quote.get("assumptions") or []:
            if text not in assumptions:
                assumptions.append(text)

    narrator = _narrator(story)
    if targets["voice"]:
        key = _narration_key(narrator)
        chars = 0
        voice_total = 0.0
        for n, shot in targets["voice"]:
            count = len((shot.get("narration") or "").strip())
            usd = pr.tts_usd(count, key)
            chars += count
            voice_total += usd
            per_shot.append({"shot_id": shot.get("id"), "position": n, "usd": usd, "kind": "narration"})
        voice_total = round(voice_total, pr.USD_DECIMALS)
        total += voice_total
        lines[(key, "narration")] = {
            "label": "Narration voice", "key": key, "unit": "1k characters", "units": round(chars / 1000, 3),
            "unit_usd": pr.usd_for(key), "usd": voice_total,
        }
        assumptions.append(f"Narration is voiced by {director.narrator_label(narrator, _voice_options(db))}.")
    if targets["deferred"]:
        assumptions.append(f"{len(targets['video'])} shots are filmed now and {targets['deferred']} more after "
                           f"them: at most {catalog.MAX_ACTIVE_JOBS} clips are made at once.")
    quote = {
        "estimated_usd": round(total, pr.USD_DECIMALS),
        "breakdown": list(lines.values()),
        "assumptions": assumptions,
        "characters": sorted(characters),
        "shots": per_shot,
        "deferred": targets["deferred"],
    }
    return quote, planned


@router.post("/{story_id}/quote")
@limiter.limit(POST_LIMIT)
async def quote_story(request: Request, story_id: int, body: QuoteIn, current_user: CurrentUser, db: DbSession):
    story = _story(db, current_user, story_id)
    if body.step == "stitch":
        return stitch.quote_stitch(db, story, music=body.music)
    if body.step == "music":
        return _jobs().quote(db, current_user.id, {"kind": "music", "story_id": story.id, "mood": body.mood})
    quote, _ = _shots_quote(db, current_user, story, _targets(db, current_user, story, body.shot_ids),
                            body.video_model, body.resolution)
    return quote


def _replayed(db, user, story: CharacterStory, key: str) -> list[CharacterJob]:
    """Jobs a produce call with this key already made (a retried request)."""
    ids = [s.get("id") for s in (story.plan or {}).get("shots") or [] if isinstance(s, dict) and s.get("id")]
    keys = [f"{key}:{sid}" for sid in ids]
    if not keys:
        return []
    return db.query(CharacterJob).filter(CharacterJob.user_id == user.id, CharacterJob.story_id == story.id,
                                         CharacterJob.idempotency_key.in_(keys)).order_by(CharacterJob.id).all()


def _link_jobs(db, user_id: int, story_id: int, created: dict[str, int]) -> None:
    """Point each filmed shot at its new job (a server field of the plan).
    A shot made again keeps its finished clip as the fallback (shot.clip with
    the job that made it), so a new take that fails leaves the story as it
    was: the old clip is shown and joined until a new one is ready."""
    story = apply_row_lock(db.query(CharacterStory).filter(
        CharacterStory.id == story_id, CharacterStory.user_id == user_id).populate_existing()).first()
    if story is None:
        db.rollback()
        return
    jobs = stitch.plan_jobs(db, story)
    plan = copy.deepcopy(story.plan) if isinstance(story.plan, dict) else plan_lib.empty_plan()
    for shot in plan.get("shots") or []:
        if shot.get("id") in created:
            shot["clip"] = plan_lib.fallback_clip(shot, jobs.get(shot.get("job_id")) if shot.get("job_id") else None)
            shot["job_id"] = created[shot["id"]]
    story.plan = plan
    story.plan_version = int(story.plan_version or 0) + 1
    story.status = "producing"
    story.updated_at = datetime.utcnow()
    db.commit()


async def _voice_narrations(db, user, story: CharacterStory, voice: list[tuple]) -> list[str]:
    """Voice each narration in the narrator voice (assets.generate_voice,
    which records it in usage_log when it lands) and store narration_audio on
    the shot. Returns warnings for the ones that failed."""
    from app.services import assets

    narrator = _narrator(story)
    title = story.title or DEFAULT_TITLE
    story_id = story.id
    made: dict[str, dict] = {}
    warnings = []
    for n, shot in voice:
        text = (shot.get("narration") or "").strip()
        try:
            asset, voice_usd = await assets.generate_voice(
                db, user.id, text=text, voice=narrator["voice"], stability=None,
                name=f"{title}: narration, shot {n}", provider=narrator.get("provider") or "elevenlabs")
        except assets.AssetError as exc:
            db.rollback()
            warnings.append(f"The narration of shot {n} was not voiced: {exc}")
            continue
        except assets.VoiceGenerationError:
            db.rollback()
            warnings.append(f"The narration of shot {n} could not be voiced right now. Press Make shots again "
                            "to retry.")
            continue
        except Exception:
            db.rollback()
            logger.exception(f"Character story {story_id}: narration of shot {n} failed")
            warnings.append(f"The narration of shot {n} could not be voiced right now. Press Make shots again "
                            "to retry.")
            continue
        made[shot["id"]] = {"asset_id": asset.id, "url": assets.url_of(asset),
                            "duration": asset.duration_seconds, "text": text, "usd": voice_usd}
    if made:
        story = apply_row_lock(db.query(CharacterStory).filter(
            CharacterStory.id == story_id, CharacterStory.user_id == user.id).populate_existing()).first()
        if story is not None:
            plan = copy.deepcopy(story.plan) if isinstance(story.plan, dict) else plan_lib.empty_plan()
            for shot in plan.get("shots") or []:
                audio = made.get(shot.get("id"))
                if audio and (shot.get("narration") or "").strip() == audio["text"]:
                    shot["narration_audio"] = audio
            story.plan = plan
            story.plan_version = int(story.plan_version or 0) + 1
            story.usd_spent = round(float(story.usd_spent or 0) + sum(float(a.get("usd") or 0)
                                                                      for a in made.values()), pr.USD_DECIMALS)
            story.updated_at = datetime.utcnow()
            db.commit()
    return warnings


@router.post("/{story_id}/produce")
@limiter.limit(POST_LIMIT)
async def produce(request: Request, story_id: int, body: ProduceIn, current_user: CurrentUser, db: DbSession):
    jobs_lib = _jobs()
    key = body.idempotency_key.strip()
    story = _story(db, current_user, story_id)
    replayed = _replayed(db, current_user, story, key)
    if replayed:
        return {"jobs": [jobs_lib.job_view(db, j) for j in replayed], "story": _story_view(db, story),
                "warnings": []}
    if body.expected_usd is None:
        current = None
        try:
            current, _ = _shots_quote(db, current_user, story, _targets(db, current_user, story, body.shot_ids),
                                      body.video_model, body.resolution)
        except FacelessError:
            pass
        raise _quote_required(current)
    # Targets and estimate are worked out with the story claimed, so no director
    # turn or plan edit can change the shots between the quote and the jobs.
    story = _claim(db, current_user, story_id, PRODUCE_SECONDS)
    made: list[CharacterJob] = []
    warnings: list[str] = []
    try:
        targets = _targets(db, current_user, story, body.shot_ids)
        quote, planned = _shots_quote(db, current_user, story, targets, body.video_model, body.resolution)
        if not _same_usd(body.expected_usd, quote["estimated_usd"]):
            raise _refuse_price("these shots", quote["estimated_usd"], quote)
        created: dict[str, int] = {}
        try:
            for n, shot, req, shot_quote in planned:
                try:
                    job = await jobs_lib.create_job(
                        db, current_user, req, idempotency_key=f"{key}:{shot['id']}",
                        expected_usd=shot_quote.get("estimated_usd"), story_id=story_id, shot_id=shot["id"])
                except FacelessError as exc:
                    if not created:
                        raise type(exc)(f"{_shot_label(n, shot)}: {exc.message}", code=exc.code, extra=exc.extra)
                    warnings.append(f"{_shot_label(n, shot)} was not started: {exc.message} The shots before it "
                                    "are being filmed.")
                    break
                created[shot["id"]] = job.id
                made.append(job)
        finally:
            if created:
                _link_jobs(db, current_user.id, story_id, created)
        if targets["voice"]:
            story = _story(db, current_user, story_id)
            warnings.extend(await _voice_narrations(db, current_user, story, targets["voice"]))
        if targets["deferred"]:
            warnings.append(f"{targets['deferred']} more shot(s) wait their turn: press Make shots again when "
                            "some of these are done.")
    finally:
        _release(db, story_id)
    story = _story(db, current_user, story_id)
    return {"jobs": [jobs_lib.job_view(db, j) for j in made], "story": _story_view(db, story),
            "warnings": warnings}


@router.post("/{story_id}/stitch")
@limiter.limit(POST_LIMIT)
async def stitch_story(request: Request, story_id: int, body: StitchIn, current_user: CurrentUser, db: DbSession):
    story = _story(db, current_user, story_id, lock=True)
    _not_busy(story)
    job = stitch.create_stitch_job(db, current_user, story, idempotency_key=body.idempotency_key,
                                   expected_usd=body.expected_usd, music=body.music,
                                   music_level=body.music_level)
    return _jobs().job_view(db, job)


# ---------------------------------------------------------------------------
# Music
# ---------------------------------------------------------------------------

@router.post("/{story_id}/music")
@limiter.limit(POST_LIMIT)
async def make_music(request: Request, story_id: int, body: MusicIn, current_user: CurrentUser, db: DbSession):
    """Compose the story's music: one job (ElevenLabs Music), started on the
    estimate the user confirmed."""
    jobs_lib = _jobs()
    story = _story(db, current_user, story_id)
    music_request = {"kind": "music", "story_id": story.id, "mood": body.mood}
    existing = jobs_lib._existing(db, current_user.id, jobs_lib._clean_key(body.idempotency_key))
    if existing is not None:
        if existing.kind != "music" or existing.story_id != story.id:
            raise Conflict("That request key was already used. Reload the page and try again.",
                           code="idempotency_key")
        return jobs_lib.job_view(db, existing)
    if body.expected_usd is None:
        raise _quote_required(jobs_lib.quote(db, current_user.id, music_request))
    if music_lib.active_music_job(db, story) is not None:
        raise Conflict("Music for this story is already being made. It takes about a minute.", code="music_busy")
    job = await jobs_lib.create_job(db, current_user, music_request, idempotency_key=body.idempotency_key,
                                    expected_usd=body.expected_usd, story_id=story.id)
    return jobs_lib.job_view(db, job)


@router.put("/{story_id}/music")
@limiter.limit(POST_LIMIT)
async def use_music_asset(request: Request, story_id: int, body: MusicAssetIn, current_user: CurrentUser,
                          db: DbSession):
    story = _story(db, current_user, story_id, lock=True)
    music_lib.use_asset(db, story, body.asset_id)
    db.commit()
    db.refresh(story)
    return _story_view(db, story)


@router.delete("/{story_id}/music")
@limiter.limit(POST_LIMIT)
async def remove_music(request: Request, story_id: int, current_user: CurrentUser, db: DbSession):
    story = _story(db, current_user, story_id, lock=True)
    if story.music is not None:
        story.music = None
        story.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(story)
    else:
        db.rollback()
    return _story_view(db, story)
