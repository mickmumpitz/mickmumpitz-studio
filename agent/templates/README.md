# Job templates of the Mumpitz Studio agent

API prompts (ComfyUI's "API format") of H3R-VIDEO and H3R-VOICE that rendered successfully. The agent changes only named slots:
STYLE, WORLD and THIS SHOT · seed · length (seconds) · RESOLUTION aspect · TURBO MODE · NAME · REF IMAGE 1–4 · the voice / audio inputs.

| File | What it is | Recipe inside |
|---|---|---|
| `video_1char_api.json` | H3R-VIDEO, one person (REF IMAGE 1–2) | default = realism 0.9 (standard) + the optional Amateur Hour 0.5, res_multistep / beta, 20 steps; `quality: draft` = TURBO MODE (turbo v4 + realism, euler / beta, 8 steps); SILVER + DMAD branch present, off |
| `video_2char_api.json` | H3R-VIDEO, two people (REF IMAGE 1–4) | the same default recipe and draft switch |
| `voice_prompt_api.json` | H3R-VOICE, a voice from a description | TURBO on (8 steps); off = 50 steps |
| `voice_ref_api.json` | H3R-VOICE with a voice reference | the same; the reference file is filled in by the agent |
| `post_api.json` | H3R-POST (the film / phone look after the render, `post_look`) | the pack's stage values; the agent fills in the video and switches stages off for the chosen look (film: colour, halation, pro-mist, grain; phone: the phone ISP stage on, grain off). Needs the H3R look nodes (ComfyUI-Mickmumpitz-Nodes 1.7.3 or newer); runs on the CPU |

The model and LoRA file names inside are the ones in `../../workflows/MODELS.md`. The SILVER / DMAD LoRAs are referenced in the sub-folder
`H3_community\2026-11-30_silveroxides\`; that branch is off by default, so the files are only needed when you switch it on.
Don't edit these files by hand unless you know the API format; the agent reads their node titles.
