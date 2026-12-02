# Characters (`/characters`)

Consistent characters for images, videos and short stories. A character is
created once as a three-panel identity sheet, saved with an @handle, given
outfit and art style looks that keep the same identity, and a voice
(ElevenLabs for international voices, Sarvam Bulbul for Indian languages).
Then the user writes prompts that tag characters (`@zara on a rocky ridge at
dawn`) and gets images or videos where every tagged character looks like
their sheet. Stories are planned shot by shot by an AI director (a LiteLLM
tool loop) and joined into one video.

Ported from the hosted SketchMaker (2026-12-02) without its accounts,
credits, plans, feature switches or admin pages. What is different here:

- Prices are estimates in USD (`services/pricing.py` `USD_COSTS`), shown
  before every step that spends money. Nothing is charged or refunded; what
  fal or Sarvam actually ran is recorded in `usage_log` on success.
- The director runs on the language model chosen in Settings through
  LiteLLM (no Agno). Its tokens are logged by `litellm_client` into
  `llm_usage` (feature `characters`).
- Sheets, outfit looks and Detailed scenes use GPT Image 2.5 (the hosted
  version uses 2.6, which this edition does not list yet). Same arguments,
  same sizes.
- Private files (real people) are served by the owner-checked route
  `/api/characters/{id}/looks/{look_id}/file`; there is no presigning.

## Product decisions (owner, 2026-12-01)

- One page, three tabs: **Cast** (library), **Create** (image or video from
  a prompt with @tags), **Stories** (director chat, shot list, one video).
  One primary action per view, defaults that work, the estimate on every
  button that spends money, advanced options folded under "More".
- Characters are the existing `faceless_character` rows (one library shared
  with Faceless Studio and Story Room). New columns and tables only add to it.
- Video on the Create tab is MiniMax H3 Max reference-to-video at 480p, 5 s,
  9:16; 768p and 1080p are offered under "More". Story shots pick their model
  next to the Make button (`catalog.VIDEO_MODELS`): Seedance 2.5 at 480p by
  default (480p, 720p, 1080p; clips of 4 s and up, so a shorter shot is
  filmed at 4 s and the estimate says so) or H3 Max (480p, 768p, 1080p). The
  choice is remembered in the browser. Seedance 2.5 names its references
  `@Image1` and takes a spoken line as `audio_urls` (`@Audio1`); H3 Max pins
  the line with `target_audio_url`. A request without `video_model` is H3
  Max. Each unmade shot has its own "Make this shot" button, so a story can
  be filmed one shot at a time and joined at the end.
- Real people only with the existing likeness consent attestation; their
  photos, sheets and looks are private storage. Possible minors that are real
  people are blocked (`faceless.consent`). Every photo a sheet or a scene
  uses is checked once by the vision model first (`characters/safety.py`);
  photos that could not be checked are not used, and a possible minor flag
  is never dropped by a later edit or a new bible.
- Characters are original: a fictional character may not name a real person
  or a known character (403 `not_original`). A scene may not name a public
  figure.

## Navigation

`/characters` with tabs (`?tab=cast|create|stories`, default cast),
`/characters/:id` (one character), `/characters/stories/:id` (one story).
Sidebar: "Characters" in the Studio group.

## Data (migration `0004_characters`)

```
faceless_character (new columns, all nullable, added in place)
  handle          varchar(40)   [a-z0-9_]{2,30}, unique per user (index
                                uq_faceless_character_user_handle); the @tag
  art_style       varchar(40)   catalog style id (photoreal, anime, animation_3d,
                                clay, comic, pixel, watercolor)
  voice_provider  varchar(20)   elevenlabs | sarvam (null: elevenlabs)
  voice_language  varchar(20)   Sarvam language code
  primary_look_id integer       the look used when a prompt names no look
  element         varchar(20)   character | location | prop (null: character)

character_look   id, user_id, character_id (cascade), name, kind: base |
                 outfit | style, change, status: pending | ready | failed,
                 image (stored media entry), job_id, created_at, updated_at

character_job    id, user_id, kind: sheet | look | image | video | stitch | music,
                 status: queued | submitted | finishing | done | failed | cancelled,
                 character_id, look_id, story_id, shot_id, prompt, final_prompt,
                 inputs, endpoint, arguments (private refs as placeholders),
                 request_id, quote, estimated_usd, usd_spent, result, error,
                 attempts, idempotency_key (unique per user), checked_at,
                 submitted_at, completed_at, created_at, updated_at

character_story  id, user_id, title, format: micro_drama | animation | story |
                 ad, aspect, target_seconds, cast_ids, plan (StoryPlan),
                 plan_version, messages (last 40), narrator, music, status,
                 output, busy_until, turns_used, usd_spent, is_archived,
                 created_at, updated_at
```

SQLite does not cascade on delete here, so deleting a character removes its
looks and their files in code (`characters/cleanup.py`), from both the
Characters page and Faceless Studio.

StoryPlan (JSON, normalized on every write): `{logline, setting, style,
notes, shots: [{id, title, prompt (with @handles), duration 2..15,
characters, looks, line, narration, job_id, clip, narration_audio}]}`, at
most 24 shots. `job_id`, `clip` and `narration_audio` are server owned and
never taken from the model or the browser.

## Storage

- Sheets and looks follow `faceless.media.store_character_bytes`: private
  media for real people (`PRIVATE_REF` placeholders in stored fal arguments,
  resolved at submit), otherwise the user's `images/` folder.
- Scene images are gallery `Image` rows (`art_style "character"`); scene
  videos and joined stories are gallery `Video` rows (`video_type
  "character"` and `"character_story"`).
- Spoken lines and narration are My Assets voices (`assets.generate_voice`,
  which records their usage itself). Composed story music is a My Assets
  audio file (source `music`).
- The browser never supplies a media URL. Every reference is resolved on the
  server from the user's own characters, looks and assets. fal cannot read
  local files, so `fal_inputs` uploads them at submit.

## Persona and prompts

`services/characters/persona.py` (its docstring lists what must survive a
rewrite): `CHARACTER_DESIGNER_SYSTEM` ("Write it for me"), the sheet layout
and light, and the art style clauses; locations and props have their own
writers, sheets and style wording (`LOCATION_DESIGNER_SYSTEM`,
`PROP_DESIGNER_SYSTEM`, `SET_STYLE_CLAUSES`, `SET_MEDIUM`). Style looks run
on Nano Banana 2.1, because GPT Image edit keeps the source's rendering.
Change any of it only with sheets made before and after, side by side.

## Locations and props

Places and objects made once as a sheet, saved with an @handle and tagged in
any prompt next to the characters. They are `faceless_character` rows with
`element` set to `location` or `prop`; Faceless Studio and Story Room list
characters only (`models.faceless.is_character_clause()`).

- Variants instead of outfits (`catalog.VARIANT_PRESETS`: Night, Golden hour,
  Rain, Festive, Abandoned; Worn, Brand new, Damaged, Open).
- Tags per scene (`catalog.tag_limits`): an image takes up to 4 characters,
  1 location and 3 props; a video up to 3 characters, 1 location and 2 props.
- Always fictional, no voice, never a speaker.
- A story cast holds 1 to 6 characters plus up to 6 locations and props.

## Voices

A character's voice is `voice_provider` + `voice_id` (+ `voice_language` for
Sarvam), from `assets.voice_catalog(db)`. A spoken line is synthesized in the
speaker's voice, measured, and pinned to the clip so the character speaks
that exact audio with lip sync. A line must fit the clip (about 2.5 words a
second) and is refused before anything is spent when it does not. A
character without a voice does not speak (400 `voice_required`). Story
narration is synthesized in the narrator voice and mixed in when the story
is joined.

## Music (`services/characters/music.py`)

A story can carry one music track, always a My Assets audio file:

- **Composed**: `POST /stories/{id}/music {mood}` is a CharacterJob of kind
  `music` (ElevenLabs Music through fal), instrumental and composed to the
  story's length with sections that change on the shot cuts.
- **Picked**: `PUT /stories/{id}/music {asset_id}` takes any audio file of at
  least 3 s from My Assets.

Joining with music mixes the track under the clips: voices leveled to -16
LUFS, the music 13 LU under them and ducked 9 dB while they are audible. A
clip without a line keeps its own sound. Without music the join is the same
as before music existed.

## Estimates (`services/pricing.py` keys)

| Step | Key | Estimate |
|---|---|---|
| Sheet from a description | `image:openai/gpt-image-2.5/sunburst/text-to-image:2k` | $0.09 |
| Sheet from photos, outfit or variant look | `edit:openai/gpt-image-2.5/sunburst/edit:2k` | $0.106 |
| Art style look, scene image (Fast) | `edit:google/nano-banana-2.1/edit:2k` | $0.075 |
| Scene image (Detailed) | `edit:openai/gpt-image-2.5/sunburst/edit:2k` | $0.106 |
| H3 Max video, per second | `video:h3-max:{480p,768p,1080p}` | $0.05, $0.08, $0.16 |
| H3 Max reference tokens over 4,096 | `video:h3-max:reference-1k-tokens` | $0.02 per 1,000 |
| Seedance 2.5 story shot, per second | `video:seedance-2.5:{480p,720p,1080p}:video-ref` | $0.1323, $0.2838, $0.6984 |
| Spoken line, narration | `audio:eleven-v4:1k-chars`, `audio:sarvam-bulbul-v4:1k-chars` | per character |
| Story music | `audio:elevenlabs-music:minute` | $0.60 per started minute |
| Joining a story | `render:minute` | $0 (runs on this machine) |
| Director replies, "Write it for me" | the language model's tokens | logged in `llm_usage` |

A quote is `{estimated_usd, breakdown: [{label, key, unit, units, unit_usd,
usd}], assumptions}`. Requests that spend money send `expected_usd`, the
estimate the user saw: without it the answer is 409 `quote_required` with
the quote, and a different current estimate answers 409 `price_changed`.

## The job engine (`services/characters/jobs.py`)

1. Validate (ownership, consent, limits, the line fits) and plan: endpoint,
   arguments (private refs as placeholders), quote. Check the hourly rate
   (`faceless.activity.check_rate`) and at most 6 unfinished jobs.
2. Insert the job (`queued`). A repeated `idempotency_key` returns the
   existing job.
3. Submit to fal: read, end the read, call fal, then write `submitted` with
   the request id (SQLite has one writer, so no write is held across the
   call). One submit per job at a time (an in-process guard). A failed submit
   stays `queued`, up to 3 attempts, then `failed`.
4. Advance: `GET /jobs/{id}` advances a job at most every 3 s, and the
   scheduler (`characters_job_processor`, every 5 s) advances every
   unfinished job. Completion is claimed with one atomic UPDATE
   `submitted -> finishing` (`job_state.update_job_if`), so exactly one
   caller stores the result.
5. Store the result (look image, gallery Image or Video), record what landed
   (`record_usage`, feature `characters`; `job.usd_spent`,
   `story.usd_spent`), `done`. Any failure: `failed` with a sentence for
   people.
6. Stitch jobs are not sent to fal: `characters_stitch_processor` (every
   10 s) takes the system-wide `render_slot`, builds a Timeline from the shot
   clips (clip sound kept, narration at each shot's start, music under it),
   renders 720p, stores a gallery Video and sets `story.output`.

## API (`/api/characters`, in `PAID_ROUTERS`)

Every endpoint filters by the current user. Errors are `FacelessError` JSON
`{detail, code, ...}` with sentences written for people.

```
GET    /config                 styles, presets, voices, consent, prices (USD),
                               price_keys, video, image, limits, elements
GET    ""                      {characters:[Character]}   ?include_archived=false
POST   ""                      {name, handle?, element?, kind, art_style,
                               description?, consent?, voice_hint?} -> Character
POST   /write                  {idea, name?, art_style?, element?} -> fields, 30/hour
GET    /{id}                   Character (with looks)
PUT    /{id}                   {name?, handle?, art_style?, description?, role?,
                               personality?, is_archived?, primary_look_id?}
DELETE /{id}                   {deleted: true} (409 job_active while a job runs)
POST   /{id}/consent           {accepted, text_version, relationship}
POST   /{id}/consent/revoke    photos and finished looks deleted
POST   /{id}/photos            multipart "file" (image, max 6)
DELETE /{id}/photos/{media_id}
PUT    /{id}/voice             {provider, voice_id, language?}
POST   /quote                  {kind: sheet|look|image|video, ...} -> Quote
POST   /{id}/sheet             {source: description|photos, expected_usd, idempotency_key} -> Job
POST   /{id}/looks             {kind: outfit|style, change, name?, from_look_id?,
                               expected_usd, idempotency_key} -> Job
PUT    /{id}/looks/{look_id}   {name?, primary?: true}
DELETE /{id}/looks/{look_id}   (the last ready base look cannot go)
GET    /{id}/looks/{look_id}/file  the owner's copy of a private look
POST   /create                 {mode: image|video, prompt, aspect, duration?,
                               resolution?, quality?, looks?, line?,
                               expected_usd, idempotency_key} -> Job
GET    /jobs                   {jobs:[Job]} ?kinds=&story_id=&limit=30
GET    /jobs/{id}              Job (advanced when due)
DELETE /jobs/{id}              finished jobs only; gallery items stay
```

Job = `{id, kind, status, prompt, inputs, quote, estimated_usd, usd_spent,
result, error, character_id, look_id, story_id, shot_id, created_at,
completed_at}`. A video's spoken line is a My Assets voice recorded on its
own: the quote includes it, `usd_spent` does not.

Stories (`/api/characters/stories`, mounted before the character routes):

```
GET    ""                      {stories:[StorySummary]} ?archived=false
POST   ""                      {idea, format, aspect, target_seconds, cast_ids, title?}
GET    /{id}                   Story
PATCH  /{id}                   {title?, is_archived?, narrator?}
DELETE /{id}
POST   /{id}/messages          {message} -> {reply, tools_used, story}  409 busy, 503
PUT    /{id}/plan              {plan, expected_version} (manual edits)
POST   /{id}/quote             {step: shots|stitch|music, shot_ids?, music?, mood?,
                               video_model?, resolution?} -> Quote
POST   /{id}/produce           {shot_ids?, expected_usd, idempotency_key,
                               video_model?, resolution?} -> {jobs, story, warnings}
POST   /{id}/stitch            {expected_usd, idempotency_key, music?, music_level?}
POST   /{id}/music             {mood, expected_usd, idempotency_key} -> Job
PUT    /{id}/music             {asset_id}
DELETE /{id}/music
```

Story carries the plan with each shot's job merged in, `stitch_job`,
`music`, `music_job`, `music_moods`, `video_models`, `video_model_default`,
`video_resolution_default`, `busy`, `turns_used` and `usd_spent`.

## Director (`services/characters/director.py`)

A LiteLLM tool loop. The model is the default from Settings
(`storyscript.llm.resolve_model`), then the backup model
(`litellm_client.resolve_fallback_model`) when the first fails. Each turn
replays the last 12 chat messages from `character_story.messages`, sends the
plan in the instructions and offers the tools as OpenAI function schemas
built from their signatures and docstrings. Sync `litellm.completion` runs in
the threadpool, at most 12 model calls per turn; the last call gets no
tools, so it answers in words. Tools never spend money: they read the cast
and edit the plan. Server-owned shot fields are carried over from the stored
plan by shot id after every turn. No model set answers 503 with "The
director needs a language model. Add one in Settings, under API keys."

Instructions teach micro drama craft: a hook in the first two seconds, one
conflict, a turn or reveal, a cliffhanger last shot; shots a video model can
film (one action and one camera move, 2 to 15 s, at most three tagged
characters, about 2.5 spoken words a second); every prompt names the shot
size and camera, the place, the light and the action, and tags the cast by
@handle.

Tools: `get_cast`, `get_plan`, `set_story`, `add_shot`, `update_shot`,
`delete_shot`, `move_shot`, `set_narrator`.

## Checklist

- Ownership on every read and write; ids, never URLs, from the browser.
- Consent and block reasons (`faceless.consent.require_can_generate`) on
  every generation that includes a character.
- `expected_usd` and idempotency keys on every step that spends money; the
  hourly rate and at most 6 unfinished jobs per user.
- SQLite: no write held across a provider call; claims by atomic UPDATE.
- Provider and library errors are logged; users see fixed sentences.
- Tests stub every provider: real calls through this port are unproven
  until run against real keys.
