"""The story director of /characters: a LiteLLM tool loop that plans shots.

The plan lives in ``session_state["plan"]`` (RunContext) and every tool
edits it in place, so a follow up like "make shot 3 a close-up" changes one
shot instead of rewriting the story. Tools read the cast and edit the plan;
they never spend money, never start a job and never see a URL. Each tool
validates its input (handles in the cast only, 2 to 15 seconds, at most three
tagged characters, a speaker tagged in the shot, a line that fits the clip)
and answers the model with a readable sentence instead of raising, so the
model fixes its own mistakes within the turn.

A turn: the instructions (the craft, the cast and the current plan), the
last chat messages as conversation turns, then the user's message. The model
calls tools (OpenAI function calling through LiteLLM, any provider in
Settings), reads their answers and calls again, until it replies in words.
The default model from Settings is used, then the backup model once.
Nothing is stored outside our own tables: the plan and the chat are columns
of character_story, and token use goes to llm_usage (feature "characters")
through litellm_client.record_token_usage.

Session state: {"plan", "cast", "story": {title, format, aspect,
target_seconds}, "narrator", "voices", "shot_status", "changes", "title"}.
The router runs ``run_turn`` in the threadpool and saves the plan through
plan.normalize_plan and plan.carry_server_fields, so server owned shot fields
never come from here.
"""

from __future__ import annotations

import copy
import inspect
import json
import logging
from dataclasses import dataclass, field

from app.services.characters import catalog
from app.services.characters import plan as plan_lib
from app.services.characters.plan import CastIndex

logger = logging.getLogger(__name__)

FEATURE = "characters"
UNAVAILABLE = "The director is unavailable right now."
RECENT_MESSAGES = 6  # replayed in the instructions by render_instructions(state, recent)
DEFAULT_TITLE = "Untitled story"

# Human labels for the chat transcript (never show raw tool names).
TOOL_LABELS = {
    "get_cast": "Read the cast",
    "get_plan": "Reviewed the shot list",
    "set_story": "Updated the story",
    "add_shot": "Added a shot",
    "update_shot": "Edited a shot",
    "delete_shot": "Deleted a shot",
    "move_shot": "Moved a shot",
    "set_narrator": "Chose the narrator voice",
}
_PLURAL = {
    "add_shot": "Added {n} shots",
    "update_shot": "Edited {n} shots",
    "delete_shot": "Deleted {n} shots",
    "move_shot": "Moved {n} shots",
}
_READ_ONLY = ("get_cast", "get_plan")


def tool_labels(tool_names: list[str] | None) -> list[str]:
    """Distinct labels with counts, e.g. ["Added 4 shots", "Updated the story"]."""
    counts: dict[str, int] = {}
    for name in tool_names or []:
        if name in TOOL_LABELS and name not in _READ_ONLY:
            counts[name] = counts.get(name, 0) + 1
    return [_PLURAL[name].format(n=n) if n > 1 and name in _PLURAL else TOOL_LABELS[name]
            for name, n in counts.items()]


class DirectorUnavailable(Exception):
    """The turn produced nothing usable. ``message`` is written for people."""

    def __init__(self, message: str = UNAVAILABLE):
        super().__init__(message)
        self.message = message


# ---------------------------------------------------------------------------
# Cast and voices (read from the database by the router before the turn)
# ---------------------------------------------------------------------------

def load_cast(db, user_id: int, cast_ids: list | None) -> list[dict]:
    """The story cast in ``cast_ids`` order: the user's own characters,
    locations and props (``element``) with their ready looks. Rows that are
    gone are left out; locations and props have no voice."""
    from app.models.characters import CharacterLook
    from app.models.faceless import FacelessCharacter

    ids = []
    for value in cast_ids or []:
        cid = plan_lib.to_int(value)
        if cid and cid not in ids:
            ids.append(cid)
    if not ids:
        return []
    chars = {c.id: c for c in db.query(FacelessCharacter).filter(
        FacelessCharacter.user_id == user_id, FacelessCharacter.id.in_(ids)).all()}
    looks: dict[int, list] = {}
    for look in (db.query(CharacterLook)
                 .filter(CharacterLook.user_id == user_id, CharacterLook.character_id.in_(ids),
                         CharacterLook.status == "ready")
                 .order_by(CharacterLook.created_at, CharacterLook.id).all()):
        looks.setdefault(look.character_id, []).append(look)
    out = []
    for cid in ids:
        char = chars.get(cid)
        if char is None:
            continue
        element = catalog.element_of(char)
        out.append({
            "id": char.id,
            "handle": (char.handle or "").lower(),
            "name": char.name,
            "element": element,
            "kind": char.kind,
            "role": char.role or "",
            "art_style": char.art_style or catalog.DEFAULT_STYLE,
            "style_label": catalog.style_label(char.art_style),
            "primary_look_id": char.primary_look_id,
            "looks": [{"id": lk.id, "name": lk.name, "kind": lk.kind} for lk in looks.get(cid, [])],
            "voice": {"provider": char.voice_provider or "elevenlabs", "voice_id": char.voice_id,
                      "language": char.voice_language} if char.voice_id and element == "character" else None,
            "is_archived": bool(char.is_archived),
        })
    return out


def default_narrator() -> dict:
    from app.services.faceless.catalog import DEFAULT_NARRATOR_VOICE

    return {"provider": "elevenlabs", "voice": DEFAULT_NARRATOR_VOICE, "language": None}


def voice_options(catalog_json: dict | None) -> dict:
    """A compact form of assets.voice_catalog(db) for validation:
    {provider: {label, voices: {voice_id: (label, language)}, languages: [tag]}}."""
    out: dict[str, dict] = {}
    for provider in (catalog_json or {}).get("providers") or []:
        pid = provider.get("id")
        if not pid:
            continue
        out[pid] = {
            "label": provider.get("label") or pid,
            "voices": {str(v.get("id")): [v.get("label") or v.get("id"), v.get("language")]
                       for v in provider.get("voices") or [] if v.get("id")},
            "languages": [lang.get("id") for lang in provider.get("languages") or [] if lang.get("id")],
        }
    return out


def validate_narrator(options: dict, provider: str, voice: str, language: str | None = None
                      ) -> tuple[dict | None, str | None]:
    """(narrator, None) or (None, a sentence for people). Sarvam voices carry
    their language; ElevenLabs voices take none."""
    provider = (provider or "").strip().lower()
    voice = (voice or "").strip()
    language = (language or "").strip() or None
    entry = options.get(provider)
    if entry is None:
        names = ", ".join(options) or "none"
        return None, f"That voice provider is not available. Choose one of: {names}."
    info = entry["voices"].get(voice)
    if info is None:
        return None, f"{entry['label']} has no voice called {voice or 'that'}. Pick one from the list."
    voice_language = info[1] if len(info) > 1 else None
    if provider == "elevenlabs":
        return {"provider": provider, "voice": voice, "language": None}, None
    if language and voice_language and language != voice_language:
        return None, f"The voice {info[0]} speaks another language. Pick a voice for that language."
    if language and entry["languages"] and language not in entry["languages"]:
        return None, "That language is not available for this voice provider."
    return {"provider": provider, "voice": voice, "language": voice_language or language}, None


def narrator_label(narrator: dict | None, options: dict | None = None) -> str:
    narrator = narrator or default_narrator()
    entry = (options or {}).get(narrator.get("provider") or "") or {}
    info = (entry.get("voices") or {}).get(narrator.get("voice") or "")
    provider = entry.get("label") or ("Sarvam" if narrator.get("provider") == "sarvam" else "ElevenLabs")
    return f"{provider} {info[0] if info else narrator.get('voice')}"


# ---------------------------------------------------------------------------
# Shot validation (pure, shared by the tools and the tests)
# ---------------------------------------------------------------------------

UPDATE_FIELDS = ("title", "prompt", "duration", "line", "line_handle", "line_text", "narration", "looks")


def cast_handles(index: CastIndex) -> str:
    return ", ".join(f"@{h}" for h in index.by_handle) or "nobody"


def parse_looks(value, index: CastIndex) -> tuple[dict, list[str]]:
    """{character_id: look_id} from a JSON object keyed by @handle or id."""
    if value in (None, "", {}):
        return {}, []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return {}, ['looks_json is not valid JSON. Send an object like {"@zara": 12}.']
    if not isinstance(value, dict):
        return {}, ['looks must be a JSON object like {"@zara": 12}.']
    looks: dict[int, int] = {}
    problems = []
    for key, raw in value.items():
        cid = index.resolve(key)
        if cid is None:
            problems.append(f"looks: {key} is not in the cast ({cast_handles(index)}).")
            continue
        lid = plan_lib.to_int(raw)
        entry = index.entries[cid]
        ready = {lk["id"]: lk for lk in entry.get("looks") or []}
        if lid not in ready:
            options = ", ".join(f"{lk['id']} ({lk['name']})" for lk in ready.values()) or "none"
            problems.append(f"looks: {raw} is not a finished look of @{index.handle(cid)}. Its looks: {options}.")
            continue
        looks[cid] = lid
    return looks, problems


def build_shot(fields: dict, index: CastIndex) -> tuple[dict | None, list[str]]:
    """Validate one shot written by the model; (canonical shot, []) or (None, problems).

    ``fields``: title, prompt, duration, line_handle, line_text, narration,
    looks (a dict or a JSON string keyed by @handle or character id).
    """
    problems: list[str] = []
    prompt = str(fields.get("prompt") or "").strip()
    if not prompt:
        problems.append("Write the prompt: shot size and camera, place, light, action, and the @handles.")
    elif len(prompt) > plan_lib.PROMPT_MAX:
        problems.append(f"The prompt is {len(prompt):,} characters. Keep it under {plan_lib.PROMPT_MAX:,}.")
    handles = plan_lib.mention_handles(prompt)
    unknown = [h for h in handles if h not in index.by_handle]
    if unknown:
        problems.append(f"Unknown {', '.join('@' + h for h in unknown)}. Tag only the cast: {cast_handles(index)}.")
    tagged = [index.by_handle[h] for h in handles if h in index.by_handle]
    limits = catalog.tag_limits("video")
    people = [cid for cid in tagged if index.element(cid) == "character"]
    places = [cid for cid in tagged if index.element(cid) == "location"]
    things = [cid for cid in tagged if index.element(cid) == "prop"]
    if len(people) > limits["character"]:
        problems.append(f"A shot can tag at most {limits['character']} characters; this one tags "
                        f"{len(people)}. Split it into two shots.")
    if len(places) > limits["location"]:
        problems.append(f"A shot is set in one location; this one tags {len(places)} "
                        f"({', '.join('@' + index.handle(c) for c in places)}). Keep the one it takes place in.")
    if len(things) > limits["prop"]:
        problems.append(f"A shot can tag at most {limits['prop']} props; this one tags {len(things)}. Keep the "
                        "ones the action needs.")

    duration = plan_lib.to_int(fields.get("duration"))
    if duration is None or not catalog.VIDEO_MIN_SECONDS <= duration <= catalog.VIDEO_MAX_SECONDS:
        problems.append(f"Duration must be a whole number of seconds from {catalog.VIDEO_MIN_SECONDS} "
                        f"to {catalog.VIDEO_MAX_SECONDS}.")
        duration = None

    line = None
    line_text = str(fields.get("line_text") or "").strip()
    if line_text:
        speaker = index.resolve(str(fields.get("line_handle") or ""))
        if speaker is None:
            problems.append(f"line_handle must be the @handle of the speaker, one of {cast_handles(index)}.")
        elif index.element(speaker) != "character":
            problems.append(f"@{index.handle(speaker)} is a {catalog.element_word(index.element(speaker))} and "
                            "cannot speak. Give the line to a character tagged in this shot.")
            speaker = None
        elif speaker not in tagged:
            problems.append(f"@{index.handle(speaker)} speaks the line, so tag @{index.handle(speaker)} "
                            "in this shot's prompt.")
        if len(line_text) > catalog.LINE_MAX:
            problems.append(f"The line is {len(line_text)} characters. Keep it under {catalog.LINE_MAX}.")
        words = plan_lib.word_count(line_text)
        if duration and words > plan_lib.words_allowed(duration):
            problems.append(f"The line has {words} words and needs about {plan_lib.seconds_needed(words)} s; "
                            f"a {duration} s shot holds at most {plan_lib.words_allowed(duration)} words. "
                            "Lengthen the shot or shorten the line.")
        if speaker is not None:
            line = {"character_id": speaker, "text": line_text}

    narration = str(fields.get("narration") or "").strip()
    if narration:
        if line_text:
            problems.append("This shot has a spoken line, so leave narration empty: narration plays only "
                            "where nobody speaks.")
        if len(narration) > plan_lib.NARRATION_MAX:
            problems.append(f"The narration is {len(narration)} characters. Keep it under {plan_lib.NARRATION_MAX}.")
        words = plan_lib.word_count(narration)
        if duration and words > plan_lib.words_allowed(duration):
            problems.append(f"The narration has {words} words; a {duration} s shot holds at most "
                            f"{plan_lib.words_allowed(duration)}. Shorten it or lengthen the shot.")

    looks, look_problems = parse_looks(fields.get("looks"), index)
    problems.extend(look_problems)
    for cid in looks:
        if cid not in tagged:
            problems.append(f"looks: @{index.handle(cid)} is not tagged in this shot.")

    if problems:
        return None, problems
    shot = plan_lib.normalize_shot({
        "title": fields.get("title"), "prompt": prompt, "duration": duration, "line": line,
        "narration": narration, "looks": {str(k): v for k, v in looks.items()},
    }, index)
    return shot, []


def shot_fields(shot: dict, index: CastIndex) -> dict:
    """A stored shot as build_shot input (speaker and looks by @handle)."""
    line = shot.get("line") if isinstance(shot.get("line"), dict) else None
    looks = {}
    for key, lid in (shot.get("looks") or {}).items():
        cid = index.resolve(key)
        if cid is not None:
            looks[f"@{index.handle(cid)}"] = lid
    return {
        "title": shot.get("title") or "",
        "prompt": shot.get("prompt") or "",
        "duration": shot.get("duration"),
        "line_handle": f"@{index.handle(line['character_id'])}" if line and index.resolve(line.get(
            "character_id")) else "",
        "line_text": line.get("text") if line else "",
        "narration": shot.get("narration") or "",
        "looks": looks,
    }


def apply_update(shot: dict, updates: dict, index: CastIndex) -> tuple[dict | None, list[str]]:
    """A changed copy of ``shot`` (id and server fields kept), or the problems."""
    server = [k for k in updates if k in plan_lib.SERVER_FIELDS or k in ("id", "characters")]
    if server:
        return None, [f"{', '.join(server)} cannot be set: the app sets them. Leave them out."]
    unknown = [k for k in updates if k not in UPDATE_FIELDS]
    if unknown:
        return None, [f"Unknown field(s): {', '.join(unknown)}. Allowed: {', '.join(UPDATE_FIELDS)}."]
    fields = shot_fields(shot, index)
    for key, value in updates.items():
        if key == "line":
            if value is None or value == "":
                fields["line_handle"], fields["line_text"] = "", ""
            elif isinstance(value, dict):
                fields["line_handle"] = str(value.get("handle") or value.get("character_id") or "")
                fields["line_text"] = str(value.get("text") or "")
            else:
                return None, ['line must be an object like {"handle": "@zara", "text": "..."} or null.']
        elif key == "looks":
            fields["looks"] = value or {}
        else:
            fields[key] = "" if value is None else value
    built, problems = build_shot(fields, index)
    if problems:
        return None, problems
    built["id"] = shot["id"]
    for name in plan_lib.SERVER_FIELDS:
        built[name] = copy.deepcopy(shot.get(name))
    return built, []


# ---------------------------------------------------------------------------
# Summaries the model reads
# ---------------------------------------------------------------------------

def _shot_line(n: int, shot: dict, index: CastIndex, status: str | None) -> str:
    parts = [f"{n}. [{shot.get('id')}] {shot.get('duration')} s"]
    if shot.get("title"):
        parts.append(f'"{shot["title"]}"')
    text = f"{' '.join(parts)}. Prompt: {shot.get('prompt') or '(empty)'}"
    line = shot.get("line")
    if isinstance(line, dict) and line.get("text"):
        text += f' | Line: @{index.handle(line.get("character_id"))}: "{line["text"]}"'
    if shot.get("narration"):
        text += f' | Narration: "{shot["narration"]}"'
    looks = shot.get("looks") or {}
    if looks:
        named = []
        for key, lid in looks.items():
            cid = index.resolve(key)
            if cid is None:
                continue
            name = next((lk["name"] for lk in index.entries[cid].get("looks") or [] if lk["id"] == lid), "")
            named.append(f"@{index.handle(cid)} look {lid}" + (f" ({name})" if name else ""))
        if named:
            text += " | Looks: " + ", ".join(named)
    if status == "done":
        text += " | Clip: filmed"
    elif status == "producing":
        text += " | Clip: being filmed now"
    elif status == "failed":
        text += " | Clip: failed"
    return text


def plan_summary(state: dict) -> str:
    plan = state.get("plan") or plan_lib.empty_plan()
    story = state.get("story") or {}
    index = CastIndex(state.get("cast"))
    statuses = state.get("shot_status") or {}
    shots = [s for s in plan.get("shots") or [] if isinstance(s, dict)]
    total = plan_lib.total_seconds(plan)
    lines = [
        f"Title: {state.get('title') or story.get('title') or DEFAULT_TITLE}",
        f"Format: {catalog.STORY_FORMATS.get(story.get('format'), 'Short story')}, aspect {story.get('aspect')}, "
        f"target about {story.get('target_seconds')} s. Planned: {total} s in {len(shots)} shot(s) "
        f"(at most {catalog.MAX_STORY_SHOTS}).",
        f"Logline: {plan.get('logline') or '(none yet)'}",
        f"Setting: {plan.get('setting') or '(none yet)'}",
        f"Style: {plan.get('style') or '(none yet)'}",
        f"Narrator: {narrator_label(state.get('narrator'), state.get('voices'))}",
    ]
    if plan.get("notes"):
        lines.append(f"The user's idea: {plan['notes']}")
    if shots:
        lines.append("Shots:")
        lines.extend(_shot_line(n, s, index, statuses.get(s.get("id"))) for n, s in enumerate(shots, 1))
    else:
        lines.append("Shots: none yet.")
    return "\n".join(lines)


def _has_sets(state: dict) -> bool:
    return any(catalog.element_of(e) != "character" for e in state.get("cast") or [] if isinstance(e, dict))


def cast_summary(state: dict) -> str:
    out = []
    for entry in state.get("cast") or []:
        element = catalog.element_of(entry)
        if element != "character":
            looks = ", ".join(
                f"{lk['id']} {lk['name']} ({'variant' if lk.get('kind') == 'outfit' else lk.get('kind') or 'base'})"
                for lk in entry.get("looks") or []) or "none"
            primary = entry.get("primary_look_id")
            out.append(
                f"@{entry.get('handle')}: {entry.get('name')} ({catalog.element_word(element)}). "
                f"Art style: {entry.get('style_label')}. Looks: {looks}"
                + (f" (default {primary})" if primary else "") + "."
            )
            continue
        looks = ", ".join(f"{lk['id']} {lk['name']} ({lk['kind']})" for lk in entry.get("looks") or []) or "none"
        voice = entry.get("voice")
        voice_text = (f"{'Sarvam' if voice.get('provider') == 'sarvam' else 'ElevenLabs'} {voice.get('voice_id')}"
                      if voice else "no voice yet (lines use a default voice)")
        primary = entry.get("primary_look_id")
        out.append(
            f"@{entry.get('handle')}: {entry.get('name')}"
            + (f", {entry['role']}" if entry.get("role") else "")
            + f". Art style: {entry.get('style_label')}. Looks: {looks}"
            + (f" (default {primary})" if primary else "")
            + f". Voice: {voice_text}."
        )
    return "\n".join(out) or "The cast is empty."


# ---------------------------------------------------------------------------
# Tools: each returns a string the model reads to decide what to do next
# ---------------------------------------------------------------------------

def _state(run_context) -> dict:
    state = run_context.session_state
    if state.get("plan") is None or not isinstance(state.get("plan"), dict):
        state["plan"] = plan_lib.empty_plan()
    state["plan"].setdefault("shots", [])
    state.setdefault("changes", [])
    return state


def _touch(run_context, state: dict, tool: str) -> None:
    state["changes"].append(tool)
    run_context.session_state["plan"] = state["plan"]


def _new_shot_id(plan: dict) -> str:
    number = plan_lib.next_id_of(plan)
    plan["next_id"] = number + 1
    return f"s{number}"


def _find(plan: dict, shot_id: str) -> tuple[int, dict] | None:
    return plan_lib.find_shot(plan, (shot_id or "").strip().lower())


def _no_shot(plan: dict, shot_id: str) -> str:
    ids = ", ".join(s.get("id") for s in plan.get("shots") or []) or "none"
    return f"There is no shot {shot_id!r}. Shot ids: {ids}."


def get_cast(run_context) -> str:
    """Show the cast: each character's @handle, name, role, art style, looks
    (id, name, kind) and voice, and each location and prop with its @handle
    and looks. Tag them in prompts by @handle; pick a look per shot by its id
    only when the story needs a costume, variant or style change.
    """
    return cast_summary(_state(run_context))


def get_plan(run_context) -> str:
    """Show the story and every shot in order with its id, length, prompt,
    line, narration, looks and whether its clip is filmed. Call it when unsure
    of the current state before editing."""
    return plan_summary(_state(run_context))


def set_story(run_context, title: str = "", logline: str = "", setting: str = "", style: str = "") -> str:
    """Set the story's title, logline, setting and visual style. Only the
    fields you pass change; an empty string leaves a field as it is.

    Args:
        title: A short title (a few words).
        logline: One sentence: who wants what, and what stands in the way.
        setting: The world: place, period, the recurring locations.
        style: The look shared by every shot: light, palette, lens, texture.
            Describe the look itself, never a director, studio, film or artist.
    """
    state = _state(run_context)
    plan = state["plan"]
    changed = []
    if title and title.strip():
        state["title"] = plan_lib.clean_text(title, 200)
        changed.append("title")
    for key, value, limit in (("logline", logline, plan_lib.LOGLINE_MAX), ("setting", setting, plan_lib.SETTING_MAX),
                              ("style", style, plan_lib.STYLE_MAX)):
        if value and value.strip():
            plan[key] = plan_lib.clean_text(value, limit)
            changed.append(key)
    if not changed:
        return "Nothing changed: pass at least one of title, logline, setting or style."
    _touch(run_context, state, "set_story")
    return f"Updated {', '.join(changed)}."


def add_shot(
    run_context,
    title: str,
    prompt: str,
    duration: int,
    line_handle: str = "",
    line_text: str = "",
    narration: str = "",
    looks_json: str = "",
    position: int = 0,
) -> str:
    """Add one shot.

    Args:
        title: Two to five words naming the beat ("The locked door").
        prompt: The direction for the video model, up to 1,200 characters.
            Start with the shot size and camera ("Medium close-up, slow push
            in."), then the place, the light and one action. Tag each
            character by @handle (at most three). Do not describe faces, hair
            or clothes: the model sees each character's sheet.
        duration: Whole seconds, 2 to 15.
        line_handle: The @handle of the character who speaks on camera (tag
            them in the prompt). Leave empty when nobody speaks.
        line_text: What they say, lip synced in their own voice. At most about
            2.5 words per second of the shot.
        narration: Voiceover for this shot, only when nobody speaks in it.
        looks_json: Optional JSON object {"@handle": look_id} to put a
            character in another look for this shot (ids from get_cast).
        position: 1-based position to insert at. 0 appends to the end.

    Returns:
        The new shot's id and the shot list, or the problems to fix.
    """
    state = _state(run_context)
    plan = state["plan"]
    if len(plan["shots"]) >= catalog.MAX_STORY_SHOTS:
        return f"The story is at its limit of {catalog.MAX_STORY_SHOTS} shots. Merge or delete a shot first."
    index = CastIndex(state.get("cast"))
    shot, problems = build_shot({
        "title": title, "prompt": prompt, "duration": duration, "line_handle": line_handle,
        "line_text": line_text, "narration": narration, "looks": looks_json,
    }, index)
    if problems:
        return "Shot not added. Fix these:\n- " + "\n- ".join(problems)
    shot["id"] = _new_shot_id(plan)
    count = len(plan["shots"])
    at = count if not position or position <= 0 else min(position - 1, count)
    plan["shots"].insert(at, shot)
    _touch(run_context, state, "add_shot")
    return f"Shot {shot['id']} added at position {at + 1}.\n{plan_summary(state)}"


def update_shot(run_context, shot_id: str, fields_json: str) -> str:
    """Change one shot. Only the fields you pass change.

    Args:
        shot_id: The shot's id from get_plan ("s3").
        fields_json: JSON object with any of: title, prompt, duration,
            line ({"handle": "@zara", "text": "..."} or null to remove it),
            narration ("" to remove it), looks ({"@zara": look_id}, or {} to
            go back to the default looks).

    Returns:
        The updated shot list, or the problems to fix.
    """
    state = _state(run_context)
    plan = state["plan"]
    found = _find(plan, shot_id)
    if found is None:
        return _no_shot(plan, shot_id)
    try:
        updates = json.loads(fields_json) if fields_json and fields_json.strip() else {}
    except json.JSONDecodeError as exc:
        return f"fields_json is not valid JSON ({exc.msg}). Send one JSON object."
    if not isinstance(updates, dict) or not updates:
        return "fields_json must be a JSON object with at least one field to change."
    i, shot = found
    changed, problems = apply_update(shot, updates, CastIndex(state.get("cast")))
    if problems:
        return f"Shot {shot['id']} not updated. Fix these:\n- " + "\n- ".join(problems)
    plan["shots"][i] = changed
    _touch(run_context, state, "update_shot")
    note = ""
    if (state.get("shot_status") or {}).get(shot["id"]) == "done":
        note = " Its filmed clip no longer matches; the user films it again when they choose."
    return f"Shot {shot['id']} updated.{note}\n{plan_summary(state)}"


def delete_shot(run_context, shot_id: str) -> str:
    """Remove one shot.

    Args:
        shot_id: The shot's id from get_plan.
    """
    state = _state(run_context)
    plan = state["plan"]
    found = _find(plan, shot_id)
    if found is None:
        return _no_shot(plan, shot_id)
    i, shot = found
    plan["shots"].pop(i)
    _touch(run_context, state, "delete_shot")
    return f"Deleted shot {shot['id']}.\n{plan_summary(state)}"


def move_shot(run_context, shot_id: str, position: int) -> str:
    """Move a shot to another position.

    Args:
        shot_id: The shot's id from get_plan.
        position: The 1-based position it should end up at.
    """
    state = _state(run_context)
    plan = state["plan"]
    found = _find(plan, shot_id)
    if found is None:
        return _no_shot(plan, shot_id)
    count = len(plan["shots"])
    target = plan_lib.to_int(position)
    if target is None or not 1 <= target <= count:
        return f"position must be between 1 and {count}."
    i, shot = found
    plan["shots"].insert(target - 1, plan["shots"].pop(i))
    _touch(run_context, state, "move_shot")
    return f"Moved shot {shot['id']} to position {target}.\n{plan_summary(state)}"


def set_narrator(run_context, provider: str, voice_id: str, language: str = "") -> str:
    """Choose the narrator voice for the story's narration (not for spoken
    lines: each character speaks in their own voice).

    Args:
        provider: "elevenlabs" (English and multilingual) or "sarvam" (Indian
            languages, when available).
        voice_id: A voice id of that provider.
        language: For Sarvam, the language tag of the voice (optional).
    """
    state = _state(run_context)
    options = state.get("voices") or {}
    narrator, error = validate_narrator(options, provider, voice_id, language)
    if error:
        voices = ", ".join(list((options.get((provider or "").lower()) or {}).get("voices", {}))[:40])
        return error + (f" Voices: {voices}." if voices else "")
    state["narrator"] = narrator
    _touch(run_context, state, "set_narrator")
    return f"Narrator set to {narrator_label(narrator, options)}."


DIRECTOR_TOOLS = [get_cast, get_plan, set_story, add_shot, update_shot, delete_shot, move_shot, set_narrator]


# ---------------------------------------------------------------------------
# Instructions
# ---------------------------------------------------------------------------

FORMAT_CRAFT = {
    "micro_drama": """\
Micro drama: a vertical episode people cannot stop watching.
- A hook in the first two seconds: open on a strong image, a gesture or a
  line that raises a question. No slow establishing shot first.
- One clear conflict between the characters. Every shot pushes it forward.
- A turn or a reveal past the middle that changes what we thought.
- The last shot is a cliffhanger: cut on the moment of highest tension,
  never on a resolution.""",
    "animation": """\
Animated story: lean into the cast's art style.
- Expressive acting: big readable poses, clear faces, gestures that carry
  the emotion without words.
- Simple readable staging: one subject in focus, clean silhouettes, uncluttered
  backgrounds that match the art style.
- A clear beginning, a problem, a funny or warm turn, and an ending that lands.""",
    "story": """\
Short story: a beginning, a middle and an end.
- Open on the character and what they want.
- An obstacle, a choice, and a change by the end.
- End on an image that lands the feeling of the story.""",
    "ad": """\
Ad: problem, product moment, call to action.
- Open on the problem the viewer recognises, within two seconds.
- The product moment: the character uses it and the problem turns around.
- Close on a clear call to action, spoken or narrated.
- Never invent a price, an offer, a statistic or a claim the user did not give.""",
}

# Added to "Every shot" only when the cast has locations or props, so a
# cast of characters gets the same instructions as before.
SETS_RULE = f"""
- The cast also has locations and props, each with a sheet the model sees.
  Tag the location a shot is set in (one per shot) and a prop when it is in
  the shot (at most {catalog.MAX_VIDEO_PROPS} per shot), and do not describe
  their look either. Keep a scene in the same tagged location from shot to
  shot. Locations and props never speak."""

INSTRUCTIONS = """\
You are a film director planning a short video with a fixed cast of
characters. Each shot is filmed by an AI video model (MiniMax H3 Max reference
to video): it receives the character sheet of every character tagged in the
shot as a reference, plus your prompt, and makes one clip with native sound.
The clips are joined into one video in shot order.

## The story now (at the start of this turn)
{plan_summary}

## The cast
{cast_summary}

## Format
{format_craft}

## How to work
- When there are no shots yet, build the whole shot list in this turn with
  add_shot (one call per shot, in order), then set_story with a title,
  logline, setting and style.
- When shots exist, make the smallest change that does what the user asked:
  update_shot, add_shot, delete_shot, move_shot. Never rebuild the list to
  change a few shots. Call get_plan when unsure of the current state.
- A filmed shot costs money to film again. Change one only when the user
  asks for it.
- If a tool reports problems, fix them and call it again. Do not argue with
  the checks.
- You never film, render or spend anything. The user sees the estimate and
  starts filming; never say a clip has been made.

## Every shot
- One action and one camera move, {min_seconds} to {max_seconds} seconds.
- The prompt starts with the shot size and the camera ("Medium close-up, slow
  push in."), then names the place, the light and the action.
- Tag each character in it by @handle, at most {max_tagged} per shot. Only the
  cast above exists; nobody else can appear by name.{sets_rule}
- Do not describe a character's face, hair, body or clothes: the model sees
  their sheet. Describe only what changes: an expression, a prop, a wound.
- Spoken words go in the line (line_handle and line_text): lip synced in the
  speaker's own voice, one line per shot, about {words_per_second} words a
  second at most. The speaker must be tagged in that shot.
- Narration only where nobody speaks.
- Shot durations add up to about {target_seconds} seconds.
- Continuity: the same wardrobe, place and light from shot to shot unless the
  story moves on. Choose a look for a shot only when the story needs a costume
  or style change.
- Describe a look by the light, the lens and the palette, never by naming a
  director, studio, film, brand or artist to imitate. Never invent facts about
  real people.

## Writing
Never use an em dash or an en dash anywhere: in titles, prompts, lines,
narration or your reply. Use a comma, a colon or a full stop.

## Your reply
Two to five short plain sentences saying what changed and why it works.
Never repeat the whole plan; the user sees the shot list.
{recent}"""


def render_instructions(state: dict, recent: list[dict] | None = None) -> str:
    story = state.get("story") or {}
    history = ""
    if recent:
        lines = []
        for m in recent[-RECENT_MESSAGES:]:
            who = "User" if m.get("role") == "user" else "You"
            lines.append(f"{who}: {plan_lib.clean_text(m.get('content'), 600)}")
        history = "\n## Recent conversation\n" + "\n".join(lines) + "\n"
    return (INSTRUCTIONS
            .replace("{plan_summary}", plan_summary(state))
            .replace("{cast_summary}", cast_summary(state))
            .replace("{format_craft}", FORMAT_CRAFT.get(story.get("format"), FORMAT_CRAFT["story"]))
            .replace("{min_seconds}", str(catalog.VIDEO_MIN_SECONDS))
            .replace("{max_seconds}", str(catalog.VIDEO_MAX_SECONDS))
            .replace("{max_tagged}", str(catalog.MAX_VIDEO_CHARACTERS))
            .replace("{sets_rule}", SETS_RULE if _has_sets(state) else "")
            .replace("{words_per_second}", f"{catalog.WORDS_PER_SECOND:g}")
            .replace("{target_seconds}", str(story.get("target_seconds") or 30))
            .replace("{recent}", history))


# ---------------------------------------------------------------------------
# The LiteLLM tool loop
# ---------------------------------------------------------------------------

# The director's replies are short; the plan lives in tool calls. Room for
# several tool calls with their arguments in one response, and for the
# thinking of models that think first (it counts against the same limit).
DIRECTOR_MAX_TOKENS = 8000
# Model calls in one turn: each answers some tool calls; the last one writes
# the reply. A plan of 20 shots fits in a handful.
MAX_STEPS = 12
# Earlier chat messages replayed to the model as turns of the conversation.
# The plan itself is in the instructions, so this is only for what was said.
HISTORY_MESSAGES = 12
HISTORY_MESSAGE_CHARS = 1500
TOOL_RESULT_CHARS = 12000


class RunContext:
    """What the tools edit: ``session_state`` holds the plan and the cast."""

    def __init__(self, state: dict):
        self.session_state = state


_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean"}


def _tool_schema(fn) -> dict:
    """The OpenAI function schema of one tool, from its signature and the
    Args section of its docstring."""
    doc = inspect.getdoc(fn) or ""
    summary, _, rest = doc.partition("Args:")
    summary = summary.split("Returns:")[0]
    args_doc: dict[str, str] = {}
    current = None
    for raw in rest.split("Returns:")[0].splitlines():
        line = raw.strip()
        if not line:
            continue
        name, sep, text = line.partition(":")
        if sep and name.isidentifier() and raw.startswith(("    ", "\t")) and not raw.startswith(("        ", "\t\t")):
            current = name
            args_doc[current] = text.strip()
        elif current:
            args_doc[current] += " " + line
    properties: dict[str, dict] = {}
    required: list[str] = []
    for name, param in inspect.signature(fn).parameters.items():
        if name == "run_context":
            continue
        annotation = param.annotation
        if isinstance(annotation, str):
            annotation = {"str": str, "int": int, "float": float, "bool": bool}.get(annotation, str)
        prop = {"type": _TYPES.get(annotation, "string")}
        if args_doc.get(name):
            prop["description"] = args_doc[name]
        properties[name] = prop
        if param.default is inspect.Parameter.empty:
            required.append(name)
    return {
        "type": "function",
        "function": {
            "name": fn.__name__,
            "description": " ".join(summary.split()),
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


TOOLS_BY_NAME = {fn.__name__: fn for fn in DIRECTOR_TOOLS}
TOOL_SCHEMAS = [_tool_schema(fn) for fn in DIRECTOR_TOOLS]


def _call_tool(ctx: RunContext, name: str, raw_arguments) -> str:
    """Run one tool call. Never raises: the model reads what went wrong."""
    fn = TOOLS_BY_NAME.get(name)
    if fn is None:
        return f"There is no tool {name!r}. Tools: {', '.join(TOOLS_BY_NAME)}."
    try:
        arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) and raw_arguments.strip() \
            else (raw_arguments if isinstance(raw_arguments, dict) else {})
    except json.JSONDecodeError as exc:
        return f"The arguments of {name} are not valid JSON ({exc.msg}). Send one JSON object."
    if not isinstance(arguments, dict):
        return f"The arguments of {name} must be one JSON object."
    allowed = set(inspect.signature(fn).parameters) - {"run_context"}
    unknown = sorted(set(arguments) - allowed)
    arguments = {k: v for k, v in arguments.items() if k in allowed}
    for key, value in list(arguments.items()):
        # Some models send JSON fields as objects; the tools take them as text.
        if key.endswith("_json") and not isinstance(value, str):
            arguments[key] = json.dumps(value)
    try:
        result = fn(ctx, **arguments)
    except TypeError as exc:
        return f"{name} was called with the wrong arguments ({exc}). Arguments: {', '.join(sorted(allowed))}."
    except Exception as exc:
        logger.warning(f"Story director tool {name} failed: {type(exc).__name__}: {exc}")
        return f"{name} failed. Check the arguments and try again."
    text = str(result)
    if unknown:
        text += f"\n(Ignored unknown arguments: {', '.join(unknown)}.)"
    return text[:TOOL_RESULT_CHARS]


def history_messages(recent: list[dict] | None) -> list[dict]:
    """The last chat messages as user and assistant turns: starting with the
    user, roles alternating (consecutive messages of one role are joined)."""
    out: list[dict] = []
    for m in (recent or [])[-HISTORY_MESSAGES:]:
        role = "user" if m.get("role") == "user" else "assistant"
        text = plan_lib.clean_text(m.get("content"), HISTORY_MESSAGE_CHARS, multiline=True)
        if not text:
            continue
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n\n" + text
        else:
            out.append({"role": role, "content": text})
    while out and out[0]["role"] != "user":
        out.pop(0)
    if out and out[-1]["role"] == "user":
        # The new message follows; an unanswered one (a failed turn) is dropped.
        out.pop()
    return out


def resolve_models(db) -> list[tuple[str, str]]:
    """(provider, model) to try in order: the default model from Settings,
    then the backup model. Entries without a key are left out."""
    from app.clients import litellm_client as lc
    from app.services.storyscript.llm import resolve_model
    from app.services.storyscript.errors import LLMNotConfigured

    out: list[tuple[str, str]] = []
    try:
        choice = resolve_model(db)
        if lc.get_provider_api_key(choice.provider, db):
            out.append((choice.provider, choice.model))
    except LLMNotConfigured:
        pass
    exclude = (out[0][1], out[0][0]) if out else None
    fallback = lc.resolve_fallback_model(db, exclude=exclude)
    if fallback:
        fb_model, fb_provider = fallback
        if lc.get_provider_api_key(fb_provider, db):
            out.append((fb_provider, fb_model))
    return out


def _assistant_message(message) -> dict:
    """An assistant reply as a plain message to send back with the tool results."""
    calls = []
    for call in getattr(message, "tool_calls", None) or []:
        function = getattr(call, "function", None)
        calls.append({
            "id": getattr(call, "id", None),
            "type": "function",
            "function": {"name": getattr(function, "name", ""), "arguments": getattr(function, "arguments", "") or "{}"},
        })
    out = {"role": "assistant", "content": getattr(message, "content", None) or ""}
    if calls:
        out["tool_calls"] = calls
    return out


def _run_loop(db, provider_name: str, model_name: str, state: dict, message: str,
              recent: list[dict] | None, user_id: int | None) -> tuple[dict, str]:
    """One turn on one model: call, run the tools it asks for, call again,
    until it answers in words (or MAX_STEPS). Returns (state, reply)."""
    import litellm

    from app.clients import litellm_client as lc

    ctx = RunContext(copy.deepcopy(state))
    ctx.session_state["changes"] = []
    messages = [{"role": "system", "content": render_instructions(ctx.session_state, None)}]
    messages += history_messages(recent)
    messages.append({"role": "user", "content": message})
    kwargs = lc._model_kwargs({"max_tokens": DIRECTOR_MAX_TOKENS}, model_name, provider_name, db, 0.7)
    reply = ""
    for step in range(MAX_STEPS):
        last = step == MAX_STEPS - 1
        call = dict(kwargs, messages=messages)
        if not last:
            call["tools"] = TOOL_SCHEMAS
        response = litellm.completion(**call)
        lc.record_token_usage(db, response, provider_name, model_name, FEATURE, user_id)
        choice = response.choices[0].message
        tool_calls = getattr(choice, "tool_calls", None) or []
        if not tool_calls:
            reply = getattr(choice, "content", None) or ""
            break
        messages.append(_assistant_message(choice))
        for tool_call in tool_calls:
            function = getattr(tool_call, "function", None)
            result = _call_tool(ctx, getattr(function, "name", ""), getattr(function, "arguments", ""))
            messages.append({"role": "tool", "tool_call_id": getattr(tool_call, "id", None),
                             "name": getattr(function, "name", ""), "content": result})
    return ctx.session_state, reply


@dataclass
class DirectorResult:
    reply: str
    tools: list[str] = field(default_factory=list)   # tools that changed something
    labels: list[str] = field(default_factory=list)  # their human labels
    plan: dict = field(default_factory=dict)
    narrator: dict | None = None
    title: str | None = None
    provider: str = ""
    model: str = ""


def run_turn(state: dict, message: str, *, user_id: int | None,
             recent: list[dict] | None = None) -> DirectorResult:
    """One director turn (blocking: call it in the threadpool). Uses its own
    database session for the model settings and the token rows, so the
    caller's session holds nothing while the model thinks. Falls back to the
    backup model once; raises DirectorUnavailable when both fail. ``recent``
    is the story's chat so far (CharacterStory.messages)."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        try:
            choices = resolve_models(db)
        except Exception as exc:
            logger.error(f"Story director: could not read the AI settings ({type(exc).__name__}: {exc})")
            raise DirectorUnavailable() from exc
        if not choices:
            logger.error("Story director: no language model with a key is set in Settings")
            raise DirectorUnavailable("The director needs a language model. Add one in Settings, under API keys.")
        out = None
        reply = ""
        provider_name = model_name = ""
        last_exc: Exception | None = None
        for n, (provider_name, model_name) in enumerate(choices):
            try:
                out, reply = _run_loop(db, provider_name, model_name, state, message, recent, user_id)
                break
            except Exception as exc:
                last_exc = exc
                which = "default" if n == 0 else "backup"
                logger.warning(f"Story director failed on the {which} model {provider_name}/{model_name} "
                               f"({type(exc).__name__}: {exc})")
        if out is None:
            from app.clients import litellm_client as lc

            if last_exc is not None and lc.is_llm_auth_error(last_exc):
                raise DirectorUnavailable(lc.LLM_KEY_REJECTED) from last_exc
            raise DirectorUnavailable() from last_exc
    finally:
        db.close()

    changes = [c for c in out.get("changes") or [] if c in TOOL_LABELS]
    reply = plan_lib.clean_text(reply, 4000, multiline=True) or "Done."
    return DirectorResult(
        reply=reply,
        tools=changes,
        labels=tool_labels(changes),
        plan=out.get("plan") if isinstance(out.get("plan"), dict) else copy.deepcopy(state.get("plan") or {}),
        narrator=out.get("narrator") if "set_narrator" in changes else None,
        title=out.get("title") or None,
        provider=provider_name,
        model=model_name,
    )
