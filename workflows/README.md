# H3R: the MICKMUMPITZ H3 pack for photoreal people and live-action shots

Consistent, photoreal characters and short film shots with sound, made locally in ComfyUI with **MiniMax H3** (video) and
**MiniMax H3-Image** (stills). This is the live-action version of our free anime H3 pack: the same canvas layout and switches, retuned
for real skin, real light and real camera behaviour, plus new workflows for character packs, post looks and 360° locations.

> Let an AI agent do the setup: give Claude or ChatGPT the file **`AGENT_INSTALL.md`** and ask it to install everything.

## What's inside

| Workflow | What it does | Model |
|---|---|---|
| `H3R-CHARACTER-CREATOR` | **start here:** one identity photo (or just a description) in, a reference pack out: portrait pair, 2×4 character sheet, expression grid, each one native 5376×3072 render | H3-Image (ComfyUI ≥ 0.45) |
| `H3R-CHARACTER-SHEET` | the older sheet workflow on the video model: casting portraits, then a 6-view photo sheet | H3 Ref2VA |
| `H3R-IMAGE` | single photoreal pictures from an instruction + references: start frames, places, the full-body photo on white for a turnaround | H3 Ref2VA |
| `H3R-TURNAROUND` | a 360° orbit around one full-body photo on white | H3 Ref2VA + orbit LoRA |
| `H3R-VOICE` | voice lines from a description, then the same voice with a voice reference | H3 Ref2VA |
| `H3R-VIDEO` | **the shot generator:** references (sheet + portrait pair per person, two people max), voice line, audio / video reference, optional upscale | H3 Ref2VA |
| `H3R-UPSCALE` | an approved clip to 2688×1536: lanczos 2×, then a light H3 re-draw with the same prompt and references | H3 Ref2VA |
| `H3R-UPSCALE-RTX4K` | the same, then NVIDIA RTX Video Super Resolution to 3840×2160 (RTX card) | H3 Ref2VA |
| `H3R-UPSCALE-K6` | optional: any clip in, 2× out. Kandinsky 6 video upscaler (57 frames at a time, blended) → **H3R Detail Split** (shapes, colour and light from your clip, fine detail from the upscaler; detail 1.0 = the full detail, lower it for less flicker) → **H3R Detail Stabilizer** (bypassed; Ctrl+B) → video with the clip's sound | Kandinsky 6 VSR |
| `H3R-POST` | the look, on the CPU: H3R Color, halation, Pro-Mist diffusion, grain, optional iPhone ISP | none (H3R look nodes, in Mickmumpitz Nodes) |
| `H3R-360` (**beta**) | one picture of a place → a 360° panorama → straight camera views for your shots, so every shot of a scene shares one place | H3-Image + ERP LoRA (from Hugging Face) |

All files are named `261029_MICKMUMPITZ_H3R-<NAME>_1-0.json`. Outputs go to `ComfyUI/output/RealH3/<Step>/<NAME>/`.

Every video-model workflow looks like the anime pack: **START HERE** note top left, then groups 1 MODELS + SPEED · 3 SETTINGS (the **NAME**
field = your output folder, **RESOLUTION**, the speed switch and the **SWITCHES** panel) · 4 INPUT (4a is always the prompt) · 5 RENDER ·
6 OUTPUT · 7 FINISH. Presets live in notes; copy them out. Optional groups are switched in **SWITCHES** (ON = that group runs). Images need
no switch: an active REF IMAGE loader is used, a bypassed one (**Ctrl+B**) is left out, and H3 numbers the active pictures `<Picture 1, 2 …>`
in order. The machinery you never need to touch is packed into subgraph nodes (double-click to look inside, Esc to come back).
CHARACTER-CREATOR and H3R-360 are flat graphs with lettered / numbered groups and their own START HERE note.

## 0. Apply for the free license first (EU, UK, South Korea, USA)
MiniMax H3's community license doesn't cover the **EU, the UK, South Korea and the USA**. If you live or work there, apply for a license
with MiniMax's form first: **https://platform.minimax.io/h3-license**. Fill it out yourself, don't let an AI agent submit it for you.
Full license: `LICENSE_MiniMax-H3.txt`. **The license's use restrictions (Section V and Exhibit A) apply to everyone who uses the model
with these workflows.** The licences of the LoRAs are in `MODELS.md`; note the optional Amateur Hour LoRA (Civitai: commercial use for images only).

## Requirements
- NVIDIA GPU, **24 GB VRAM or more recommended** (see `../README.md` for the tiers and render times), **64 GB system RAM recommended**
  (the H3 weights are staged through RAM; on Windows the H3-Image workflows need about 50 GB of free commit memory, so a large page file helps).
- Disk: ~45 GB for the video model set, +49 GB for the H3-Image set, + outputs.
- **ComfyUI v0.37.0 or newer** for the video-model workflows; **v0.45.0 or newer** for CHARACTER-CREATOR and H3R-360. Use one install
  of 0.45+ for everything.
- Node packs: KJNodes, Mickmumpitz Nodes (**1.7.3 or newer**: it holds the H3R nodes of H3R-POST, H3R-360 and H3R-UPSCALE-K6),
  MMH3 UltimateUpscale, rgthree (from the registry).
  `H3R-UPSCALE-RTX4K` also needs the NVIDIA RTX nodes (RTX card, driver ≥ 570.65, `nvidia-vfx`).
  `H3R-UPSCALE-K6` (optional; the studio's finish_shot, finish_scene and upscale_folder use it) needs ComfyUI 0.45 or newer,
  ComfyUI-Mickmumpitz-Nodes 1.7.3 or newer (Kandinsky 6 VSR, H3R Kandinsky 6 any length, Detail Split) and about 17.5 GB of Kandinsky files (MIT licence; the setup agent
  offers them, nothing is downloaded without your yes). Speed and memory: about 11 min per 5-second shot on a 96 GB workstation
  card; not yet tested on cards with 32 GB or less, it may run out of memory there. The upscale is tested on one computer (96 GB card, 64 GB RAM): a 5 s clip peaks at about 48 GB of system memory (about 43 GB with `--highvram` on big cards); machines with 64 GB of RAM in total are not yet confirmed. The stabilizer ships switched off: it helps
  a little on leaves and softens faces.

## Install (5 steps)
1. **ComfyUI:** install or update it (Desktop app, or portable: `update\update_comfyui.bat`).
2. **Our H3R nodes:** nothing to copy. They are part of ComfyUI-Mickmumpitz-Nodes 1.7.3 or newer (step 3 installs it from the registry;
   the setup agent installs or updates it after your yes).
   If `ComfyUI/custom_nodes/` still holds an old `ComfyUI-H3R-Looks` or `ComfyUI-H3R-Location360` folder, move it out: it holds the
   same nodes (the setup agent's doctor reports it).
   Never keep a renamed backup copy of a node folder inside `custom_nodes` (ComfyUI loads it as a second node pack).
3. **Workflows + registry node packs:** drag a workflow onto the ComfyUI canvas. If nodes show up red: **View details** on the "errors found"
   box → *Missing Node Packs* → **Install All** → restart ComfyUI.
4. **Models:** every file, its folder and its link are in **`MODELS.md`**. The *Missing Models* list in ComfyUI offers most downloads too;
   a few optional files (Amateur Hour with a Civitai login, SILVER / DMAD) are "by hand". We recommend getting them all; a missing
   optional file: bypass its loader (Ctrl+B), see `MODELS.md`.
5. **Check:** `python tools/verify_models.py <your ComfyUI folder>` should end with `ALL REQUIRED MODELS OK`
   (portable: use `python_embeded\python.exe`).

## Pipeline order
1. **CHARACTER-CREATOR**: one portrait in (or a description: group A · CASTING), the reference pack out. Render 3 seeds and keep the best face.
   The **portrait pair** and the **sheet** are what keeps the face the same in every later shot. (The older CHARACTER-SHEET does the same on
   the video model in two stages: *Casting portraits · 2 views* preset first, then the 6-view sheet with that pair in REF IMAGE 2.)
2. **IMAGE**: a full-body photo on white (studio preset, 1:1) for the turnaround; start frames and places when you need an exact composition.
3. **TURNAROUND** *(optional)*: an orbit from that full-body photo.
4. **VOICE**: design a voice once per character, then every line in that voice (VOICE REFERENCE?).
5. **VIDEO**: the shots. REF IMAGE 1 = the sheet, REF IMAGE 2 = the portrait pair (`ref_image_size match`); for two people REF IMAGE 3 / 4 =
   the second person's sheet and pair. Pin a line with **VOICE LINE?**. Two seeds per shot, then pick.
6. **UPSCALE** (or UPSCALE-RTX4K): the keepers to 2688×1536 (or 4K).
7. **POST**: grade, halation, diffusion, grain (or `tools/phone_look.py` for an iPhone-candid look). Grain, glow and the film look go here,
   never into the prompt.
8. *(optional, beta)* **H3R-360**: a 360° location; give H3R-VIDEO a **camera view** of it as an extra reference, never the panorama itself.

## The H3R-VIDEO recipe switch: TURBO MODE
- **Off (default): realism LoRA 0.9, res_multistep / beta, 20 steps**, plus the **optional Amateur Hour LoRA 0.5** (group 1c) for a casual
  real-footage feel. The realism LoRA is the standard look; bypass the AMATEUR HOUR node (Ctrl+B) if you don't have the file, for commercial
  video (its Civitai licence allows commercial use for images only) or for the plain realism look. For a stylized, non-photoreal film,
  bypass the realism LoRA too. About 4–6 min per 5 s clip on a 96 GB card. 20 steps is on purpose: more steps smooth the look away, fewer let the background morph.
- **On: the turbo v4 LoRA + realism 0.7, euler / beta, 8 steps.** About 2.5× faster, a bit rougher: for trying ideas. Re-render the keepers
  with TURBO MODE off.
- **SILVER + DMAD?** (group 1b, off, needs TURBO MODE on): another 8-step recipe with more pore detail; its two LoRAs are optional downloads.
  If you skip them, bypass the two loaders *SILVER DARETIES* and *DMAD 4-step* in group 1b (Ctrl+B): ComfyUI checks every wired loader,
  even on a branch that is switched off.
- The **UPSCALE?** group inside H3R-VIDEO re-draws with the recipe you rendered with; with TURBO MODE off this combination is not tested yet.
  The separate H3R-UPSCALE workflow (realism 0.7 + turbo v4) is the tested path.

## What changed against the anime pack
| Workflow | Change |
|---|---|
| all video-model workflows | a REALISM LoRA node in group 1 (UNET → REALISM → TURBO); photoreal STYLE / WORLD / CHARACTER texts and presets; output folder `RealH3` |
| CHARACTER-SHEET | prompt templates say *casting photo sheet … photographed* instead of *model sheet … drawn*; casting presets; the H3 re-draw for the 2× step stays off (it smooths the skin); TURBO off by default; a bypassed REALISM SLIDER node (it re-casts the face, leave it off) |
| IMAGE | realism LoRA 1.0, live-action STYLE / WORLD, the H3 re-draw upscale off |
| TURNAROUND | realism 0.7 ahead of the orbit and turbo LoRAs; REF IMAGE 1 = a full-body photo on white (`Lena_fullbody.png`), the sheet in REF IMAGE 2 is bypassed (it adds nothing and can grey the backdrop). **The UPSCALE? group is not face-safe at full-body framing:** the 2× re-draw keeps figure and clothes but invents a new face. Render the orbit closer, or upscale it without a generative model |
| VOICE | unchanged apart from the output folder |
| VIDEO | the TURBO MODE recipe switch above; STYLE / WORLD / THIS SHOT default = Lena at the station taxi rank at night; REF IMAGE 1 = sheet, 2 = portrait pair |
| UPSCALE / UPSCALE-RTX4K | realism 0.7 in the re-draw (keep the draft's strength); **lanczos ×2 pre-scale instead of RealESRGAN** (no sharpening halo on skin) |
| new | CHARACTER-CREATOR, POST, 360 |

## Rules that make it look real
* **Positive prompts only.** H3 is CFG-distilled: "no X" tends to add X. Describe what *is* there (`PROMPT_PRESETS_PHOTOREAL.md`).
* Describe **visible** things. Meta wording like "filmed by a friend" does nothing; "handheld at arm's length, small jerky reframes, flat bright
  exposure" does.
* **Faces need pixels:** medium close-up or closer for face moments and spoken lines; a pure profile is the weakest angle for identity.
  A small head in a wide shot is a lost cause at any resolution.
* One shot = one camera angle; a reverse shot is a new shot. At most two people per shot (two references each).
* A shot with a pinned voice line should be only a little longer than the line (about +0.3 s); in a longer shot H3 may say the line again.
* 1344×768 (16:9, 1.0x) is H3's trained size and the tested canvas; lengths snap to H3's 17-frame grid. 9:16 and 8–10 s clips are untested.
* Black side bars or thin grid lines in a clip are tied to the seed: re-rolling the same seed gives the same clip, a new seed fixes it.
* Grain, halation, gate weave and the look go on in POST / the grade, never in the prompt.

## The workflows one by one
**CHARACTER-CREATOR.** Group 3 YOUR CHARACTER holds the inputs: IDENTITY photo, optional 2nd FACE and OUTFIT (a flat-lay, no face; then the
CHARACTER text holds no clothes), CHARACTER (visible attributes, positive only), SUBJECT (character / creature / vehicle / location) and
INPUT IS (photo / sketch / 3D render). Group A CASTING (bypassed by default) makes the portrait from text for a character without a photo:
un-bypass it and switch USE IDENTITY PHOTO? off. Group B is the reference pack from the IDENTITY photo (B1 portrait pair, B2 2×4 sheet,
B3 expression grid; each one native render, never chained), C copyable scene groups, D EXPORT? cuts the grids into single named panels.
Settings: NAME, SIZE (on = FULL 5376×3072, off = DRAFT 2688×1536, a preview), SEED (goes up by 1 per run: Run ×3 = 3 seeds). Fixed recipe: euler_ancestral, simple, 6 steps, cfg 1. About 50 GB of card memory at FULL (DRAFT
does not save memory, only time); a 32 GB card runs it with offloading (`--reserve-vram`), slower. Faces in the full-body row are small:
the close-up row carries the identity.

**VIDEO.** Group 3: NAME, RESOLUTION, Length, Seed, TURBO MODE. Group 4: STYLE, WORLD, THIS SHOT (`<Subject 1> is NAME in <Picture 1>
and <Picture 2>`), REF IMAGE 1–4, START / END FRAME. Switches: VOICE LINE? (your recording, lips follow it), AUDIO REFERENCE? (the voice
says new words), VIDEO REFERENCE? with VIDEO REFERENCE MODE *Follow acting* (your acting; write no action words in THIS SHOT), *Exact layout*
(Union ControlNet: a Blender gray box becomes the real shot, frame-exact camera) or *Both*; UPSCALE?. A video reference makes a clip about
3–4× slower.

**IMAGE.** An INSTRUCTION in plain sentences, STYLE, WORLD, optional REF IMAGE 1–4. 2016×1152 (1.5x).
Use it for start frames (load into VIDEO's START FRAME), new angles of a place, and the full-body photo for the turnaround.

**TURNAROUND.** REF IMAGE 1 = the full-body photo on white; the orbit LoRA's trigger text in the ORBIT box is kept word for word.
1:1 768² (the LoRA's training size). About 30–40 s per orbit with TURBO on, ~3 min off.

**VOICE.** Describe the voice, then switch VOICE REFERENCE? on with a short sample (≤ 4 s) to keep it. Saves FLAC.

**UPSCALE / UPSCALE-RTX4K.** Load the approved clip plus the **same** prompt and references as the draft; denoise 0.25. Save drafts at high
bitrate before you upscale (the pack writes CRF 15). Card memory peaks around 50 GB at 2688×1536; on a 32 GB card keep clips short.

**POST.** LoadVideo (`your_render.mp4` → your clip) → Phone ISP (iPhone indoor-night, bypassed) → H3R Color (*Phone | iPhone warm* 0.6) →
Halation (35 mm 0.6) → Diffusion (1/8 Black Pro-Mist 0.8) → Grain (0.015) → SaveVideo. Every stage can be bypassed; CPU only, about
1–3 min per 5 s clip. Needs ComfyUI-Mickmumpitz-Nodes 1.7.3 or newer (its `nodes/looks/README.md` lists every preset).

**H3R-360 (beta).** USE PHOTO? off = an H3-Image still from DESCRIPTION; on = your PHOTO (landscape, level, eye height). The picture is placed on
a 2:1 canvas (hFOV 75), H3-Image + the ERP outpaint LoRA fill the rest (1408×704, 6 steps: the LoRA on steps 1–3, the base model finishes; **LoRA STEPS**), a check flags leftover green (try a new SEED),
and group 5 cuts four straight camera views (35 / 50 / 50 / 40 mm, 1344×768). The ERP
outpaint LoRA comes from Hugging Face (`MODELS.md` #16); it goes into ComfyUI's `models/loras` (the setup agent names the link and the folder). Needs
ComfyUI-Mickmumpitz-Nodes 1.7.3 or newer (the H3R 360 nodes).

## Tools
- `tools/verify_models.py <ComfyUI>`: checks every model file of `MODELS.md` by size (`--sha256` for the hashes).
- `tools/phone_look.py CLIP.mp4 --preset indoor --strength 0.6`: turns a finished clip into an iPhone-style candid video on the CPU
  (shake, rolling shutter, auto exposure, focus hunts, phone colour, ISP noise reduction, sharpening, HEVC at phone bitrates, 24 → 30 fps).
  Presets `daylight`, `indoor` (recommended), `night`, `cinematic-mode`; `--strength 0–1`; `--reframe 9:16`; `--no-<step>` / `--only a,b`;
  `--dump-params` lists every number. About 0.5 s per 1080p frame. Needs numpy, OpenCV, PyAV and an ffmpeg with libx265 (ComfyUI's
  embedded Python plus `imageio-ffmpeg` has them); the optional MediaPipe `face_landmarker.task` (path in `H3R_FACE_LANDMARKER`, or next to
  the script) makes the face-aware steps follow the face. The file is tagged as a synthetic phone look; no device metadata is written.

## Files
```
*.json                       the 11 workflows
MODELS.md                    every model file: folder, size, link, licence
AGENT_INSTALL.md             step-by-step setup for AI agents (with checks)
PROMPT_PRESETS_PHOTOREAL.md  STYLE / WORLD / CHARACTER / camera presets for live-action
tools/                       verify_models.py, phone_look.py
LICENSE_MiniMax-H3.txt       the MiniMax H3 Community License (copy)
NOTICE.txt                   the license notice
```

## Help
- Red nodes after installing: restart ComfyUI and look for `IMPORT FAILED` in the console.
- Out of memory: close other GPU apps, don't start ComfyUI with `--highvram` / `--gpu-only`, use TURBO MODE and a smaller RESOLUTION scale;
  for H3-Image on 32 GB cards start ComfyUI with `--reserve-vram` so it offloads.
- Windows error 1450 / `hostbuf_file_reader_read` while loading: not enough free RAM; close RAM-heavy apps, enlarge the page file.
- `Unknown model architecture` or missing `MiniMaxH3…` nodes: ComfyUI is too old (0.37 for video, 0.45 for H3-Image).

---
MiniMax H3 is licensed under the MiniMax H3 Community License Agreement, Copyright © 2026 MiniMax. All Rights Reserved.
