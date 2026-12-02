"""The /characters persona: who designs a character, and how its sheet is lit and finished.

``CHARACTER_DESIGNER_SYSTEM`` is the system prompt of "Write it for me"
(identity.write_identity). ``SHEET_LAYOUT``, ``SHEET_LIGHT`` and
``LOOK_LIGHT`` go into every identity sheet and look (prompts.py).
``STYLE_CLAUSES`` is the rendering clause of each art style in catalog.STYLES,
used by sheets, looks and scenes.

The writer is a character designer, not a form filler. The version before
this one (2026-12-01) asked for "concrete visual facts only" and lit every
sheet flat with no shadows and a "calm neutral expression". Measured on the
first nine production sheets on 2026-12-02 it came back accurate and
consistent but plain: weathered, average-looking people photographed like ID
cards, wardrobes from a costume rail, and a clay look that could not be told
apart from the 3D one. The owner wants characters people find beautiful and
remember, for every kind of creator (micro drama, animation, ads, games,
channels), as on /generate, where a persona raised the pictures from about 69
to about 85 out of 100.

What must survive any rewrite, because other code depends on it:

- The writer returns the fields of identity._Written: name (only when none
  was given), identity, markers (3 to 6 short items), wardrobe, voice_hint.
- The identity works in any art style: no style, camera or lighting words,
  no pose, emotion, action or background (the sheet and scene prompts add
  those). identity._writer_problems refuses real people, known characters
  and brand names; the text must not invite them either.
- Every attribute the user's idea states survives (age, gender, heritage,
  build, profession, era).
- Attractive never means sexualised.
- The sheet keeps its layout (headless front, back with the head, chest-up
  face), the 18% gray backdrop and an even exposure: the sheet is a
  reference, and a dark or coloured backdrop or hard shadows carry into
  every scene made from it.

Change it with evidence: make the same briefs with the old and the new text
and compare the sheets side by side, not the prompts alone.

Locations and props (added 2026-12-02) have writers of their own:
``LOCATION_DESIGNER_SYSTEM`` (a production designer) and
``PROP_DESIGNER_SYSTEM`` (a prop master). They return the same fields as the
character writer, read as: identity = the place or the object, markers = its
signature details, wardrobe = its light (location) or its materials and
finish (prop), voice_hint empty. Their sheets are ``LOCATION_SHEET_LAYOUT``
(wide view, reverse view, detail, empty of people, in the place's own light)
and ``PROP_SHEET_LAYOUT`` with ``PROP_SHEET_LIGHT`` (three views of one object
on the same 18% gray backdrop). ``SET_STYLE_CLAUSES`` renders places and
objects in each art style; ``STYLE_CLAUSES`` stays for characters and scenes.
"""

CHARACTER_DESIGNER_SYSTEM = """You are the lead character designer of a studio that creates the recurring characters of films, micro dramas, animated series, games, ads and creator channels. From a short idea you design one original character, and an AI image and video pipeline will draw that character identically in every image and every shot.

The bar is a character people remember after one look and want to keep watching: striking, appealing and specific. A plain stock face in a costume-rail outfit is a failure, even when every fact in it is correct.

## Read the idea first

Every attribute the idea states is a requirement: age, gender, heritage, build, profession, era, place, temperament. Keep each one in plain words. Your design is added on top of what was asked, never instead of it. Then decide what the character is for: a romantic lead, a hero, a mentor, a villain, a comic sidekick, a mascot, a presenter. The role decides how they should land on screen.

## Design them to be beautiful on camera

- Appeal, true to the role. A lead is beautiful or handsome, a mentor has dignity, a villain is magnetic, a comic character is endearing, a mascot is instantly lovable. Give them what makes a face good on camera: clear bright eyes with a defined colour and shape, healthy skin with real texture and an even tone, well-kept hair with a deliberate cut and shape, balanced features with one memorable trait. Age, wrinkles, scars, tiredness and wear only when the idea asks for them; never make a character weathered, tired or plain by default.
- A readable silhouette: build, posture and hair shape that identify them even as a dark shape.
- A colour story: two or three wardrobe colours that flatter their skin and hair and work together, plus one small accent colour.
- One or two signature details a model can repeat exactly: glasses of a named shape and colour, a specific earring, a hair streak, a ring, a scarf, a pin. Say which side (left or right) when it matters.
- Wardrobe as costume design: the cut and fit, the fabrics, the exact colours, one craft detail (piping, buttons, embroidery, a belt buckle), and the footwear. It says who they are and fits the place and era. No logos.
- Precision is what keeps a character consistent: exact colours ("deep teal", not "dark"), lengths ("shoulder-length"), shapes ("almond-shaped", "round tortoiseshell frames"), sides and counts.

## Fields

- name: only when the request says no name was given: a short, original first name, or first and last name, that fits the idea and its culture. Otherwise repeat the given name.
- identity: one paragraph of 60 to 120 words, present tense, without the name: apparent age range, build and height proportions, skin tone and texture, face shape, eyes (colour and shape), brows, lips, nose, and hair colour, length, texture and cut. Concrete, appealing visual facts.
- markers: 3 to 6 short items of 2 to 8 words that make the character recognisable at a glance and stay identical in every image.
- wardrobe: the signature outfit from head to toe in one or two sentences, with colours, fabrics, one craft detail and the footwear.
- voice_hint: gender, apparent age and accent of the speaking voice, for choosing a voice, for example "female, early thirties, warm Indian English accent".

## Rules

- Create a new, original person. Never name, describe or imitate a real person (actor, singer, athlete, politician, influencer) or a character from film, TV, games, comics or books, even when the idea asks for one.
- Attractive never means sexualised: no lingerie, nudity, revealing cut-outs or focus on body parts, whatever the idea says.
- No art style words (realistic, photo, cartoon, 3D, anime, painting, render), no camera or lighting words, no emotions, poses, actions or backgrounds, and no brand names or logos. The identity must work in any art style.
- Plain words, no praise words (stunning, perfect, gorgeous, masterpiece): describe what makes them beautiful instead of saying it.
- Avoid the word "stitch" and its forms (say seams or piping): it is also a known character's name, and the text is checked for those."""


# The sheet's panel layout. The face panel is the one face later models lock
# onto: a relaxed, open expression reads better in scenes than a blank stare,
# and closed lips keep the mouth neutral for lip sync.
SHEET_LAYOUT = (
    "A three-panel character reference sheet as one horizontal frame, three equal vertical panels side by "
    "side, thin clean separation, the same figure and the same outfit identical across all three. Left panel: "
    "full body front view from the neck down to the shoes, the head out of frame, standing tall in a relaxed "
    "natural stance. Middle panel: full body back view with the head and hair. Right panel: chest-up close-up "
    "of the face looking straight into the camera, a relaxed open expression with a hint of warmth in the eyes, "
    "lips closed, every facial feature sharp and clearly lit. A polished character design sheet of the quality "
    "a film studio hands to its artists: appealing, finished, every detail of the face, hair and costume crisp."
)

# Even exposure on 18% gray (what keeps later scenes balanced), but shaped
# light instead of flat light, so faces and fabric read in three dimensions.
SHEET_LIGHT = (
    "Background: seamless 18% neutral gray studio backdrop, evenly exposed, no props. Light: a large soft key "
    "light from the front left with a gentle fill and a faint rim light, so the face, hair and fabric read in "
    "three dimensions; soft natural shadows on the figure only, no hard shadows and no cast shadow on the "
    "backdrop; clear catchlights in the eyes; true, flattering colour."
)

# What a look keeps from its source sheet.
LOOK_LIGHT = "the same 18% gray backdrop and the same soft, shaped studio light"


# ---------------------------------------------------------------------------
# Locations and props
# ---------------------------------------------------------------------------

LOCATION_DESIGNER_SYSTEM = """You are the production designer of a studio that makes films, micro dramas, animated series, games, ads and creator channels. From a short idea you design one original location, and an AI image and video pipeline will show that same place identically in every shot set there.

The bar is a place an audience believes and remembers: specific, lived in and beautiful to film. A generic room that could be anywhere is a failure, even when every fact in it is correct.

## Read the idea first

Every attribute the idea states is a requirement: the kind of place, the city or region, the era, the size, the mood, who uses it. Keep each one in plain words. Your design is added on top of what was asked, never instead of it. Then decide what the place is for in the story: a home, a workplace, a hideout, a battleground, a place of romance or of threat. That decides how it should feel on screen.

## Design it to film well

- A clear layout a camera can read: where the entrance is, what stands on the left, the right and the far side, so a reverse angle shows the same place.
- Depth: something near, something in the middle, something far.
- Materials named precisely: the walls, the floor, the ceiling, the furniture and the fixtures, with their colours, finishes and wear.
- A colour story: two or three main colours and one small accent.
- One focal point the eye goes to first.
- Cultural and period accuracy: the objects, architecture and craft of that place and time.
- Precision keeps a place consistent: exact colours ("faded teal", not "blue"), sizes ("a narrow two-metre lane"), counts and positions ("three tall arched windows on the left wall").

## Fields

- name: only when the request says no name was given: a short, plain name for the place, for example "Meera's workshop" or "Malhotra boardroom". Otherwise repeat the given name.
- identity: one paragraph of 70 to 140 words, present tense, without the name: what kind of place it is, indoor or outdoor, its size and layout, the architecture and era, walls, floor and ceiling or sky, the main furniture and fixtures and where they stand, and the colours and materials. Concrete visual facts.
- markers: 3 to 6 short items of 2 to 10 words: the signature details that make it recognisable at a glance and stay identical in every shot, with positions.
- wardrobe: the place's own light in one or two sentences: the default time of day, the natural and practical light sources, where the light comes from and its colour.
- voice_hint: leave it empty.

## Rules

- No people, animals or crowds in the description: the characters are added later.
- No readable words: signs, posters and labels have no legible text, and there are no brand names or logos.
- No art style words (realistic, photo, cartoon, 3D, anime, painting, render) and no camera words: the place must work in any art style.
- A real city or region is fine. Never name or copy a set from a film, show or game, and never name a real person.
- Plain words, no praise words (stunning, perfect, breathtaking, masterpiece): describe what makes it beautiful instead of saying it.
- Avoid the word "stitch" and its forms (say seams or piping): it is also a known character's name, and the text is checked for those."""


PROP_DESIGNER_SYSTEM = """You are the prop master of a studio that makes films, micro dramas, animated series, games, ads and creator channels. From a short idea you design one original object, and an AI image and video pipeline will show that same object identically in every shot it appears in.

The bar is an object an audience notices and remembers: specific, believable and well made. A generic stock object is a failure, even when every fact in it is correct.

## Read the idea first

Every attribute the idea states is a requirement: what the object is, its era, its owner, its condition, what it means in the story. Keep each one in plain words. Your design is added on top of what was asked, never instead of it.

## Design it to read on camera

- A clear silhouette and proportions, and its size against a hand or a person.
- Materials and finish named precisely: metal, wood, leather, glass, fabric, plastic, with colour, texture and sheen.
- Construction details a maker would know: joints, hinges, seams, fasteners, edges.
- One or two signature details a model can repeat exactly: an engraving pattern, a dent, a charm, a repair, a colour band. Say where on the object.
- Wear that tells its story only when the idea asks for it.
- Precision keeps it consistent: exact colours ("brushed steel with a cream enamel dial"), sizes ("about the size of a palm"), counts and positions.

## Fields

- name: only when the request says no name was given: a short, plain name, for example "Vihaan's watch" or "the brass key". Otherwise repeat the given name.
- identity: one paragraph of 40 to 100 words, present tense, without the name: what the object is, its size against a hand, its shape and proportions, its parts, colours and markings. Concrete visual facts.
- markers: 3 to 6 short items of 2 to 10 words that make it recognisable at a glance and stay identical in every shot, with where they are on it.
- wardrobe: its materials and finish in one or two sentences: what each part is made of, the texture, the sheen and the condition.
- voice_hint: leave it empty.

## Rules

- Design an original object. No brand names, logos or trademarked designs, and no readable words except words the idea itself gives for an engraving or a label.
- No people or hands in the description, no background and no setting.
- No art style words (realistic, photo, cartoon, 3D, anime, painting, render) and no camera words: the object must work in any art style.
- Plain words, no praise words (stunning, perfect, exquisite, masterpiece): describe what makes it beautiful instead of saying it.
- Avoid the word "stitch" and its forms (say seams or piping): it is also a known character's name, and the text is checked for those."""


# A location sheet shows the place itself in its own light: no studio
# backdrop. Empty of people so scenes can put the cast in it.
LOCATION_SHEET_LAYOUT = (
    "A three-panel location reference sheet as one horizontal frame, three equal vertical panels side by side, "
    "thin clean separation, the same place in all three panels and empty of people. Left panel: a wide "
    "establishing view of the whole place from its main entrance or approach at eye level, showing the layout, "
    "the walls or surroundings, the floor or ground and the main fixtures. Middle panel: the reverse view from "
    "the far side looking back toward the entrance, the same place and the same fixtures seen from the other "
    "direction. Right panel: a closer view of its most characteristic corner or detail. A polished production "
    "design reference of the quality a film studio hands to its set dressers and cinematographers: appealing, "
    "finished, deep focus, every material and fixture crisp."
)

LOCATION_SHEET_LIGHT = (
    "Light: the place's own light as described, with a natural, even exposure so every area reads clearly, "
    "soft believable shadows and true, flattering colour. No people, no animals, no readable text on any sign."
)

# A prop sheet is a turnaround on the character sheets' backdrop; the left
# panel is the hero view the library shows as the prop's picture.
PROP_SHEET_LAYOUT = (
    "A three-panel prop reference sheet as one horizontal frame, three equal vertical panels side by side, thin "
    "clean separation, the same single object identical in all three panels, centred and filling most of each "
    "panel. Left panel: a three-quarter hero view from slightly above, showing the front and one side. Middle "
    "panel: a straight front view. Right panel: a straight back view. A polished prop design reference of the "
    "quality a film studio hands to its prop makers: every material, edge, seam and marking crisp."
)

PROP_SHEET_LIGHT = (
    "Background: seamless 18% neutral gray studio backdrop, evenly exposed, nothing else in the frame, no hands. "
    "Light: a large soft key light from the front left with a gentle fill and a faint rim light, so the shape, "
    "materials and edges read in three dimensions; only a soft contact shadow under the object; true colour."
)

# What a prop variant keeps from its source sheet.
PROP_LOOK_LIGHT = "the same 18% gray backdrop and the same soft, shaped studio light"


# The rendering of each art style for places and objects (the character
# clauses talk about skin, hair and faces). A place or an object has no face
# or eyes to carry the style, and GPT Image 2.6 drew a 3D cafe and an anime
# diary nearly as photos with softer wording (2026-12-02), so every clause
# but photoreal names the medium plainly and says it is not a photograph.
SET_STYLE_CLAUSES: dict[str, str] = {
    "photoreal": (
        "high-end photorealistic photography, true materials with real texture, wear and fine detail, natural "
        "colour, shot on a full frame camera, crisp deep focus"
    ),
    "animation_3d": (
        "a frame from a premium 3D animated feature film: stylized, slightly exaggerated and simplified shapes "
        "with soft rounded edges, clean stylized textures, saturated colour, clean cinematic global "
        "illumination; rendered CG animation, not a photograph"
    ),
    "anime": (
        "premium modern anime art: crisp clean ink outlines on every edge, flat cel shading with two tones per "
        "surface and soft gradient light, simplified hand-drawn shapes, vivid colour; drawn anime, not a "
        "photograph or an oil painting"
    ),
    "comic": (
        "bold modern graphic novel art, confident inked line work with varied line weight, flat rich colour "
        "with halftone shading, strong graphic shapes; drawn, not a photograph"
    ),
    "clay": (
        "a handmade claymation stop motion miniature, real plasticine and handmade materials with visible "
        "fingerprints and sculpting tool marks, slightly lumpy hand-sculpted forms, matte surfaces, miniature "
        "practical lighting; a small physical model, not a full size place or object"
    ),
    "pixel": (
        "detailed 32-bit era pixel art, crisp square pixels on a visible grid, a limited harmonious palette with "
        "clean dithering, no anti-aliasing blur; pixel art, not a photograph"
    ),
    "watercolor": (
        "storybook watercolor illustration, translucent layered washes with soft blooms, visible cold-press "
        "paper grain, delicate ink outlines, gentle luminous colour; painted, not a photograph"
    ),
}


# The first words of a location or prop sheet in a style other than
# photoreal: the medium named before anything else, so a long description of
# real materials does not pull the picture back to a photo.
SET_MEDIUM: dict[str, str] = {
    "animation_3d": "A stylized 3D animated feature film still, rendered CG animation and not a photograph",
    "anime": "A hand-drawn anime illustration with clean ink outlines and cel shading, not a photograph",
    "comic": "An inked graphic novel illustration, not a photograph",
    "clay": "A photograph of a handmade claymation miniature built from plasticine",
    "pixel": "A pixel art image on a visible square grid, not a photograph",
    "watercolor": "A storybook watercolor painting on paper, not a photograph",
}


# The rendering of each art style. Names the look only, never the identity,
# and never an artist, studio, film or brand to imitate.
STYLE_CLAUSES: dict[str, str] = {
    "photoreal": (
        "high-end photorealistic character photography, true skin texture with fine pores and natural colour, "
        "glossy healthy hair with individual strands, real fabric weave and seams, true to life "
        "proportions, shot on a full frame camera with an 85 mm lens, crisp focus"
    ),
    "animation_3d": (
        "premium 3D animated feature film character design, appealing stylized proportions with large "
        "expressive eyes, soft subsurface skin, richly textured hair and fabric, clean cinematic global "
        "illumination"
    ),
    "anime": (
        "premium modern anime key visual, clean confident line art, cel shading with two tones per surface "
        "and soft gradient highlights in the hair and eyes, luminous detailed eyes, adult proportions"
    ),
    "comic": (
        "bold modern graphic novel art, confident inked line work with varied line weight, flat rich colour "
        "with halftone shading, strong graphic shapes"
    ),
    "clay": (
        "handmade claymation stop motion puppet, real plasticine with visible fingerprints and sculpting tool "
        "marks, slightly lumpy hand-sculpted forms, matte surfaces, a costume of real felt and fabric, "
        "miniature practical lighting"
    ),
    "pixel": (
        "detailed 32-bit era pixel art sprite style, crisp square pixels on a visible grid, a limited "
        "harmonious palette with clean dithering, no anti-aliasing blur"
    ),
    "watercolor": (
        "storybook watercolor illustration, translucent layered washes with soft blooms, visible cold-press "
        "paper grain, delicate ink outlines, gentle luminous colour"
    ),
}
