# Cast: the three example characters

Three casting lines written for H3's CHARACTER box (the sheet workflow appends *", clear natural skin"* itself). Every line names skin texture,
one distinguishing mark and real materials, because those are what the model renders instead of a smooth surface. The young woman is the
hard case for plastic skin and therefore the pack default; the grandmother and the fisherman carry the texture cues (lines, grey hair, sun
damage) that read as real at once. All three were made from these text lines with the pack (prompt only, no photo).

| Name | Role | CHARACTER line (copy into the sheet / creator workflow) |
|---|---|---|
| **Lena Novak** (pack default) | 24, a young European woman, spends a summer waiting tables at the harbour café | `Lena Novak, a beautiful 24-year-old European woman from the Czech Republic with an oval face, fair natural skin with visible fine pores, light freckles across the nose and cheeks and a tiny mole under the left eye, blue-grey eyes, long wavy light-brown hair with loose strands falling over one shoulder, no makeup except a little lip balm, a cream knitted sweater with visible wool texture over a white T-shirt, light-blue straight jeans and white canvas sneakers` |
| **Grace Okafor** | 71, a Black grandmother, runs the guesthouse by the harbour | `Grace Okafor, a 71-year-old Black woman of Nigerian descent, warm deep-brown skin with soft lines around the eyes and mouth, a few dark age spots on the cheeks, short tightly coiled silver-grey hair, round gold-rimmed reading glasses on a beaded chain, small gold stud earrings, a mustard-yellow cardigan with wooden buttons over a dark-green floral blouse, a long navy skirt and flat brown leather shoes` |
| **Taro Shimizu** | 61, a fisherman | `Taro Shimizu, a 61-year-old Japanese fisherman, stocky and broad-shouldered, deeply lined sun-weathered skin with age spots and broken capillaries on the cheeks and nose, short white stubble, thick grey eyebrows, narrow dark eyes, a faded orange rain jacket with cracked rubberised fabric over a grey wool sweater, dark work trousers, black rubber boots and a worn navy cap` |

## The files in `_inputs/`
| File | What | Made with |
|---|---|---|
| `Lena_portraits_2x.png`, `Grace_portraits_2x.png`, `Taro_portraits_2x.png` | portrait pair (front + three-quarter), 4032×2304 | H3R-CHARACTER-SHEET stage 1, preset *Casting portraits · 2 views*, prompt only, a 2× finish (an in-house sharpening step, not part of the pack) |
| `Lena_sheet_2x.png`, `Grace_sheet_2x.png`, `Taro_sheet_2x.png` | 6-view photo sheet, 4032×2304 | H3R-CHARACTER-SHEET stage 2, with the portrait pair in REF IMAGE 2, a 2× finish (an in-house sharpening step, not part of the pack) |
| `Lena_fullbody.png` | full body on a near-white studio backdrop | H3R-IMAGE, studio preset, 1:1 at 1.5x, seed 101, a 2× finish (an in-house sharpening step, not part of the pack) |

Copy them into ComfyUI's `input/` folder. The workflows load them by default: H3R-VIDEO, H3R-IMAGE, H3R-UPSCALE and H3R-UPSCALE-RTX4K use
`Lena_sheet_2x.png` (REF IMAGE 1) and `Lena_portraits_2x.png` (REF IMAGE 2); H3R-TURNAROUND uses `Lena_fullbody.png`. For Grace or Taro, pick
their files in the same loaders. Keep each sheet with its **own** portrait pair: a pair from another seed of the same person weakens the identity.

## Naming convention for your own renders
`<Name>_portraits` (the portrait pair), `<Name>_sheet` (the sheet), `<Name>_faces` (expressions); the 2× files end in `_2x`.

## Place
The WORLD presets are set in a small coastal town in rural Japan (`../workflows/PROMPT_PRESETS_PHOTOREAL.md` §3): the station taxi rank
at night (the VIDEO default), the harbour at dawn (Taro's boat), the café / convenience store (Lena's shift), Grace's guesthouse veranda.

See `LICENSE.txt`.
