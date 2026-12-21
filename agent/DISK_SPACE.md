# Mumpitz Studio: disk space for the whole agentic pipeline

Decimal GB (1 GB = 10^9 bytes), measured on our installation. Each file counted once.

## Required for the studio
| Part | What | GB |
|---|---|---|
| Video models | H3 Ref2VA int8 20.97, text encoder NVFP4 15.69, video VAE 5.21, audio VAE 0.61, realism 0.13, Amateur Hour 0.16, turbo v4 0.62 | **43.4** |
| Voices | Qwen3-TTS Base 4.54 + VoiceDesign 4.52, its Python environment ≈ 3.6, WavLM 0.41, faster-whisper medium 1.53 | **14.6** |
| Agent | Ollama + qwen4 (35B-A3B Q4_K_M, with projector) ≈ 39.4, Hermes ≈ 3.3 (incl. its ffmpeg), the studio Python environment ≈ 4.4 | **47.1** |
| Face check | AuraFace 0.26 + YuNet 0.0002 | **0.3** |
| ComfyUI | one install with its Python (portable ≈ 8 GB), node packs ≈ 0.5 | **≈ 9–16** |
| **Minimum** | | **≈ 115–122** |

The two Python environments can be larger than listed here: on a Linux install we measured 6.1 GB (studio) and 5.6 GB (voices).
The installer therefore plans with about 6 GB each and checks the free disk space first.

## Optional
| Part | GB |
|---|---|
| SILVER + DMAD LoRAs (needed by the one-person video template, see `SETUP.md`) | +3.1 |
| Image path: H3-Image int8 20.98 + int8 text encoder 27.14 + VAE 1.17 + orbit LoRA 0.16 (characters from text, turnarounds) | +49.5 |
| Union ControlNet (H3R-VIDEO's VIDEO REFERENCE?) | +4.5 |
| Your own upscaler runner (`SETUP.md` section 7) | depends on the upscaler; video upscalers we tested needed 1–45 GB |
| **Practical full studio** (minimum + SILVER/DMAD + image path) | **≈ 170** |

## Output per film
A finished 15-shot film of about 78 s, every shot upscaled 2×: **≈ 4 GB** (mostly the ProRes master; ≈ 0.25 GB per upscaled 5 s shot),
plus a few hundred MB left in ComfyUI's `output/`. Keep 20–50 GB free for work.
