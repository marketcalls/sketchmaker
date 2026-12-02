"""Constants of /characters (docs/CHARACTERS.md): styles, models, limits, presets.

Prices are never here: every estimate reads app/services/pricing.py USD_COSTS keys.
"""

from __future__ import annotations

import re

from app.services.faceless import catalog as _fl_catalog

from .persona import SET_STYLE_CLAUSES, STYLE_CLAUSES

# ---------------------------------------------------------------------------
# Art styles. The clause goes into sheet, look and scene prompts; it names
# the rendering only, never the identity. The clauses are part of the
# persona (characters/persona.py).
# ---------------------------------------------------------------------------

STYLES: dict[str, dict[str, str]] = {
    "photoreal": {"label": "Photoreal", "prompt": STYLE_CLAUSES["photoreal"]},
    "animation_3d": {"label": "3D animation", "prompt": STYLE_CLAUSES["animation_3d"]},
    "anime": {"label": "Anime", "prompt": STYLE_CLAUSES["anime"]},
    "comic": {"label": "Comic", "prompt": STYLE_CLAUSES["comic"]},
    "clay": {"label": "Clay", "prompt": STYLE_CLAUSES["clay"]},
    "pixel": {"label": "Pixel art", "prompt": STYLE_CLAUSES["pixel"]},
    "watercolor": {"label": "Watercolor", "prompt": STYLE_CLAUSES["watercolor"]},
}
DEFAULT_STYLE = "photoreal"


def style_clause(style_id: str | None) -> str:
    return STYLES.get(style_id or "", STYLES[DEFAULT_STYLE])["prompt"]


def style_label(style_id: str | None) -> str:
    return STYLES.get(style_id or "", STYLES[DEFAULT_STYLE])["label"]


def set_style_clause(style_id: str | None) -> str:
    """The art style worded for places and objects (location and prop sheets,
    and scenes with no character in them)."""
    key = style_id if style_id in SET_STYLE_CLAUSES else DEFAULT_STYLE
    return SET_STYLE_CLAUSES[key]


# Looks: one tap presets. Outfit presets are wardrobe sentences; style
# presets are style ids from STYLES.
OUTFIT_PRESETS: list[dict[str, str]] = [
    {"label": "Evening wear", "change": "an elegant black satin evening outfit with matching polished shoes"},
    {"label": "Smart casual", "change": "a relaxed beige linen blazer over a white tee, charcoal trousers and white sneakers"},
    {"label": "Summer", "change": "a light sage green linen summer outfit with flat tan sandals"},
    {"label": "Winter", "change": "a long camel wool coat over a cream knit sweater, a chunky gray scarf, leather gloves and tall brown boots"},
    {"label": "Business", "change": "a tailored navy business suit with a crisp white shirt and dark leather shoes"},
    {"label": "Sportswear", "change": "a fitted charcoal athletic set with a light zip jacket and running shoes"},
    {"label": "Traditional Indian", "change": "a richly embroidered traditional Indian outfit in deep maroon and gold with matching footwear"},
]
STYLE_PRESETS: list[str] = ["anime", "animation_3d", "comic", "clay", "pixel", "watercolor", "photoreal"]

# ---------------------------------------------------------------------------
# Elements: the library holds characters, locations and props (one table,
# faceless_character.element; None reads as character). Locations and props
# have handles, sheets, looks and photos like characters, but no voice and no
# real person consent. Their "outfit" looks are variants: the same place or
# object at another time, in other weather or in another state.
# ---------------------------------------------------------------------------

ELEMENTS: dict[str, dict[str, str]] = {
    "character": {"label": "Character", "plural": "Characters"},
    "location": {"label": "Location", "plural": "Locations"},
    "prop": {"label": "Prop", "plural": "Props"},
}
DEFAULT_ELEMENT = "character"


def element_of(char) -> str:
    """The element of a library row: character, location or prop."""
    value = getattr(char, "element", None) if not isinstance(char, dict) else char.get("element")
    return value if value in ELEMENTS else DEFAULT_ELEMENT


def element_label(element: str | None) -> str:
    return ELEMENTS.get(element or "", ELEMENTS[DEFAULT_ELEMENT])["label"]


def element_word(element: str | None) -> str:
    """The lower case noun of an element, for sentences ("location")."""
    return element_label(element).lower()


VARIANT_PRESETS: dict[str, list[dict[str, str]]] = {
    "location": [
        {"label": "Night", "change": "at night, lit only by its own practical lights: lamps, signs and windows, with deep shadows between them"},
        {"label": "Golden hour", "change": "in the last hour of sunlight, low warm sun raking across it and long soft shadows"},
        {"label": "Rain", "change": "during steady rain: wet reflective surfaces, rain on every window and opening, cool overcast light"},
        {"label": "Festive", "change": "decorated for a celebration with marigold garlands, string lights and small oil lamps, warm glowing light"},
        {"label": "Abandoned", "change": "years later and abandoned: dust, cobwebs, peeling paint, broken fixtures, light through the gaps"},
    ],
    "prop": [
        {"label": "Worn", "change": "heavily used and aged: scratches, scuffs, faded colours and worn edges"},
        {"label": "Brand new", "change": "brand new and pristine, every surface clean and unmarked"},
        {"label": "Damaged", "change": "damaged: cracked, dented and chipped in places, still clearly the same object"},
        {"label": "Open", "change": "opened up to show its inside, with the inner parts and details visible"},
    ],
}

# ---------------------------------------------------------------------------
# Models. Sheets and looks use GPT Image 2.5 (photoreal faces, fine detail,
# the closest to the GPT Image 2 of the reference workflow). Scene images
# default to Nano Banana 2.1 edit (fast, up to 14 references).
# ---------------------------------------------------------------------------

SHEET_T2I_MODEL = "openai/gpt-image-2.5/sunburst/text-to-image"
SHEET_EDIT_MODEL = "openai/gpt-image-2.5/sunburst/edit"
SHEET_RESOLUTION = "2k"
SHEET_ASPECT = "16:9"
# Art style looks redraw the whole sheet in another medium. GPT Image 2.6
# (the SaaS's successor of 2.5) edit keeps the source's rendering (a watercolor look came back as a photo
# with paper grain); Nano Banana 2.1 edit changes the medium and keeps the
# identity (measured 2026-12-02 on watercolor, clay and anime looks).
# Outfit looks stay on SHEET_EDIT_MODEL, which holds the face best.
STYLE_LOOK_MODEL = "google/nano-banana-2.1/edit"

SCENE_IMAGE_MODELS: dict[str, str] = {
    "fast": "google/nano-banana-2.1/edit",
    "detailed": "openai/gpt-image-2.5/sunburst/edit",
}
DEFAULT_IMAGE_QUALITY = "fast"
SCENE_IMAGE_RESOLUTION = "2k"

# Video: MiniMax H3 Max reference-to-video, the low cost family, with native
# sound. A spoken line is pinned with target_audio_url (lip synced).
VIDEO_FAMILY = "h3-max"
VIDEO_ENDPOINT = "minimax/h3-max/reference-to-video"
VIDEO_RESOLUTIONS = ["480p", "768p", "1080p"]
VIDEO_RESOLUTION_VALUES = {"480p": "480P", "768p": "768P", "1080p": "1080P"}
DEFAULT_VIDEO_RESOLUTION = "480p"
VIDEO_MIN_SECONDS = 2
VIDEO_MAX_SECONDS = 15
DEFAULT_VIDEO_SECONDS = 5
VIDEO_DURATION_CHOICES = [5, 10, 15]
# H3 Max reference tokens: 4,096 included per request, worst case 2,560 per
# image (5:2); the estimate uses the worst case and what lands is recorded on
# the tokens fal reports (pricing "video:h3-max:reference-1k-tokens").
VIDEO_TOKENS_INCLUDED = 4096
VIDEO_TOKENS_PER_IMAGE = 2560
VIDEO_TOKEN_KEY = "video:h3-max:reference-1k-tokens"

# The video models a scene video can be made with: Stories families
# (fal_client.STORY_VIDEO_MODELS) in reference-to-video mode. A request
# without video_model is H3 Max (the Create tab and older pages); story
# pages send their choice, Seedance 2.5 at 480p unless the user picks
# another. H3 Max pins a spoken line exactly (target_audio_url); Seedance
# 2.5 takes it as a reference audio (@Audio1) and voices the clip itself.
VIDEO_MODELS: dict[str, dict] = {
    "seedance-2.5": {
        "label": "Seedance 2.5",
        "endpoint": "bytedance/seedance-2.5/us/reference-to-video",
        "resolutions": ["480p", "720p", "1080p"],
        "min_seconds": 4,
        "line": "reference",
    },
    "h3-max": {
        "label": "MiniMax H3 Max",
        "endpoint": VIDEO_ENDPOINT,
        "resolutions": list(VIDEO_RESOLUTIONS),
        "min_seconds": VIDEO_MIN_SECONDS,
        "line": "pinned",
    },
}
STORY_VIDEO_MODEL = "seedance-2.5"      # what a story page starts on
STORY_VIDEO_RESOLUTION = "480p"


def video_model_of(value) -> str:
    """A known video model id; ValueError otherwise (None: H3 Max)."""
    if value in (None, ""):
        return VIDEO_FAMILY
    model = str(value).strip().lower()
    if model not in VIDEO_MODELS:
        raise ValueError(model)
    return model

ASPECTS = ["9:16", "16:9", "1:1"]
DEFAULT_ASPECT = "9:16"

# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------

MAX_CHARACTERS = 60            # active characters per user
MAX_LOOKS = 24                 # looks per character
MAX_PHOTOS = 6                 # reference photos per character
MAX_IMAGE_CHARACTERS = 4       # tagged characters in one scene image
MAX_VIDEO_CHARACTERS = 3       # tagged characters in one scene video
# Tagged locations and props: one place per scene, and few enough props that
# a video stays within H3 Max's 9 reference images (3 + 1 + 2 = 6) and an
# image within the edit models' inputs (4 + 1 + 3 = 8).
MAX_IMAGE_LOCATIONS = 1
MAX_IMAGE_PROPS = 3
MAX_VIDEO_LOCATIONS = 1
MAX_VIDEO_PROPS = 2


def tag_limits(kind: str) -> dict[str, int]:
    """{element: most tags} in one scene image ("image") or video (anything else)."""
    if kind == "image":
        return {"character": MAX_IMAGE_CHARACTERS, "location": MAX_IMAGE_LOCATIONS, "prop": MAX_IMAGE_PROPS}
    return {"character": MAX_VIDEO_CHARACTERS, "location": MAX_VIDEO_LOCATIONS, "prop": MAX_VIDEO_PROPS}


def order_tagged(rows: list) -> list:
    """Tagged rows in reference order: characters, then the location, then props
    (tag order kept within each), so the reference roles number them the same way."""
    rank = {"character": 0, "location": 1, "prop": 2}
    return sorted(rows, key=lambda r: rank[element_of(r)])


PROMPT_MAX = 2000
LINE_MAX = 300
DESCRIPTION_MAX = 4000
WORDS_PER_SECOND = 2.5         # spoken words a clip can hold per second
MAX_ACTIVE_JOBS = 6            # unfinished jobs per user
WRITE_PER_HOUR = 30            # free "Write it for me" calls per user and hour
JOBS_PER_HOUR = 120            # paid jobs per user and hour (abuse brake)

# Stories
STORY_FORMATS = {
    "micro_drama": "Micro drama",
    "animation": "Animated story",
    "story": "Short story",
    "ad": "Ad",
}
MAX_STORY_SHOTS = 24
STORY_TARGETS = [15, 30, 60, 90]
MAX_STORY_CAST = 6             # characters in a story's cast
MAX_STORY_SETS = 6             # locations and props in a story's cast, together
DIRECTOR_MESSAGE_MAX = 4000
STITCH_WIDTH_SHORT_SIDE = 720  # joined stories render at 720p

# Story music: one instrumental ElevenLabs Music track composed to the story's
# length (characters/music.py), kept in My Assets, mixed under the voices when
# the story is joined. The moods are Faceless Studio's (tempo and key
# included), without "template" and "none".
MUSIC_ENDPOINT = _fl_catalog.MUSIC_ENDPOINT
MUSIC_MOODS: list[dict] = [m for m in _fl_catalog.MUSIC_MOODS if m["id"] not in ("template", "none")]
MUSIC_MOOD_IDS = {m["id"] for m in MUSIC_MOODS}
DEFAULT_MUSIC_MOOD = {"micro_drama": "suspense", "animation": "playful", "story": "uplifting", "ad": "uplifting"}
MUSIC_MIN_SECONDS = 5
MUSIC_MAX_SECONDS = 600        # the provider's longest track
# A story whose length moved by more than this since its music was made is
# told the music no longer fits.
MUSIC_FIT_SLACK_SECONDS = 1.5
# Join mix: the music trim on top of the engine's leveling (dB).
MUSIC_LEVELS = {"low": -4.0, "medium": 0.0, "high": 3.0}
DEFAULT_MUSIC_LEVEL = "medium"

HANDLE_RE = re.compile(r"^[a-z0-9_]{2,30}$")
# An @tag inside prompt text: not preceded by a word character or another @.
MENTION_RE = re.compile(r"(?<![\w@])@([A-Za-z0-9_]{2,30})")


def handle_from_name(name: str) -> str:
    """A handle candidate from a display name ("Zara Khan" -> "zara_khan")."""
    base = re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")
    base = base[:30] or "character"
    return base if len(base) >= 2 else f"{base}_1"
