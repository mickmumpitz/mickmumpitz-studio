# MICKMUMPITZ STUDIO: photoreal people and live-action shots with MiniMax H3 (by Mickmumpitz)

**Version 1** (2026-12-18)

**What it is:** 11 ComfyUI workflows, prompt presets, an example cast and a beta AI agent that together take you from
an idea to a finished, upscaled live-action shot with consistent characters, voices and a real-camera look, all on your own GPU.
It builds on MiniMax H3 (video, sound and voice in one model) and MiniMax H3-Image (stills). The standard look comes from the realism
LoRA; Amateur Hour and SILVER / DMAD are optional extras, and for a stylized film you switch the LoRAs off (the studio agent does it for you).

**Who it's for:** creators who already run ComfyUI (or want to start) and want people who look filmed instead of rendered: short films,
music videos, ads, previs. You need an NVIDIA GPU with 24 GB+ (see Hardware). No coding needed; the agent part is for the curious.

## Before you start: this runs on a local AI
The studio agent runs in Hermes with a chat model on your own computer. That keeps everything private and free to use, but a local model
is not as steady as a cloud agent like Claude Code or Codex. Expect small hiccups:

- **It sometimes takes a wrong turn.** It may skip a step, ask something twice, or call a tool the wrong way. Tell it in plain words what you wanted; it usually recovers.
- **It is slower.** The chat model shares your graphics card with the renders, so answers and renders wait for each other.
- **A bigger chat model works better.** Small models lose track in long chats. When that happens, start a new chat; your films, characters and shots are saved on disk, not in the chat.

That is what this pack is for: the skills, the tools and their checks give a local agent enough guidance to do the kind of work a cloud agent
does, as far as it can. It is a beta, not a finished product. If something goes wrong, the agent writes it to `errors.log` in your films folder.

The workflows themselves do not depend on the agent: all 11 run by hand in ComfyUI.

## Pipeline order
| Step | Workflow | What you get |
|---|---|---|
| 1 | **H3R-CHARACTER-CREATOR** | a photo (or a description) in → portrait pair, 2×4 sheet, expressions, scenes out |
| 2 | **H3R-CHARACTER-SHEET** | the classic route: portrait pair + 6-view photo sheet (the references every video uses) |
| 3 | **H3R-IMAGE** | a full-body photo on a studio backdrop, keyframes, stills with the cast |
| 4 | **H3R-TURNAROUND** | a 360° orbit of the character (more references, a turntable) |
| 5 | **H3R-IMAGE** | keyframes / start images for shots |
| 6 | **H3R-VOICE** | a voice per character, lines with mood and intonation |
| 7 | **H3R-VIDEO** | the shot: up to 4 reference pictures, voice, motion, sound (TURBO MODE for drafts) |
| 8 | **H3R-UPSCALE** / **H3R-UPSCALE-RTX4K** | 2× re-draw upscale, or up to 4K with the NVIDIA RTX upscaler |
| 9 | **H3R-POST** (CPU) | the camera look: phone, film, VHS, grain, colour presets |
| opt. | **H3R-360** (**beta**) | a 360° panorama of a location from one photo, plus camera views. Needs the ERP outpaint LoRA (our own), **from Hugging Face** (not inside the pack); it goes into ComfyUI's `models/loras` (the setup agent names the link and the folder) |
| opt. | **3D layout** (studio agent, beta) | a gray-box set and camera per shot from your words, the layout clip drives H3R-VIDEO; needs Blender (free, blender.org, not bundled) |
| opt. | **Picture editing** (studio agent) | edit a still, place picture or character sheet by text; originals are kept |
| opt. | **Props** (studio agent) | a picture of an object (a car, a lamp, a bike) that stays the same in every shot it's in |
| opt. | **Music under the film** (studio agent) | lays your own music file under the finished film (loops, fades out, keeps the film sound); the pack makes no music |
| opt. | **Batch and background** (studio agent) | upscale a whole folder; keep rendering in the background while you chat |
| opt. | **Pose from a photo** (studio agent) | a still in the pose of a photo you give (needs the DWPose model, about 350 MB, after your yes) |

Details per workflow: `workflows/README.md`.

## Hardware and render times
| Tier | VRAM | Notes |
|---|---|---|
| large | ≥ 48 GB | tested (RTX PRO 6000, 96 GB) |
| standard | 32–47 GB | tested (RTX 5090, 32 GB); H3-Image with `--reserve-vram` |
| medium | 24–31 GB | community numbers; TURBO MODE recommended |
| low | 16–23 GB | community numbers; TURBO MODE + RESOLUTION 0.75x, 5 s clips |
| minimum | 12–15 GB | community numbers; 0.5x, drafts only |
| – | < 12 GB | not supported; use a cloud GPU |

Windows on Arm: supported through NVIDIA's ARM64 ComfyUI portable (untested by us; the studio agent's installer needs Python 3.12 or 3.13
ARM64, not 3.14, and can install Python 3.13 for you with winget after asking; its spoken-word check uses a slower CPU fallback there). The agent's Python
environments go to a local folder that never syncs (`%LOCALAPPDATA%\H3R\` on Windows, `~/.local/share/h3r/` on Linux and DGX Spark; `--env` overrides). System RAM: 64 GB recommended, 32 GB minimum. Disk: ≈ 45 GB (video set) + 9 GB (stills finisher) + 49 GB (image set).

| Job | Time (RTX PRO 6000 unless noted) |
|---|---|
| H3R-VIDEO, 5 s clip, realism recipe (20 steps) | ≈ 3.7–6 min |
| H3R-VIDEO, 5 s clip, TURBO MODE (8 steps) | ≈ 2–2.8 min |
| H3R-VIDEO on an RTX 5090 | ≈ 10–14 min per 5 s take including model loading; ≈ 32 GB VRAM, ≈ 48 GB RAM |
| H3R-CHARACTER-CREATOR, one render | 25–40 s (≈ 50 GB VRAM); 22–28 s on a 32 GB card with `--reserve-vram` |
| H3R-TURNAROUND | 25–36 s with TURBO MODE, ≈ 170 s without |
| H3R-UPSCALE, 5 s clip | ≈ 8 min, ≈ 50 GB peak |
| H3R-POST (CPU) | 40 s – 3.5 min per clip |

The first run of a session also loads the models (1–5 min, depending on disk and RAM).

## Quick start
**You need:** a Windows or Linux PC with an NVIDIA GPU, the Hermes agent app with a chat model, Python 3.11 or newer, and about
120 GB of free disk space (`agent/DISK_SPACE.md`). In the EU, the UK, South Korea or the USA, apply for the MiniMax H3 license
first: https://platform.minimax.io/h3-license

1. **Download** this repository as a zip (Releases, or Code → Download ZIP) and unzip it anywhere.
2. **Make two empty folders:** one for ComfyUI, one for your films. Already have ComfyUI? Then only the one for your films.
3. **Tell Hermes:** *"Set up Mickmumpitz Studio in `<folder>`: follow `<folder>\agent\AGENT_INSTALL_STUDIO.md`"* (`<folder>` = where you
   unzipped it).
4. **Answer its questions:** which ComfyUI, where your films go, which models to download. It shows you a plan first; nothing is
   created or installed without your yes.
5. **Make the test shot** when it offers one: a 3-second clip that shows everything works.

More about the agent and other ways to set it up: `agent/SETUP.md`.

Without Hermes, step by step by hand:

1. **License:** in the EU, the UK, South Korea or the USA, apply for the MiniMax H3 license first: https://platform.minimax.io/h3-license
   (details in `workflows/README.md`, section 0).
2. Install ComfyUI ≥ 0.45, the node packs and the models: `workflows/README.md` → *Install*. Or hand `workflows/AGENT_INSTALL.md` to an
   AI agent (Claude, ChatGPT, …) and let it do the steps with you. No ComfyUI yet? On Windows with an NVIDIA GPU the agent can set up
   a clean ComfyUI portable after your yes (into an empty folder you created; about 2 GB; the download is checked by size and SHA-256).
3. Copy `examples/_inputs/*.png` into `ComfyUI/input/`.
4. Open `workflows/261029_MICKMUMPITZ_H3R-VIDEO_1-0.json`, switch **TURBO MODE** on, press **Run**: Lena at the station taxi rank.
5. Read the **START HERE** note in each workflow, then make your own character with H3R-CHARACTER-CREATOR.

## Folder map
```
README.md                   this file
LICENSE                     MIT licence for our workflows, tools and agent code
workflows/                  the 11 workflows, README (user guide), MODELS.md, PROMPT_PRESETS_PHOTOREAL.md, AGENT_INSTALL.md,
                            LICENSE_MiniMax-H3.txt, NOTICE.txt
  tools/                    verify_models.py (checks your model files), phone_look.py (the phone look as a stand-alone script)
examples/                   CAST.md (Lena, Grace, Taro), _inputs/ (their sheets and portraits), LICENSE.txt
skills/                     the three Hermes skills of the studio agent (mumpitz-setup, mumpitz-studio, h3r-workflows): the instructions;
                            the tools they use are in agent
agent/                      Mumpitz Studio (beta): a local AI agent (Hermes + Ollama) that plans and renders short films with these
                            workflows; README.md, SETUP.md, DISK_SPACE.md
```

## Not included
- **No model files.** The H3R-360 ERP outpaint LoRA (`minimax_h3_image_360_erp_outpaint_lora_v1.safetensors`, our own) comes from Hugging Face; every other model is downloaded
  from its own source (`workflows/MODELS.md`), under its own licence.
- The optional extras Amateur Hour and SILVER / DMAD (by hand). We recommend
  downloading all models; a missing optional one is bypassed (Ctrl+B), and the studio agent switches it off for you.
  The Amateur Hour LoRA (`AmateurHour_H3_000017500.safetensors`, 0.16 GB, the casual phone-video look) needs a free Civitai login, so
  the setup agent cannot download it: get it yourself from https://civitai.com/models/2530917?modelVersionId=3317385 and put it
  into `ComfyUI/models/loras`.
- ComfyUI, the node packs, Hermes, Ollama and the LLM (installed from their sources). Our own H3R nodes (H3R-POST, H3R-360,
  H3R-UPSCALE-K6) are part of ComfyUI-Mickmumpitz-Nodes 1.7.3 or newer.
- An upscaler runner for the studio agent's `finish_shot` (use H3R-UPSCALE by hand).
- Finished example videos.

## Licences: which one covers what
| What | Licence |
|---|---|
| Our workflows (`workflows/*.json`), tools (`workflows/tools/`) and the Mumpitz Studio agent code (`agent/`) | **MIT**, Copyright (c) 2026 Mickmumpitz: `LICENSE`. The H3R nodes are part of ComfyUI-Mickmumpitz-Nodes (MIT, with its own third-party notices) |
| The example cast (Lena, Grace, Taro: images and character texts in `examples/`) | educational use only, no commercial use; may be passed on only unchanged and as part of the pack (a copy or a fork), never on their own: `examples/LICENSE.txt` |
| MiniMax H3 and H3-Image (and everything trained on them) | **MiniMax H3 Community License**: `workflows/LICENSE_MiniMax-H3.txt`, notice in `workflows/NOTICE.txt`. It excludes the EU, UK, South Korea and USA (apply with the form above), restricts some uses and asks you to disclose machine-generated content when you publish |
| Every other model (LoRAs, upscalers, face and voice models), node pack and program | **its own licence**, listed in `workflows/MODELS.md`. The optional Amateur Hour LoRA allows commercial use for images only |

No model weights ship with this pack; the MIT licence of our code does not change the licence of any model you download.
