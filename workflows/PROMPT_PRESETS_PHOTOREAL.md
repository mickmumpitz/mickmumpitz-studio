# Photoreal prompt presets for the H3R workflows

Same skeleton as the anime pack (STYLE + WORLD once, THIS SHOT per shot, `{STYLE}` / `{WORLD}` placeholders), rewritten for live-action. Positive prompts only: H3 is CFG-distilled, *"no X"* adds X. Every preset below describes what **is** there.

Sources of the wording: the realistic examples of the anime pack, the sheet fix "every panel … is a real camera photograph", and the common recipe against plastic skin (natural unretouched skin, visible fine pores, soft highlight roll-off, one large soft source, a named lens).

## 1. STYLE presets (VIDEO, IMAGE, UPSCALE)

**Live-action film (pack default)**
```
A real live-action film shot: a real camera photograph in motion with true-to-life detail, natural unretouched skin texture with visible fine pores, real hair strands and real eyes, real fabrics and materials, a sharp 35 mm cinema lens with real depth of field, one large soft key light with gentle fill and soft highlight roll-off, natural daylight and neutral, accurate colour. Every frame looks like footage from a Japanese independent film.
```

**Documentary / handheld**
```
Real handheld documentary footage shot on a 24 mm lens: natural unretouched skin with visible pores, real fabrics, available light only, slight camera sway, neutral accurate colour, the honest look of an observational documentary.
```

**Night exterior, cinema**
```
A real live-action night exterior on a 50 mm anamorphic cinema lens: real skin texture, sodium streetlights and neon signs as the only light sources, soft bloom on the practicals, shallow depth of field, deep clean blacks, neutral skin tones.
```

**Car interior, daylight (Shibuwaka shots 02, 03, 08)**
```
A real live-action shot inside a small Japanese kei car on a 35 mm lens: real skin with visible pores, real fabric seats and worn plastic trim, daylight through the windows with soft bounce from the dashboard, mild reflections on the glass, neutral accurate colour.
```

**Studio portrait (keyframes, IMAGE)**
```
A real studio photograph on an 85 mm lens: one large soft key light from the side with gentle fill, soft highlight roll-off on the skin, visible fine pores and individual hairs, real fabric weave, seamless grey backdrop, neutral accurate colour.
```

## 2. STYLE for CHARACTER-SHEET (pack default, revised: casting photo)
```
A casting photo sheet of a real person, shot on a digital cinema camera with a sharp 85 mm lens on a seamless light-grey studio backdrop: one large soft key light from 45 degrees above the left, gentle fill from the right, a soft highlight roll-off and a natural matte skin finish; natural unretouched skin with visible fine pores, slight redness and tonal variation, individual eyebrow hairs, real hair with separate soft strands, minimal makeup, a subtle natural asymmetry of the face; real cotton jersey with visible weave, real worn denim, real leather and metal; neutral accurate colour, real depth of field. Every panel, the head close-ups included, is a real camera photograph of a real living person; the reference pictures give only the build, hairstyle, outfit and accessories, translated into real life.
```
Changes vs the anime pack's *Realistic (photo)* preset: a **side key light** instead of "soft even light from the front and both sides" (flat frontal light is what made the shipped sheets waxy), **matte skin finish** against the sheen, pores / strands / weave named, and "build, hairstyle, outfit and accessories" instead of "outfit, hairstyle and accessories" so the skin is not asked to follow the drawing. The last sentence is still the anime pack's "real camera photograph" fix. The hidden templates of the H3R sheet also say *casting photo sheet … photographed … only the photographs* (the anime pack's *model sheet … drawn … drawings on paper* pulled toward illustration) and no longer preserve the references' "markings" (Ken's blush stripes).

**Casting portraits · 2 views** (SHEET box, stage 1 of the two-stage recipe)
```
Two panels side by side of identical size, separated by a thin black line, both head-and-shoulders portraits at identical scale.
LEFT: the face straight from the front with a calm neutral expression, eyes on the camera.
RIGHT: the head turned to a three-quarter view with a slight natural smile, eyes on the camera.
```

**Casting line for CHARACTER**: name, age, build, skin (weathered, freckled, lined: texture words give the model something to render), hair, one distinguishing mark (a scar, a crooked tooth), outfit with materials. The three cast lines in `examples/CAST.md` are the templates; the workflow appends *", clear natural skin"* itself.

## 3. WORLD presets (the new cast's town, `examples/CAST.md`)
**Station taxi rank at night (pack default)**
```
The taxi rank in front of the small station of a coastal town in rural Japan, late evening: two white taxis under the station canopy's fluorescent light, a shuttered kiosk, a drink vending machine glowing beside the entrance, wet asphalt reflecting the lights, a few parked bicycles and the dark harbour road beyond. Cool fluorescent light from the canopy, warm sodium streetlights further back, a soft sea breeze.
```
**Harbour at dawn**
```
A small fishing harbour in rural Japan just after sunrise: concrete quay, stacked crates and coiled rope, three small boats with peeling paint, gulls, low mist over flat grey water, the hills behind still in shadow. Soft cool overcast light, no hard shadows, wet surfaces.
```
**Convenience store, night**
```
A small real Japanese convenience store at 2 a.m.: bright even fluorescent light inside, glass front with posters, the counter with a hot-food case and a coffee machine, aisles of snacks, rain on the glass and an empty parking lot outside. Flat bright interior light with a cool tint, warm reflections on the floor.
```
**Rural street, midday (hard-light case, for tests)**
```
A quiet street on the edge of a small town in rural Japan at clear midday: small shops with weathered signboards, a row of drink vending machines, trimmed hedges, utility poles with cables across a hazy pale sky. Hard summer sunlight with short crisp shadows, heat haze over the asphalt.
```

## 4. Words that help and words that hurt
| Use | Avoid (gives plastic / uncanny faces) |
|---|---|
| natural unretouched skin texture, visible fine pores, individual eyebrow hairs | flawless, glowing, luminous, glass skin, wet, dewy |
| soft highlight roll-off, one large soft key light, gentle negative fill | hard double rim light, beauty light, ring light |
| a named lens and distance (35 mm medium shot, 85 mm portrait) | "8K", "ultra-detailed", "hyper-sharp" (over-sharpens) |
| minimal makeup, subtle expression asymmetry | perfect, symmetrical, model-like |
| the honest look of a documentary / an independent film | "cinematic masterpiece", "award-winning" |
| real fabrics with weave and wear | pristine, spotless |

Film grain, halation, gate weave: **not in the prompt** (in-model grain crawls between frames; it also costs the upscale). Add them in the grade (the Shibuwaka final used a DCTL + a grain plate at Overlay 15 %).

## 5. THIS SHOT skeleton (unchanged from the anime pack)
```
subject_definitions:
<Subject 1> is NAME in <Picture 1>, a real … (age, build, skin, hair, outfit).

summary:
[reference generation] WHAT HAPPENS, one sentence.

detailed_description:
{STYLE}

{WORLD}

[Shot 1] CAMERA (size, height, lens, movement). ACTION in order, with the timing.

overall_soundscape:
AMBIENCE and every sound in order.

non_diegetic_music:
N/A
```
Camera sizes that keep faces alive at 1344×768: close-up, medium close-up, medium shot. A wide shot with a face 60 px tall stays mushy at any output size (head-size-in-frame problem, HF #30, FaceRefine README) → cut to a closer shot or shoot the wide without a readable face.

## 6. Footnote: anime → real conversion (not used in this project; kept for one that starts from drawings)
With the Anime2Realsim__H3 LoRA (R4), video reference mode *Follow acting* with the anime clip as `<Video 1>`, then THIS SHOT:
```
subject_definitions:
<Video 1> is the anime clip to be recreated: WHAT HAPPENS, every cut listed with its time.
<Subject 1> is NAME in <Picture 1>, the real actor: …

summary:
[video editing + reference generation] LumiReal, natural photorealistic live-action style. Recreate the anime reference in a natural photorealistic live-action style, preserving the subjects, distinctive character features, pose, composition, clothing, objects, setting, lighting, and colour palette. The target video keeps the camera, timing and every movement of <Video 1>; the drawing becomes real footage of <Subject 1>.

retention_analysis:
<Video 1>: fully_preserved - camera, framing, motion, timing, lips.
<Subject 1>: attribute_transfer - the real look of <Picture 1> on the person of <Video 1>.
```
List every shot change (`[Shot 2] At 00:0X.XXX, …`): the LoRA author reports that cuts not described in the prompt stay anime.

## 7. Candid camera lines (tested: camera behaviour responds to wording, lens artefacts barely)
Put these in the `[Shot 1]` camera line of THIS SHOT. Cost: real motion blur and drifting focus lower the measurable skin texture (pores 12.6 -> 5-6) and the identity score (0.72 -> 0.65), because the face is genuinely softer and sometimes covered; the look is the gain.

**Handheld operator** (C1: the most "real footage" for the least damage; shake 3.2x the stock look)
```
Medium close-up at eye height on a 50 mm lens, handheld by an operator who walks and breathes: small natural camera shake and little reframes, focus that drifts slightly and catches up, natural motion blur on her quick head and hand movements, a 180-degree shutter.
```
**Fully candid** (C4: the handheld line plus imperfect framing; shake 5x, she drifts to the frame edge)
```
…, a 180-degree shutter; imperfect framing that lets her drift towards the edge of frame for a moment, half out of the light, caught between takes.
```
**Phone video** (C3: reads as a casual phone clip, deeper focus, flatter auto-exposure, but the shiniest face, sheen 176 vs 157). STYLE:
```
Real footage filmed on a phone by a friend: natural unretouched skin with visible pores, real hair and real fabrics, available light only, auto exposure that breathes slightly as she moves, a little handheld wobble, the honest look of a casual video someone shot that evening.
```
camera line:
```
Medium close-up at eye height, a phone held by a friend standing close, a little shaky, small reframes as she moves, natural motion blur on quick movements.
```
**Old lens wording** (C2: *old 35 mm lens wide open, soft corners, vignetting, halation, flares, colour fringing*) changes almost nothing in H3: one faint flare, a warmer shinier face. Lens character belongs in the grade.

---
## Correction note (later tests)
This note corrects the text above.
- §4 "Use" and §7 C3: wording like "filmed on a phone by a friend" or "the honest look of a casual video" is meta wording the model cannot see. Describe the visible phone-video traits instead: "handheld at arm's length, small jerky reframes, flat bright exposure, auto white balance that shifts with the light".
- The live-action preset's "natural daylight" fights night and interior scenes. Leave the light to the WORLD / scene look on night and interior shots.
