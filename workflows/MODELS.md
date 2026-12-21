# Models: what to download and where it goes

Mickmumpitz Studio uses **two MiniMax models**: **H3 Ref2VA** (video, voice, sheets, images, turnaround, upscale) and **H3-Image**
(CHARACTER-CREATOR and H3R-360). On top come three small LoRAs for the photoreal look and a few files
that only one workflow or one switch needs. No model file ships with this pack: download each one from the link below.

Paths are relative to your ComfyUI folder (`ComfyUI/models/...`). On ComfyUI Desktop that is the `models` folder you chose during setup.
Sizes are exact bytes. Every link below is a **direct file link** (`resolve/` = the file itself, not a page). **Checked 2026-12-10**
(✔ in the tables): the link resolves and its size and SHA-256 (Hugging Face LFS hash, or the Civitai API hash) equal the file we tested
with; no file was downloaded for the check. The same list, machine-readable, is `../agent/setup/models_manifest.json`.
Most loaders in the workflows also carry their download link (ComfyUI's **Missing Models** list offers it); for SILVER, DMAD and
Amateur Hour use the links here.

**We recommend downloading all of these models** (sections 1–3; the ERP LoRA comes from Hugging Face). Then every workflow and
every switch works as shipped. What you really need:

| Level | Files | Without them |
|---|---|---|
| **required** | #1–5 and #7 (video set with the realism LoRA = the standard look), #10–12 (image set, for CHARACTER-CREATOR) | the workflow that uses them does not run |
| **optional extras** | #6 Amateur Hour, #13 orbit LoRA, #14 Union ControlNet, #17–18 SILVER + DMAD | bypass the loader (see below); the rest of the workflow runs |
| **from Hugging Face** | #16 ERP outpaint LoRA (our own, not inside the pack; the setup agent names the link and the folder) | H3R-360 (beta) does not run |

**A missing optional file, by hand in ComfyUI:** ComfyUI checks every loader that is wired into the graph, even on a branch that is switched
off, and stops with "value not in list". Click the loader of the missing file and press **Ctrl+B** (bypass, it turns purple); for a LoRA
loader the model then passes through unchanged. Save the workflow. **With the Mumpitz Studio agent** you don't do this yourself: it switches off
what is missing and tells you what it switched off.

Check your files with `python tools/verify_models.py <your ComfyUI folder>` (sizes; add `--sha256` for the hashes, `--set video|image|stills|extra`
for one group).

## 1. Video model set: required except #6 (VIDEO, IMAGE, CHARACTER-SHEET, TURNAROUND, VOICE, UPSCALE, UPSCALE-RTX4K)

| # | File | Level | Put it in | Size | Direct download | Licence | Checked |
|---|---|---|---|---|---|---|---|
| 1 | `minimax_h3_ref2va_pruned_int8_convrot.safetensors`: **the H3 video model** (Ref2VA, int8) | required | `models/diffusion_models/` | 20,970,379,616 B (19.5 GiB) | https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors | MiniMax H3 Community License | ✔ |
| 2 | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`: text encoder (NVFP4: full speed on RTX 50 / Blackwell, works slower on older cards) | required | `models/text_encoders/` | 15,687,142,551 B (14.6 GiB) | https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors | MiniMax H3 Community License | ✔ |
| 3 | `minimax_h3_video_vae_fp16.safetensors`: video VAE | required | `models/vae/` | 5,207,808,496 B (4.9 GiB) | https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/vae/minimax_h3_video_vae_fp16.safetensors | MiniMax H3 Community License | ✔ |
| 4 | `minimax_h3_audio_vae_fp32.safetensors`: audio VAE (sound and voices) | required | `models/vae/` | 605,254,808 B (577 MiB) | https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/vae/minimax_h3_audio_vae_fp32.safetensors | MiniMax H3 Community License | ✔ |
| 5 | `h3-realism-people-t2v-i2v-r2v.safetensors`: **Realism People LoRA** (fal): **the standard look**: real skin, light and handheld motion | required | `models/loras/` | 131,229,656 B (125 MiB) | https://huggingface.co/fal/MiniMax-H3-Realism-People-LoRA/resolve/main/h3-realism-people-t2v-i2v-r2v.safetensors | MiniMax H3 Community License (model card) | ✔ |
| 6 | `AmateurHour_H3_000017500.safetensors`: **Amateur Hour LoRA** (QualityControl), **optional extra**: a casual phone-video / real-footage feel on top of realism | optional | `models/loras/` | 155,110,288 B (148 MiB) | **by hand, Civitai login needed**: https://civitai.com/api/download/models/3317385?fileId=3202919 (page: https://civitai.com/models/2530917?modelVersionId=3317385). Without a login Civitai answers 401; log in on the page and press Download | Civitai: commercial use **for images only**, credit the creator | ✔ (size + SHA-256 from the Civitai API) |
| 7 | `minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors`: turbo LoRA (8 steps, TURBO MODE / TURBO?) | required | `models/loras/` | 620,285,592 B (592 MiB) | https://huggingface.co/drbaph/MiniMax-H3-Turbo-Lora-ComfyUI/resolve/main/minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors | apache-2.0 (repo card) | ✔ |

Total: **43.4 GB**. How the LoRAs are used: **the realism LoRA is the standard** in every video-model workflow (0.9 in H3R-VIDEO with
TURBO MODE off, 20 steps; 0.7 with TURBO MODE on + turbo v4, 8 steps; 0.7 or 1.0 for sheets and images). In the shipped H3R-VIDEO, the
TURBO-MODE-off path (group 1c) also loads **Amateur Hour at 0.5** as an extra: without the file, for commercial video, or when you want the
plain realism look, bypass the *AMATEUR HOUR* node (Ctrl+B). For a **stylized** (non-photoreal) film, bypass the realism and Amateur Hour
loaders as well; the Mumpitz Studio agent does this by itself when you ask for a stylized film.

## 2. Image model set: H3-Image (CHARACTER-CREATOR and H3R-360; needs ComfyUI 0.45 or newer)

| # | File | Level | Put it in | Size | Direct download | Licence | Checked |
|---|---|---|---|---|---|---|---|
| 10 | `minimax_h3_image_pruned_int8_convrot.safetensors`: **MiniMax H3-Image** (int8) | required (creator) | `models/diffusion_models/` | 20,979,314,802 B (19.5 GiB) | https://huggingface.co/Comfy-Org/MiniMax-H3-Image/resolve/main/diffusion_models/minimax_h3_image_pruned_int8_convrot.safetensors | MiniMax H3-Image Community License | ✔ |
| 11 | `qwen3vl_32b_minimax_h3_int8_convrot.safetensors`: text encoder (int8) | required (creator) | `models/text_encoders/` | 27,141,342,152 B (25.3 GiB) | https://huggingface.co/Comfy-Org/MiniMax-H3-Image/resolve/main/text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors (the identical file is also in `Comfy-Org/MiniMax-H3`, `text_encoders/`) | MiniMax H3 Community License | ✔ |
| 12 | `minimax_h3_image_vae_fp16.safetensors`: H3-Image VAE | required (creator) | `models/vae/` | 1,168,505,312 B (1.1 GiB) | https://huggingface.co/Comfy-Org/MiniMax-H3-Image/resolve/main/vae/minimax_h3_image_vae_fp16.safetensors | MiniMax H3-Image Community License | ✔ |

Total: **49.3 GB**. These are the links the workflows themselves carry.

## 3. Needed by one workflow or one switch

| # | File | Used by | Level | Put it in | Size | Direct download | Licence | Checked |
|---|---|---|---|---|---|---|---|---|
| 13 | `minimax_h3_flf2v_lora_v1.safetensors`: 360° orbit LoRA (community, pablodawson) | H3R-TURNAROUND | optional (needed by that workflow) | `models/loras/` | 155,111,424 B (148 MiB) | https://huggingface.co/pablodawson/MiniMax-H3-360-Orbit-LoRA/resolve/main/minimax_h3_flf2v_lora_v1.safetensors | MiniMax H3 Community License | ✔ |
| 14 | `minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors`: Union ControlNet 2.0 | H3R-VIDEO, whenever **VIDEO REFERENCE?** is on (the loader is checked in every mode) | optional | `models/model_patches/` | 4,531,220,608 B (4.2 GiB) | https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/model_patches/minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors | MiniMax H3 Community License | ✔ |
| 16 | **ERP outpaint LoRA** for H3-Image (`minimax_h3_image_360_erp_outpaint_lora_v1.safetensors` in the workflow; used on steps 1–3 of 6) | H3R-360 (**beta**) | Hugging Face (not in the pack) | `models/loras/` | 155,109,896 B (148 MiB), sha256 `08265f302e975ae1b6aa82e350aa71830f465637b62c06507c8abe68985c5ebe` | our own LoRA, not inside the pack: from Hugging Face into ComfyUI's `models/loras/`; the setup agent names the link and the folder. H3R-360 cannot fill the panorama without it | – | – |

Optional switch in H3R-VIDEO, **SILVER + DMAD?** (off by default, only with TURBO MODE on):

| # | File | Put it in (the workflow looks in this sub-folder) | Size | Direct download | Licence | Checked |
|---|---|---|---|---|---|---|
| 17 | `minimax_h3_ref2v_turbo_silver_dareties_comfy_pruned_v2.safetensors` (silveroxides, community) | `models/loras/H3_community/2026-11-30_silveroxides/` | 1,105,883,213 B (1.0 GiB) | https://huggingface.co/silveroxides/MiniMax-H3_tests/resolve/main/silver_official_releases/minimax_h3_ref2v_turbo_silver_dareties_comfy_pruned_v2.safetensors | no licence on the repo card; MiniMax H3 Community License for the base | ✔ |
| 18 | `dmad_minimax_h3_4step_lora_critic_comfyui.safetensors` (DMAD 4-step, ComfyUI copy by silveroxides) | `models/loras/H3_community/2026-11-30_silveroxides/` | 1,957,167,112 B (1.8 GiB) | https://huggingface.co/silveroxides/MiniMax-H3_tests/resolve/62a70a7bcbdfbb90a3ee02257eaec0c0fbc6043b/dmad_4step_comfyui/dmad_minimax_h3_4step_lora_critic_comfyui.safetensors (pinned to an older commit: silveroxides removed the folder from the repo on 2026-12-07; the link still gives the exact file we tested) | MiniMax H3 Community License (DMAD card) | ✔ |

> **DMAD, same name, two files:** the original publisher, https://huggingface.co/ZhengmingYu/DMAD, has
> `minimax_h3/dmad_minimax_h3_4step_lora_critic_comfyui.safetensors` with **1,956,195,960 B** (SHA-256 `a4f54d9e…5b3a7`), a different
> conversion from the 1,957,167,112 B file the SILVER switch was tested with. Not tested in Mickmumpitz Studio (open point). If the pinned
> link above stops working, this is the fallback; compare before you rely on it.

If you put these two files straight into `models/loras/`, pick them again in the two SILVER loaders of group 1b.
**Without these two files:** the SILVER loaders are wired into the graph even while the switch is off, and ComfyUI checks every wired loader
before it runs. Select the two loaders *SILVER DARETIES ref2v v2* and *DMAD 4-step* in group 1b and bypass them (**Ctrl+B**); then H3R-VIDEO
runs without them. (The Mumpitz Studio agent's job templates contain the same two loaders; see `../agent/SETUP.md`.)

## 4. Not needed (nodes that are bypassed in the shipped workflows)

| File | Where | Note |
|---|---|---|
| `MMH3-RealismSlider-V1.safetensors` (alcaitiff, Civitai, 2,700,080 B) | H3R-CHARACTER-SHEET, REALISM SLIDER node, bypassed | tested: it re-casts the face, so it stays off. Link inside the node: https://civitai.com/api/download/models/3421124?fileId=3315156 (page https://civitai.com/models/3014078; ✔ size + hash) |
| `kandinsky_imagesr_2.0_2.7B.safetensors` (4,259,634,360 B) + FLUX.1 `ae.safetensors` (335,304,388 B) | none: H3R-CHARACTER-SHEET / H3R-IMAGE ship without a 2× finish (stills need no upscale) | an alternative still upscaler for your own workflows; needs an extra node pack (`LVKandinskySRModel`). Links if you want it: https://huggingface.co/lvladikov/Kandinsky-ImageSR-2.0-Prune-2.7B/resolve/main/kandinsky_imagesr_2.0_2.7B.safetensors (MIT) and https://huggingface.co/Comfy-Org/Lumina_Image_2.0_Repackaged/resolve/main/split_files/vae/ae.safetensors (the FLUX.1 VAE, apache-2.0) |
| `Ken_voice.flac` | H3R-VOICE, VOICE REFERENCE loader, bypassed | a placeholder name; load your own voice sample there |
| `RealESRGAN_x2.pth` | none | the anime pack needed it; the H3R re-draws pre-scale with lanczos instead |

## 5. Alternatives (pick instead of the default)

| File | Instead of | Why | Put it in | Size | Direct download | Checked |
|---|---|---|---|---|---|---|
| `minimax_h3_video_vae_int8_convrot.safetensors` (**Kijai's**) | #3 | smaller video VAE (3.2 GB, 2 GB less); not tested in Mickmumpitz Studio | `models/vae/` | 3,171,670,912 B | https://huggingface.co/Kijai/MiniMax-H3-experimental/resolve/main/minimax_h3_video_vae_int8_convrot.safetensors | ✔ |
| `minimax_h3_ref2va_pruned_w4a8_mixed.safetensors` (Kijai, experimental) | #1 | 9 GB smaller file for less disk and system RAM; slower than int8 and not tested in Mickmumpitz Studio | `models/diffusion_models/` | 11,770,657,048 B | https://huggingface.co/Kijai/MiniMax-H3-experimental/resolve/main/minimax_h3_ref2va_pruned_w4a8_mixed.safetensors | ✔ |
| `minimax_h3_ref2va_pruned-Q4_K.gguf` / `-Q3_K.gguf` (unsloth) | #1 | GGUF, 11.4 / 8.7 GB; needs the ComfyUI-GGUF node pack and a GGUF version of the workflow (not built) | `models/diffusion_models/` | 11,381,096,544 B / 8,716,105,824 B | https://huggingface.co/unsloth/MiniMax-H3-GGUF/resolve/main/minimax_h3_ref2va_pruned-Q4_K.gguf · https://huggingface.co/unsloth/MiniMax-H3-GGUF/resolve/main/minimax_h3_ref2va_pruned-Q3_K.gguf | ✔ |

> **Same name, two files:** Comfy-Org's and Kijai's `minimax_h3_video_vae_int8_convrot.safetensors` are different conversions
> (Comfy-Org 2,811,065,184 B, SHA-256 `52a2c8c7…60c0e`; Kijai 3,171,670,912 B). The size above is Kijai's, so take Kijai's link.
> Check the size if a decode looks wrong.

If you pick an alternative, select it in the loader node of each workflow (group 1 MODELS + SPEED).

**Smaller cards and the Mumpitz Studio agent:** the setup agent offers the two smaller safetensors files above automatically, by VRAM: the int8
video VAE on cards with 24 GB or less, the w4a8 video model on cards with 16 GB or less (GGUF is not offered). Both are labelled *not tested
in Mickmumpitz Studio yet* and are downloaded only after your yes. When the standard file is missing, the studio uses the smaller one instead and
tells you.

## 6. Custom node packs (no model files)

| Node pack (registry id) | Repository | Used by |
|---|---|---|
| `comfyui-kjnodes` | https://github.com/kijai/ComfyUI-KJNodes | the video-model workflows (Set/Get, helpers) |
| `comfyui-mickmumpitz-nodes` (**1.7.3 or newer**) | https://github.com/mickmumpitz/ComfyUI-Mickmumpitz-Nodes | RESOLUTION, labels, Image Exists; the H3R nodes of H3R-POST and H3R-360 (CPU); Kandinsky 6 VSR (H3R-UPSCALE-K6) |
| `rgthree-comfy` | https://github.com/rgthree/rgthree-comfy | the SWITCHES panel, BEFORE / AFTER slider |
| `Comfyui-MMH3-UltimateUpscale` | https://github.com/bbaudio-2025/Comfyui-MMH3-UltimateUpscale | the H3 re-draw upscale (UPSCALE?, H3R-UPSCALE, H3R-UPSCALE-RTX4K) |
| `comfyui_nvidia_rtx_nodes` (0.2.1 or newer) + `nvidia-vfx` ≥ 0.2 | https://github.com/Comfy-Org/ComfyUI_Nvidia_VFX_Nodes | only H3R-UPSCALE-RTX4K (needs an NVIDIA RTX card, driver ≥ 570.65) |

CHARACTER-CREATOR uses ComfyUI core nodes only.

## 7. Files the Mumpitz Studio agent needs (only if you use `agent`)

| What | Put it in | Size | Direct download | Licence | Checked |
|---|---|---|---|---|---|
| AuraFace v1 `glintr100.onnx` (face match) | `models/face_commercial/auraface_v1/` | 260,694,151 B | https://huggingface.co/fal/AuraFace-v1/resolve/main/glintr100.onnx | Apache 2.0 | ✔ |
| YuNet `face_detection_yunet_2023mar.onnx` (face finder) | `models/face_commercial/yunet/` | 232,589 B | https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx (GitHub: by hand) | MIT | ✔ (size; GitHub gives no hash) |
| Qwen3-TTS-12Hz-1.7B-VoiceDesign (voices from a description) | `<ComfyUI models>/h3r_tts/Qwen3-TTS-12Hz-1.7B-VoiceDesign/` (or `H3R_QTTS_MODELS`); the setup agent asks before it downloads | 4,520,163,832 B (whole repo, 13 files) | the whole repo: https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign (`huggingface-cli download Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign --local-dir <folder>`); main file https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/model.safetensors, 3,833,402,552 B | Apache 2.0 | ✔ |
| Qwen3-TTS-12Hz-1.7B-Base (voice clone from a recording) | `<ComfyUI models>/h3r_tts/Qwen3-TTS-12Hz-1.7B-Base/` | 4,544,229,700 B (whole repo, 13 files) | the whole repo: https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base; main file https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/model.safetensors, 3,857,413,744 B. Both repos include `speech_tokenizer/`; the separate tokenizer repo is not needed | Apache 2.0 | ✔ |
| microsoft `wavlm-base-plus-sv` (same-voice check) | `agent/wavlm-base-plus-sv/` (or `H3R_WAVLM_DIR`) | 404,611,134 B (whole repo, 5 files) | the whole repo: https://huggingface.co/microsoft/wavlm-base-plus-sv; main file https://huggingface.co/microsoft/wavlm-base-plus-sv/resolve/main/pytorch_model.bin, 404,547,053 B | no licence tag on the card (WavLM code: MIT); check before commercial use | ✔ |
| faster-whisper `medium` (checks the spoken words; every machine except Windows on Arm) | `<ComfyUI models>/h3r_asr/faster-whisper-medium/` (or `H3R_ASR_DIR`); the setup agent asks before it downloads | 1,530,571,735 B (4 files: config.json, model.bin, tokenizer.json, vocabulary.txt) | https://huggingface.co/Systran/faster-whisper-medium; main file https://huggingface.co/Systran/faster-whisper-medium/resolve/main/model.bin, 1,527,906,378 B | MIT | ✔ |
| openai `whisper-medium` (checks the spoken words on Windows on Arm; faster-whisper has no Arm build) | `<ComfyUI models>/h3r_asr/whisper-medium/` (or `H3R_ASR_DIR`); the setup agent asks before it downloads | 3,059,917,072 B (11 files) | https://huggingface.co/openai/whisper-medium; main file https://huggingface.co/openai/whisper-medium/resolve/main/model.safetensors, 3,055,544,304 B | Apache 2.0 | ✔ |
| local LLM for Hermes (tested: Qwen4 35B-A3B Q4_K_M in Ollama, 64k context) | Ollama | about 37 GB | https://ollama.com/library/qwen4 (`ollama pull`) | Apache 2.0 | – |

Details: `agent/SETUP.md` and `agent/DISK_SPACE.md`.

## SHA-256 (to verify a download)

```
9255f52b6677845ad238f20dfaafa94727053694127ab7f255c048f0f9365779  minimax_h3_ref2va_pruned_int8_convrot.safetensors
35a88d51044231fe332301d7a62aa81e3f2cba62febeb446e2c1e3e0ef76f2c6  qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors
7c1f131492e7eddacaac9069a61b81bdd39de5cc96561e677c5eab1cdce5e522  minimax_h3_video_vae_fp16.safetensors
8e505d95dd1561d47abd43d4238fd40d9bb1ae9e147ed0a4cba778d76ae4db48  minimax_h3_audio_vae_fp32.safetensors
acc529601d2da117fb81179e76c56e488a3beab1171659d305f04fa3655b787e  h3-realism-people-t2v-i2v-r2v.safetensors
4e31be727c0e7a787f02dfaad346282e3e7a9d3231765688d8df692fe6a28aa4  AmateurHour_H3_000017500.safetensors
7098acf3ee75028fd9fcd948f50fcc8d995057fabb76f86bd3ca2c0ffc58e409  minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors
83eb140f1ff95c068f8a6886e6d3f3d0d4ab2e07bb2fe6d2ef992a51146ee622  minimax_h3_image_pruned_int8_convrot.safetensors
bc2ced0fbea64757fa9acddccfc0b3f4819d1dcf1da6c124d690d368be283923  qwen3vl_32b_minimax_h3_int8_convrot.safetensors
d80e9c2e5cfc9844869961ff5a58c9a9e52182df6bfb30b26018dd7f348721af  minimax_h3_image_vae_fp16.safetensors
14f13e3effaf3e729fdc0c97680344aa63f473be0c55963f963d718b3db2a4d4  minimax_h3_flf2v_lora_v1.safetensors
890af58bb350f0c2f6c409b1c67ea8f4196654297d037769b72de1e6f504c612  minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors
6f085fb58dc3830cadb0fd3a927df730bfb500f9ea1f456a1ad605f0cf928c10  minimax_h3_ref2v_turbo_silver_dareties_comfy_pruned_v2.safetensors
d515f8a37aae98b727ccf8faad8477321a715bf1a6b40f902a3a981c660ae25f  dmad_minimax_h3_4step_lora_critic_comfyui.safetensors   (silveroxides' copy, the tested one)
a7933ea5330113b01c9b60351d8f4c33003f145d8470ac5f0e52ee2effe25c60  glintr100.onnx
8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4  face_detection_yunet_2023mar.onnx
9bb2d96f218c76babd85e0611b85ca8fb330a90546c01a0005e8a58a59593410  minimax_h3_video_vae_int8_convrot.safetensors   (Kijai's)
de2c6c29c4ee702b45e48e40daae3834aeee58ab681c732d9152589a87c89910  minimax_h3_ref2va_pruned_w4a8_mixed.safetensors
2fa5840021cf6967843eaeefde9aaa277e540de02986d5ee3d5b0e6a7a8c9dec  minimax_h3_ref2va_pruned-Q4_K.gguf
1e93dbb3b88177c2ea459bcc86bed45c98e60dd39447306ce65680b590045559  minimax_h3_ref2va_pruned-Q3_K.gguf
```
A size check is enough to catch a broken download.

## Licences
- **MiniMax H3 / H3-Image weights** (Comfy-Org repackages) and every LoRA or adapter on them (realism, Amateur Hour, turbo v4, orbit,
  SILVER, DMAD, ERP outpaint): the **MiniMax H3 Community License Agreement** applies (`LICENSE_MiniMax-H3.txt`). It does **not** cover the
  EU, the UK, South Korea and the USA: apply for a licence with MiniMax first (`README.md`, section 0). Read Section V and Exhibit A
  (use restrictions) before you publish anything.
- **Realism People LoRA** (fal): the model card names the MiniMax H3 Community License.
- **Amateur Hour LoRA** (Civitai): the Civitai licence settings allow commercial use **for images only** and ask for credit to the creator.
  It is an optional extra: for a commercial video, bypass the Amateur Hour node (group 1c, Ctrl+B) or use TURBO MODE; the realism LoRA
  alone is the standard look.
- **Turbo v4 LoRA** (drbaph): the repo card says `apache-2.0`; the H3 licence applies to the base model anyway.
- **SILVER** (silveroxides): no licence on the repo card. **DMAD**
  (ZhengmingYu): the repo card names the MiniMax H3 Community License. Check the pages before commercial use.
- The workflows, the tools and the agent in this pack are by Mickmumpitz, MIT licence (`../LICENSE`, `NOTICE.txt`). They
  contain no model weights; every model keeps its own licence. The H3R nodes are part of ComfyUI-Mickmumpitz-Nodes (MIT); ported
  parts keep their licences: see that pack's notices.
