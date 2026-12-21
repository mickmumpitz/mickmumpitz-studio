# AGENT_INSTALL.md: install the MICKMUMPITZ H3R realism pack (for AI agents)

> You are an AI agent (Claude, ChatGPT, …) setting up this workflow pack on the user's computer.
> Follow the steps **in order**, run every **CHECK**, and stop to ask the user when a CHECK fails or a step needs a decision
> marked **ASK**. Don't skip the downloads' size check. Never delete or overwrite files the user already has without asking.
> Humans: the same steps, explained more gently, are in `README.md`.

## Safety rules (they apply to every step below)
1. **Ask before every install, update and download.** Say what it is, where it comes from, how big it is and where it goes; wait for a yes.
   One yes covers that one item, not the rest of the list.
2. **Downloads only from the links in `MODELS.md`** (Hugging Face, GitHub, the registry, and Civitai by the user's own hand). Don't search
   for files elsewhere, don't use mirrors or re-uploads. After each download check the exact size (`tools/verify_models.py`) and, where
   `MODELS.md` gives one, the SHA-256 (`--sha256`). A file that doesn't match: tell the user and don't use it.
3. **No piped scripts, no admin rights.** Never run `curl … | bash`, `iwr … | iex` or downloaded installers you didn't name to the user;
   no `sudo`, no "Run as administrator", no `--break-system-packages`. Never disable antivirus, firewall, SmartScreen, UAC or any other
   security feature, and never add exclusions to them.
4. **Python packages:** only the packages named in this guide, only into ComfyUI's own Python (`PY`), never into the system Python.
   Never install, upgrade or downgrade `torch` / `torchvision` / `numpy` as a side effect; if a `requirements.txt` would change them, stop
   and ASK. Show the user a node pack's `requirements.txt` before you install it.
5. **No secrets.** None of the downloads needs a login or a token. Don't ask for passwords or API keys, don't write tokens into files,
   don't log in anywhere for the user (Civitai and the MiniMax form are the user's own steps).
6. **ComfyUI is the user's.** Its port is configurable (default **8188**; ask the user which port their ComfyUI uses). Never kill, restart or
   update a running ComfyUI yourself, never cancel or clear its queue or other people's jobs: when a restart is needed, ask the user to do
   it. Only send a render (the smoke test) when the queue is empty.
7. **Stay inside your folders:** write only into `COMFY/models`, `COMFY/custom_nodes`, `COMFY/user/default/workflows`, `COMFY/input` and
   this pack's folder. Before you edit any existing file (e.g. a `.bat`), ASK and keep a backup copy next to it.

What gets installed: ComfyUI 0.45 or newer (if missing or too old) · 4 node packs from the registry + 2 node packs that ship with this pack
(`custom_nodes/`) · the **video model set** (MiniMax H3 Ref2VA + text encoder + 2 VAEs + the realism LoRA (standard look) and turbo LoRA, ≈ 43 GB; Amateur Hour is an optional extra) ·
the **image model set** (MiniMax H3-Image + int8 text encoder + VAE, ≈ 49 GB) ·
optional files for single workflows (orbit LoRA, Union ControlNet) · the 10 workflow templates.

---

## 0. License first (EU, UK, South Korea, USA): the user has to apply

The MiniMax H3 Community License does **not** cover the European Union, the United Kingdom, the Republic of Korea and the
United States of America ("Excluded Territories", license §I.5). Users there need a separate license from MiniMax, requested through
MiniMax's application form: **https://platform.minimax.io/h3-license**.

1. **ASK** the user in which country they (or their company) are.
2. If it is in the EU, the UK, South Korea or the USA: give them the form link and tell them to fill it out **themselves**.
   **You must not fill out or submit the form for them** (it asks for their personal/company details and is their legal agreement).
   Wait until they confirm they've applied before you continue with the model downloads.
3. Everyone: point them to `LICENSE_MiniMax-H3.txt` (use restrictions in Section V and Exhibit A, the "machine-generated" disclosure for
   public posts, the revenue threshold for commercial use) and to the **Licences** section of `MODELS.md` (the optional Amateur Hour LoRA
   allows commercial use for images only).

## 0b. Facts you need (don't guess these)

| Item | Value |
|---|---|
| ComfyUI | **v0.45.0 or newer** for everything (CHARACTER-CREATOR and H3R-360 need H3-Image, which needs 0.45). The video-model workflows alone run from **v0.37.0**. Built on 0.37.0 (video) and 0.45.2 (H3-Image) |
| Python / PyTorch | whatever the ComfyUI install brings (portable/Desktop ship CUDA PyTorch). Needs an NVIDIA GPU with CUDA |
| GPU | NVIDIA, **24 GB VRAM or more recommended**. Tested on an RTX PRO 6000 (96 GB) and an RTX 5090 (32 GB). 16–23 GB cards: community numbers only, use TURBO MODE and RESOLUTION 0.75x. Below 12 GB: not supported |
| System RAM | **64 GB recommended**, 32 GB minimum. ≈ 36 GB of video weights and ≈ 48 GB of H3-Image weights are staged through RAM; on Windows the H3-Image workflows need ≈ 50 GB of free commit memory (RAM + page file) |
| Disk | ≈ 45 GB (video set) + ≈ 49 GB (H3-Image set) + optional files + room for outputs |
| Node packs (registry ids) | `comfyui-kjnodes`, `comfyui-mickmumpitz-nodes`, `Comfyui-MMH3-UltimateUpscale`, `rgthree-comfy`; for H3R-UPSCALE-RTX4K only: `comfyui_nvidia_rtx_nodes` |
| Our H3R nodes | part of `comfyui-mickmumpitz-nodes` **1.7.3 or newer** (H3R-POST, H3R-360, H3R-UPSCALE-K6); nothing is copied from this pack |
| Model list | `MODELS.md` (file name, folder, exact size, link, licence) |
| License | `LICENSE_MiniMax-H3.txt` (the models) + `../LICENSE` (MIT: our workflows, tools, agent) + `NOTICE.txt`; keep them with the files if you pass the pack on |
| Workflows | `*.json` in this folder (`261029_MICKMUMPITZ_H3R-<NAME>_1-0.json`) |
| From Hugging Face | the ERP outpaint LoRA of **H3R-360** (beta): `minimax_h3_image_360_erp_outpaint_lora_v1.safetensors`, not inside the pack. The setup agent's `check_models` names the link and the folder (ComfyUI's `models/loras`); a copy in the pack's `models/loras` is still copied over, size + sha256 checked |

## 1. Find (or install) ComfyUI

1. **ASK** the user whether ComfyUI is already installed and where. Common places:
   - ComfyUI Desktop (Windows/macOS): models folder chosen at setup, e.g. `C:\Users\<user>\Documents\ComfyUI\`
   - Windows portable: `...\ComfyUI_windows_portable\ComfyUI\` with `..\python_embeded\python.exe`
   - git / manual: a folder containing `main.py`
2. If there is none, **ASK** which way the user wants:
   - **Clean portable (Windows + NVIDIA, x64 or ARM64), set up by the agent:** ask the user to create an empty folder and tell you its path;
     after their yes, run `agent/install_studio.py --new-comfyui "<folder>"` (it shows its plan first, then with `--yes` downloads
     the official `ComfyUI_windows_portable_nvidia(_arm64).7z` from the ComfyUI GitHub releases, about 2 GB, checks size and SHA-256 and
     unpacks it there). Or let the user download and unpack that file by hand.
   - Otherwise: install **ComfyUI Desktop** from https://www.comfy.org/download (Windows/macOS), or on Linux:
   `git clone https://github.com/comfyanonymous/ComfyUI && cd ComfyUI && python -m venv venv && venv/bin/pip install -r requirements.txt`
   plus a CUDA PyTorch from https://pytorch.org (pick the CUDA build that matches the driver).
3. Set two variables for the rest of this guide:
   - `COMFY` = the folder that contains `models/` and `custom_nodes/`
   - `PY` = the Python that runs ComfyUI (portable: `python_embeded\python.exe`; venv: `venv/bin/python`; Desktop: `.venv` inside the ComfyUI folder)

**CHECK 1:** `PY -c "import torch; print(torch.__version__, torch.cuda.is_available())"` prints `True`.
**CHECK 2:** ComfyUI version: read `COMFY/comfyui_version.py`. **≥ 0.45.0** = everything works. 0.37–0.44 = only the video-model workflows
(tell the user CHARACTER-CREATOR and H3R-360 need an update). Lower: update ComfyUI (portable: `update\update_comfyui.bat`; git:
`git pull` then `PY -m pip install -r requirements.txt`; Desktop: the app updates itself). **ASK** first, because updating can affect the
user's other workflows.

## 2. Hardware and free space

**CHECK 3:** read the GPU name and VRAM (`nvidia-smi --query-gpu=name,memory.total --format=csv`) and the system RAM. Tell the user which tier
they are in (`../README.md`, "Hardware"). Below 12 GB VRAM or below 32 GB RAM: stop and explain; suggest a cloud GPU.
**CHECK 4:** free disk space on the drive that holds `COMFY/models` (or the folder `extra_model_paths.yaml` points to): ≥ 50 GB for the video
set, ≥ 100 GB with the H3-Image set. If the user keeps models elsewhere (`extra_model_paths.yaml`), put the files there instead, in
the same sub-folders. **ASK** whether they want the H3-Image set (CHARACTER-CREATOR; recommended) or only the video workflows.

## 3. Node packs

**Our H3R nodes** (H3R Color, Look, Glow, 360, Kandinsky 6 any length) are part of the registry pack `comfyui-mickmumpitz-nodes`,
**1.7.3 or newer**; nothing is copied from this pack. If `COMFY/custom_nodes` still holds an old `ComfyUI-H3R-Looks` or
`ComfyUI-H3R-Location360` folder, it holds the same nodes: **ASK** the user to move it out of `custom_nodes` (not delete it), for
example into `COMFY/h3r_node_backups/`.
Never keep a renamed backup copy of a node folder inside `custom_nodes` (ComfyUI loads it as a second node pack).

The H3R look nodes need OpenCV (some ComfyUI builds, for example the Windows ARM64 portable, don't have it). It is listed in the
`requirements.txt` of `comfyui-mickmumpitz-nodes`, so it comes with that pack's install below.

**Registry packs:** preferred is **ComfyUI Manager**. ComfyUI Desktop has it built in. The Windows portable may ship without it; turn it on:
```
cd <portable folder>
python_embeded\python.exe -s -m pip install -r ComfyUI\manager_requirements.txt
```
then add `--enable-manager` to the start line in `run_nvidia_gpu.bat` and ask the user to restart ComfyUI. **ASK** before the pip install
and before editing the user's .bat (keep a copy of the original .bat).
Then the user opens a pack workflow; the box **"N errors found → View details"** opens the **Issues** panel: **Missing Node Packs → Install
All** (tell the user which packs that installs, from the table below, and get the yes first), then the user restarts ComfyUI. Or one by one:

| Registry id | Repository | Used for |
|---|---|---|
| `comfyui-kjnodes` | https://github.com/kijai/ComfyUI-KJNodes | Set/Get nodes, helpers |
| `comfyui-mickmumpitz-nodes` (**1.7.3 or newer**) | https://github.com/mickmumpitz/ComfyUI-Mickmumpitz-Nodes | RESOLUTION (MiniMax H3 Resolution), labels, Image Exists; the H3R nodes of H3R-POST and H3R-360; Kandinsky 6 VSR (H3R-UPSCALE-K6) |
| `rgthree-comfy` | https://github.com/rgthree/rgthree-comfy | the **SWITCHES** panel, BEFORE / AFTER slider |
| `Comfyui-MMH3-UltimateUpscale` | https://github.com/bbaudio-2025/Comfyui-MMH3-UltimateUpscale | the H3 tiled re-draw (UPSCALE?, H3R-UPSCALE, H3R-UPSCALE-RTX4K) |
| `comfyui_nvidia_rtx_nodes` | https://github.com/Comfy-Org/ComfyUI_Nvidia_VFX_Nodes | **only H3R-UPSCALE-RTX4K**. Needs an NVIDIA **RTX** GPU, driver ≥ 570.65 and `PY -m pip install nvidia-vfx --extra-index-url https://pypi.nvidia.com`. **ASK** before installing it |

Without the Manager (ASK for each pack): `cd COMFY/custom_nodes`, `git clone <repository from the table>`; show the user the pack's
`requirements.txt` (if it exists) and, after their yes, `PY -m pip install -r <folder>/requirements.txt` (rule 4: stop if it would change
torch or numpy). Then ask the user to restart ComfyUI.

**CHECK 5:** after the restart, the console shows no `IMPORT FAILED` line for these packs and lists the nodes `H3RColor`, `H3RLookGrain`,
`H3R360View` (search them in the node library), and opening each workflow shows no red nodes.
Known harmless red nodes: in H3R-CHARACTER-SHEET and H3R-IMAGE two **bypassed** Kandinsky ImageSR nodes (`LVKandinskySRModel`,
`LVKandinskySRUpscale`) belong to a node pack the pack does not use. They may show red; leave them bypassed.

## 4. Models

We recommend all files in `MODELS.md` sections 1–3 (the user decides; see its *required / optional* table). ASK with the total size first,
then download each file into the folder given there. Two ways, both only with the links from `MODELS.md`:
- **curl** (built into Windows 10/11, macOS, Linux; nothing to install), one file at a time, resumable:
  `curl -L -C - --fail -o <COMFY/models/<folder>/<file>> <link from MODELS.md>`
- **the Hugging Face CLI** (resumes, keeps sub-folders). Check first whether `hf` already works
  (`hf --help`); install it only after a yes, into `PY`, without upgrading what ComfyUI already has: `PY -m pip install "huggingface_hub[cli]"`.
```
# video model set (Comfy-Org repo: its folders match ComfyUI's models/ folders)
hf download Comfy-Org/MiniMax-H3 diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors vae/minimax_h3_video_vae_fp16.safetensors vae/minimax_h3_audio_vae_fp32.safetensors --local-dir COMFY/models
hf download fal/MiniMax-H3-Realism-People-LoRA h3-realism-people-t2v-i2v-r2v.safetensors --local-dir COMFY/models/loras
hf download drbaph/MiniMax-H3-Turbo-Lora-ComfyUI minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors --local-dir COMFY/models/loras
# image model set (CHARACTER-CREATOR, H3R-360); ASK first (49 GB)
hf download Comfy-Org/MiniMax-H3-Image diffusion_models/minimax_h3_image_pruned_int8_convrot.safetensors text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors vae/minimax_h3_image_vae_fp16.safetensors --local-dir COMFY/models
# H3R-TURNAROUND
hf download pablodawson/MiniMax-H3-360-Orbit-LoRA minimax_h3_flf2v_lora_v1.safetensors --local-dir COMFY/models/loras
# only for H3R-VIDEO's VIDEO REFERENCE? (4.5 GB); ASK first
hf download Comfy-Org/MiniMax-H3 model_patches/minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors --local-dir COMFY/models
```
(Older `huggingface_hub`: `huggingface-cli download` with the same arguments.) Without the CLI: `curl -L -C - -o <target file> <link from MODELS.md>`.
`hf download --local-dir` leaves a `.cache/huggingface` folder in the target; it's harmless. None of these repos need a Hugging Face login.

**By hand (the user does these, you explain):**
- **Amateur Hour LoRA** `AmateurHour_H3_000017500.safetensors` (**optional extra**, recommended; Civitai licence: commercial use for images
  only, tell the user): Civitai model 2530917, version 3317385,
  needs a free Civitai login. **Don't log in for the user.** Ask them to download it and put it into `COMFY/models/loras/`. Until it is there,
  H3R-VIDEO with TURBO MODE off needs the *AMATEUR HOUR* node in group 1c bypassed (Ctrl+B); the realism LoRA alone is the standard look.
- The SILVER / DMAD LoRAs (optional switch, sub-folder
  `models/loras/H3_community/2026-11-30_silveroxides/`): see `MODELS.md`. **ASK** whether the user wants them at all.
  **If the user skips SILVER / DMAD:** in H3R-VIDEO, bypass the two loaders *SILVER DARETIES ref2v v2* and *DMAD 4-step* in group 1b
  (select, Ctrl+B) and save the workflow. They are wired even while the switch is off, and ComfyUI refuses to queue a graph with a missing
  LoRA file ("value not in list").
- The **ERP outpaint LoRA** for H3R-360 comes only from the pack's Hugging Face page (`check_models` names the link). Don't search for it elsewhere.

**CHECK 6 (sizes, seconds):** `PY tools/verify_models.py COMFY` → must end with `ALL REQUIRED MODELS OK` (it reads files only, no network).
List every optional file that is missing and tell the user which loader to bypass (Ctrl+B) for it, as `MODELS.md` explains. If the user skipped the image set:
`PY tools/verify_models.py COMFY --set video`.
**CHECK 7 (recommended, minutes):** `PY tools/verify_models.py COMFY --sha256` checks the SHA-256 of every file that has one in `MODELS.md`.

**3D layout (optional, only for the Mumpitz Studio agent):** Install Blender from blender.org (free, GPL; a separate app, not bundled with the pack; tested with Blender 5.1, builds exist for Windows x64 and Windows on Arm). The studio finds it by itself in the standard install folders or on PATH; for an unusual folder set `H3R_BLENDER` to its `blender.exe`. Blender runs headless in the background and never touches an open Blender. Without Blender the 3D-layout tools are switched off and say so clearly; everything else works. The layout clip drives the shot through H3R-VIDEO's exact-layout mode, which needs the Union ControlNet file (`MODELS.md`). ASK before suggesting the Blender install; never install it yourself.

## 5. Load the workflows

1. Copy `*.json` from this folder to `COMFY/user/default/workflows/` → they show up in ComfyUI's **Workflows** sidebar
   (or drag a `.json` onto the canvas).
2. Copy the example cast from `../examples/_inputs/*.png` into `COMFY/input/`: the workflows load `Lena_sheet_2x.png`,
   `Lena_portraits_2x.png` and `Lena_fullbody.png` by default.
3. Open each workflow once. If the Issues panel lists **Missing Models**: a file name or folder in step 4 is wrong; compare with `MODELS.md`.
4. Every workflow has a **START HERE** note top left. Read it to the user. Optional parts are switched in the **SWITCHES** panel (ON = that
   group runs); unused REF IMAGE loaders are bypassed (Ctrl+B).

**CHECK 8:** each workflow opens with nothing under Missing Node Packs / Missing Models (except the known items: the bypassed Kandinsky nodes
and optional files the user chose not to get). Nodes in groups that are switched off by default (VIDEO REFERENCE?,
SILVER + DMAD?, UPSCALE?) are not checked by the frontend until their switch is on, so those files come from `MODELS.md`.

## 6. Smoke test (first render)

Ask the user to start ComfyUI (with the node packs loaded) and tell you its port (default 8188). Check that its queue is empty; if another
job is running, wait or ask, never cancel it. The user presses **Run**, or you queue the one test job after their yes.

If the image set is installed: open `*_H3R-CHARACTER-CREATOR_1-0.json`, switch SIZE off (**DRAFT**), un-bypass group **A · CASTING**, switch
**USE IDENTITY PHOTO?** off (prompt only, the default CHARACTER text), NAME = `smoke_test`, press **Run**. Otherwise: open `*_H3R-VIDEO_1-0.json`, switch **TURBO MODE** on, NAME = `smoke_test`,
Length 3 s, Run (it uses the Lena references from step 5.2).

**CHECK 9:** the console shows the models loading (first load: 1–5 min, depending on disk and RAM) and then sampling steps; a result appears in
`COMFY/output/RealH3/…/smoke_test/`. Reference on an RTX PRO 6000: a CREATOR render 10–40 s after loading; a 5 s TURBO MODE clip about 2–3 min.

Common failures:
| Symptom | Fix |
|---|---|
| `CUDA out of memory` | close other GPU apps; don't start ComfyUI with `--highvram` / `--gpu-only`; TURBO MODE and RESOLUTION 0.75x; for H3-Image on ≤ 32 GB start ComfyUI with `--reserve-vram` (offloading) |
| very slow first run, disk busy | normal: 36–48 GB are read once and staged in RAM |
| Windows error 1450 / `hostbuf_file_reader_read` | not enough free RAM / commit memory while loading: close RAM-heavy apps, increase the page file |
| `Unknown model architecture` / missing `MiniMaxH3…` nodes | ComfyUI too old → step 1 CHECK 2 |
| red `H3R…` nodes | the two folders from `custom_nodes/` are missing or failed to import: check the console for `IMPORT FAILED` |
| red nodes after installing packs | ask the user to restart ComfyUI; check the console for `IMPORT FAILED`; the pack's `requirements.txt` only after a yes (safety rule 4); the Mumpitz Setup `doctor` with the ComfyUI address names a missing Python module of a pack that did not load |

## 7. Report to the user
Tell the user: ComfyUI version, the GPU and RAM (and the tier), the node packs installed, the `verify_models.py` result, what was skipped
(image set, optional files, Amateur Hour if still missing), the smoke-test time, and where the workflows are. Point them to `README.md` for how
each workflow is used, and to `../agent/SETUP.md` if they want the Mumpitz Studio agent.
