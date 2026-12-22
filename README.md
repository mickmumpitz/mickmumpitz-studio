# Mickmumpitz Studio

**Photoreal people and live-action shots with MiniMax H3, on your own GPU.**

11 ComfyUI workflows, prompt presets, an example cast and a beta AI agent that take you from an idea to a finished,
upscaled shot with consistent characters, voices and a real-camera look.

Version 1 · 2026-12-22 · by [Mickmumpitz](https://github.com/mickmumpitz)

> [!NOTE]
> **This runs on a local AI.** The agent works in Hermes with a chat model on your own computer. That is less steady and slower
> than a cloud agent like Claude Code or Codex: expect a skipped step or a repeated question now and then. Tell it what you
> wanted, or start a new chat; your films are saved on disk. The pack gives a local agent the guidance to get as close as it can.

## What you get

- **Workflows** for characters, stills, voices, video, upscaling and the camera look. All 11 run by hand in ComfyUI.
- **Mumpitz Studio**, an agent for [Hermes](https://hermesagent.com) that plans and renders short films with those workflows from a chat.
- **An example cast** (Lena, Grace, Taro) to try everything before you make your own characters.

It builds on MiniMax H3 (video, sound and voice in one model) and MiniMax H3-Image (stills). The standard look comes from a
realism LoRA; for a stylized film you switch the LoRAs off.

## Quick start

> [!IMPORTANT]
> In the EU, the UK, South Korea or the USA, apply for the free MiniMax H3 license first:
> https://platform.minimax.io/h3-license

**You need** a Windows or Linux PC with an NVIDIA GPU, Hermes with a chat model, Python 3.11 or newer and about 120 GB of
free disk space.

1. **Download** this repository as a zip and unzip it anywhere.
2. **Make two empty folders:** one for ComfyUI, one for your films. If you already have ComfyUI, only the films folder.
3. **Tell Hermes:** *"Set up Mickmumpitz Studio in `<folder>`: follow `<folder>\agent\AGENT_INSTALL_STUDIO.md`"*
4. **Answer its questions.** It shows a plan first; nothing is created or installed without your yes.
5. **Make the test shot** when it offers one: a 3-second clip that shows everything works.

Prefer to do it by hand, without an agent? Follow *Install* in the [workflow guide](workflows/README.md).

> [!NOTE]
> The agent runs on a local chat model. That keeps everything private and free, but it is less steady than a cloud agent:
> it can skip a step or ask twice, and it shares the graphics card with the renders. Tell it in plain words what you wanted,
> or start a new chat; your films are saved on disk, not in the chat. It is a beta.

## The workflows

| Step | Workflow | What you get |
|---|---|---|
| 1 | **H3R-CHARACTER-CREATOR** | a photo or a description in; portraits, character sheet, expressions and scenes out |
| 2 | **H3R-CHARACTER-SHEET** | the classic route: portrait pair and a 6-view photo sheet |
| 3 | **H3R-IMAGE** | full-body photos, keyframes and stills with the cast |
| 4 | **H3R-TURNAROUND** | a 360° orbit of the character |
| 5 | **H3R-VOICE** | a voice per character, lines with mood and intonation |
| 6 | **H3R-VIDEO** | the shot: up to 4 reference pictures, voice, motion and sound |
| 7 | **H3R-UPSCALE**, **-RTX4K**, **-K6** | 2× re-draw upscale, or up to 4K |
| 8 | **H3R-POST** | the camera look: phone, film, VHS, grain, colour presets |
| optional | **H3R-360** (beta) | a 360° panorama of a location from one photo |

The agent adds picture editing, props that stay the same across shots, music under the film, batch upscaling and a 3D
layout mode (beta, needs Blender). Details: [workflow guide](workflows/README.md) and [agent overview](agent/README.md).

## Hardware

| Tier | VRAM | Status |
|---|---|---|
| large | 48 GB and more | tested (RTX PRO 6000, 96 GB) |
| standard | 32–47 GB | tested (RTX 5090, 32 GB) |
| medium | 24–31 GB | community numbers; turbo mode recommended |
| low | 16–23 GB | community numbers; turbo mode, 0.75x video size, 5 s clips |
| minimum | 12–15 GB | community numbers; 0.5x video size, drafts only |
| – | under 12 GB | not supported; use a cloud GPU |

System RAM: 64 GB recommended, 32 GB minimum. A 5-second clip takes about 2 to 6 minutes on an RTX PRO 6000 and about
10 to 14 minutes on an RTX 5090, including model loading. More numbers are in the [workflow guide](workflows/README.md).

## Documentation

| | |
|---|---|
| [workflows/README.md](workflows/README.md) | the user guide: install by hand, every workflow, the rules that make it look real |
| [workflows/MODELS.md](workflows/MODELS.md) | every model, where it comes from and its licence |
| [workflows/PROMPT_PRESETS_PHOTOREAL.md](workflows/PROMPT_PRESETS_PHOTOREAL.md) | the prompt presets |
| [agent/SETUP.md](agent/SETUP.md) | the agent's setup in detail, settings and limits |
| [agent/README.md](agent/README.md) | how the agent works and what its tools do |
| [agent/DISK_SPACE.md](agent/DISK_SPACE.md) | what takes how much disk space |
| [examples/CAST.md](examples/CAST.md) | the example cast |

The repository has four folders: `workflows/`, `agent/`, `skills/` (the three Hermes skills) and `examples/`.

## Not included

- **Model files.** Each model is downloaded from its own source, under its own licence; the setup agent does this after
  your yes. The H3R-360 LoRA is on Hugging Face, and the optional Amateur Hour LoRA needs a free Civitai login.
- **ComfyUI, the node packs, Hermes and the chat model.** They are installed from their sources. Our own H3R nodes are part
  of [ComfyUI-Mickmumpitz-Nodes](https://github.com/mickmumpitz/ComfyUI-Mickmumpitz-Nodes) 1.7.3 or newer.
- **Finished example videos.**

## Licences

| What | Licence |
|---|---|
| Our workflows, tools and agent code | **MIT**: [LICENSE](LICENSE) |
| The example cast (images and character texts) | educational use only, no commercial use; may be passed on only unchanged and as part of the pack (a copy or a fork), never on their own: [examples/LICENSE.txt](examples/LICENSE.txt) |
| MiniMax H3 and H3-Image, and everything trained on them | **MiniMax H3 Community License**: [text](workflows/LICENSE_MiniMax-H3.txt), [notice](workflows/NOTICE.txt). It excludes the EU, UK, South Korea and USA unless you apply, restricts some uses and asks you to disclose machine-generated content |
| Every other model, node pack and program | its own licence, listed in [workflows/MODELS.md](workflows/MODELS.md) |

No model weights ship with this repository; the MIT licence of our code does not change the licence of any model you download.
