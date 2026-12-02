"""Characters API (/api/characters): the cast library, looks, voices, quotes and jobs.

Contract: docs/CHARACTERS.md ("API"). Stories are app/routers/character_stories.py
(/api/characters/stories, mounted before this router). Characters are the
faceless_character rows of Faceless Studio (one shared library).

Every endpoint filters by the current user; ids of other users answer 404.
Errors are FacelessError JSON {detail, code, ...extra} with sentences written
for people. Estimates are in USD (services/pricing.py); what lands is
recorded in usage_log by the job engine.

Config
  GET    /config                {styles, outfit_presets: [{label, change}], style_presets: [{id, label}],
                                 elements: [{id, label, plural}], variant_presets: {location, prop},
                                 voices, consent, prices (USD), price_keys, video, image, limits,
                                 enabled}
Library (characters, locations and props: Character.element)
  GET    ""                     {characters: [Character]}  ?include_archived=false
  POST   ""                     {name, handle?, element?, kind, art_style?, description?, role?,
                                 personality?, consent?, voice_hint?} -> Character (201). Free, 30
                                 writes an hour. A fictional character may not name a real person or
                                 a known character (403 not_original); voice_hint (from /write) picks
                                 a fitting stock voice. A location or prop is always fictional and
                                 has no voice.
  POST   /write                 {idea, name?, art_style?, element?} -> {name, identity, markers,
                                 wardrobe, voice_hint, description, safety_flags}. Free, 30 writes an
                                 hour. A location or prop comes back with its own labels and an
                                 empty voice_hint.
  GET    /{id}                  Character
  PUT    /{id}                  {name?, handle?, art_style?, description?, role?, personality?,
                                 is_archived?, primary_look_id?} -> Character
  DELETE /{id}                  {deleted: true} (409 job_active while a job for it runs)
  POST   /{id}/consent          {accepted, text_version, relationship} -> Character
  POST   /{id}/consent/revoke   -> Character (its photos and finished looks are deleted)
  POST   /{id}/photos           multipart "file" (PNG, JPEG, WebP or AVIF, 25 MB, at most 6)
                                 -> Character
  DELETE /{id}/photos/{media_id}           -> Character
  PUT    /{id}/voice            {provider: elevenlabs|sarvam, voice_id, language?} -> Character
                                 (400 voice_not_for_element for a location or prop)
Looks
  POST   /{id}/sheet            {source: description|photos, expected_usd, idempotency_key}
                                 -> Job (202)
  POST   /{id}/looks            {kind: outfit|style, change, name?, from_look_id?, expected_usd,
                                 idempotency_key} -> Job (202)
  PUT    /{id}/looks/{look_id}  {name?, primary?: true} -> Character
  DELETE /{id}/looks/{look_id}  -> Character (409 for the last ready base look or a busy look)
  GET    /{id}/looks/{look_id}/file        the owner's own copy of a look image
Scenes and jobs
  POST   /quote                 {kind, character_id?, source?, look_kind?, change?, from_look_id?,
                                 prompt?, aspect?, duration?, resolution?, quality?, looks?, line?}
                                 -> Quote (400 with the reason when the request cannot run)
  POST   /create                {mode: image|video, prompt, aspect?, duration?, resolution?,
                                 quality?, looks?, line?, expected_usd, idempotency_key} -> Job (202)
  GET    /jobs                  {jobs: [Job]}  ?kinds=image,video&story_id=&limit=30 (story_id=none:
                                 the jobs of no story)
  GET    /jobs/{job_id}         Job (advanced when due)
  DELETE /jobs/{job_id}         {deleted: true} (finished jobs only; gallery items stay)

Requests that spend money send expected_usd, the estimate the user saw (409
quote_required without it, 409 price_changed when the estimate moved), and an
idempotency key in the body or the Idempotency-Key header (a repeated key
returns the same job, made once).
"""

import logging
import os
import re
from typing import Literal, Optional

from fastapi import APIRouter, File, Header, Request, Response, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from app.database import apply_row_lock
from app.dependencies import CurrentUser, DbSession
from app.middleware.rate_limiter import limiter
from app.models.characters import CharacterJob, CharacterLook
from app.models.faceless import FacelessCharacter, FacelessStepRun
from app.schemas.faceless import ConsentIn
from app.services import pricing as pr
from app.services.characters import catalog, cleanup, identity, safety, views
from app.services.faceless import activity
from app.services.faceless import catalog as faceless_catalog
from app.services.faceless import consent, media
from app.services.faceless.errors import Blocked, Conflict, FacelessError, InvalidRequest, NotFound

logger = logging.getLogger(__name__)

router = APIRouter()

POST_LIMIT = "30/minute"
UPLOAD_LIMIT = "20/minute"

FEATURE = "characters"
WRITE_KIND = "character_write"          # faceless_activity kind behind the free write limit
MAX_TOTAL_CHARACTERS = 200              # archived included, as Faceless Studio allows
PHOTO_MAX_BYTES = faceless_catalog.IMAGE_UPLOAD_MAX_BYTES
FINISHED = ("done", "failed", "cancelled")
JOB_KINDS = ("sheet", "look", "image", "video", "stitch", "music")
FACELESS_ACTIVE = ("queued", "running")  # faceless orchestrator.ACTIVE
_IDEMPOTENCY_RE = re.compile(r"^[A-Za-z0-9_.:\-]{8,80}$")


def _jobs():
    """The job engine (app/services/characters/jobs.py, contract A)."""
    from app.services.characters import jobs

    return jobs


# ---------------------------------------------------------------------------
# Bodies. Hard caps only; the services answer with sentences for people.
# ---------------------------------------------------------------------------

class CharacterCreateBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    handle: Optional[str] = Field(None, max_length=40)
    # character | location | prop (catalog.ELEMENTS); set once, at creation.
    element: Literal["character", "location", "prop"] = "character"
    kind: Literal["fictional", "real_person"] = "fictional"
    art_style: Optional[str] = Field(None, max_length=40)
    description: Optional[str] = Field(None, max_length=20_000)
    role: Optional[str] = Field(None, max_length=120)
    personality: Optional[str] = Field(None, max_length=2000)
    consent: Optional[ConsentIn] = None
    # The voice_hint /write returned ("female, early thirties, warm accent").
    voice_hint: Optional[str] = Field(None, max_length=400)


class CharacterUpdateBody(BaseModel):
    name: Optional[str] = Field(None, max_length=120)
    handle: Optional[str] = Field(None, max_length=40)
    art_style: Optional[str] = Field(None, max_length=40)
    description: Optional[str] = Field(None, max_length=20_000)
    role: Optional[str] = Field(None, max_length=120)
    personality: Optional[str] = Field(None, max_length=2000)
    is_archived: Optional[bool] = None
    primary_look_id: Optional[int] = None


class WriteBody(BaseModel):
    idea: str = Field(..., max_length=5000)
    name: Optional[str] = Field(None, max_length=120)
    art_style: Optional[str] = Field(None, max_length=40)
    element: Optional[Literal["character", "location", "prop"]] = None


class VoiceBody(BaseModel):
    provider: Literal["elevenlabs", "sarvam"] = "elevenlabs"
    voice_id: str = Field(..., min_length=1, max_length=60)
    language: Optional[str] = Field(None, max_length=20)


class LineIn(BaseModel):
    character_id: int
    text: str = Field(..., max_length=5000)


class _Paid(BaseModel):
    expected_usd: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    idempotency_key: Optional[str] = Field(None, max_length=120)


class SheetBody(_Paid):
    source: Literal["description", "photos"] = "description"


class LookBody(_Paid):
    kind: Literal["outfit", "style"]
    change: str = Field(..., max_length=5000)
    name: Optional[str] = Field(None, max_length=120)
    from_look_id: Optional[int] = None


class LookUpdateBody(BaseModel):
    name: Optional[str] = Field(None, max_length=120)
    primary: Optional[bool] = None


class CreateBody(_Paid):
    mode: Literal["image", "video"]
    prompt: str = Field(..., max_length=20_000)
    aspect: Optional[str] = Field(None, max_length=10)
    duration: Optional[int] = None
    resolution: Optional[str] = Field(None, max_length=10)
    quality: Optional[Literal["fast", "detailed"]] = None
    looks: Optional[dict[str, int]] = None
    line: Optional[LineIn] = None


class QuoteBody(BaseModel):
    kind: Literal["sheet", "look", "image", "video"]
    character_id: Optional[int] = None
    source: Optional[Literal["description", "photos"]] = None
    look_kind: Optional[Literal["outfit", "style"]] = None
    change: Optional[str] = Field(None, max_length=5000)
    name: Optional[str] = Field(None, max_length=120)
    from_look_id: Optional[int] = None
    prompt: Optional[str] = Field(None, max_length=20_000)
    aspect: Optional[str] = Field(None, max_length=10)
    duration: Optional[int] = None
    resolution: Optional[str] = Field(None, max_length=10)
    quality: Optional[Literal["fast", "detailed"]] = None
    looks: Optional[dict[str, int]] = None
    line: Optional[LineIn] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _character(db, user, char_id: int, lock: bool = False) -> FacelessCharacter:
    query = db.query(FacelessCharacter).filter(
        FacelessCharacter.id == char_id, FacelessCharacter.user_id == user.id)
    char = (apply_row_lock(query.populate_existing()) if lock else query).first()
    if char is None:
        raise NotFound("Character not found.")
    return char


def _look(db, char: FacelessCharacter, look_id: int) -> CharacterLook:
    look = db.query(CharacterLook).filter(
        CharacterLook.id == look_id, CharacterLook.character_id == char.id,
        CharacterLook.user_id == char.user_id).first()
    if look is None:
        raise NotFound("Look not found.")
    return look


def _job(db, user, job_id: int) -> CharacterJob:
    job = db.query(CharacterJob).filter(CharacterJob.id == job_id, CharacterJob.user_id == user.id).first()
    if job is None:
        raise NotFound("Job not found.")
    return job


def _one_line(text: str | None) -> str:
    return " ".join(str(text or "").split())


def _row_id(item) -> int | None:
    return item.get("id") if isinstance(item, dict) else getattr(item, "id", None)


def _attr(item, name: str):
    return item.get(name) if isinstance(item, dict) else getattr(item, name, None)


def _as_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _handle_conflict(handle: str | None = None) -> Conflict:
    if handle:
        return Conflict(f"@{handle} is already used by another of your characters. Pick another handle.",
                        code="handle_taken")
    return Conflict("That handle was just taken by another of your characters. Try again.", code="handle_taken")


def _check_room(db, user_id: int, *, reactivating: bool = False) -> None:
    """At most catalog.MAX_CHARACTERS active characters, and MAX_TOTAL_CHARACTERS in all."""
    active = db.query(FacelessCharacter).filter(
        FacelessCharacter.user_id == user_id, FacelessCharacter.is_archived == False).count()  # noqa: E712
    if active >= catalog.MAX_CHARACTERS:
        raise InvalidRequest(f"You can have up to {catalog.MAX_CHARACTERS} active characters, locations and props "
                             "together. Archive or delete one first.", code="character_limit")
    if not reactivating:
        total = db.query(FacelessCharacter).filter(FacelessCharacter.user_id == user_id).count()
        if total >= MAX_TOTAL_CHARACTERS:
            raise InvalidRequest(f"You can keep at most {MAX_TOTAL_CHARACTERS} characters, locations and props, "
                                 "archived ones included. Delete some first.", code="character_limit")


def _ensure_handles(db, user_id: int, chars: list[FacelessCharacter]) -> None:
    """Give characters made before /characters (Faceless Studio, Story Room)
    a handle made from their name, so they can be tagged too."""
    missing = [c for c in chars if not c.handle]
    if not missing:
        return
    taken = identity.user_handles(db, user_id)
    for char in missing:
        handle = identity.suggest_handle(char.name, taken)
        taken.add(handle)
        char.handle = handle
    try:
        db.commit()
    except IntegrityError:
        # A parallel request named them first; the next read shows its handles.
        db.rollback()
        logger.info(f"Characters: handle backfill for user {user_id} lost a race; left for the next read")


def _idempotency_key(body_key: str | None, header_key: str | None) -> str:
    key = (body_key or header_key or "").strip()
    if not key:
        raise InvalidRequest("This request is missing its idempotency key. Reload the page and try again.",
                             code="idempotency_key_required")
    if not _IDEMPOTENCY_RE.match(key):
        raise InvalidRequest("This request carries an invalid idempotency key. Reload the page and try again.",
                             code="invalid_idempotency_key")
    return key


def _looks_map(raw: dict | None) -> dict | None:
    """{character_id: look_id} with the string keys JSON gives (the stored story plan shape)."""
    if not raw:
        return None
    out = {}
    for key, value in raw.items():
        cid, lid = _as_int(key), _as_int(value)
        if cid is None or lid is None:
            raise InvalidRequest("Pick looks from your own characters.", code="invalid_looks")
        out[str(cid)] = lid
    return out


def _job_request(kind: str, **fields) -> dict:
    """A JobRequest (contract A) without the fields that were not sent."""
    request = {"kind": kind}
    for key, value in fields.items():
        if value is None:
            continue
        if key == "looks":
            value = _looks_map(value)
            if not value:
                continue
        if key == "line" and isinstance(value, LineIn):
            value = {"character_id": value.character_id, "text": value.text}
        request[key] = value
    return request


def _require_expected(db, user_id: int, request: dict, expected_usd) -> None:
    """Requests that spend money start only on the estimate the user saw. A
    request without expected_usd is refused (409 quote_required) with the
    current quote when one can be built."""
    if expected_usd is not None:
        return
    extra = {}
    try:
        extra["quote"] = _jobs().quote(db, user_id, request)
    except FacelessError:
        pass
    raise Conflict("Review the estimate and confirm it to continue.", code="quote_required", extra=extra)


def _job_out(db, item) -> dict:
    return item if isinstance(item, dict) else _jobs().job_view(db, item)


async def _start_job(db, user, request: dict, body: _Paid, header_key: str | None) -> dict:
    key = _idempotency_key(body.idempotency_key, header_key)
    _require_expected(db, user.id, request, body.expected_usd)
    job = await _jobs().create_job(db, user, request, idempotency_key=key, expected_usd=body.expected_usd)
    return _jobs().job_view(db, job)


def _active_jobs(db, char: FacelessCharacter) -> list:
    return list(_jobs().active_jobs_for_character(db, char.id) or [])


def _job_uses_look(job, look_id: int) -> bool:
    if _as_int(_attr(job, "look_id")) == look_id:
        return True
    inputs = _attr(job, "inputs")
    if not isinstance(inputs, dict):
        return False
    if any(_as_int(inputs.get(k)) == look_id for k in ("look_id", "from_look_id", "base_look_id")):
        return True
    looks = inputs.get("looks")
    if isinstance(looks, dict) and any(_as_int(v) == look_id for v in looks.values()):
        return True
    return False


def _view(db, char: FacelessCharacter) -> dict:
    return views.character_view(db, char)


def _require_original(kind: str, name: str, description: str | None) -> None:
    """A fictional character may not name a real person or a known character
    (the same rule as /write); a real person takes the likeness consent."""
    if kind == "real_person":
        return
    problem = safety.originality_problem(name, description)
    if problem:
        raise Blocked(problem, code="not_original")


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

@router.get("/config")
async def get_config(current_user: CurrentUser, db: DbSession):
    from app.services.assets import voice_catalog

    table = pr.cost_table()

    def price(key: str):
        value = table.get(key)
        return round(float(value), pr.USD_DECIMALS) if value is not None else None

    keys = {
        "sheet": pr.image_key(catalog.SHEET_T2I_MODEL, catalog.SHEET_RESOLUTION),
        "sheet_photos": pr.edit_key(catalog.SHEET_EDIT_MODEL, catalog.SHEET_RESOLUTION),
        "look": pr.edit_key(catalog.SHEET_EDIT_MODEL, catalog.SHEET_RESOLUTION),
        "style_look": pr.edit_key(catalog.STYLE_LOOK_MODEL, catalog.SHEET_RESOLUTION),
        "image_fast": pr.edit_key(catalog.SCENE_IMAGE_MODELS["fast"], catalog.SCENE_IMAGE_RESOLUTION),
        "image_detailed": pr.edit_key(catalog.SCENE_IMAGE_MODELS["detailed"], catalog.SCENE_IMAGE_RESOLUTION),
        "video_reference_1k_tokens": catalog.VIDEO_TOKEN_KEY,
    }
    video_keys = {res: pr.video_key(catalog.VIDEO_FAMILY, res) for res in catalog.VIDEO_RESOLUTIONS}
    return {
        "styles": [{"id": sid, "label": s["label"], "prompt": s["prompt"]} for sid, s in catalog.STYLES.items()],
        "default_style": catalog.DEFAULT_STYLE,
        # {label shown on the chip, change: the wardrobe sentence the look takes}.
        "outfit_presets": [{"label": p["label"], "change": p["change"]} for p in catalog.OUTFIT_PRESETS],
        "style_presets": [{"id": sid, "label": catalog.style_label(sid)} for sid in catalog.STYLE_PRESETS
                          if sid in catalog.STYLES],
        "elements": [{"id": eid, "label": e["label"], "plural": e["plural"]} for eid, e in catalog.ELEMENTS.items()],
        # A location's or prop's "outfit" look: the same place or object changed.
        "variant_presets": {element: [{"label": p["label"], "change": p["change"]} for p in presets]
                            for element, presets in catalog.VARIANT_PRESETS.items()},
        "voices": voice_catalog(db),
        "consent": {"version": faceless_catalog.CONSENT_TEXT_VERSION, "text": faceless_catalog.CONSENT_TEXT,
                    "relationships": list(faceless_catalog.CONSENT_RELATIONSHIPS)},
        "prices": {
            **{name: price(key) for name, key in keys.items()},
            "video_per_second": {res: price(key) for res, key in video_keys.items()},
        },
        "price_keys": {**keys, "video_per_second": video_keys},
        "video": {
            "durations": list(catalog.VIDEO_DURATION_CHOICES),
            "min": catalog.VIDEO_MIN_SECONDS,
            "max": catalog.VIDEO_MAX_SECONDS,
            "resolutions": list(catalog.VIDEO_RESOLUTIONS),
            "default_resolution": catalog.DEFAULT_VIDEO_RESOLUTION,
            "default_duration": catalog.DEFAULT_VIDEO_SECONDS,
            "aspects": list(catalog.ASPECTS),
            "default_aspect": catalog.DEFAULT_ASPECT,
            "max_characters": catalog.MAX_VIDEO_CHARACTERS,
            "max_locations": catalog.MAX_VIDEO_LOCATIONS,
            "max_props": catalog.MAX_VIDEO_PROPS,
            "words_per_second": catalog.WORDS_PER_SECOND,
        },
        "image": {
            "aspects": list(catalog.ASPECTS),
            "default_aspect": catalog.DEFAULT_ASPECT,
            "max_characters": catalog.MAX_IMAGE_CHARACTERS,
            "max_locations": catalog.MAX_IMAGE_LOCATIONS,
            "max_props": catalog.MAX_IMAGE_PROPS,
            "qualities": list(catalog.SCENE_IMAGE_MODELS),
            "default_quality": catalog.DEFAULT_IMAGE_QUALITY,
        },
        "limits": {
            "max_characters": catalog.MAX_CHARACTERS,
            "max_looks": catalog.MAX_LOOKS,
            "max_photos": catalog.MAX_PHOTOS,
            "photo_max_bytes": PHOTO_MAX_BYTES,
            "prompt_max": catalog.PROMPT_MAX,
            "line_max": catalog.LINE_MAX,
            "description_max": catalog.DESCRIPTION_MAX,
            "idea_max": identity.IDEA_MAX,
            "write_per_hour": catalog.WRITE_PER_HOUR,
            "max_active_jobs": catalog.MAX_ACTIVE_JOBS,
            "max_story_cast": catalog.MAX_STORY_CAST,
            "max_story_sets": catalog.MAX_STORY_SETS,
        },
        "enabled": True,
    }


# ---------------------------------------------------------------------------
# Writer (static paths before /{char_id})
# ---------------------------------------------------------------------------

@router.post("/write")
@limiter.limit(POST_LIMIT)
async def write_character(request: Request, body: WriteBody, current_user: CurrentUser, db: DbSession):
    activity.check_rate(db, current_user.id, WRITE_KIND, catalog.WRITE_PER_HOUR, label="character writes")
    # Counted before the model call, so failed calls count too.
    activity.log_activity(db, current_user.id, WRITE_KIND, action="write")
    db.commit()
    return await identity.write_identity(db, current_user.id, idea=body.idea, name=body.name,
                                         art_style=body.art_style, element=body.element)


# ---------------------------------------------------------------------------
# Quotes, scenes and jobs (static paths before /{char_id})
# ---------------------------------------------------------------------------

@router.post("/quote")
@limiter.limit(POST_LIMIT)
async def quote(request: Request, body: QuoteBody, current_user: CurrentUser, db: DbSession):
    job_request = _job_request(
        body.kind, character_id=body.character_id, source=body.source, look_kind=body.look_kind,
        change=body.change, name=body.name, from_look_id=body.from_look_id, prompt=body.prompt,
        aspect=body.aspect, duration=body.duration, resolution=body.resolution, quality=body.quality,
        looks=body.looks, line=body.line,
    )
    return _jobs().quote(db, current_user.id, job_request)


@router.post("/create", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit(POST_LIMIT)
async def create_scene(request: Request, body: CreateBody, current_user: CurrentUser, db: DbSession,
                       idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key")):
    job_request = _job_request(
        body.mode, prompt=body.prompt, aspect=body.aspect, duration=body.duration, resolution=body.resolution,
        quality=body.quality, looks=body.looks, line=body.line,
    )
    return await _start_job(db, current_user, job_request, body, idempotency_key)


@router.get("/jobs")
async def list_jobs(current_user: CurrentUser, db: DbSession, kinds: Optional[str] = None,
                    story_id: Optional[str] = None, limit: int = 30):
    """story_id: a story's id, or "none" for the jobs that belong to no story."""
    without_story = False
    story = None
    if story_id is not None and story_id.strip():
        if story_id.strip().lower() == "none":
            without_story = True
        else:
            story = _as_int(story_id)
            if story is None:
                raise InvalidRequest("Unknown story.", code="invalid_story")
    kind_list = None
    if kinds:
        kind_list = [k.strip() for k in kinds.split(",") if k.strip()]
        if any(k not in JOB_KINDS for k in kind_list):
            raise InvalidRequest("Unknown job kind. Use sheet, look, image, video or stitch.", code="invalid_kind")
    limit = max(1, min(int(limit or 30), 100))
    rows = _jobs().list_jobs(db, current_user.id, kinds=kind_list or None, story_id=story, limit=limit,
                             without_story=without_story)
    return {"jobs": [_job_out(db, row) for row in rows or []]}


@router.get("/jobs/{job_id}")
def get_job(job_id: int, current_user: CurrentUser, db: DbSession):
    """A plain def, so FastAPI runs it in the thread pool: advancing a job
    asks fal for its status and may store the result."""
    jobs = _jobs()
    job = _job(db, current_user, job_id)
    try:
        job = jobs.advance(db, job) or job
    except Exception:
        logger.exception(f"Character job {job_id}: advance failed; showing the stored state")
        db.rollback()
        job = _job(db, current_user, job_id)
    return jobs.job_view(db, job)


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: int, current_user: CurrentUser, db: DbSession):
    job = _job(db, current_user, job_id)
    if job.status not in FINISHED:
        raise Conflict("This is still being made. Delete it when it has finished.", code="job_active")
    if job.story_id and job.status == "done":
        raise Conflict("This clip belongs to a story. Remove the shot from the story instead.", code="story_job")
    db.delete(job)
    db.commit()
    return {"deleted": True}


# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------

@router.get("")
async def list_characters(current_user: CurrentUser, db: DbSession, include_archived: bool = False):
    query = db.query(FacelessCharacter).filter(FacelessCharacter.user_id == current_user.id)
    if not include_archived:
        query = query.filter(FacelessCharacter.is_archived == False)  # noqa: E712
    chars = query.order_by(FacelessCharacter.created_at.desc(), FacelessCharacter.id.desc()).all()
    _ensure_handles(db, current_user.id, chars)
    return {"characters": views.character_views(db, chars)}


@router.post("", status_code=status.HTTP_201_CREATED)
@limiter.limit(POST_LIMIT)
async def create_character(request: Request, body: CharacterCreateBody, current_user: CurrentUser,
                           db: DbSession):
    uid = current_user.id
    element = body.element
    is_set = element != catalog.DEFAULT_ELEMENT
    name = _one_line(body.name)
    if not name:
        raise InvalidRequest(f"Give the {catalog.element_word(element)} a name.", code="name_required")
    if is_set and (body.kind == "real_person" or body.consent is not None):
        raise InvalidRequest(f"A {catalog.element_word(element)} is always fictional: the likeness consent is for "
                             "characters based on a real person.", code="element_fictional")
    style = body.art_style or catalog.DEFAULT_STYLE
    if style not in catalog.STYLES:
        raise InvalidRequest("Pick one of the art styles in the list.", code="unknown_style")
    description = (body.description or "").strip()
    if len(description) > catalog.DESCRIPTION_MAX:
        raise InvalidRequest(f"The description is {len(description):,} characters. Keep it under "
                             f"{catalog.DESCRIPTION_MAX:,}.", code="too_long")
    if body.kind == "real_person" and body.consent is None:
        raise InvalidRequest("A character based on a real person needs the likeness consent.",
                             code="consent_required")
    _require_original(body.kind, name, description)
    _check_room(db, uid)
    if body.handle:
        handle = identity.clean_handle(body.handle)
        if identity.handle_taken(db, uid, handle):
            raise _handle_conflict(handle)
    else:
        handle = identity.free_handle(db, uid, name)
    activity.check_rate(db, uid, WRITE_KIND, catalog.WRITE_PER_HOUR, label="character writes")

    char = FacelessCharacter(
        user_id=uid, name=name, kind=body.kind, role=_one_line(body.role) or None,
        personality=(body.personality or "").strip() or None, species=element if is_set else "human", media=[],
        safety_flags=[], handle=handle, art_style=style,
        # Characters keep NULL, as every row made before locations and props.
        element=element if is_set else None,
    )
    voice = None if is_set else identity.voice_from_hint(body.voice_hint)
    if voice:
        char.voice_provider = "elevenlabs"
        char.voice_id = voice
    if body.kind == "real_person":
        consent.attest(char, accepted=body.consent.accepted, text_version=body.consent.text_version,
                       relationship=body.consent.relationship)
    if description:
        # Before the row joins the session: a model call that records its
        # token usage commits, and must not commit half a character.
        await identity.apply_description(db, char, description, user_id=uid)
    db.add(char)
    try:
        db.flush()
        if char.consent_attested_at:
            activity.log_activity(db, uid, "consent_attested", character_id=char.id,
                                 text_version=char.consent_text_version, relationship=char.consent_relationship)
        activity.log_activity(db, uid, WRITE_KIND, character_id=char.id, action="create")
        if char.kind == "real_person" and consent.possible_minor(char):
            activity.log_activity(db, uid, "blocked_possible_minor", character_id=char.id)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise _handle_conflict(handle if body.handle else None)
    db.refresh(char)
    return views.character_view(db, char, looks=[])


@router.get("/{char_id}")
async def get_character(char_id: int, current_user: CurrentUser, db: DbSession):
    char = _character(db, current_user, char_id)
    _ensure_handles(db, current_user.id, [char])
    return _view(db, char)


@router.put("/{char_id}")
@limiter.limit(POST_LIMIT)
async def update_character(request: Request, char_id: int, body: CharacterUpdateBody, current_user: CurrentUser,
                           db: DbSession):
    uid = current_user.id
    char = _character(db, current_user, char_id)
    data = body.model_dump(exclude_unset=True)
    new_handle = None

    new_name = _one_line(data["name"]) if data.get("name") is not None else char.name
    new_description = data["description"].strip() if data.get("description") is not None else (char.notes or "")
    if new_name != char.name or new_description != (char.notes or "").strip():
        _require_original(char.kind, new_name, new_description)

    if data.get("name") is not None:
        name = _one_line(data["name"])
        if not name:
            raise InvalidRequest(f"Give the {catalog.element_word(catalog.element_of(char))} a name.",
                                 code="name_required")
        if name != char.name:
            old = char.name
            char.name = name
            identity.rename(char, old)
    if data.get("handle") is not None:
        handle = identity.clean_handle(data["handle"])
        if handle != char.handle:
            if identity.handle_taken(db, uid, handle, exclude_id=char.id):
                raise _handle_conflict(handle)
            char.handle = new_handle = handle
    if data.get("art_style") is not None:
        if data["art_style"] not in catalog.STYLES:
            raise InvalidRequest("Pick one of the art styles in the list.", code="unknown_style")
        char.art_style = data["art_style"]
        identity.sync_style(char)
    if "role" in data:
        char.role = _one_line(data["role"])[:120] or None
    if "personality" in data:
        char.personality = (data["personality"] or "").strip() or None
    if data.get("is_archived") is not None:
        archive = bool(data["is_archived"])
        if char.is_archived and not archive:
            _check_room(db, uid, reactivating=True)
        char.is_archived = archive
    if data.get("primary_look_id") is not None:
        look = _look(db, char, data["primary_look_id"])
        if look.status != "ready":
            raise InvalidRequest("Only a finished look can be the main look.", code="look_not_ready")
        char.primary_look_id = look.id
    if data.get("description") is not None:
        description = data["description"].strip()
        if description != (char.notes or "").strip():
            # Describing free text may call the model: the same write limit
            # as creating.
            activity.check_rate(db, uid, WRITE_KIND, catalog.WRITE_PER_HOUR, label="character writes")
            activity.log_activity(db, uid, WRITE_KIND, character_id=char.id, action="describe")
            await identity.apply_description(db, char, description, user_id=uid)
            if char.kind == "real_person" and consent.possible_minor(char):
                activity.log_activity(db, uid, "blocked_possible_minor", character_id=char.id)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise _handle_conflict(new_handle)
    db.refresh(char)
    return _view(db, char)


@router.delete("/{char_id}")
async def delete_character(char_id: int, current_user: CurrentUser, db: DbSession):
    uid = current_user.id
    char = _character(db, current_user, char_id)
    active = _active_jobs(db, char)
    if active:
        raise Conflict("Something is still being made for this character. Try again when it finishes.",
                       code="job_active", extra={"job_ids": [_row_id(j) for j in active]})
    run = db.query(FacelessStepRun).filter(
        FacelessStepRun.character_id == char.id, FacelessStepRun.status.in_(FACELESS_ACTIVE)).first()
    if run is not None:
        raise Conflict("A sheet is being made for this character in Faceless Studio. Try again when it "
                       "finishes.", code="step_active", extra={"run_id": run.id})
    # Looks cascade in PostgreSQL; deleted here too so every database agrees.
    files = cleanup.take_looks(db, char) + list(char.media or [])
    activity.log_activity(db, uid, "character_deleted", character_id=char.id)
    db.delete(char)
    db.commit()
    for entry in files:
        await media.delete_stored(entry, uid)
    return {"deleted": True}


# ---------------------------------------------------------------------------
# Consent and photos
# ---------------------------------------------------------------------------

@router.post("/{char_id}/consent")
@limiter.limit(POST_LIMIT)
async def attest_consent(request: Request, char_id: int, body: ConsentIn, current_user: CurrentUser,
                         db: DbSession):
    char = _character(db, current_user, char_id)
    if char.kind != "real_person":
        raise InvalidRequest("Only characters based on a real person take the likeness consent.",
                             code="consent_not_required")
    consent.attest(char, accepted=body.accepted, text_version=body.text_version, relationship=body.relationship)
    activity.log_activity(db, current_user.id, "consent_attested", character_id=char.id,
                         text_version=char.consent_text_version, relationship=char.consent_relationship)
    db.commit()
    db.refresh(char)
    return _view(db, char)


@router.post("/{char_id}/consent/revoke")
@limiter.limit(POST_LIMIT)
async def revoke_consent(request: Request, char_id: int, current_user: CurrentUser, db: DbSession):
    """Revoking erases the person's photos and finished sheets: nothing of
    their likeness stays stored for later generation. A sheet still being
    made is left to its job, which fails or finishes against the revoked
    consent; delete it afterwards."""
    from app.services.faceless.media import set_json

    uid = current_user.id
    char = _character(db, current_user, char_id)
    if char.kind != "real_person":
        raise InvalidRequest("Only characters based on a real person take the likeness consent.",
                             code="consent_not_required")
    consent.revoke(char)
    files = list(char.media or [])
    set_json(char, "media", [])
    files += cleanup.take_looks(db, char, keep_pending=True)
    activity.log_activity(db, uid, "consent_revoked", character_id=char.id, files_deleted=len(files))
    db.commit()
    for entry in files:
        await media.delete_stored(entry, uid)
    db.refresh(char)
    return _view(db, char)


@router.post("/{char_id}/photos")
@limiter.limit(UPLOAD_LIMIT)
async def upload_photo(request: Request, char_id: int, current_user: CurrentUser, db: DbSession,
                       file: UploadFile = File(...)):
    from app.services.faceless.media import set_json

    uid = current_user.id
    char = _character(db, current_user, char_id)
    consent.require_can_upload(char)
    _check_photo_room(char)
    content = await file.read(PHOTO_MAX_BYTES + 1)
    if not content:
        raise InvalidRequest("The file is empty.", code="empty_file")
    if len(content) > PHOTO_MAX_BYTES:
        raise InvalidRequest("The photo is larger than 25 MB. Upload a smaller one.", code="too_large")
    try:
        kind = media.sniff_kind(content)
    except InvalidRequest:
        kind = None
    if kind != "image":
        raise InvalidRequest("Upload a photo as PNG, JPEG, WebP or AVIF.", code="unsupported_file")
    # Stored exactly like a Faceless Studio character upload: private for a
    # real person, the user's uploads folder otherwise.
    info = await run_in_threadpool(media.prepare_image, content)
    stored = await media.store_character_bytes(char, info["content"], prefix="fl_char", ext=info["ext"],
                                               content_type=info["content_type"])
    entry = media.media_entry(stored, kind="image", role="reference", width=info["width"], height=info["height"])

    char = apply_row_lock(
        db.query(FacelessCharacter).filter(FacelessCharacter.id == char.id).populate_existing()).first()
    # Re-checked under the lock: consent may have been revoked, or the limit
    # reached by a parallel upload, while this file was processed.
    if char is None or consent.consent_status(char) in ("missing", "outdated", "revoked"):
        db.rollback()
        await media.delete_stored(entry, uid)
        raise Blocked("Consent for this character changed during the upload. Nothing was stored.",
                      code="consent_required")
    try:
        _check_photo_room(char)
    except InvalidRequest:
        db.rollback()
        await media.delete_stored(entry, uid)
        raise
    set_json(char, "media", list(char.media or []) + [entry])
    activity.log_activity(db, uid, "character_media", character_id=char.id, media_kind="image", files=1)
    db.commit()
    db.refresh(char)
    return _view(db, char)


def _check_photo_room(char: FacelessCharacter) -> None:
    if views.photo_count(char) >= catalog.MAX_PHOTOS:
        raise InvalidRequest(f"A character can have up to {catalog.MAX_PHOTOS} photos. Delete one first.",
                             code="photo_limit")
    if len(char.media or []) >= faceless_catalog.MAX_CHARACTER_MEDIA:
        raise InvalidRequest(f"A character can have at most {faceless_catalog.MAX_CHARACTER_MEDIA} media files. "
                             "Delete some first.", code="photo_limit")


@router.delete("/{char_id}/photos/{media_id}")
async def delete_photo(char_id: int, media_id: str, current_user: CurrentUser, db: DbSession):
    from app.services.faceless.media import set_json

    char = _character(db, current_user, char_id)
    entries = list(char.media or [])
    if not any(m.get("id") == media_id and views.is_photo(m) for m in entries):
        raise NotFound("Photo not found.")
    if any(_attr(j, "kind") == "sheet" for j in _active_jobs(db, char)):
        raise Conflict("A sheet is being made from these photos. Try again when it finishes.", code="job_active")
    removed = [m for m in entries if m.get("id") == media_id]
    set_json(char, "media", [m for m in entries if m.get("id") != media_id])
    db.commit()
    for entry in removed:
        await media.delete_stored(entry, current_user.id)
    db.refresh(char)
    return _view(db, char)


# ---------------------------------------------------------------------------
# Voice
# ---------------------------------------------------------------------------

@router.put("/{char_id}/voice")
@limiter.limit(POST_LIMIT)
async def set_voice(request: Request, char_id: int, body: VoiceBody, current_user: CurrentUser, db: DbSession):
    from app.services.assets import voice_catalog

    char = _character(db, current_user, char_id)
    element = catalog.element_of(char)
    if element != catalog.DEFAULT_ELEMENT:
        raise InvalidRequest(f"Only characters have a voice, and {char.name} is a {catalog.element_word(element)}.",
                             code="voice_not_for_element")
    providers = {p["id"]: p for p in voice_catalog(db).get("providers") or []}
    provider = providers.get(body.provider)
    if provider is None:
        if body.provider == "sarvam":
            raise InvalidRequest("Indian voices (Sarvam) are not available yet. Pick an ElevenLabs voice.",
                                 code="provider_unavailable")
        raise InvalidRequest("Pick a voice provider from the list.", code="unknown_provider")
    voice = next((v for v in provider.get("voices") or [] if v.get("id") == body.voice_id), None)
    if voice is None:
        raise InvalidRequest("Pick a voice from the list.", code="unknown_voice")
    language = None
    if body.provider == "sarvam":
        offered = {lang.get("id"): lang for lang in provider.get("languages") or []}
        language = body.language or voice.get("language") or provider.get("default_language")
        if language not in offered:
            raise InvalidRequest("Pick a language from the list.", code="unknown_language")
        if voice.get("language") and voice["language"] != language:
            spoken = (offered.get(voice["language"]) or {}).get("label") or "another language"
            raise InvalidRequest(f"{voice.get('label') or 'This voice'} speaks {spoken}. Pick a voice for the "
                                 "language you chose.", code="voice_language_mismatch")
    char.voice_provider = body.provider
    char.voice_id = body.voice_id
    char.voice_language = language
    db.commit()
    db.refresh(char)
    return _view(db, char)


# ---------------------------------------------------------------------------
# Looks
# ---------------------------------------------------------------------------

@router.post("/{char_id}/sheet", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit(POST_LIMIT)
async def make_sheet(request: Request, char_id: int, body: SheetBody, current_user: CurrentUser, db: DbSession,
                     idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key")):
    char = _character(db, current_user, char_id)
    job_request = _job_request("sheet", character_id=char.id, source=body.source)
    return await _start_job(db, current_user, job_request, body, idempotency_key)


@router.post("/{char_id}/looks", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit(POST_LIMIT)
async def make_look(request: Request, char_id: int, body: LookBody, current_user: CurrentUser, db: DbSession,
                    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key")):
    char = _character(db, current_user, char_id)
    job_request = _job_request("look", character_id=char.id, look_kind=body.kind, change=body.change,
                               name=_one_line(body.name)[:80] or None, from_look_id=body.from_look_id)
    return await _start_job(db, current_user, job_request, body, idempotency_key)


@router.put("/{char_id}/looks/{look_id}")
@limiter.limit(POST_LIMIT)
async def update_look(request: Request, char_id: int, look_id: int, body: LookUpdateBody,
                      current_user: CurrentUser, db: DbSession):
    char = _character(db, current_user, char_id)
    look = _look(db, char, look_id)
    if body.name is not None:
        name = _one_line(body.name)
        if not name:
            raise InvalidRequest("Give the look a name.", code="name_required")
        look.name = name[:80]
    if body.primary:
        if look.status != "ready":
            raise InvalidRequest("Only a finished look can be the main look.", code="look_not_ready")
        char.primary_look_id = look.id
    db.commit()
    db.refresh(char)
    return _view(db, char)


@router.delete("/{char_id}/looks/{look_id}")
async def delete_look(char_id: int, look_id: int, current_user: CurrentUser, db: DbSession):
    char = _character(db, current_user, char_id)
    look = _look(db, char, look_id)
    looks = db.query(CharacterLook).filter(CharacterLook.character_id == char.id).all()
    if look.status == "pending":
        raise Conflict("This look is still being made. Delete it when it has finished.", code="job_active")
    active = _active_jobs(db, char)
    current_sheet = views.sheet_look(char, looks)
    if any(_job_uses_look(j, look.id) for j in active) or (active and current_sheet and current_sheet.id == look.id):
        raise Conflict("A picture or video that uses this look is still being made. Try again when it finishes.",
                       code="job_active")
    if look.kind == "base" and look.status == "ready" and not any(
            lk.id != look.id and lk.kind == "base" and lk.status == "ready" for lk in looks):
        raise Conflict(f"This is the only identity sheet of {char.name}. Make a new one first (New look, then "
                       "New sheet), then delete this one.", code="last_base_look")
    if char.primary_look_id == look.id:
        others = [lk for lk in looks if lk.id != look.id and lk.status == "ready"]
        nxt = next((lk for lk in others if lk.kind == "base"), None) or (others[0] if others else None)
        char.primary_look_id = nxt.id if nxt else None
    entry = look.image if (look.image or {}).get("file") else None
    db.delete(look)
    db.commit()
    if entry:
        await media.delete_stored(entry, current_user.id)
    db.refresh(char)
    return _view(db, char)


@router.get("/{char_id}/looks/{look_id}/file")
async def look_file(char_id: int, look_id: int, current_user: CurrentUser, db: DbSession):
    """The owner's own copy of a look image. A real person's sheets are only
    ever reachable here; this route checks the owner on every request."""
    char = _character(db, current_user, char_id)
    look = _look(db, char, look_id)
    entry = look.image or {}
    if not entry.get("file") or not entry.get("storage"):
        raise NotFound("This look has no image yet.")
    if not media.is_private(entry):
        return RedirectResponse(media.public_url(entry, current_user.id), status_code=302)
    content = await media.read_bytes(entry, current_user.id)
    if content is None:
        raise NotFound("The file is missing.")
    ctype = media.content_type_for(os.path.splitext(entry["file"])[1])
    if not ctype.startswith("image/"):
        ctype = "application/octet-stream"
    return Response(content=content, media_type=ctype, headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": "inline", "Content-Security-Policy": "default-src 'none'; sandbox",
    })
