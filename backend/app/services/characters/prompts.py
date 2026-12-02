"""Prompts of /characters (docs/CHARACTERS.md, "Prompts").

Handles: find_handles() reads the @tags of a prompt; resolve_cast() turns them
into the user's characters and replaces each tag with the character's name,
so a model never sees an @handle.

Sheets: one 16:9 image with three panels (headless front, back with the head,
chest-up face) on an evenly exposed 18% gray backdrop with soft, shaped
light, from a description (text to image) or from photos (edit model). Looks
rebuild the same sheet from a base sheet with only the wardrobe or the art
style changed. The layout, the light and the style clauses come from the
persona (persona.py).

Locations and props: a location sheet shows the place itself in its own
light (wide view, reverse view, detail, empty of people); a prop sheet is a
turnaround of the object on the same gray backdrop (hero three-quarter,
front, back). Their "outfit" looks are variants (the same place at night, the
same object worn), and their art style looks redraw the place or the object.
Their names are left out of their own sheets, so no model paints the name on
a sign.

Scenes: each reference image gets one job and a list of what not to take from
it (characters first, then the location, then props); then the scene with
names instead of tags, the style, the exact number of people (the tagged
characters; a scene with none says nothing about people) and the no-collage,
no-text rules. Video prompts add the spoken line (Name says: "line") and a
CONTINUITY block.

Length: image prompts are capped at 4,000 characters and video prompts at
2,000. Only the user's scene text is trimmed to fit; the identity, the
reference roles, the line and the rules are never cut.
"""

from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.models.faceless import FacelessCharacter
from app.services.faceless.errors import InvalidRequest

from . import catalog, persona

IMAGE_PROMPT_MAX = 4000
VIDEO_PROMPT_MAX = 2000

# Parts of a sheet prompt, capped so a long description cannot push the
# prompt past IMAGE_PROMPT_MAX.
IDENTITY_MAX = 1800
MARKERS_MAX = 500
WARDROBE_MAX = 500
OUTFIT_MAX = 600  # an outfit look's change (validated to this length by jobs.py)
MAX_MARKERS = 12

NO_TEXT = "No text, labels, captions or watermark."
# Layout and light come from the persona (characters/persona.py).
SHEET_BACKGROUND = persona.SHEET_LIGHT
SHEET_LAYOUT = persona.SHEET_LAYOUT
SCENE_IMAGE_RULES = "One single frame, not a collage, grid or split screen. No text, no captions, no watermark."


# ---------------------------------------------------------------------------
# Handles
# ---------------------------------------------------------------------------

def find_handles(text: str) -> list[str]:
    """The @handles in ``text``: lowercased, unique, in order of appearance."""
    out: list[str] = []
    for match in catalog.MENTION_RE.finditer(text or ""):
        handle = match.group(1).lower()
        if handle not in out:
            out.append(handle)
    return out


def resolve_cast(db: Session, user_id: int, text: str) -> tuple[list, str]:
    """The user's characters tagged in ``text`` (in tag order) and the text
    with every @handle replaced by the character's name.

    Only the user's own characters are looked up; an unknown handle raises
    InvalidRequest. Archived or blocked characters are returned (the caller
    checks consent and archive state with a sentence of its own)."""
    handles = find_handles(text)
    if not handles:
        return [], _squash(text)
    rows = (
        db.query(FacelessCharacter)
        .filter(FacelessCharacter.user_id == user_id, FacelessCharacter.handle.in_(handles))
        .all()
    )
    by_handle = {(row.handle or "").lower(): row for row in rows}
    for handle in handles:
        if handle not in by_handle:
            raise InvalidRequest(f"No character is tagged @{handle} in your cast.", code="unknown_handle",
                                 extra={"handle": handle})

    def name_of(match: re.Match) -> str:
        return by_handle[match.group(1).lower()].name

    replaced = catalog.MENTION_RE.sub(name_of, text or "")
    return [by_handle[h] for h in handles], _squash(replaced)


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------

def _squash(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _sentence(text: str) -> str:
    """Text without a trailing full stop, so it can be placed before one."""
    return _squash(text).rstrip(" .;,")


def _cap(text: str, limit: int) -> str:
    text = _squash(text)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    return (cut[:space] if space > limit * 0.6 else cut).rstrip(" ,;")


def identity_parts(char) -> dict:
    """{identity, markers, wardrobe} of a character, from its bible.

    The bible written by /characters has identity, markers and wardrobe;
    older Faceless Studio bibles have canonical_description,
    distinguishing_features and outfit, which are read as the same thing."""
    bible = char.bible if isinstance(getattr(char, "bible", None), dict) else {}
    identity = ""
    for key in ("identity", "canonical_description", "description", "likeness_clause"):
        value = bible.get(key)
        if isinstance(value, str) and value.strip():
            identity = value
            break
    if not identity:
        identity = getattr(char, "notes", None) or ""

    raw = bible.get("markers")
    if not raw:
        raw = bible.get("distinguishing_features")
    if isinstance(raw, str):
        raw = re.split(r"[;\n]+", raw)
    markers: list[str] = []
    for item in raw or []:
        value = _sentence(item if isinstance(item, str) else str(item or ""))
        if value and value not in markers:
            markers.append(value)
        if len(markers) >= MAX_MARKERS:
            break

    wardrobe = bible.get("wardrobe")
    if not (isinstance(wardrobe, str) and wardrobe.strip()):
        wardrobe = bible.get("outfit") if isinstance(bible.get("outfit"), str) else ""
    return {"identity": _sentence(identity), "markers": markers, "wardrobe": _sentence(wardrobe or "")}


def _markers_text(markers: list[str]) -> str:
    return _cap("; ".join(markers), MARKERS_MAX)


def _join(parts: list[str]) -> str:
    return " ".join(p.strip() for p in parts if p and p.strip())


def _image_prompt(parts: list[str]) -> str:
    """A sheet or look prompt. The part caps keep it under the limit; the
    final cut is a guard only."""
    return _join(parts)[:IMAGE_PROMPT_MAX]


# ---------------------------------------------------------------------------
# Sheets and looks
# ---------------------------------------------------------------------------

def sheet_prompt(char, style_id: str | None) -> str:
    """The identity sheet from the character's description (text to image);
    a location's or prop's sheet for those elements."""
    element = catalog.element_of(char)
    if element != "character":
        return _set_sheet_prompt(char, element, style_id, photo_count=0)
    parts = identity_parts(char)
    identity = _cap(parts["identity"] or char.name, IDENTITY_MAX)
    markers = _markers_text(parts["markers"])
    wardrobe = _cap(parts["wardrobe"], WARDROBE_MAX)
    return _image_prompt([
        SHEET_LAYOUT,
        f"IDENTITY (described once, applies to all panels): {char.name}, {identity}." if identity != char.name
        else f"IDENTITY (described once, applies to all panels): {char.name}.",
        f"Identity markers, identical in every panel: {markers}." if markers else "",
        f"Wardrobe: {wardrobe}." if wardrobe else "",
        SHEET_BACKGROUND,
        f"Style: {catalog.style_clause(style_id)}.",
        NO_TEXT,
    ])


def _images_phrase(count: int) -> str:
    return "Image 1 is a photo" if count <= 1 else f"Images 1 to {count} are photos"


def photo_sheet_prompt(char, photo_count: int, style_id: str | None) -> str:
    """The identity sheet from the character's photos (edit model); a
    location's or prop's sheet from its photos for those elements."""
    element = catalog.element_of(char)
    if element != "character":
        return _set_sheet_prompt(char, element, style_id, photo_count=photo_count)
    parts = identity_parts(char)
    markers = _markers_text(parts["markers"])
    wardrobe = _cap(parts["wardrobe"], WARDROBE_MAX)
    identity = _cap(parts["identity"], IDENTITY_MAX)
    return _image_prompt([
        (f"{_images_phrase(photo_count)} of {char.name}: preserve the identity exactly, the same face, hair, "
         "skin tone, build and proportions."),
        SHEET_LAYOUT,
        f"IDENTITY (described once, applies to all panels): {identity}." if identity else "",
        f"Identity markers, identical in every panel: {markers}." if markers else "",
        f"Wardrobe: {wardrobe}." if wardrobe else "Wardrobe: the outfit worn in the photos.",
        SHEET_BACKGROUND,
        f"Style: {catalog.style_clause(style_id)}.",
        NO_TEXT,
    ])


# ---------------------------------------------------------------------------
# Location and prop sheets
# ---------------------------------------------------------------------------

PROP_NO_TEXT = "No labels, captions or watermark on the sheet, and no words on the object unless its description gives them."
LOCATION_PANELS = ("the wide establishing view from the entrance, the reverse view from the far side and the close "
                   "detail, from the same camera positions as the source, empty of people")
PROP_PANELS = "three-quarter hero view from slightly above, straight front view, straight back view"


def _set_sheet_prompt(char, element: str, style_id: str | None, *, photo_count: int) -> str:
    """A location sheet (wide, reverse, detail in the place's own light) or a
    prop turnaround (hero, front, back on the gray backdrop), from the
    description or, with ``photo_count`` photos, from the photos."""
    parts = identity_parts(char)
    identity = _cap(parts["identity"], IDENTITY_MAX)
    markers = _markers_text(parts["markers"])
    third = _cap(parts["wardrobe"], WARDROBE_MAX)
    medium = persona.SET_MEDIUM.get(style_id or "")
    medium = f"{medium}." if medium else ""
    if element == "location":
        source = (f"{_images_phrase(photo_count)} of this place: keep the place exactly, the same architecture, "
                  "layout, materials, colours and fixtures in the same positions. Leave out any people, vehicles "
                  "passing through and anything temporary in the photos.") if photo_count else ""
        return _image_prompt([
            medium,
            source,
            persona.LOCATION_SHEET_LAYOUT,
            f"Style of all three panels: {catalog.set_style_clause(style_id)}.",
            f"THE PLACE (described once, the same in all three panels): {identity}." if identity else "",
            f"Signature details, identical in every panel and in the same positions: {markers}." if markers else "",
            f"Its own light: {third}." if third else ("Its own light: the light of the photos." if photo_count else ""),
            persona.LOCATION_SHEET_LIGHT,
            NO_TEXT,
        ])
    source = (f"{_images_phrase(photo_count)} of this object: keep it exactly, the same shape, proportions, parts, "
              "materials, colours and markings. Leave out the hands, the background and everything else in the "
              "photos.") if photo_count else ""
    return _image_prompt([
        medium,
        source,
        persona.PROP_SHEET_LAYOUT,
        f"Style of all three panels: {catalog.set_style_clause(style_id)}.",
        f"THE OBJECT (described once, identical in all three panels): {identity}." if identity else "",
        f"Signature details, identical in every panel: {markers}." if markers else "",
        f"Materials and finish: {third}." if third else "",
        persona.PROP_SHEET_LIGHT,
        PROP_NO_TEXT,
    ])


def _source_sheet(char, base: bool) -> str:
    word = catalog.element_word(catalog.element_of(char))
    return f"Image 1 is the {'base ' if base else ''}{word} reference sheet of {char.name}."


def _variant_prompt(char, element: str, change: str, style_id: str | None, *, base: bool) -> str:
    """The same place or object at another time, in other weather or in
    another state (a location's or prop's "outfit" look)."""
    markers = _markers_text(identity_parts(char)["markers"])
    change = _sentence(_cap(change, OUTFIT_MAX))
    if element == "location":
        keep = ("the same architecture, layout, materials and fixtures"
                + (f", and {markers}" if markers else "") + ", all in the same positions")
        return _image_prompt([
            _source_sheet(char, base),
            f"Keep the place exactly: {keep}.",
            f"Only this changes: {change}.",
            f"Rebuild the same three-panel sheet: {LOCATION_PANELS}.",
            f"Style: {catalog.set_style_clause(style_id)}.",
            NO_TEXT,
        ])
    keep = "the same shape, proportions and parts" + (f", and {markers}" if markers else "")
    return _image_prompt([
        _source_sheet(char, base),
        f"Keep the object exactly: {keep}.",
        f"Only this changes: {change}.",
        f"Rebuild the same three-panel sheet with {persona.PROP_LOOK_LIGHT}: {PROP_PANELS}.",
        f"Style: {catalog.set_style_clause(style_id)}.",
        PROP_NO_TEXT,
    ])


def _set_style_look_prompt(char, element: str, style_id: str, *, base: bool) -> str:
    """A location or prop redrawn in another art style."""
    markers = _markers_text(identity_parts(char)["markers"])
    label = catalog.style_label(style_id).lower()
    noun = "place" if element == "location" else "object"
    if style_id == "photoreal":
        medium = (f"Render it as a real photograph of a real {noun}: true materials with real texture, nothing "
                  "drawn, painted or modelled is left from the source.")
    else:
        surfaces = ("the walls, floor, materials, fixtures and the light" if element == "location"
                    else "every material, edge, marking and the backdrop")
        medium = (f"Every surface, {surfaces}, is rendered entirely as {label}; nothing photographic or from the "
                  "source's rendering is left.")
    if element == "location":
        keep = ("the same layout, architecture and fixtures" + (f", {markers}" if markers else "")
                + ", all in the same positions, and the same colours")
        panels = f"Rebuild the same three-panel sheet: {LOCATION_PANELS}."
    else:
        keep = "the same shape, proportions and parts" + (f", {markers}" if markers else "") + ", and the same colours"
        panels = f"Rebuild the same three-panel sheet with {persona.PROP_LOOK_LIGHT}: {PROP_PANELS}."
    return _image_prompt([
        _source_sheet(char, base),
        f"Redraw the whole sheet of {char.name} in a completely different art style: {label}.",
        medium,
        f"Keep it unmistakably the same {noun}: {keep}.",
        panels,
        f"Style: {catalog.set_style_clause(style_id)}.",
        NO_TEXT if element == "location" else PROP_NO_TEXT,
    ])


def outfit_look_prompt(char, change: str, style_id: str | None, *, base: bool = True) -> str:
    """A new wardrobe on the same identity (edit model, Image 1 = the source
    sheet); a variant of a location or prop for those elements."""
    element = catalog.element_of(char)
    if element != "character":
        return _variant_prompt(char, element, change, style_id, base=base)
    markers = _markers_text(identity_parts(char)["markers"])
    keep = f"the same face, {markers}, the same build and proportions" if markers else \
        "the same face and hair, the same build and proportions"
    return _image_prompt([
        _source_sheet(char, base),
        f"Preserve the identity exactly: {keep}.",
        "Only the wardrobe changes.",
        (f"Rebuild the same three-panel sheet with {persona.LOOK_LIGHT}: full body front view with the "
         "head out of frame, full body back view with the head and hair, chest-up close-up of the face."),
        f"Wardrobe: {_sentence(_cap(change, OUTFIT_MAX))}.",
        f"Style: {catalog.style_clause(style_id)}.",
        NO_TEXT,
    ])


def style_look_prompt(char, style_id: str, *, base: bool = True) -> str:
    """The same identity in another art style (edit model, Image 1 = the source sheet).

    The edit model keeps the source's rendering unless told plainly to
    replace all of it ("translate into watercolor" came back as a photo with
    paper grain, measured 2026-12-02), so the prompt redraws every surface
    and keeps only the identity and the wardrobe."""
    element = catalog.element_of(char)
    if element != "character":
        return _set_style_look_prompt(char, element, style_id, base=base)
    markers = _markers_text(identity_parts(char)["markers"])
    label = catalog.style_label(style_id).lower()
    keep = (f"the same face shape, {markers}, the same hair colour and cut, build and proportions"
            if markers else "the same face shape, hair colour and cut, build and proportions")
    if style_id == "photoreal":
        medium = ("Render it as a real photograph of a real person: true skin, hair and fabric, nothing drawn, "
                  "painted or modelled is left from the source.")
    else:
        medium = (f"Every surface, the skin, hair, eyes, fabric and the backdrop, is rendered entirely as "
                  f"{label}; nothing photographic or from the source's rendering is left.")
    return _image_prompt([
        _source_sheet(char, base),
        f"Redraw the whole sheet of {char.name} in a completely different art style: {label}.",
        medium,
        f"Keep {char.name} unmistakably the same person: {keep}, and the same wardrobe in the same colours.",
        (f"Rebuild the same three-panel sheet with {persona.LOOK_LIGHT}: full body front view with the head "
         "out of frame, full body back view with the head and hair, chest-up close-up of the face."),
        f"Style: {catalog.style_clause(style_id)}.",
        NO_TEXT,
    ])


# ---------------------------------------------------------------------------
# Scenes
# ---------------------------------------------------------------------------

def _elements(names: list[str], elements: list[str] | None) -> list[str]:
    """The element of each name (every name a character when not given)."""
    if not elements:
        return ["character"] * len(names)
    if len(elements) != len(names):
        raise ValueError("one element per name")
    return [e if e in catalog.ELEMENTS else "character" for e in elements]


def reference_roles(names: list[str], elements: list[str] | None = None) -> list[str]:
    """One job per reference image, and what not to take from it."""
    roles = []
    for i, (name, element) in enumerate(zip(names, _elements(names, elements)), start=1):
        if element == "location":
            roles.append(
                f"Image {i} is the location sheet of {name}: the scene takes place here. Use it for the place "
                "itself, its architecture, layout, materials, fixtures and colours; take nothing else from it, not "
                "the panel layout or its camera angles.")
        elif element == "prop":
            roles.append(
                f"Image {i} is the prop sheet of {name}: use it for that object's exact shape, materials, colours "
                "and markings only; take nothing else from it, not the gray background, the panel layout or the "
                "three views.")
        else:
            roles.append(
                f"Image {i} is the character sheet of {name}: use it for {name}'s face, hair, body and outfit "
                "only; take nothing else from it, not the gray background, the panel layout or the poses.")
    return roles


def _cast_names(names: list[str], elements: list[str] | None) -> list[str]:
    return [n for n, e in zip(names, _elements(names, elements)) if e == "character"]


def _scene_style(names: list[str], elements: list[str] | None, style_id: str | None) -> str:
    """The character style clause, or the places-and-objects clause when no
    character is tagged."""
    if _cast_names(names, elements):
        return catalog.style_clause(style_id)
    return catalog.set_style_clause(style_id)


def _people(names: list[str]) -> str:
    n = len(names)
    listed = names[0] if n == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"
    return f"exactly {n} {'person' if n == 1 else 'people'} ({listed})"


def spoken_line(name: str, text: str, delivery: str | None = None) -> str:
    """Name says: "line" (or Name says, delivery: "line")."""
    line = _squash(text).replace('"', "'")
    delivery = _sentence(delivery or "")
    return f'{name} says, {delivery}: "{line}"' if delivery else f'{name} says: "{line}"'


def fit_scene(fixed: list[str], scene: str, cap: int, *, scene_index: int) -> str:
    """Join ``fixed`` with the scene inserted at ``scene_index``, trimming
    only the scene so the whole stays within ``cap`` characters."""
    scene = _squash(scene)
    fixed_text = _join(fixed)
    label = "Scene: "
    room = cap - len(fixed_text) - len(label) - 2  # two joining spaces
    if room <= 0:
        # The fixed parts alone reach the cap (never with the catalog limits);
        # the scene is dropped rather than a role or a rule.
        return fixed_text[:cap]
    if len(scene) > room:
        scene = _cap(scene, room)
    parts = list(fixed)
    parts.insert(scene_index, f"{label}{_sentence(scene)}." if scene else "")
    return _join(parts)[:cap]


def scene_image_prompt(names: list[str], scene: str, style_id: str | None,
                       elements: list[str] | None = None) -> str:
    """A scene image over the tagged sheets (edit model). ``elements`` gives
    the element of each name (all characters when left out)."""
    roles = reference_roles(names, elements)
    cast = _cast_names(names, elements)
    fixed = [
        *roles,
        f"Style: {_scene_style(names, elements, style_id)}.",
        f"The image shows {_people(cast)}." if cast else "",
        SCENE_IMAGE_RULES,
    ]
    return fit_scene(fixed, scene, IMAGE_PROMPT_MAX, scene_index=len(roles))


def scene_video_prompt(names: list[str], scene: str, style_id: str | None, line: dict | None = None,
                       elements: list[str] | None = None) -> str:
    """A scene video over the tagged sheets (H3 Max reference to video).
    ``line`` is {name, text, delivery?} for a spoken line; ``elements`` gives
    the element of each name (all characters when left out)."""
    roles = reference_roles(names, elements)
    kinds = _elements(names, elements)
    cast = _cast_names(names, elements)
    keep = []
    if cast:
        keep.append("the same outfits, hair and accessories as the references")
    if "location" in kinds:
        keep.append("the same place, layout and fixtures as its location sheet")
    if "prop" in kinds:
        keep.append("each prop exactly as on its sheet")
    if cast:
        keep.append(_people(cast))
    keep.append("no text, captions or subtitles")
    fixed = [
        *roles,
        f"Style: {_scene_style(names, elements, style_id)}.",
        spoken_line(line["name"], line["text"], line.get("delivery")) if line else "",
        "CONTINUITY: " + "; ".join(keep) + ".",
    ]
    return fit_scene(fixed, scene, VIDEO_PROMPT_MAX, scene_index=len(roles))


_IMAGE_ROLE_RE = re.compile(r"\bImage (\d+) is the ")


def seedance_refs(prompt: str) -> str:
    """A scene video prompt with each reference named the way Seedance 2.5
    names them ("@Image1 is the character sheet of Zara")."""
    return _IMAGE_ROLE_RE.sub(lambda m: f"@Image{m.group(1)} is the ", prompt or "")


def with_reference_voice(prompt: str, name: str) -> str:
    """Seedance 2.5: the spoken line is voiced in the reference audio @Audio1."""
    return _join([prompt, f"{name} speaks the line in the voice of @Audio1, word for word, lip synced to it."])
