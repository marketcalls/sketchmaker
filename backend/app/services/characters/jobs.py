"""The /characters job engine: sheets, looks, scene images, scene videos and
story music (the music plan and its storing live in characters/music.py).

docs/CHARACTERS.md, "Estimates and the job engine". One CharacterJob is one
provider request.

  quote()        Validates a request and estimates it in USD (pricing.py
                 USD_COSTS keys); spends nothing. The same _plan() feeds
                 create_job, so the estimate shown is the one stored.
  create_job()   Validates, checks expected_usd (409 price_changed), rate
                 limits and MAX_ACTIVE_JOBS, makes the spoken line first when
                 there is one (a My Assets voice, recorded on its own), then
                 inserts the job (one commit) and submits it to fal. A
                 repeated idempotency key returns the existing job.
  advance()      Submits a queued job (3 attempts), polls a submitted one,
                 claims a completed one with an atomic UPDATE
                 submitted -> finishing (exactly one caller stores it),
                 stores the result, records what landed in usage_log and
                 marks it done. Throttled to one check every 3 s per job.
                 Any failure: failed with a sentence for people.
  tick()         The scheduler entry (every 5 s, in-process scheduler).

SQLite has one writer: nothing here calls a provider or ffmpeg between the
first write and its commit. The pattern is read, commit, call the provider,
then lock (apply_row_lock), re-check, apply, commit. Provider references are
rebuilt on the server from the user's own looks and photos; private (real
person) media stays a PRIVATE_REF placeholder in the stored arguments and is
uploaded to fal storage only at submit time.

advance() calls fal, downloads results and runs ffmpeg: call it from a worker
thread (a sync endpoint or run_in_threadpool), never on the event loop.
"""

from __future__ import annotations

import asyncio
import io
import logging
import math
import os
import random
import re
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.database import apply_row_lock
from app.models.characters import CharacterJob, CharacterLook, CharacterStory
from app.models.content import Image, Video
from app.models.faceless import FacelessCharacter
from app.services import pricing as pr
from app.services.faceless import activity as fl_activity
from app.services.faceless import consent, media
from app.services.faceless.errors import (
    Conflict,
    FacelessError,
    InvalidRequest,
    NotFound,
    UpstreamError,
)
from app.services.job_state import lock_skip, update_job_if
from app.services.usage import record_usage

from . import catalog, prompts, safety

logger = logging.getLogger(__name__)

KINDS = ("sheet", "look", "image", "video", "music")
ALL_KINDS = KINDS + ("stitch",)
UNFINISHED = ("queued", "submitted", "finishing")
FINISHED = ("done", "failed", "cancelled")

CHECK_EVERY_SECONDS = 3
MAX_SUBMIT_ATTEMPTS = 3
MAX_RESULT_ATTEMPTS = 3
CLAIM_STALE = timedelta(minutes=10)
IMAGE_TIMEOUT = timedelta(minutes=15)
VIDEO_TIMEOUT = timedelta(minutes=45)
TICK_LIMIT = 20
RATE_KIND = "character_job"  # FacelessActivity kind counted by check_rate
USAGE_FEATURE = "characters"  # usage_log feature of what lands here
USD_DECIMALS = pr.USD_DECIMALS

OUTFIT_MAX = prompts.OUTFIT_MAX
LOOK_NAME_MAX = 80
DELIVERY_MAX = 80
LINE_MIN_CHARS = 2
# H3 Max takes a target audio of at least 2 s; a longer line than the clip is
# not pinned either (the model would have to cut it).
LINE_PIN_MIN_SECONDS = 2.0
LINE_PIN_SLACK_SECONDS = 0.5
SEED_MAX = 2_147_483_646  # gallery seed columns are 32 bit

WHAT = {"sheet": "sheet", "look": "look", "image": "image", "video": "video", "stitch": "story video",
        "music": "music"}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.utcnow()


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _set_json(obj, attr: str, value) -> None:
    setattr(obj, attr, value)
    flag_modified(obj, attr)


def _usd(value) -> float:
    return round(float(value or 0), USD_DECIMALS)


def usd_text(value) -> str:
    """An estimate for a sentence: "$0.42", "$0.0525"."""
    amount = _usd(value)
    text = f"{amount:.4f}".rstrip("0")
    if text.endswith("."):
        text += "00"
    elif len(text.split(".")[1]) == 1:
        text += "0"
    return f"${text}"


def _squash(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _run(coro):
    """Run a coroutine from sync code, also when this thread already runs an
    event loop (then on a helper thread)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return media.run_async(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(media.run_async, coro).result()


def _int(value, message: str, *, code: str | None = None) -> int:
    if isinstance(value, bool):
        raise InvalidRequest(message, code=code)
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise InvalidRequest(message, code=code)
    return number


def _seed_of(result: dict, fallback) -> int | None:
    seed = (result or {}).get("seed")
    if isinstance(seed, int) and not isinstance(seed, bool) and 0 <= seed <= SEED_MAX:
        return seed
    return fallback if isinstance(fallback, int) and 0 <= fallback <= SEED_MAX else None


def _image_size(content: bytes) -> tuple[int | None, int | None]:
    try:
        from PIL import Image as PILImage

        with PILImage.open(io.BytesIO(content)) as img:
            return img.size
    except Exception:
        return None, None


def _line(label: str, key: str, unit: str, units, unit_usd: float, usd: float | None = None) -> dict:
    total = _usd(float(unit_usd) * float(units)) if usd is None else _usd(usd)
    return {"label": label, "key": key, "unit": unit, "units": units, "unit_usd": _usd(unit_usd), "usd": total}


def _quote_of(lines: list[dict], assumptions: list[str], chars: list) -> dict:
    return {
        "estimated_usd": _usd(sum(float(x["usd"]) for x in lines)),
        "breakdown": lines,
        "assumptions": [a for a in assumptions if a],
        "characters": [c.id for c in chars],
    }


# ---------------------------------------------------------------------------
# Prices the tests and the router share
# ---------------------------------------------------------------------------

def video_price(db: Session, resolution: str, duration: int, image_count: int,
                model: str = catalog.VIDEO_FAMILY) -> dict:
    """Estimated USD of one scene video: the per second price times the length,
    plus (H3 Max only) the reference tokens at the worst case (2,560 tokens per
    image beyond the 4,096 included), in whole blocks of 1,000 tokens. Seedance
    2.5 has no reference token price for images. ``db`` is unused (kept so the
    callers read like the other estimates)."""
    per_second = pr.usd_for(pr.video_key(model, resolution))
    tokens_apply = model == catalog.VIDEO_FAMILY
    per_1k = pr.usd_for(catalog.VIDEO_TOKEN_KEY) if tokens_apply else 0.0
    reserved_tokens = max(0, int(image_count) * catalog.VIDEO_TOKENS_PER_IMAGE - catalog.VIDEO_TOKENS_INCLUDED) \
        if tokens_apply else 0
    blocks = math.ceil(reserved_tokens / 1000)
    seconds_usd = _usd(per_second * int(duration))
    token_usd = _usd(blocks * per_1k)
    return {
        "per_second": per_second,
        "seconds_usd": seconds_usd,
        "reserved_tokens": reserved_tokens,
        "token_blocks": blocks,
        "per_1k_tokens": per_1k,
        "token_usd": token_usd,
        "usd": _usd(seconds_usd + token_usd),
    }


def tokens_usd(reserved_usd: float, per_1k_tokens: float, reported_tokens) -> float:
    """USD of the reference tokens fal reports it used (None or a non number:
    the worst case estimate stands)."""
    if not isinstance(reported_tokens, (int, float)) or isinstance(reported_tokens, bool):
        return _usd(reserved_usd)
    extra = max(0.0, float(reported_tokens) - catalog.VIDEO_TOKENS_INCLUDED)
    return _usd(math.ceil(round(extra / 1000, 6)) * float(per_1k_tokens or 0))


def check_line_fits(text: str, duration: int) -> None:
    """InvalidRequest when a spoken line has more words than the clip holds
    (WORDS_PER_SECOND), with the length it needs."""
    words = len(_squash(text).split())
    if words <= duration * catalog.WORDS_PER_SECOND:
        return
    need = math.ceil(round(words / catalog.WORDS_PER_SECOND, 6))
    pick = next((d for d in catalog.VIDEO_DURATION_CHOICES if d >= need), None)
    if pick is None or need > catalog.VIDEO_MAX_SECONDS:
        raise InvalidRequest(
            f"This line needs about {need} s, more than the longest clip ({catalog.VIDEO_MAX_SECONDS} s). "
            "Shorten it.",
            code="line_too_long", extra={"seconds_needed": need},
        )
    raise InvalidRequest(f"This line needs about {need} s. Pick {pick} s or shorten it.",
                         code="line_too_long", extra={"seconds_needed": need, "suggested_duration": pick})


# ---------------------------------------------------------------------------
# Characters and looks (always the user's own)
# ---------------------------------------------------------------------------

def _owned_character(db: Session, user_id: int, character_id) -> FacelessCharacter:
    if character_id in (None, ""):
        raise InvalidRequest("Choose a character.", code="character_required")
    cid = _int(character_id, "Character not found.")
    char = db.query(FacelessCharacter).filter(
        FacelessCharacter.id == cid, FacelessCharacter.user_id == user_id).first()
    if char is None:
        raise NotFound("Character not found.")
    return char


def _ready_look(db: Session, char: FacelessCharacter, look_id) -> CharacterLook:
    lid = _int(look_id, "Look not found.")
    look = db.query(CharacterLook).filter(
        CharacterLook.id == lid, CharacterLook.character_id == char.id, CharacterLook.user_id == char.user_id,
    ).first()
    if look is None:
        raise NotFound("Look not found.")
    if look.status != "ready" or not (look.image or {}).get("file"):
        raise InvalidRequest(f"That look of {char.name} is not ready yet.", code="look_not_ready")
    return look


def _ready_looks(db: Session, char: FacelessCharacter, kind: str | None = None) -> list[CharacterLook]:
    query = db.query(CharacterLook).filter(
        CharacterLook.character_id == char.id, CharacterLook.user_id == char.user_id,
        CharacterLook.status == "ready",
    )
    if kind:
        query = query.filter(CharacterLook.kind == kind)
    return [lk for lk in query.order_by(CharacterLook.created_at.desc(), CharacterLook.id.desc()).all()
            if (lk.image or {}).get("file")]


def _default_look(db: Session, char: FacelessCharacter) -> CharacterLook | None:
    """The look a tag uses when none is chosen: the primary look, else the
    newest ready base look."""
    if char.primary_look_id:
        look = next((lk for lk in _ready_looks(db, char) if lk.id == char.primary_look_id), None)
        if look is not None:
            return look
    bases = _ready_looks(db, char, "base")
    return bases[0] if bases else None


def _base_look(db: Session, char: FacelessCharacter) -> CharacterLook | None:
    """Image 1 of a new look: the primary look when it is a base sheet, else
    the newest ready base sheet."""
    bases = _ready_looks(db, char, "base")
    primary = next((lk for lk in bases if lk.id == char.primary_look_id), None)
    return primary or (bases[0] if bases else None)


def _look_style(look: CharacterLook, char: FacelessCharacter) -> str:
    """The art style a look's sheet is drawn in."""
    entry = look.image or {}
    if entry.get("style") in catalog.STYLES:
        return entry["style"]
    if look.kind == "style" and look.change in catalog.STYLES:
        return look.change
    return char.art_style if char.art_style in catalog.STYLES else catalog.DEFAULT_STYLE


def _char_style(char: FacelessCharacter) -> str:
    return char.art_style if char.art_style in catalog.STYLES else catalog.DEFAULT_STYLE


def _check_look_room(db: Session, char: FacelessCharacter) -> None:
    count = db.query(CharacterLook).filter(
        CharacterLook.character_id == char.id, CharacterLook.status != "failed").count()
    if count >= catalog.MAX_LOOKS:
        raise InvalidRequest(
            f"{char.name} has {catalog.MAX_LOOKS} looks, the most a character can keep. Delete one first.",
            code="too_many_looks",
        )


def _photo_refs(char: FacelessCharacter, user_id: int) -> list[str]:
    """Provider references of the character's uploaded photos (and frames of
    uploaded videos), as faceless pricing.reference_images builds them, but
    without earlier Faceless sheets: a sheet from photos must start from
    photos. Private media becomes a PRIVATE_REF placeholder."""
    from app.services.faceless.pricing import _ROLE_ORDER

    entries = [
        m for m in (char.media or [])
        if m.get("kind") == "image" and m.get("role") in ("reference", "frame")
        and m.get("usable_as_reference", True) and m.get("file")
    ]
    entries.sort(key=lambda m: (_ROLE_ORDER[m["role"]], m.get("created_at") or ""))
    return [media.provider_ref(m, user_id) for m in entries[: catalog.MAX_PHOTOS]]


def _look_name(raw, fallback: str) -> str:
    name = _squash(raw)[:LOOK_NAME_MAX]
    return name or fallback[:LOOK_NAME_MAX]


def _no_voice(char: FacelessCharacter) -> InvalidRequest:
    return InvalidRequest(f"Pick a voice for {char.name} first: open {char.name} in Cast and choose one in Voice.",
                          code="voice_required", extra={"character_id": char.id})


def _voice_of(db: Session, char: FacelessCharacter) -> dict:
    """{provider, voice, key, label} of a character's voice. A character
    without a voice from the catalog does not speak (InvalidRequest
    voice_required): a stock voice nobody picked would put a stranger's voice,
    often of the wrong gender, on the clip."""
    from app.services import assets, sarvam_tts
    from app.services.faceless import catalog as fl_catalog

    provider = (char.voice_provider or "elevenlabs").lower()
    if provider == "sarvam":
        if char.voice_id not in sarvam_tts.VOICE_IDS:
            raise _no_voice(char)
        if not assets.sarvam_key(db):
            raise InvalidRequest(
                f"{char.name}'s Sarvam voice is not available right now. Pick an ElevenLabs voice for "
                f"{char.name}.", code="voice_unavailable", extra={"character_id": char.id})
        return {"provider": "sarvam", "voice": char.voice_id, "key": pr.SARVAM_BULBUL_KEY, "label": "Sarvam"}
    if char.voice_id not in fl_catalog.VOICE_IDS:
        raise _no_voice(char)
    return {"provider": "elevenlabs", "voice": char.voice_id, "key": pr.ELEVEN_V4_KEY, "label": "ElevenLabs"}


# ---------------------------------------------------------------------------
# Planning: validation, provider arguments and price (nothing charged)
# ---------------------------------------------------------------------------

def _plan(db: Session, user_id: int, request: dict, *, strict: bool, photos_checked: bool = False) -> dict:
    """The validated plan of a request. ``strict`` (creating a job) also
    requires the fields a quote can do without (the new look's change).
    ``photos_checked`` refuses a sheet from photos the safety check has not
    seen (create_job runs the check before it plans the charge)."""
    if not isinstance(request, dict):
        raise InvalidRequest("Choose what to make: a sheet, a look, an image or a video.")
    kind = str(request.get("kind") or "").strip().lower()
    if kind == "sheet":
        return _plan_sheet(db, user_id, request, photos_checked=photos_checked)
    if kind == "look":
        return _plan_look(db, user_id, request, strict=strict)
    if kind in ("image", "video"):
        return _plan_scene(db, user_id, request, kind)
    if kind == "music":
        from .music import plan_music

        return plan_music(db, user_id, request)
    raise InvalidRequest("Choose what to make: a sheet, a look, an image or a video.", code="unknown_kind")


def _plan_sheet(db: Session, user_id: int, request: dict, *, photos_checked: bool = False) -> dict:
    from app.clients.fal_client import (
        build_edit_arguments,
        build_generation_arguments,
        edit_max_images,
    )

    char = _owned_character(db, user_id, request.get("character_id"))
    consent.require_can_generate([char])
    safety.require_allowed([char])
    source = str(request.get("source") or "description").strip().lower()
    if source not in ("description", "photos"):
        raise InvalidRequest("Make the sheet from a description or from photos.", code="unknown_source")
    _check_look_room(db, char)
    style = _char_style(char)
    seed = random.randint(1, SEED_MAX)
    element = catalog.element_of(char)
    sheet_word = "Identity" if element == "character" else catalog.element_label(element)
    if source == "photos":
        refs = _photo_refs(char, user_id)
        if not refs:
            raise InvalidRequest(f"Upload at least one photo of {char.name} first.", code="photos_required")
        unchecked = safety.unchecked_photos(char)
        if unchecked and photos_checked:
            raise Conflict(f"New photos of {char.name} arrived while this started. Try again.",
                           code="photos_changed")
        model = catalog.SHEET_EDIT_MODEL
        prompt = prompts.photo_sheet_prompt(char, len(refs), style)
        arguments = build_edit_arguments(model, prompt, refs, aspect_ratio=catalog.SHEET_ASPECT, resolution="2K",
                                         output_format="png", num_images=edit_max_images(model, 1), seed=seed)
        key = pr.edit_key(model, catalog.SHEET_RESOLUTION)
        label = f"{sheet_word} sheet from photos (GPT Image 2.5, 2K)"
        notes = [f"One 16:9 three-panel sheet from {len(refs)} photo(s) of {char.name}."]
        if unchecked:
            notes.append("The photos are checked for safety first by the language model.")
    else:
        parts = prompts.identity_parts(char)
        if not parts["identity"] and not parts["markers"]:
            raise InvalidRequest(f"Describe {char.name} first, or make the sheet from photos.",
                                 code="description_required")
        refs = []
        model = catalog.SHEET_T2I_MODEL
        prompt = prompts.sheet_prompt(char, style)
        arguments = build_generation_arguments(prompt, model, aspect_ratio=catalog.SHEET_ASPECT,
                                               resolution=catalog.SHEET_RESOLUTION, num_images=1, seed=seed)
        key = pr.image_key(model, catalog.SHEET_RESOLUTION)
        label = f"{sheet_word} sheet (GPT Image 2.5, 2K)"
        notes = [f"One 16:9 three-panel sheet of {char.name} from the description."]
    lines = [_line(label, key, "image", 1, pr.usd_for(key))]
    return {
        "kind": "sheet", "character": char, "chars": [char], "endpoint": model, "arguments": arguments,
        "final_prompt": prompt, "prompt": None, "model": model, "price_keys": [key],
        "inputs": {"source": source, "photos": len(refs), "style": style, "model": model, "seed": seed},
        "quote": _quote_of(lines, notes, [char]), "voice": None,
        "look": {"name": _look_name(request.get("name"), "Base"), "kind": "base", "change": None},
    }


def _plan_look(db: Session, user_id: int, request: dict, *, strict: bool) -> dict:
    from app.clients.fal_client import build_edit_arguments, edit_max_images

    char = _owned_character(db, user_id, request.get("character_id"))
    consent.require_can_generate([char])
    safety.require_allowed([char])
    # A location's or prop's "outfit" look is a variant: the same place or
    # object at another time, in other weather or in another state.
    element = catalog.element_of(char)
    variant = element != "character"
    change_word = "variant" if variant else "outfit"
    look_kind = str(request.get("look_kind") or "").strip().lower()
    if look_kind not in ("outfit", "style"):
        raise InvalidRequest(f"Choose {'a variant' if variant else 'an outfit'} or an art style for the new look.",
                             code="unknown_look_kind")
    raw_change = request.get("change")
    if look_kind == "outfit":
        change = _squash(raw_change)
        if len(change) > OUTFIT_MAX:
            raise InvalidRequest(f"Keep the {change_word} description to {OUTFIT_MAX} characters.",
                                 code="change_too_long")
        if not change and strict:
            raise InvalidRequest(f"Describe the {change_word}.", code="change_required")
    else:
        change = str(raw_change or "").strip().lower()
        if change and change not in catalog.STYLES:
            raise InvalidRequest("Pick an art style from the list.", code="unknown_style")
        if not change and strict:
            raise InvalidRequest("Pick an art style from the list.", code="change_required")
    _check_look_room(db, char)

    from_look_id = request.get("from_look_id")
    if from_look_id not in (None, ""):
        source = _ready_look(db, char, from_look_id)
    else:
        source = _base_look(db, char)
        if source is None:
            raise InvalidRequest(f"Make {char.name}'s sheet first.", code="sheet_required",
                                 extra={"character_id": char.id})
    source_style = _look_style(source, char)
    is_base = source.kind == "base"
    ref = media.provider_ref(source.image, user_id)
    if look_kind == "outfit":
        model = catalog.SHEET_EDIT_MODEL
        style = source_style
        presets = catalog.VARIANT_PRESETS[element] if variant else catalog.OUTFIT_PRESETS
        prompt = prompts.outfit_look_prompt(char, change or ("another variant" if variant else "a new outfit"),
                                            style, base=is_base)
        preset = next((p["label"] for p in presets if p["change"] == change), None)
        name = _look_name(request.get("name"), preset or ("Variant" if variant else "Outfit"))
        label = f"{'Variant' if variant else 'Outfit'} look (GPT Image 2.5 edit, 2K)"
    else:
        model = catalog.STYLE_LOOK_MODEL
        style = change or source_style
        prompt = prompts.style_look_prompt(char, style, base=is_base)
        name = _look_name(request.get("name"), catalog.style_label(style))
        label = "Art style look (Nano Banana 2.1 edit, 2K)"
    seed = random.randint(1, SEED_MAX)
    arguments = build_edit_arguments(model, prompt, [ref], aspect_ratio=catalog.SHEET_ASPECT, resolution="2K",
                                     output_format="png", num_images=edit_max_images(model, 1), seed=seed)
    key = pr.edit_key(model, catalog.SHEET_RESOLUTION)
    lines = [_line(label, key, "image", 1, pr.usd_for(key))]
    notes = [f"One 16:9 sheet of {char.name} rebuilt from the '{source.name}' sheet with the identity locked."]
    return {
        "kind": "look", "character": char, "chars": [char], "endpoint": model, "arguments": arguments,
        "final_prompt": prompt, "prompt": change or None, "model": model, "price_keys": [key],
        "inputs": {"look_kind": look_kind, "change": change, "name": name, "from_look_id": source.id,
                   "style": style, "model": model, "seed": seed},
        "quote": _quote_of(lines, notes, [char]), "voice": None,
        "look": {"name": name, "kind": look_kind, "change": change},
    }


def _parse_looks(raw) -> dict[int, int]:
    if raw in (None, "", {}):
        return {}
    if not isinstance(raw, dict):
        raise InvalidRequest("Pick looks from the list.", code="invalid_looks")
    out: dict[int, int] = {}
    for key, value in raw.items():
        if value in (None, ""):
            continue
        out[_int(key, "Pick looks from the list.")] = _int(value, "Pick looks from the list.")
    return out


def _parse_line(raw, chars: list, duration: int) -> dict | None:
    if raw in (None, "", {}):
        return None
    if not isinstance(raw, dict):
        raise InvalidRequest("The spoken line is not valid. Type it again.", code="invalid_line")
    text = _squash(raw.get("text"))
    if not text:
        return None
    if len(text) > catalog.LINE_MAX:
        raise InvalidRequest(f"A spoken line can be up to {catalog.LINE_MAX} characters.", code="line_too_long")
    if len(text) < LINE_MIN_CHARS:
        raise InvalidRequest("Type the line the character says.", code="line_required")
    if raw.get("character_id") in (None, ""):
        raise InvalidRequest("Choose who says the line.", code="speaker_required")
    cid = _int(raw.get("character_id"), "Tag the speaker of the line in the prompt.")
    speaker = next((c for c in chars if c.id == cid), None)
    if speaker is None:
        raise InvalidRequest("Tag the speaker of the line in the prompt.", code="speaker_not_tagged")
    if catalog.element_of(speaker) != "character":
        raise InvalidRequest(f"Only a character can say a line, and {speaker.name} is a "
                             f"{catalog.element_word(catalog.element_of(speaker))}.", code="speaker_not_character",
                             extra={"character_id": speaker.id})
    check_line_fits(text, duration)
    delivery = _squash(raw.get("delivery"))[:DELIVERY_MAX]
    return {"character": speaker, "text": text, "delivery": delivery or None}


def check_tag_limits(chars: list, kind: str) -> None:
    """InvalidRequest when a scene tags more characters, locations or props
    than one image ("image") or one video holds (catalog.tag_limits)."""
    limits = catalog.tag_limits(kind)
    counts = {e: 0 for e in catalog.ELEMENTS}
    for c in chars:
        counts[catalog.element_of(c)] += 1
    what = "An image" if kind == "image" else "A video"
    if counts["character"] > limits["character"]:
        raise InvalidRequest(f"{what} can show up to {limits['character']} tagged characters. This prompt tags "
                             f"{counts['character']}.", code="too_many_characters")
    if counts["location"] > limits["location"]:
        raise InvalidRequest(f"A scene takes place in one location. This prompt tags {counts['location']}: keep "
                             "the one it is set in.", code="too_many_locations")
    if counts["prop"] > limits["prop"]:
        raise InvalidRequest(f"{what} can show up to {limits['prop']} tagged props. This prompt tags "
                             f"{counts['prop']}.", code="too_many_props")


def _plan_scene(db: Session, user_id: int, request: dict, kind: str) -> dict:
    from app.clients.fal_client import (
        build_edit_arguments,
        build_story_arguments,
        edit_max_images,
        resolve_story_options,
    )

    raw_prompt = request.get("prompt")
    raw_prompt = raw_prompt if isinstance(raw_prompt, str) else ""
    text = raw_prompt.strip()
    if not text:
        raise InvalidRequest("Describe the scene and tag at least one character, location or prop with @, for "
                             "example @zara.", code="prompt_required")
    if len(text) > catalog.PROMPT_MAX:
        raise InvalidRequest(f"The prompt is {len(text):,} characters. Keep it to {catalog.PROMPT_MAX:,}.",
                             code="prompt_too_long")
    chars, scene = prompts.resolve_cast(db, user_id, text)
    if not chars:
        raise InvalidRequest("Tag at least one character, location or prop with @, for example @zara.",
                             code="tag_required")
    check_tag_limits(chars, kind)
    # Reference order: characters, then the location, then props.
    chars = catalog.order_tagged(chars)
    consent.require_can_generate(chars)
    safety.require_allowed(chars)

    aspect = str(request.get("aspect") or catalog.DEFAULT_ASPECT).strip()
    if aspect not in catalog.ASPECTS:
        raise InvalidRequest(f"Pick an aspect ratio: {', '.join(catalog.ASPECTS)}.", code="invalid_aspect")

    chosen_ids = _parse_looks(request.get("looks"))
    looks: list[CharacterLook] = []
    for char in chars:
        look_id = chosen_ids.get(char.id)
        look = _ready_look(db, char, look_id) if look_id else _default_look(db, char)
        if look is None:
            raise InvalidRequest(f"Make {char.name}'s sheet first.", code="sheet_required",
                                 extra={"character_id": char.id})
        looks.append(look)
    refs = [media.provider_ref(look.image, user_id) for look in looks]
    # The first character's look sets the style (characters come first).
    style = _look_style(looks[0], chars[0])
    names = [c.name for c in chars]
    elements = [catalog.element_of(c) for c in chars]
    seed = random.randint(1, SEED_MAX)
    inputs = {
        "scene": scene, "aspect": aspect, "characters": [c.id for c in chars],
        "looks": {str(c.id): lk.id for c, lk in zip(chars, looks)}, "style": style, "seed": seed,
    }
    notes = [f"Look sheets used: {', '.join(f'{c.name} ({lk.name})' for c, lk in zip(chars, looks))}."]

    if kind == "image":
        safety.check_scene_text(chars, text)
        quality = str(request.get("quality") or catalog.DEFAULT_IMAGE_QUALITY).strip().lower()
        if quality not in catalog.SCENE_IMAGE_MODELS:
            raise InvalidRequest("Pick Fast or Detailed.", code="invalid_quality")
        model = catalog.SCENE_IMAGE_MODELS[quality]
        prompt = prompts.scene_image_prompt(names, scene, style, elements)
        arguments = build_edit_arguments(model, prompt, refs, aspect_ratio=aspect, resolution="2K",
                                         output_format="png", num_images=edit_max_images(model, 1), seed=seed)
        key = pr.edit_key(model, catalog.SCENE_IMAGE_RESOLUTION)
        lines = [_line(f"Scene image ({'Fast' if quality == 'fast' else 'Detailed'}, 2K)", key, "image", 1,
                       pr.usd_for(key))]
        inputs.update({"quality": quality, "model": model})
        return {
            "kind": "image", "character": chars[0], "chars": chars, "endpoint": model, "arguments": arguments,
            "final_prompt": prompt, "prompt": raw_prompt, "model": model, "price_keys": [key], "inputs": inputs,
            "quote": _quote_of(lines, notes, chars), "voice": None, "look": None,
        }

    raw_duration = request.get("duration")
    if raw_duration in (None, ""):
        duration = catalog.DEFAULT_VIDEO_SECONDS
    else:
        if isinstance(raw_duration, float) and not raw_duration.is_integer():
            raise InvalidRequest(f"A video can be {catalog.VIDEO_MIN_SECONDS} to {catalog.VIDEO_MAX_SECONDS} "
                                 "whole seconds long.", code="invalid_duration")
        duration = _int(int(raw_duration) if isinstance(raw_duration, float) else raw_duration,
                        f"A video can be {catalog.VIDEO_MIN_SECONDS} to {catalog.VIDEO_MAX_SECONDS} whole "
                        "seconds long.", code="invalid_duration")
    if not catalog.VIDEO_MIN_SECONDS <= duration <= catalog.VIDEO_MAX_SECONDS:
        raise InvalidRequest(f"A video can be {catalog.VIDEO_MIN_SECONDS} to {catalog.VIDEO_MAX_SECONDS} seconds "
                             "long.", code="invalid_duration")
    try:
        video_model = catalog.video_model_of(request.get("video_model"))
    except ValueError:
        raise InvalidRequest("Pick a video model from the list.", code="invalid_video_model")
    model_spec = catalog.VIDEO_MODELS[video_model]
    if duration < model_spec["min_seconds"]:
        raise InvalidRequest(f"{model_spec['label']} makes clips of {model_spec['min_seconds']} to {catalog.VIDEO_MAX_SECONDS} "
                             "seconds.", code="invalid_duration")
    resolution = str(request.get("resolution") or catalog.DEFAULT_VIDEO_RESOLUTION).strip().lower()
    if resolution not in model_spec["resolutions"]:
        raise InvalidRequest(f"Pick a resolution for {model_spec['label']}: {', '.join(model_spec['resolutions'])}.",
                             code="invalid_resolution")
    line = _parse_line(request.get("line"), chars, duration)
    safety.check_scene_text(chars, text, line["text"] if line else None)

    price = video_price(db, resolution, duration, len(refs), video_model)
    line_spec = {"name": line["character"].name, "text": line["text"], "delivery": line["delivery"]} \
        if line else None
    prompt = prompts.scene_video_prompt(names, scene, style, line_spec, elements)
    if video_model == catalog.VIDEO_FAMILY:
        opts = resolve_story_options(video_model, "reference-to-video", str(duration), resolution, aspect)
        arguments = build_story_arguments(opts, prompt, image_urls=refs, seed=seed)
        # fal schema of minimax/h3-max/reference-to-video (checked 2026-12-01):
        # duration is a number, the safety checker defaults to on and is pinned
        # here, and target_audio_url (added at creation, once the line is made)
        # is accepted in reference mode as long as no reference audio is sent.
        # build_story_arguments refuses a target audio in reference mode, so it is
        # set on the arguments directly.
        arguments["duration"] = float(duration)
        arguments["enable_safety_checker"] = True
    else:
        # Seedance 2.5 names its references @Image1, @Image2 in the prompt
        # (fal schema, checked 2026-12-02); the line's audio is added at
        # creation as @Audio1 (_charge_and_insert).
        prompt = prompts.seedance_refs(prompt)
        opts = resolve_story_options(video_model, "reference-to-video", str(duration), resolution, aspect)
        arguments = build_story_arguments(opts, prompt, image_urls=refs, end_user_id=str(user_id))
    endpoint = model_spec["endpoint"]
    video_key = pr.video_key(video_model, resolution)
    short_label = "H3 Max" if video_model == catalog.VIDEO_FAMILY else model_spec["label"]
    lines = [_line(f"{short_label} video {resolution}", video_key, "second", duration, price["per_second"],
                   price["seconds_usd"])]
    keys = [video_key]
    if price["token_usd"] > 0:
        lines.append(_line("Reference tokens over 4,096 (worst case)", catalog.VIDEO_TOKEN_KEY, "1k tokens",
                           price["token_blocks"], price["per_1k_tokens"], price["token_usd"]))
        keys.append(catalog.VIDEO_TOKEN_KEY)
        notes.append("Reference tokens are estimated at the worst case; the tokens fal reports are what is "
                     "recorded when the video is ready.")
    voice = None
    if line:
        speaker = line["character"]
        spec = _voice_of(db, speaker)
        chars_count = len(line["text"])
        per_1k = pr.usd_for(spec["key"])
        voice_usd = pr.tts_usd(chars_count, spec["key"])
        lines.append(_line(f"Spoken line ({spec['label']} voice)", spec["key"], "1k characters",
                           round(chars_count / 1000, 3), per_1k, voice_usd))
        keys.append(spec["key"])
        if video_model == catalog.VIDEO_FAMILY:
            notes.append(f"{speaker.name}'s line is voiced first and saved to My Assets "
                         f"(about {usd_text(voice_usd)}), then the video is made with that audio, lip synced.")
        else:
            notes.append(f"{speaker.name}'s line is voiced first and saved to My Assets "
                         f"(about {usd_text(voice_usd)}), then {model_spec['label']} makes the video with that "
                         "audio as the voice to speak it in.")
        voice = {**spec, "character": speaker, "text": line["text"], "delivery": line["delivery"],
                 "usd": voice_usd}
        inputs["line"] = {"character_id": speaker.id, "text": line["text"], "delivery": line["delivery"]}
    inputs.update({
        "duration": duration, "resolution": resolution, "model": endpoint, "video_model": video_model,
        "tokens": {"images": len(refs), "reserved_tokens": price["reserved_tokens"],
                   "reserved_usd": price["token_usd"], "per_1k": price["per_1k_tokens"]},
        "seconds_usd": price["seconds_usd"],
    })
    quote = _quote_of(lines, notes, chars)
    return {
        "kind": "video", "character": chars[0], "chars": chars, "endpoint": endpoint,
        "arguments": arguments, "final_prompt": prompt, "prompt": raw_prompt, "model": endpoint,
        "price_keys": keys, "inputs": inputs, "quote": quote, "voice": voice, "look": None,
    }


# ---------------------------------------------------------------------------
# Public: quote, create
# ---------------------------------------------------------------------------

def quote(db: Session, user_id: int, request: dict) -> dict:
    """{estimated_usd, breakdown, assumptions, characters} of a request.
    Validates it (InvalidRequest, Blocked, NotFound with sentences for
    people); spends nothing."""
    plan = _plan(db, user_id, request, strict=False)
    return dict(plan["quote"])


def record_landed(db: Session, job, usd: float, *, model: str | None = None, units: float | None = None,
                  unit: str | None = None, extra_usd: float = 0.0, detail: dict | None = None) -> None:
    """Record what a finished job is estimated to have cost: one usage_log row
    of ``usd`` (the provider work of this job), and ``usd + extra_usd`` on the
    job and its story (``extra_usd``: the spoken line, already recorded by
    assets.generate_voice). No commit: it lands with the job's own status
    change. Success only: a failed job is not billed."""
    usd = _usd(usd)
    record_usage(
        db, feature=USAGE_FEATURE, usd=usd, model=model or job.endpoint, units=units, unit=unit,
        job_type=f"character_{job.kind}", job_id=job.id,
        detail={"character_id": job.character_id, "story_id": job.story_id, "shot_id": job.shot_id,
                **(detail or {})},
    )
    landed = _usd(usd + float(extra_usd or 0))
    job.usd_spent = landed
    if job.story_id and landed > 0:
        story = db.query(CharacterStory).filter(
            CharacterStory.id == job.story_id, CharacterStory.user_id == job.user_id).first()
        if story is not None:
            story.usd_spent = _usd(float(story.usd_spent or 0) + landed)


def _job_usd(job) -> float:
    """The estimate of the job's own provider work: the quote without the
    spoken line's voice (which generate_voice recorded)."""
    return _usd(max(0.0, float(job.estimated_usd or 0) - _line_usd(job)))


def _line_usd(job) -> float:
    """The spoken line's voice of a job (recorded by generate_voice)."""
    line = (job.inputs or {}).get("line") if isinstance(job.inputs, dict) else None
    try:
        return _usd((line or {}).get("usd") or 0)
    except (TypeError, ValueError):
        return 0.0


def _clean_key(key: str | None) -> str:
    """The stored idempotency key (80 characters at most). A longer key (a
    story key plus a shot id) is folded into a hash of itself, so the same
    request still maps to the same key."""
    key = str(key or "").strip()
    if not key:
        return f"auto-{uuid.uuid4().hex}"
    if len(key) > 80:
        import hashlib

        return "h-" + hashlib.sha256(key.encode("utf-8")).hexdigest()
    return key


def _existing(db: Session, user_id: int, key: str) -> CharacterJob | None:
    return db.query(CharacterJob).filter(
        CharacterJob.user_id == user_id, CharacterJob.idempotency_key == key).first()


def _same_or_conflict(job: CharacterJob, request: dict) -> CharacterJob:
    kind = str((request or {}).get("kind") or "").strip().lower()
    if kind and kind != job.kind:
        raise Conflict("This request was already sent for something else. Refresh the page and try again.",
                       code="key_reused")
    return job


def _check_expected(quote_: dict, expected_usd) -> None:
    if expected_usd is None:
        return
    try:
        expected = _usd(expected_usd)
    except (TypeError, ValueError):
        raise InvalidRequest("The estimate could not be read. Refresh the page and try again.")
    current = _usd(quote_["estimated_usd"])
    if abs(expected - current) > 10 ** -USD_DECIMALS / 2:
        raise Conflict(f"The estimate changed from {usd_text(expected)} to {usd_text(current)}. Check the new "
                       "estimate.", code="price_changed", extra={"quote": quote_})


def _active_count(db: Session, user_id: int, exclude_id: int | None = None) -> int:
    query = db.query(CharacterJob).filter(CharacterJob.user_id == user_id, CharacterJob.status.in_(UNFINISHED))
    if exclude_id is not None:
        query = query.filter(CharacterJob.id != exclude_id)
    return query.count()


def _too_many(count: int) -> Conflict:
    return Conflict(f"You have {count} generations running, the most at once. Wait for one to finish.",
                    code="too_many_jobs", extra={"active": count, "max": catalog.MAX_ACTIVE_JOBS})


# In-process guard so a double click that sends the same idempotency key
# twice cannot make the spoken line twice (the unique key protects the job
# row in every case).
_create_locks: dict[tuple[int, str], asyncio.Lock] = {}


async def _make_line(db: Session, user_id: int, plan: dict) -> dict:
    """Voice the spoken line (recorded and saved to My Assets by
    generate_voice) and pin it to the video when its length allows."""
    from app.services import assets

    voice = plan["voice"]
    speaker = voice["character"]
    duration = int(plan["inputs"]["duration"])
    try:
        asset, voice_usd = await assets.generate_voice(
            db, user_id, text=voice["text"], voice=voice["voice"], stability=None,
            name=f"{speaker.name}, spoken line", provider=voice["provider"], pace=None,
        )
    except assets.AssetError as exc:
        raise InvalidRequest(str(exc), code="line_invalid")
    except assets.VoiceGenerationError:
        logger.exception(f"Spoken line for user {user_id} failed")
        raise UpstreamError("The spoken line could not be made. Please try again.", code="line_failed")
    seconds = float(asset.duration_seconds or 0)
    url = assets.url_of(asset)
    pinned = LINE_PIN_MIN_SECONDS <= seconds <= duration + LINE_PIN_SLACK_SECONDS
    note = None
    if seconds < LINE_PIN_MIN_SECONDS:
        note = (f"The spoken line is {seconds:.1f} s, shorter than the 2 s the video model can lip sync, so "
                "the model voices it from the prompt instead. The voice is in My Assets.")
    elif not pinned:
        note = (f"The spoken line is {seconds:.1f} s, longer than the {duration} s clip, so the model voices "
                "it from the prompt instead. The voice is in My Assets.")
    return {
        "character_id": speaker.id, "text": voice["text"], "delivery": voice.get("delivery"),
        "asset_id": asset.id, "url": url, "duration": round(seconds, 3), "usd": _usd(voice_usd),
        "provider": voice["provider"], "voice": voice["voice"], "pinned": pinned, "note": note,
    }


async def create_job(db: Session, user, request: dict, *, idempotency_key: str,
                     expected_usd: float | None = None, story_id: int | None = None,
                     shot_id: str | None = None) -> CharacterJob:
    """Validate, insert and submit one job (see the module docstring)."""
    from fastapi.concurrency import run_in_threadpool

    user_id = int(user.id)
    key = _clean_key(idempotency_key)
    existing = _existing(db, user_id, key)
    if existing is not None:
        return _same_or_conflict(existing, request)

    plan = _plan(db, user_id, request, strict=True)
    if story_id is not None:
        owned = db.query(CharacterStory.id).filter(
            CharacterStory.id == int(story_id), CharacterStory.user_id == user_id).first()
        if owned is None:
            raise NotFound("Story not found.")
    _check_expected(plan["quote"], expected_usd)
    fl_activity.check_rate(db, user_id, RATE_KIND, catalog.JOBS_PER_HOUR, label="generations")
    active = _active_count(db, user_id)
    if active >= catalog.MAX_ACTIVE_JOBS:
        raise _too_many(active)
    # Photos nobody has checked yet (a new sheet from photos, or a character
    # from before the check) are looked at by the vision model first; what it
    # flags (a possible real minor) is enforced by the plan made after it.
    checked = False
    for char in list(plan["chars"]):
        if safety.unchecked_photos(char):
            await safety.check_photos(db, char.id, user_id)
            checked = True
    if checked:
        plan = _plan(db, user_id, request, strict=True, photos_checked=True)
        _check_expected(plan["quote"], expected_usd)

    lock_key = (user_id, key)
    lock = _create_locks.setdefault(lock_key, asyncio.Lock())
    try:
        async with lock:
            existing = _existing(db, user_id, key)  # a twin request may have finished meanwhile
            if existing is not None:
                return _same_or_conflict(existing, request)
            job = await _insert(db, user_id, plan, key=key, story_id=story_id, shot_id=shot_id)
    finally:
        if not lock.locked():
            _create_locks.pop(lock_key, None)
    if job.status == "queued":
        await run_in_threadpool(_submit_quietly, db, job.id)
        try:
            db.refresh(job)
        except Exception:
            db.rollback()
    return job


async def _insert(db: Session, user_id: int, plan: dict, *, key: str,
                  story_id: int | None, shot_id: str | None) -> CharacterJob:
    kind = plan["kind"]
    inputs = dict(plan["inputs"])
    arguments = dict(plan["arguments"])
    final_prompt = plan["final_prompt"]
    if plan.get("voice"):
        # The line is delivered (and recorded) on its own: if the video job
        # cannot be created after this, the voice stays in My Assets.
        line = await _make_line(db, user_id, plan)
        inputs["line"] = line
        if line["pinned"]:
            if inputs.get("video_model") in (None, catalog.VIDEO_FAMILY):
                arguments["target_audio_url"] = line["url"]
            else:
                # Seedance 2.5: the line's audio is a reference the model
                # speaks the line in (fal takes 1.8 to 30.2 s, inside the pin
                # limits).
                arguments["audio_urls"] = [line["url"]]
                arguments["prompt"] = prompts.with_reference_voice(
                    arguments.get("prompt") or "", plan["voice"]["character"].name)
                final_prompt = arguments["prompt"]
    char = plan["character"]
    job = CharacterJob(
        user_id=user_id,
        kind=kind,
        status="queued",
        character_id=char.id if char is not None else None,
        story_id=int(story_id) if story_id is not None else None,
        shot_id=str(shot_id)[:20] if shot_id else None,
        prompt=plan["prompt"],
        final_prompt=final_prompt,
        inputs=inputs,
        endpoint=plan["endpoint"],
        arguments=arguments,
        quote=plan["quote"],
        estimated_usd=_usd(plan["quote"]["estimated_usd"]),
        usd_spent=0.0,
        attempts=0,
        idempotency_key=key,
    )
    try:
        db.add(job)
        db.flush()
        # The flush took SQLite's one write lock: two requests cannot both
        # pass the limit.
        active = _active_count(db, user_id, exclude_id=job.id)
        if active >= catalog.MAX_ACTIVE_JOBS:
            raise _too_many(active)
        if plan.get("look"):
            spec = plan["look"]
            look = CharacterLook(
                user_id=user_id, character_id=char.id, name=spec["name"], kind=spec["kind"],
                change=spec["change"], status="pending", job_id=job.id,
            )
            db.add(look)
            db.flush()
            job.look_id = look.id
        fl_activity.log_activity(db, user_id, RATE_KIND, character_id=job.character_id, job_id=job.id,
                                 job_kind=kind, estimated_usd=float(job.estimated_usd or 0))
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = _existing(db, user_id, key)
        if existing is not None:
            return existing
        raise
    except Exception:
        db.rollback()
        raise
    db.refresh(job)
    logger.info(f"Character {kind} job {job.id} queued for user {user_id}: estimated "
                f"${float(job.estimated_usd or 0):g}")
    return job


# ---------------------------------------------------------------------------
# Failure
# ---------------------------------------------------------------------------

def _fail_locked(db: Session, job: CharacterJob, message: str) -> None:
    """Fail a locked job: the sentence for people, the pending look marked
    failed. Nothing is recorded in usage_log. No commit."""
    job.status = "failed"
    job.error = message[:1000]
    job.completed_at = _now()
    job.checked_at = _now()
    _fail_look(db, job)
    logger.info(f"Character job {job.id} failed ({message})")


def _fail_look(db: Session, job: CharacterJob) -> None:
    if not job.look_id:
        return
    look = db.query(CharacterLook).filter(
        CharacterLook.id == job.look_id, CharacterLook.user_id == job.user_id).first()
    if look is not None and look.status == "pending":
        look.status = "failed"


def _fail(db: Session, job_id: int, message: str, *, states=UNFINISHED) -> bool:
    """Lock the job and fail it if it is still in ``states``. Commits."""
    locked = apply_row_lock(
        db.query(CharacterJob).filter(CharacterJob.id == job_id).populate_existing()
    ).first()
    if locked is None or locked.status not in states:
        db.rollback()
        return False
    _fail_locked(db, locked, message)
    db.commit()
    return True


def _cancel_locked(db: Session, job: CharacterJob, message: str) -> None:
    """End a job whose result is not kept for a reason the user caused
    (consent withdrawn, look or character deleted). The provider was paid,
    so what it is estimated to have cost is recorded. No commit."""
    if job.status == "finishing" and not float(job.usd_spent or 0):
        record_landed(db, job, _job_usd(job), detail={"cancelled": True})
    job.status = "cancelled"
    job.error = message[:1000]
    job.completed_at = _now()
    job.checked_at = _now()
    _fail_look(db, job)


# ---------------------------------------------------------------------------
# Advancing (web workers and the scheduler)
# ---------------------------------------------------------------------------

def _job_character_ids(job: CharacterJob) -> list[int]:
    ids: list[int] = []
    for raw in list((job.quote or {}).get("characters") or []) + [job.character_id]:
        try:
            cid = int(raw)
        except (TypeError, ValueError):
            continue
        if cid not in ids:
            ids.append(cid)
    return ids


def _block_reason(db: Session, job: CharacterJob) -> str | None:
    """Why nothing may be sent to the provider any more (a character deleted,
    archived, or its consent withdrawn since the charge), or None."""
    ids = _job_character_ids(job)
    if not ids:
        return None
    rows = {c.id: c for c in db.query(FacelessCharacter).filter(
        FacelessCharacter.id.in_(ids), FacelessCharacter.user_id == job.user_id).all()}
    reasons = []
    for cid in ids:
        char = rows.get(cid)
        if char is None:
            reasons.append("A character in this request was deleted.")
            continue
        reason = consent.generation_block_reason(char) or safety.block_reason(char)
        if reason:
            reasons.append(reason)
    if not reasons:
        return None
    return " ".join(reasons) + " Nothing was sent to the AI service."


def _consent_withdrawn(db: Session, job: CharacterJob) -> str | None:
    """A real person in the job whose consent the user withdrew after the job
    was charged. Only a revocation counts: a consent statement that became
    outdated (a new CONSENT_TEXT_VERSION) was valid when the job passed its
    checks, so that result is kept; the next generation asks for the new
    statement."""
    ids = _job_character_ids(job)
    if not ids:
        return None
    since = job.created_at
    for char in db.query(FacelessCharacter).filter(
            FacelessCharacter.id.in_(ids), FacelessCharacter.user_id == job.user_id).all():
        revoked = char.consent_revoked_at
        if char.kind != "real_person" or revoked is None:
            continue
        if since is None or revoked >= since:
            return f"Consent for {char.name} was withdrawn while this was being made, so the result was not kept."
    return None


# Job ids being submitted right now. One process runs the app, so this keeps
# the request that created a job and the scheduler from both submitting it.
_submitting: set[int] = set()
_submitting_lock = threading.Lock()


def _submit(db: Session, job_id: int) -> None:
    """Send a queued job to fal (once: see _submitting). No write is held
    while fal is called. Commits."""
    with _submitting_lock:
        if job_id in _submitting:
            return
        _submitting.add(job_id)
    try:
        _submit_one(db, job_id)
    finally:
        with _submitting_lock:
            _submitting.discard(job_id)


def _submit_one(db: Session, job_id: int) -> None:
    locked = lock_skip(
        db.query(CharacterJob).filter(CharacterJob.id == job_id, CharacterJob.status == "queued")
    ).populate_existing().first()
    if locked is None or locked.kind == "stitch":
        db.rollback()
        return
    what = WHAT.get(locked.kind, "request")
    reason = _block_reason(db, locked)
    if reason:
        _fail(db, job_id, reason, states=("queued",))
        return
    endpoint, arguments, user_id = locked.endpoint, locked.arguments or {}, locked.user_id
    db.rollback()  # no read transaction is kept across the provider call
    try:
        if media.has_private_refs(arguments):
            # Private character media goes to fal storage now; the stored
            # arguments keep the placeholder.
            arguments = media.resolve_provider_refs(arguments, user_id, db)
        request_id = media.fal_submit(db, endpoint, arguments)
    except Exception:
        logger.exception(f"Character job {job_id}: submit failed")
        db.rollback()
        locked = apply_row_lock(
            db.query(CharacterJob).filter(CharacterJob.id == job_id, CharacterJob.status == "queued")
            .populate_existing()
        ).first()
        if locked is None:
            db.rollback()
            return
        locked.attempts = int(locked.attempts or 0) + 1
        locked.checked_at = _now()
        if locked.attempts >= MAX_SUBMIT_ATTEMPTS:
            _fail_locked(db, locked, f"The {what} could not be started.")
        db.commit()
        return
    locked = apply_row_lock(
        db.query(CharacterJob).filter(CharacterJob.id == job_id).populate_existing()
    ).first()
    if locked is None or locked.status != "queued":
        db.rollback()
        logger.warning(f"Character job {job_id}: submitted as {request_id} but no longer queued")
        return
    now = _now()
    locked.request_id = str(request_id)[:160]
    locked.status = "submitted"
    locked.submitted_at = now
    locked.checked_at = now
    db.commit()
    logger.info(f"Character job {job_id} submitted to {locked.endpoint}: {request_id}")


def _submit_quietly(db: Session, job_id: int) -> None:
    try:
        _submit(db, job_id)
    except Exception:
        db.rollback()
        logger.exception(f"Character job {job_id}: submit step failed; the scheduler retries it")


def _touch(db: Session, job_id: int) -> None:
    db.query(CharacterJob).filter(CharacterJob.id == job_id).update(
        {CharacterJob.checked_at: _now()}, synchronize_session=False)
    db.commit()


def _claim(db: Session, job_id: int) -> bool:
    """submitted -> finishing in one UPDATE: only the caller that gets True stores."""
    now = _now()
    return update_job_if(db, CharacterJob, job_id, ("submitted",),
                         {"status": "finishing", "completed_at": now, "checked_at": now})


def _release_stale_claims(db: Session, job_id: int | None = None) -> int:
    """finishing claims older than CLAIM_STALE (a worker that died while
    storing) go back to submitted. completed_at holds the claim time. Stitch
    jobs render while finishing and belong to stitch.tick, never to this."""
    cutoff = _now() - CLAIM_STALE
    query = db.query(CharacterJob).filter(
        CharacterJob.status == "finishing",
        CharacterJob.kind != "stitch",
        or_(CharacterJob.completed_at.is_(None), CharacterJob.completed_at < cutoff),
    )
    if job_id is not None:
        query = query.filter(CharacterJob.id == job_id)
    changed = query.update({CharacterJob.status: "submitted", CharacterJob.completed_at: None},
                           synchronize_session=False)
    db.commit()
    if changed:
        logger.warning(f"Released {changed} stale character job claim(s)")
    return changed


def advance(db: Session, job, *, force: bool = False) -> CharacterJob:
    """Move one job forward (submit, poll, store). No-op for finished jobs and
    for stitch jobs (stitch.tick owns them); at most one check every 3 s per
    job unless ``force``. Never raises for provider or storage trouble."""
    if job is None or job.status in FINISHED or job.kind == "stitch":
        return job
    if not force and job.checked_at is not None and \
            (_now() - job.checked_at).total_seconds() < CHECK_EVERY_SECONDS:
        return job
    job_id = job.id
    try:
        _advance(db, job_id)
    except Exception:
        db.rollback()
        logger.exception(f"Character job {job_id}: advancing failed")
    try:
        db.refresh(job)
    except Exception:
        db.rollback()
    return job


def _advance(db: Session, job_id: int) -> None:
    job = db.query(CharacterJob).filter(CharacterJob.id == job_id).populate_existing().first()
    if job is None or job.status in FINISHED or job.kind == "stitch":
        db.rollback()
        return
    if job.status == "queued":
        _submit(db, job_id)
        return
    if job.status == "finishing":
        _release_stale_claims(db, job_id)
        return
    # submitted
    what = WHAT.get(job.kind, "request")
    _touch(db, job_id)
    timeout = VIDEO_TIMEOUT if job.kind == "video" else IMAGE_TIMEOUT
    started = job.submitted_at or job.created_at or _now()
    if _now() - started > timeout:
        _fail(db, job_id, f"The AI service took too long on this {what}.", states=("submitted",))
        return
    try:
        state = media.fal_status(db, job.endpoint, job.request_id)
    except Exception as exc:
        db.rollback()
        logger.warning(f"Character job {job_id}: status check failed: {type(exc).__name__}: {exc}")
        return
    db.rollback()  # end the read transaction before the claim
    if state != "completed":
        return
    if not _claim(db, job_id):
        return
    _finish(db, job_id)


# ---------------------------------------------------------------------------
# Storing results (the caller holds the finishing claim)
# ---------------------------------------------------------------------------

class _Refused(Exception):
    """The provider delivered nothing usable for a reason that will not
    change on a retry (safety filter): fail."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class _Lost(Exception):
    """The claim was released (stale) and another caller may store."""


def _finish(db: Session, job_id: int) -> None:
    job = db.query(CharacterJob).filter(CharacterJob.id == job_id).populate_existing().first()
    if job is None or job.status != "finishing":
        db.rollback()
        return
    what = WHAT.get(job.kind, "request")
    user_id, kind = job.user_id, job.kind
    try:
        result = media.fal_result(db, job.endpoint, job.request_id)
    except Exception as exc:
        from app.clients.fal_client import is_content_policy_error

        if is_content_policy_error(exc):
            logger.warning(f"Character job {job_id}: refused by the provider's content filter")
            _fail(db, job_id, f"The AI service's safety filter refused this {what}.", states=("finishing",))
            return
        logger.exception(f"Character job {job_id}: fetching the result failed")
        _retry_or_fail(db, job_id, f"The {what} could not be made.")
        return
    db.rollback()
    trash: list[dict] = []
    try:
        STORERS[kind](db, job, result if isinstance(result, dict) else {}, trash)
    except _Refused as exc:
        db.rollback()
        _delete_files(trash, user_id)
        _fail(db, job_id, exc.message, states=("finishing",))
    except _Lost:
        db.rollback()
        _delete_files(trash, user_id)
        logger.warning(f"Character job {job_id}: claim lost while storing; the result was not kept twice")
    except Exception:
        db.rollback()
        _delete_files(trash, user_id)
        logger.exception(f"Character job {job_id}: storing the result failed")
        _retry_or_fail(db, job_id, f"The {what} could not be saved.")


def _retry_or_fail(db: Session, job_id: int, message: str) -> None:
    """Give the claimed job back to the poller, or fail it after
    MAX_RESULT_ATTEMPTS. Commits."""
    db.rollback()
    locked = apply_row_lock(
        db.query(CharacterJob).filter(CharacterJob.id == job_id, CharacterJob.status == "finishing")
        .populate_existing()
    ).first()
    if locked is None:
        db.rollback()
        return
    inputs = dict(locked.inputs or {})
    errors = int(inputs.get("_result_errors") or 0) + 1
    inputs["_result_errors"] = errors
    _set_json(locked, "inputs", inputs)
    if errors >= MAX_RESULT_ATTEMPTS:
        _fail_locked(db, locked, message)
    else:
        locked.status = "submitted"
        locked.completed_at = None
    db.commit()


def _lock_finishing(db: Session, job_id: int) -> CharacterJob:
    locked = apply_row_lock(
        db.query(CharacterJob).filter(CharacterJob.id == job_id, CharacterJob.status == "finishing")
        .populate_existing()
    ).first()
    if locked is None:
        raise _Lost()
    return locked


def _done(job: CharacterJob, result: dict) -> None:
    now = _now()
    _set_json(job, "result", result)
    job.status = "done"
    job.error = None
    job.completed_at = now
    job.checked_at = now


def _delete_files(trash: list[dict], user_id: int) -> None:
    for entry in trash:
        try:
            _run(media.delete_stored(entry, user_id))
        except Exception as exc:
            logger.warning(f"Could not delete {entry.get('file')}: {exc}")


def _first_image(result: dict, what: str) -> dict:
    from app.clients.fal_client import drop_safety_flagged

    kept, blocked = drop_safety_flagged(result or {})
    images = kept.get("images") or []
    if not images:
        if blocked:
            raise _Refused(f"The safety filter blocked this {what}.")
        raise ValueError("The provider returned no image")
    first = images[0] if isinstance(images[0], dict) else {"url": images[0]}
    if not first.get("url"):
        raise ValueError("The provider returned no image URL")
    return first


def _download(file: dict, max_bytes: int, kind: str) -> bytes:
    content = _run(media.download(file["url"], max_bytes))
    media.check_result_kind(content, kind)
    return content


async def _upload(content: bytes, *, user_id: int, storage: str, filename: str, content_type: str) -> dict:
    from app.services.storage_service import storage_service

    await storage_service.upload_file(file_data=content, filename=filename, storage_type=storage,
                                      content_type=content_type, user_id=user_id)
    return {"file": filename, "storage": storage}


async def _store_look_bytes(char: FacelessCharacter, content: bytes, ext: str) -> dict:
    """A look sheet: private for a real person (like store_character_bytes),
    otherwise the user's images folder, with the gallery's other pictures
    (store_character_bytes writes to uploads/, the folder of generation
    inputs)."""
    content_type = media.content_type_for(ext)
    if char.kind == "real_person":
        return await media.store_private(content, user_id=char.user_id, prefix="ch_look", ext=ext,
                                         content_type=content_type)
    return await media.store_bytes(content, user_id=char.user_id, storage="images", prefix="ch_look", ext=ext,
                                   content_type=content_type)


def _store_look(db: Session, job: CharacterJob, result: dict, trash: list[dict]) -> None:
    what = WHAT[job.kind]
    file = _first_image(result, what)
    char = db.query(FacelessCharacter).filter(
        FacelessCharacter.id == job.character_id, FacelessCharacter.user_id == job.user_id).first()
    if char is None:
        locked = _lock_finishing(db, job.id)
        _cancel_locked(db, locked, f"The character was deleted before this {what} was ready.")
        db.commit()
        return
    content = _download(file, media.RESULT_IMAGE_MAX_BYTES, "image")
    ext = media.ext_from_result(file, ".png")
    stored = _run(_store_look_bytes(char, content, ext))
    trash.append(stored)
    width, height = _image_size(content)

    locked = _lock_finishing(db, job.id)
    look = apply_row_lock(
        db.query(CharacterLook).filter(CharacterLook.id == locked.look_id, CharacterLook.user_id == locked.user_id)
        .populate_existing()
    ).first()
    withdrawn = _consent_withdrawn(db, locked)
    if look is None or withdrawn:
        _cancel_locked(db, locked, withdrawn or f"The look was deleted before this {what} was ready.")
        db.commit()
        _delete_files(trash, job.user_id)
        trash.clear()
        return
    record_landed(db, locked, _job_usd(locked), units=1, unit="image")
    entry = media.media_entry(stored, kind="image", role="sheet", width=width, height=height)
    entry["style"] = (locked.inputs or {}).get("style")
    entry["job_id"] = locked.id
    _set_json(look, "image", entry)
    look.status = "ready"
    look.updated_at = _now()
    owner = apply_row_lock(
        db.query(FacelessCharacter).filter(FacelessCharacter.id == char.id).populate_existing()
    ).first()
    if owner is not None and not owner.primary_look_id:
        owner.primary_look_id = look.id
    _done(locked, {"look_id": look.id, "width": width, "height": height})
    db.commit()
    trash.clear()
    logger.info(f"Character job {job.id}: look {look.id} of character {char.id} is ready")


def _store_image(db: Session, job: CharacterJob, result: dict, trash: list[dict]) -> None:
    file = _first_image(result, "image")
    content = _download(file, media.RESULT_IMAGE_MAX_BYTES, "image")
    ext = media.ext_from_result(file, ".png")
    filename = f"character_{uuid.uuid4().hex}{ext}"
    trash.append(_run(_upload(content, user_id=job.user_id, storage="images", filename=filename,
                              content_type=media.content_type_for(ext))))
    width, height = _image_size(content)

    locked = _lock_finishing(db, job.id)
    withdrawn = _consent_withdrawn(db, locked)
    if withdrawn:
        _cancel_locked(db, locked, withdrawn)
        db.commit()
        _delete_files(trash, job.user_id)
        trash.clear()
        return
    inputs = locked.inputs or {}
    image = Image(
        filename=filename,
        prompt=(inputs.get("scene") or locked.prompt or "Character scene")[:4000],
        magic_prompt=locked.final_prompt,
        art_style="character",
        width=width,
        height=height,
        model=str(inputs.get("model") or locked.endpoint)[:100],
        seed=_seed_of(result, inputs.get("seed")),
        rendering="Character",
        aspect_ratio=inputs.get("aspect"),
        user_id=locked.user_id,
    )
    db.add(image)
    db.flush()
    record_landed(db, locked, _job_usd(locked), units=1, unit="image", detail={"image_id": image.id})
    _done(locked, {"image_id": image.id, "url": image.get_url(), "width": width, "height": height})
    db.commit()
    trash.clear()
    logger.info(f"Character job {job.id}: image {image.id} stored")


def _store_video(db: Session, job: CharacterJob, result: dict, trash: list[dict]) -> None:
    file = result.get("video")
    if isinstance(file, list):
        file = file[0] if file else None
    if not isinstance(file, dict) or not file.get("url"):
        raise ValueError("The provider returned no video")
    content = _download(file, media.RESULT_VIDEO_MAX_BYTES, "video")
    with tempfile.TemporaryDirectory(prefix="character_video_") as workdir:
        path = os.path.join(workdir, "clip.mp4")
        with open(path, "wb") as fh:
            fh.write(content)
        info = media.probe_file(path)
        seconds = info.get("duration")
        thumb = media.video_thumbnail(path, min(1.0, float(seconds or 2) / 2))
    filename = f"character_{uuid.uuid4().hex}.mp4"
    trash.append(_run(_upload(content, user_id=job.user_id, storage="videos", filename=filename,
                              content_type="video/mp4")))
    thumb_name = None
    if thumb:
        thumb_name = f"thumb_{uuid.uuid4().hex}.jpg"
        trash.append(_run(_upload(thumb, user_id=job.user_id, storage="thumbnails", filename=thumb_name,
                                  content_type="image/jpeg")))

    locked = _lock_finishing(db, job.id)
    withdrawn = _consent_withdrawn(db, locked)
    if withdrawn:
        _cancel_locked(db, locked, withdrawn)
        db.commit()
        _delete_files(trash, job.user_id)
        trash.clear()
        return
    inputs = locked.inputs or {}
    video = Video(
        filename=filename,
        thumbnail_filename=thumb_name,
        video_type="character",
        prompt=inputs.get("scene") or locked.prompt,
        original_prompt=locked.prompt,
        duration_seconds=float(seconds) if seconds else float(inputs.get("duration") or 0) or None,
        width=info.get("width"),
        height=info.get("height"),
        model=locked.endpoint or catalog.VIDEO_ENDPOINT,
        seed=_seed_of(result, inputs.get("seed")),
        file_size_bytes=len(content),
        user_id=locked.user_id,
    )
    db.add(video)
    db.flush()
    # What landed: the seconds, plus the reference tokens fal reports.
    tokens = result.get("reference_tokens")
    plan_tokens = inputs.get("tokens") or {}
    token_cost = tokens_usd(plan_tokens.get("reserved_usd") or 0, plan_tokens.get("per_1k") or 0, tokens)
    seconds_usd = _usd(inputs.get("seconds_usd") or 0)
    if not seconds_usd:
        seconds_usd = _usd(_job_usd(locked) - float(plan_tokens.get("reserved_usd") or 0))
    record_landed(db, locked, seconds_usd + token_cost, units=inputs.get("duration"), unit="second",
                  extra_usd=_line_usd(locked),
                  detail={"video_id": video.id, "reference_tokens": tokens if isinstance(tokens, (int, float))
                          and not isinstance(tokens, bool) else None})
    _done(locked, {
        "video_id": video.id, "url": video.get_url(), "thumbnail_url": video.get_thumbnail_url(),
        "duration": video.duration_seconds, "width": video.width, "height": video.height,
        "reference_tokens": tokens if isinstance(tokens, (int, float)) and not isinstance(tokens, bool) else None,
    })
    db.commit()
    trash.clear()
    logger.info(f"Character job {job.id}: video {video.id} stored")


def _store_music(db: Session, job: CharacterJob, result: dict, trash: list[dict]) -> None:
    from .music import store_music

    store_music(db, job, result, trash)


STORERS = {
    "sheet": _store_look,
    "look": _store_look,
    "image": _store_image,
    "video": _store_video,
    "music": _store_music,
}


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------

def tick() -> None:
    """Advance up to TICK_LIMIT unfinished jobs, least recently checked first.
    Own session; never raises. Stitch jobs are stitch.tick's."""
    try:
        from app.database import SessionLocal

        db = SessionLocal()
    except Exception:
        logger.exception("Characters tick could not open a session")
        return
    try:
        _release_stale_claims(db)
        ids = [
            jid for (jid,) in db.query(CharacterJob.id)
            .filter(CharacterJob.status.in_(("queued", "submitted")), CharacterJob.kind != "stitch")
            .order_by(CharacterJob.checked_at.isnot(None), CharacterJob.checked_at, CharacterJob.created_at)
            .limit(TICK_LIMIT)
            .all()
        ]
        db.rollback()
        for job_id in ids:
            try:
                job = db.query(CharacterJob).filter(CharacterJob.id == job_id).first()
                if job is not None:
                    advance(db, job)
            except Exception:
                db.rollback()
                logger.exception(f"Characters tick: job {job_id} failed")
    except Exception:
        logger.exception("Characters tick failed")
        try:
            db.rollback()
        except Exception as exc:
            logger.warning(f"Characters tick: rollback failed: {exc}")
    finally:
        try:
            db.close()
        except Exception as exc:
            logger.warning(f"Characters tick: closing the session failed: {exc}")


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def list_jobs(db: Session, user_id: int, *, kinds: list | None = None, story_id: int | None = None,
              limit: int = 30, without_story: bool = False) -> list:
    """The user's jobs (CharacterJob rows), newest first. ``kinds`` is a list
    or a comma separated string; unknown kinds are ignored. ``without_story``
    leaves out the clips of stories (the Create feed)."""
    query = db.query(CharacterJob).filter(CharacterJob.user_id == user_id)
    if kinds:
        raw = kinds.split(",") if isinstance(kinds, str) else list(kinds)
        wanted = [str(k).strip().lower() for k in raw if str(k).strip().lower() in ALL_KINDS]
        if not wanted:
            return []
        query = query.filter(CharacterJob.kind.in_(wanted))
    if story_id is not None:
        query = query.filter(CharacterJob.story_id == int(story_id))
    elif without_story:
        query = query.filter(CharacterJob.story_id.is_(None))
    try:
        limit = max(1, min(int(limit or 30), 100))
    except (TypeError, ValueError):
        limit = 30
    return query.order_by(CharacterJob.created_at.desc(), CharacterJob.id.desc()).limit(limit).all()


def active_jobs_for_character(db: Session, character_id: int) -> list:
    """Unfinished jobs that use the character: its own sheets and looks, and
    scenes that tag it."""
    char = db.query(FacelessCharacter).filter(FacelessCharacter.id == int(character_id)).first()
    query = db.query(CharacterJob).filter(CharacterJob.status.in_(UNFINISHED))
    if char is not None:
        query = query.filter(CharacterJob.user_id == char.user_id)
    else:
        query = query.filter(CharacterJob.character_id == int(character_id))
    return [job for job in query.all() if int(character_id) in _job_character_ids(job)]


def _result_view(db: Session, job: CharacterJob) -> dict | None:
    stored = dict(job.result) if isinstance(job.result, dict) else None
    if not stored:
        return None
    # progress: a story being joined reports it while it renders (stitch.py).
    out = {k: stored.get(k) for k in ("image_id", "video_id", "look_id", "asset_id", "url", "thumbnail_url",
                                      "width", "height", "duration", "progress") if stored.get(k) is not None}
    if not out:
        return None
    try:
        if stored.get("look_id"):
            look = db.query(CharacterLook).filter(
                CharacterLook.id == stored["look_id"], CharacterLook.user_id == job.user_id).first()
            char = db.query(FacelessCharacter).filter(
                FacelessCharacter.id == look.character_id).first() if look is not None else None
            out["url"] = None
            if look is not None and char is not None and look.status == "ready":
                from app.services.characters import views

                out["url"] = views.look_url(look, char)
        elif stored.get("image_id"):
            image = db.query(Image).filter(Image.id == stored["image_id"], Image.user_id == job.user_id).first()
            out["url"] = image.get_url() if image is not None else None
        elif stored.get("video_id"):
            video = db.query(Video).filter(Video.id == stored["video_id"], Video.user_id == job.user_id).first()
            out["url"] = video.get_url() if video is not None else None
            out["thumbnail_url"] = video.get_thumbnail_url() if video is not None else None
        elif stored.get("asset_id"):
            from app.models.asset import UserAsset
            from app.services import assets

            asset = db.query(UserAsset).filter(UserAsset.id == stored["asset_id"],
                                               UserAsset.user_id == job.user_id).first()
            out["url"] = assets.url_of(asset) if asset is not None else None
    except Exception as exc:
        logger.warning(f"Character job {job.id}: result URL not rebuilt: {type(exc).__name__}: {exc}")
    return out


def job_view(db: Session, job) -> dict:
    """The Job JSON of docs/CHARACTERS.md."""
    inputs = job.inputs if isinstance(job.inputs, dict) else None
    if inputs is not None:
        inputs = {k: v for k, v in inputs.items() if not str(k).startswith("_")}
    return {
        "id": job.id,
        "kind": job.kind,
        "status": job.status,
        "prompt": job.prompt,
        "inputs": inputs,
        "quote": job.quote if isinstance(job.quote, dict) else None,
        "estimated_usd": _usd(job.estimated_usd),
        "usd_spent": _usd(job.usd_spent),
        "result": _result_view(db, job),
        "error": job.error,
        "character_id": job.character_id,
        "look_id": job.look_id,
        "story_id": job.story_id,
        "shot_id": job.shot_id,
        "created_at": _iso(job.created_at),
        # While finishing, completed_at holds the claim time.
        "completed_at": _iso(job.completed_at) if job.status in FINISHED else None,
    }


__all__ = [
    "FacelessError",
    "active_jobs_for_character",
    "advance",
    "check_line_fits",
    "create_job",
    "job_view",
    "list_jobs",
    "quote",
    "record_landed",
    "tick",
    "tokens_usd",
    "usd_text",
    "video_price",
]
