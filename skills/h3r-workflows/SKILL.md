---
name: h3r-workflows
description: What each workflow of Mickmumpitz Studio (MiniMax H3 in ComfyUI) does, its inputs, outputs and important switches, and when to use which, in plain words for ComfyUI beginners. Use when the user asks how the pipeline works, what a workflow or switch does, which workflow to open for a task, or wants to do a step by hand instead of through the agent.
---

# The H3R workflows, explained

The pack turns a description or a photo into consistent, photoreal people and short film shots with sound. It is a set of ComfyUI workflows (JSON files you drag into ComfyUI). The Mumpitz Studio agent runs two of them for the user (CHARACTER-CREATOR and VIDEO); the others are run by hand for now.

How to explain things:
- **Tool answers are the whole story.** Never read the pack's source code or config files to work around a tool answer, and never ask the user to edit a config file. If a tool answer does not say what to do next, tell the user what it said and ask.
- One workflow at a time, in the order of the pipeline. Say what goes in, what comes out, and the one or two switches that matter.
- Name things as they appear in ComfyUI (group names, the switch titles in capitals), so the user can find them.
- Every answer may end with: "If you prefer to do this by hand, open <file> in ComfyUI; the green boxes are the ones you type in."

## The pipeline in one picture
**describe or photo** > CHARACTER-CREATOR (reference pack) > VIDEO (the shots, with sound) > UPSCALE (sharper, bigger) > POST (grade, glow, grain, phone look) > edit.
IMAGE makes single pictures on the side: start frames, places, full-body photos.

## 1. H3R-CHARACTER-CREATOR: one person in, a reference pack out
- **File:** `261029_MICKMUMPITZ_H3R-CHARACTER-CREATOR_1-0.json`. Model: MiniMax H3-Image. **Needs ComfyUI 0.45 or newer**, no extra node packs.
- **In:** either an **identity photo** of the person (group B, IDENTITY photo), or **only a description** (group A, casting: text to a portrait first). Optional: an **outfit picture** (then the description holds no clothes).
- **Out:** a **portrait pair** (front + three-quarter, side by side), a **2x4 character sheet** (full body and close-ups), an **expression grid** (2x3). Each is one high-resolution render (5376x3072 FULL, 2688x1536 DRAFT).
- **Switches:** USE IDENTITY PHOTO? (photo or casting), USE OUTFIT?, SIZE (FULL / DRAFT), SEED.
- **When:** first, for every character. The sheet and the portrait pair are what keeps the face the same in every later shot.
- **Good to know:** render 3 seeds and keep the best face match (the agent does this). About 50 GB of card memory at FULL, under a minute per picture on a big card. Faces in the full-body row are small; the close-ups carry the identity.

## 2. H3R-VIDEO: a shot with picture and sound
- **File:** `261029_MICKMUMPITZ_H3R-VIDEO_1-0.json`. Model: MiniMax H3 Ref2VA. Needs ComfyUI 0.37+, KJNodes, Mickmumpitz Nodes, rgthree, MMH3 Ultimate Upscale.
- **In:**
  - **STYLE** (the camera and look, once), **WORLD** (the place and light), **THIS SHOT** (who does what; the green box)
  - **REF IMAGE 1-4:** the characters' sheet and portrait pair (two pictures per person, so at most two people per shot)
  - optional: START FRAME / END FRAME, a voice line, an audio or video reference
- **Out:** an MP4 with sound in `output/RealH3/Video/<NAME>/`, plus a PNG with the full workflow inside (drag it in to get every setting back).
- **Settings (group 3):** NAME (output folder), RESOLUTION (aspect + scale; 1.0x = 1344x768, H3's trained size), Length (seconds), Seed.
- **The recipe switch, TURBO MODE:**
  - **off (default) = F9N:** realism LoRA 0.9 + Amateur Hour LoRA 0.5, res_multistep sampler, **20 steps**. Real skin, a natural phone-video feel, about 4-6 minutes per 5 s clip on a big card. 20 steps is on purpose: 30 steps loses the look.
  - **on = TURBO MODE:** the 8-step turbo LoRA, about twice as fast, a bit rougher. For trying ideas; re-render the keepers with TURBO MODE off.
  - SILVER + DMAD? (only with TURBO MODE on): another 8-step recipe with more pores; off by default.
- **Other switches:** VOICE LINE? (your recording, lips follow it), AUDIO REFERENCE? (a voice that says new sentences), VIDEO REFERENCE? (your acting or a Blender layout), UPSCALE? (the same shot again at 2688x1536).
- **Good to know:**
  - One shot = one camera angle. A cut or a reverse shot is a new shot.
  - H3 renders in steps of 17 frames: the length snaps up a little (LENGTH CHECK shows it).
  - `<Picture N>` counts the active pictures in order (START FRAME, then REF IMAGE 1-4). Bypassing one renumbers the rest; the agent does the numbering for you.
  - Faces need pixels: medium close-up or closer for face moments. A pure profile is the weakest angle.
  - 5 s at 16:9 is tested; 9:16 and 8-10 s are not yet.

## 3. H3R-IMAGE: one picture from words and references
- **File:** `261029_MICKMUMPITZ_H3R-IMAGE_1-0.json`. Same model family as VIDEO, same node packs.
- **In:** an INSTRUCTION in plain sentences, STYLE, WORLD, optional REF IMAGE 1-4 (characters, a place, an earlier frame).
- **Out:** one PNG (2016x1152 at 1.5x), the same shape as the videos.
- **Switches:** TURBO? (8 fast steps; off = 50 steps, about 3x slower), UPSCALE? (re-draw at 4032x2304, off). Stills ship without a 2× finish.
- **When:** a **start frame** for an exact composition or pose (load it into VIDEO's START FRAME), a picture of a place from a new angle, the full-body photo on white for a turnaround. The agent does not make start frames yet: this is the "by hand" route.

## 4. H3R-UPSCALE (and UPSCALE-RTX4K): sharper and bigger
- **Files:** `261029_MICKMUMPITZ_H3R-UPSCALE_1-0.json`, `..._H3R-UPSCALE-RTX4K_1-0.json`. Needs MMH3 Ultimate Upscale; RTX4K also an RTX Video Super Resolution node.
- **In:** a finished VIDEO clip plus the same references and text. **Out:** the clip at 2688x1536; RTX4K then goes on to 3840x2160.
- **How:** lanczos 2x, then H3 re-draws the details gently (denoise 0.25, same LoRA, same references).
- **Status:** the agent's `finish_shot` / `finish_scene` upscale with Kandinsky 6 VSR 2x + detail split (full detail by default; a lower detail setting gives less flicker), through the pack's H3R-UPSCALE-K6 workflow (an external upscaler set in `H3R_UPSCALE_CMD` is used instead when it is set). The Kandinsky 6 upscale is tested on one computer (96 GB card, 64 GB RAM): a 5 s clip peaks at about 48 GB of system memory (about 43 GB with --highvram on big cards); machines with 64 GB of RAM in total are not yet confirmed. The pack's other upscale workflows (H3R-UPSCALE re-draw, H3R-UPSCALE-RTX4K) stay available by hand.

## 5. H3R-POST: the look (grade, glow, grain, phone)
- **File:** `261029_MICKMUMPITZ_H3R-POST_1-0.json`. Needs the node pack ComfyUI-Mickmumpitz-Nodes 1.7.3 or newer (it holds the H3R look nodes). Runs on the CPU.
- **In:** any H3R video. **Out:** the same video, graded.
- **Stages (each can be switched off):** Phone ISP (iPhone indoor-night, off by default), H3R Color (iPhone warm 0.6), Halation (35 mm, 0.6), Diffusion (1/8 Black Pro-Mist, 0.8), Grain (0.015).
- **When:** last, on the upscaled clip. Grain, glow and the film look go here, never into the prompt.
- The agent runs this look itself on any video, also a file of the user's own: `post_look(file="<path>", look="phone" | "film")` in the studio (the new file goes next to the old one). Never run scripts or ffmpeg from a terminal for it, never search the disk for tools and never use files of another install: only the studio's tools.

## 6. The older or side workflows
- **H3R-CHARACTER-SHEET** (video model): the earlier way to make sheets; CHARACTER-CREATOR replaced it for new characters.
- **H3R-TURNAROUND:** an orbit around a full-body photo on white.
- **H3R-VOICE:** a voice line on its own.

## Which workflow for which wish
| The user wants | Use |
|---|---|
| a new person, from words or a photo | CHARACTER-CREATOR (agent: `create_character`) |
| they already have a sheet + portrait pair | skip the creator (agent: `import_file` + `character_from_files`) |
| a shot / a scene / a short film | VIDEO (agent: `add_shot`, `render_scene`, `assemble_movie`) |
| an exact pose or composition | IMAGE for a start frame, then VIDEO with START FRAME (by hand for now) |
| the character speaks a given line | VIDEO with VOICE LINE? (by hand for now) |
| sharper, 2K or 4K | 2K: the agent's `finish_scene` (Kandinsky 6 VSR 2x); 4K or the re-draw upscale: UPSCALE by hand |
| film or phone look | POST (the agent: `post_look`, also with `file=`) |
