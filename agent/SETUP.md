# SETUP: run the Mumpitz Studio agent on your computer (beta)

The studio is three pieces: **ComfyUI** with the Mickmumpitz Studio workflows (renders), **Ollama** with a local LLM (thinks), and **Hermes** (the chat app that
connects the LLM to the tools in this folder over MCP). Plan an afternoon. Windows, or Linux with a ComfyUI you already have (section 1).

> Do this **after** the pack works by hand: `../workflows/README.md` (or let an AI agent follow `../workflows/AGENT_INSTALL.md`),
> and render one H3R-VIDEO clip yourself. The studio uses exactly those workflows and models.
> Disk space for the whole agentic pipeline: `DISK_SPACE.md` (≈ 122 GB minimum, ≈ 180 GB for the full studio).

**The easy way:** let Hermes do it. Tell it: *"Set up Mickmumpitz Studio in `<folder>`: follow
`<folder>\agent\AGENT_INSTALL_STUDIO.md`"*. It runs `install_studio.py`, which only shows a plan until you agree (`--yes`),
and it asks before every install and download. **You decide, the agent guides:** it asks you where the films go (a folder you create
yourself and give it the path of), which ComfyUI to use (your existing one, which it checks, or a clean ComfyUI: after your yes it downloads the official ComfyUI Windows portable for your machine (NVIDIA, x64 or ARM64; about 2 GB, from the ComfyUI GitHub releases, checked by size and SHA-256) and unpacks it into an empty folder you created), where its Python environment goes, which models may be
downloaded, and whether the language model stays loaded. Nothing is created or installed without your choice. The installer pins the package versions we tested and installs the CUDA build of
torch (cu130) when it finds an NVIDIA GPU. The sections below are the same steps by hand.
With an existing ComfyUI, the installer also looks through its models folders (including `extra_model_paths.yaml`; read only, nothing is moved) and tells you which models are already there, which sit in a wrong folder and which are still needed.

**Skills first (optional):** `hermes skills install <owner>/<repo>/skills/mumpitz-setup` (owner and repo as in this repository's
address) puts the setup guide into Hermes without the pack. Then say *"set up Mickmumpitz Studio"*: the skill asks where the pack folder is
(download or clone this repository first), shows you the plan and installs the tools and the other two skills after your yes. The
skills alone are only the instructions; the tools, workflows and example cast are in this repository.

## Safety: what the two agents do and never do
- **Your ComfyUI stays yours.** The port is configurable (default **8188**). The agents start, stop and restart only the ComfyUI the setup installed or checked (the `comfyui` tool: when it is not running, when memory is low after earlier jobs, after node packs changed, or when you ask), with one line to you first; a different ComfyUI on that port is left alone, with your own render running they ask first, and they never update ComfyUI or touch any
  other program. They never cancel, clear or reorder other jobs in its queue: if the GPU is busy, they wait and tell you. The one exception
  is your own render: when you say stop, `stop_render` stops (or removes from the queue) only the job this agent sent.
- **Nothing is installed or downloaded without your yes.** The setup agent asks before every download (name, size, where it goes) and
  downloads only files listed in `setup/models_manifest.json`, only from their listed source, and only when it was started with
  `--allow-downloads`. Each file is checked against the exact size (and the SHA-256 where the manifest has one) before it is used; existing
  files are never overwritten. Node packs are installed or updated only by the setup agent, at their tested versions and only
  after your yes (`install_node_packs` / `update_node_packs`; with their Python packages, into ComfyUI's own Python). ComfyUI itself is
  never updated by the agents: they tell you what is
  missing and how to add it. (The installer does the same for what you agreed to in its plan: the studio's own Python environment, the node
  packs at their tested versions (`--install-node-packs`) and, if you chose it, a clean ComfyUI portable in the empty folder you made.)
- **No secrets.** No login or token is needed; the agents don't ask for passwords or keys and don't store any.
- **Your folders.** The agents never create folders on their own: make a folder for your films yourself and give its path
  (`H3R_STUDIO_HOME`; the installer needs it as `--films`).
- **Stays inside its folders.** The studio writes only inside that films folder (`H3R_STUDIO_HOME`) and talks only to local servers
  (127.0.0.1). It deletes nothing.
- **Missing models:** a missing optional LoRA (Amateur Hour, SILVER / DMAD, …) is bypassed and you are told; a missing turbo LoRA turns
  TURBO MODE off; a missing base model, text encoder or VAE stops the job before anything is queued, with the file name to get.
- These protections are the default; you don't need to set anything for them. (`H3R_PUBLIC=0` is only for the authors' own test setup.)
- **Your own photos:** for a real person, it asks you to confirm you have their consent.

## 1. ComfyUI for the studio
The studio sends its jobs to **one ComfyUI**, by default on ComfyUI's standard port **8188**. Start it as usual; if you want to keep working
by hand in a separate ComfyUI, start a second one on another port and tell the studio (`H3R_RENDER_PORT`):
```
python main.py --port 8189            (portable: python_embeded\python.exe -s ComfyUI\main.py --windows-standalone-build --port 8189)
```
- It needs **ComfyUI ≥ 0.45** if you want characters from text (`create_character` uses CHARACTER-CREATOR); 0.37 is enough for video and voice.
- Linux: use a ComfyUI you already have (0.44 or newer); the installer sets one up on Windows only.
- The same node packs and models as the pack (step 3 and 4 of `../workflows/AGENT_INSTALL.md`). If you use a second install, point it
  at your models with `extra_model_paths.yaml`.
- The H3R nodes (H3R Color, Look, Glow, 360, Kandinsky 6 any length) are part of ComfyUI-Mickmumpitz-Nodes 1.7.3 or newer. The setup agent
  installs or updates that pack after your yes (`install_node_packs` / `update_node_packs`; an older folder is moved to `h3r_node_backups/`,
  nothing is deleted), then restart ComfyUI. Never keep a renamed backup copy of a node folder inside `custom_nodes` (ComfyUI loads it as a second node pack); the installer puts its backups in `h3r_node_backups/` next to `custom_nodes`, outside it.
- After updating: restart Hermes (or `/reload mcp`) and start a new chat — the old chat keeps the old tool list; your films are kept.
- Port settings: `H3R_RENDER_PORT` (and `H3R_CREATOR_PORT` if CHARACTER-CREATOR runs on another ComfyUI).
- Before every render the studio only *reads* the queue: if another client's job is running, it waits (up to `H3R_QUEUE_WAIT_S`, default
  1 h) and does not free the GPU memory meanwhile. It never sends clear-queue, history, manager, restart or reboot requests; an interrupt only for its own job, when you say stop (`stop_render`).
- **Look:** realistic (the realism LoRA on, the standard) or stylized. `new_movie` guesses it from your idea and `set_look` changes it;
  stylized bypasses the realism and Amateur Hour LoRAs. Amateur Hour stays off unless you ask for the amateur look (`amateur_look`;
  Civitai licence: commercial use for images only). SILVER / DMAD are optional extras.
- **Quality:** chosen per video, not in the setup: every video starts as turbo (TURBO MODE, faster); after you have seen clips the agent
  offers final (F9N, 20 steps, better). Your last choice is kept in `<films>/studio_defaults.json`, and `set_quality` changes it.

## 2. Ollama and the LLM
1. Install Ollama: https://ollama.com/download.
2. Pull the model we tested: `ollama pull qwen4` (Qwen4 35B-A3B, Q4_K_M, ≈ 37 GB). The studio unloads the LLM during renders only when
   needed (`H3R_UNLOAD_LLM=auto`: unified-memory systems and GPUs with ≥ 80 GB keep it loaded; the setup profile can decide this too). Before every render the studio also checks how much memory it can still use: when the render would not fit next to the chat model, the chat model is paused first and comes back with the next answer (section 6: `H3R_UNLOAD_LLM`, `H3R_JOB_HEADROOM_GB`). With `H3R_UNLOAD_LLM=never` the chat model stays loaded and the studio asks before a render that does not fit. Below `H3R_MEM_FLOOR_GB` (default 4 GB free) a render that loads new models is not started. A render that would not fit even after pausing the chat model (or next to a chat model the studio cannot pause) is not started either: the studio says so before the start and names what helps (a smaller context window for the chat model, pausing it, closing other programs); render anyway only as a last choice, at the user's own request (it can freeze the computer). `status` shows the memory, the chat model as the studio sees it and these settings.
3. The studio needs a **64k context**. Make an alias with a `Modelfile`:
   ```
   FROM qwen4
   PARAMETER num_ctx 65536
   ```
   `ollama create qwen4-64k -f Modelfile`
4. Start Ollama as usual (`ollama serve`, Ollama's standard port 11434). The studio finds it by itself: the server Hermes points at
   (`config.yaml` `model.base_url`), else the standard port 11434, and the model Hermes is set to (`model.default`).
   `H3R_OLLAMA_PORT` / `H3R_OLLAMA_MODEL` override it.
5. On cards where the language model spills into system memory, set `OLLAMA_KEEP_ALIVE=30m` so long tool calls don't unload it;
   the studio still unloads it for renders.

**Alternative: llama.cpp instead of Ollama.** If you already run llama.cpp (install it yourself from https://github.com/ggml-org/llama.cpp),
start `llama-server` with the same model as a GGUF, a 64k context and its chat template, e.g.
`llama-server -m <model>.gguf -c 65536 --jinja --host 127.0.0.1 --port 8080`, and point Hermes at it: `base_url: "http://127.0.0.1:8080/v1"`
(`model.default` = the model name the server reports). Keep it on 127.0.0.1. Unloading during renders: the studio can unload a llama-server
that runs in **router mode** (several models; the port is read from Hermes' `config.yaml` `model.base_url`, or set `H3R_LLAMACPP_PORT`; else 8080); this is best-effort and not yet tested on a real
server. A plain single-model llama-server cannot be unloaded (the studio never restarts it): on smaller cards, stop it yourself during long
renders, or use Ollama. Set `H3R_LLAMACPP_PORT=0` if nothing should be sent to llama-server. With one fixed model (`-m`) the chat model stays loaded and the studio says so once; on a computer with 64 GB of RAM a smaller context (`--ctx-size`) leaves more room for renders. With `--api-key-file` the studio never reads the key, so it cannot pause the chat model: it says so once and offers a smaller context window or a shorter idle unload in the agent; render anyway only as a last choice, at the user's own request (it can freeze the computer). The context window sets the chat model's size in memory (a very large window can make a 35B model hold about 38 GB); on a computer that also renders, set a fixed, smaller window in the agent's settings.

**Chat models we ran with the studio (measured; no smaller model was tested).**
- Qwen4 35B-A3B (Q4_K_M, a file of about 37 GB) in Ollama with a 64k context, on a computer with a 96 GB graphics card: the model
  the studio was tested with. When the agent raised its context window to about 500k tokens, the model held about 38 GB.
- A computer with a 32 GB graphics card and a 36 GB model file: the model did not fit the card's own memory. The setup's
  `recommend` now says how big the model file may be on your card and warns when it is bigger.
- A unified-memory computer with the chat app's own managed llama-server: the chat model held about 55 GB, rising to about 58 GB
  over an evening of work. That runtime sets the context window itself and unloads an idle model after 15 minutes.

We have not run a smaller chat model with the studio, so we don't name one. The context window adds to the model's size in
memory: on a computer that also renders, a fixed, smaller window is the first thing to try (section 5, `llm_context`).

## 3. Python environments
**A. The studio environment** (Python 3.11 or newer): run `install_studio.py` (see "The easy way" above; without `--yes` it only shows
its plan). It makes the environment `h3r_env` in a local folder that never syncs (`%LOCALAPPDATA%\H3R\` on Windows, `~/.local/share/h3r/` on Linux and DGX Spark; `--env` overrides) and picks the right pinned
packages for your machine: x64 + NVIDIA → CUDA torch;
Windows on Arm → CPU torch. On Windows on Arm the spoken-word check uses a slower fallback (transformers Whisper medium on the CPU,
untested; openai whisper-medium, about 3 GB, downloaded by the setup agent to `<ComfyUI models>/h3r_asr` after asking), and the installer needs
Python **3.12 or 3.13 ARM64** from python.org (Hermes' bundled Python 3.14 is refused: there is no Arm torch build for 3.14). Check it with `py -3.13 --version`; if it is missing, the agent offers to
install it with Windows' own winget (official python.org installer, for your user only, no admin rights; only after you say yes).
Then run the installer with it: `py -3.13 "<pack>\agent\install_studio.py"`.
If you pick an environment folder that is synced (a cloud drive or NAS: Synology Drive, OneDrive, Dropbox, …), the installer tells you it
will also be copied to your other computers; keep it or pick another folder. The environment runs the MCP servers, the clip check (`check_clip.py`, `face_aura.py`), the spoken-word
check (`asr_words.py`: faster-whisper `medium`, about 1.5 GB, downloaded by the setup agent to `<ComfyUI models>/h3r_asr` after asking; `H3R_ASR_ENGINE=auto|faster-whisper|transformers`) and the same-voice check (`speaker_sim.py`).
`mumpitz_setup_mcp.py` needs only the standard library.

**B. The voice environment** (Qwen3-TTS, separate because of its pinned packages): `install_studio.py` makes it as `h3r_voice_env`
next to the studio environment (`%LOCALAPPDATA%\H3R\` on Windows, `~/.local/share/h3r/` on Linux and DGX Spark; `--env` overrides), installs the pinned packages for your machine, checks that it loads and writes `H3R_QTTS_PY` into the
Hermes config (`--no-voices` skips it; spoken lines then wait). On Windows on Arm the voices run on the CPU (about 20 s per take);
torchaudio, sox and soxr have no Arm builds there, and the voice worker stands in for them (the 12 Hz voice models don't use them).
By hand: follow https://github.com/QwenLM/Qwen3-TTS (`pip install qwen-tts`), add `librosa soundfile`, and set `H3R_QTTS_PY` to this
environment's `python.exe`.

**C. ffmpeg** is not part of the pack. The setup agent (`ffmpeg_setup`, also in the doctor) looks for one that runs on this computer:
the `H3R_FFMPEG` setting, the path the setup recorded, the films folder's `_studio/bin/<platform>/`, ffmpeg on the PATH, winget's
folder (Windows) and ComfyUI's own imageio-ffmpeg. A candidate counts only after its `ffmpeg -version` run works here; a copy inside
another app's package folder (`Program Files\WindowsApps`) is skipped, because other programs may not start it. When none runs, the
setup offers an install, only after your yes: Windows x64 with winget: `winget install Gyan.FFmpeg` (a GPL full build); Windows on
Arm: the native LGPL v3 arm64 build by BtbN; other systems: the LGPL v3 static build by BtbN for your platform (no GPL parts such as
x264; the studio encodes H.264 with OpenH264), checked against its sha256 and unpacked into `<films folder>/_studio/bin/<platform>/`
with its licence; macOS with Homebrew: `brew install ffmpeg`. An installed ffmpeg is used only after its run check works. To use
another ffmpeg, set `H3R_FFMPEG` to its path. Links and licences: `setup/ffmpeg_sources.json`.

## 4. Model files for the checks and voices (not in ComfyUI)
| What | Where it goes (default) | Or set |
|---|---|---|
| AuraFace `glintr100.onnx` (https://huggingface.co/fal/AuraFace-v1) | `agent/face_commercial/auraface_v1/glintr100.onnx` | `FACE_COMMERCIAL_DIR` |
| YuNet `face_detection_yunet_2023mar.onnx` (OpenCV Zoo) | `agent/face_commercial/yunet/` | same |
| Qwen3-TTS-12Hz-1.7B-**Base** and **-VoiceDesign** (Hugging Face `Qwen/…`, about 9 GB; the setup agent downloads them after your yes) | `<ComfyUI models>/h3r_tts/<model name>/` | `H3R_QTTS_MODELS` |
| `microsoft/wavlm-base-plus-sv` | `agent/wavlm-base-plus-sv/` | `H3R_WAVLM_DIR` |

Sizes and links: `../workflows/MODELS.md`, section "Mumpitz Studio agent". The Mumpitz Setup agent can download the files marked as checked in
`setup/models_manifest.json` (only with `--allow-downloads` and your yes).

## 5. Hermes
Install Hermes (the open-source agent app by Nous Research) and point it at Ollama. In Hermes' `config.yaml`:
```yaml
model:
  default: "qwen4-64k"
  provider: "custom"
  base_url: "http://127.0.0.1:11434/v1"
  context_length: 65536    # must match the server's real context; the setup tool `llm_context` checks it and, after your yes, fixes it (backup first)

mcp_servers:
  mumpitz-setup:
    command: '<LOCALAPPDATA>/H3R/h3r_env/Scripts/python.exe'   # <LOCALAPPDATA> = your %LOCALAPPDATA% folder (the installer's default; it writes these entries for you)
    args: ['-X', 'utf8', '-I', 'C:/path/to/MickmumpitzStudio/agent/mumpitz_setup_mcp.py']
    timeout: 900
  mumpitz-studio:
    command: '<LOCALAPPDATA>/H3R/h3r_env/Scripts/python.exe'
    args: ['-X', 'utf8', '-I', 'C:/path/to/MickmumpitzStudio/agent/mumpitz_studio_mcp.py', '--live']
    env:
      PYTHONIOENCODING: 'utf-8'
      H3R_RENDER_PORT: '8188'                          # the port of your ComfyUI
      H3R_STUDIO_HOME: 'C:/path/to/my_films'          # a folder YOU created for the films; always set it
      H3R_QTTS_PY: '<LOCALAPPDATA>/H3R/h3r_voice_env/Scripts/python.exe'
    timeout: 10800                                     # a 5–6 shot scene with re-rolls can take over an hour
```
The installer copies the skills for you (copies you made by hand are moved to a backup); in compact mode (`H3R_COMPACT=1`) it uses `skills_variants/mumpitz-studio-compact/SKILL.md` as the `mumpitz-studio` skill. Restart Hermes.
Use forward slashes in the paths. **Always start the studio with `--live`**: the dry mode of this beta needs test files that are not
part of the pack.

## 6. Settings (environment variables, all optional)
| Variable | Default | What |
|---|---|---|
| `H3R_STUDIO_HOME` | **required**: a folder you created | where movies, voices and the profile are written. Not set or not existing: the studio and the setup agent refuse and ask you for it; they never create it |
| `H3R_RENDER_PORT` / `H3R_CREATOR_PORT` | 8188 / same | the ComfyUI ports for video+voice / CHARACTER-CREATOR |
| `H3R_COMPACT` | 0 (the installer sets 1 without a graphics card of 24 GB or more of its own, or when the chat model's context window is 96K tokens or less) | 1 = compact mode for small context windows: short tool descriptions, short answers, the short studio skill (`install_studio.py --compact on\|off\|auto`) |
| `H3R_CHAT_WINDOW` | read by the installer | for `install_studio.py`: the chat model's context window in tokens, if you know it. Otherwise the installer reads it once, at install time, from the running model server or its settings, without any key. If the server later starts with a smaller window, the studio says so once and tells you to run the installer again with `--compact on` |
| `H3R_SHARED_CAST` | 1 | characters made before (in the "Studio" project or another movie) are the cast of every movie; `0` = each movie has its own cast |
| `H3R_STANDALONE_TITLE` | Studio | the standing project for work without a movie (a sheet, one shot, a voice, a place picture) |
| `H3R_SHOW_EACH` | 1 | `render_scene` / `finish_scene` return after each finished shot so the agent shows it in the chat right away; `0` = the whole scene in one call |
| `H3R_QUEUE_WAIT_S` | 3600 | how long to wait for other clients' jobs in the ComfyUI queue |
| `H3R_WORKFLOWS_DIR` | `<pack>/workflows` | where the pack's workflow JSONs are |
| `H3R_CAST_DIR` | `<pack>/examples/_inputs` | the example cast |
| `H3R_OLLAMA_PORT` / `H3R_OLLAMA_MODEL` | from Hermes' `config.yaml` (`model.base_url`, else 11434 / `model.default`) | the Ollama LLM the studio unloads during renders when needed |
| `H3R_UNLOAD_LLM` | auto | `auto`: unload only when needed (the setup profile, else: unified memory or ≥ 80 GB VRAM keeps the LLM loaded); in addition, before every render the studio checks how much memory it can still use (Windows: the memory Windows can still hand out; other systems: the free RAM) and pauses the chat model when the render would not fit next to it; the chat model comes back with the next answer; `always`; `never`: the chat model stays loaded, and when a render would not fit the studio says so once per session and offers to pause the chat model for the next render (`status pause_chat_model='next'`), for this session (`'session'`) or not (`'off'`) |
| `H3R_JOB_HEADROOM_GB` | 8 | the memory (GB) kept free on top of what a render needs before the chat model is paused; raise it if renders still run out of memory, lower it to keep the chat model loaded more often |
| `H3R_LLM_NEED_GB` | 28 | how much memory (GB) the chat model needs when the studio cannot measure it (llama-server, or no size from Ollama); after a render the studio releases its render models when the chat model would not fit back next to `H3R_JOB_HEADROOM_GB`, so it can load again; set it to your chat model's size |
| `H3R_MEM_FLOOR_GB` | 4 | below this much free memory (GB; Windows: the memory Windows can still hand out; other systems: the free RAM) a render that loads new models is not started, and the answer says why and what to do; a render whose models are already loaded still runs; `0` turns the floor and the check before a render starts off (the one-time question when Windows has little memory left still comes) |
| `H3R_UNIFIED` | not set (measured) | `1` = this computer's GPU shares the system memory (unified memory), `0` = it has memory of its own; set it only when `status` or the doctor names the wrong one (their `memory` lines say how it was decided). Measured otherwise: a GPU that reports no memory of its own, an NVIDIA GPU next to an Arm processor, or a GPU as big as the RAM that the graphics driver reports as integrated |
| `H3R_UNIFIED_IMAGE_NEED_GB` | 22 | unified memory only: the memory (GB) a picture job is expected to take before this computer has measured its own value |
| `H3R_LLAMACPP_PORT` | from Hermes' `config.yaml`, else 8080 | llama-server in router mode to unload during renders (best-effort, untested); `0` = off |
| `H3R_FFMPEG` | the first ffmpeg that runs here (section 3, C: the recorded one, the films folder's `_studio/bin/<platform>/`, PATH, winget, ComfyUI's imageio-ffmpeg) | another ffmpeg (one with libx264 is used with crf as before) |
| `H3R_QTTS_PY` / `H3R_QTTS_MODELS` | `h3r_voice_env` next to the studio environment (`%LOCALAPPDATA%\H3R\` on Windows, `~/.local/share/h3r/` on Linux and DGX Spark; `--env` overrides; set by the installer) / `<ComfyUI models>/h3r_tts` | voices |
| `H3R_WAVLM_DIR`, `FACE_COMMERCIAL_DIR` | next to the scripts | check models |
| `H3R_ASR_MODEL` | medium | Whisper model size |
| `H3R_ASR_DIR` | – | folder holding `faster-whisper-medium/` or `whisper-medium/` (default: `<ComfyUI models>/h3r_asr` from the setup profile) |
| `H3R_QTTS_TAKES` / `H3R_QTTS_TAKES_CPU` | 3 / 1 | takes per spoken line with a GPU / on the CPU (the best one is kept) |
| `H3R_VOICE_BACKEND` | qwen | `h3r` = make voices with H3R-VOICE instead (no Qwen3-TTS needed) |
| `H3R_UPSCALE_CMD` / `H3R_IMAGE_UPSCALE_CMD` | not set | the upscaler commands (section 7) |
| `H3R_UPSCALE_DETAIL` | 1.0 | how much fine detail the video upscale (the pack's H3R-UPSCALE-K6 workflow) keeps: 1.0 = all of it, the most texture; lower = a little less texture and less flicker. Your own `H3R_UPSCALE_CMD` uses its own setting |
| `H3R_GPU_LOG` | `<studio home>/gpu_bookings.md` | optional booking log, written only with `--live-booking` |
| `H3R_MACHINE` | not set | the machine name the studio writes in its booking lines; not set: "PC" in live bookings (`--live-booking`), else the system and processor type, e.g. "Windows ARM64" |
| `H3R_LOCATION360` | auto | the 360-location tools (beta): on by themselves when the H3R-360 ERP LoRA (from Hugging Face, into `models/loras`) is in a loras folder the setup found; `0` = off, `1` = on. With a location, `add_shot` / `edit_shot` take `background=` (one sentence about what is visible behind the person, read from the shot's view of the place; camera-direction words are refused) and `location_picture="pano"` (the whole panorama as the location picture instead of the view). |

## 7. Upscaling (`finish_shot`, `finish_scene`, `upscale_image`)
`finish_shot`, `finish_scene` and `upscale_folder` upscale with the pack's H3R-UPSCALE-K6 workflow (the Kandinsky 6 video upscaler, 2x, then a detail split against flicker). It needs ComfyUI 0.45 or newer, the node pack ComfyUI-Mickmumpitz-Nodes 1.7.3 or newer (MIT: Kandinsky 6 VSR, H3R Kandinsky 6 any length, Detail Split; the setup agent installs or updates it after your yes) and about 17.5 GB of model files (MIT), which the setup agent offers and downloads only after your yes. Speed and memory: about 11 min per 5-second shot on a 96 GB workstation card; not yet tested on cards with 32 GB or less, it may run out of memory there. The upscale is tested on one computer (96 GB card, 64 GB RAM): a 5 s clip peaks at about 48 GB of system memory (about 43 GB with `--highvram` on big cards); machines with 64 GB of RAM in total are not yet confirmed. Without these files the tools say what is missing and offer the setup agent; everything else works. To use your own upscaler instead, set `H3R_UPSCALE_CMD` as a JSON list, e.g. `H3R_UPSCALE_CMD=["C:/path/python.exe", "-I", "C:/path/my_upscale.py"]`; when it is set, it is used instead of the workflow. `upscale_image` (pictures) always needs your own command in `H3R_IMAGE_UPSCALE_CMD` (not part of this pack); without it, it answers that no still upscaler is configured.

## 7b. 3D layout (optional)
`layout_scene` / `layout_shot` build a simple gray-box set of a scene's place, a camera per shot and a gray layout clip. Install Blender from blender.org (free, GPL; a separate app, not bundled with the pack; tested with Blender 5.1, builds exist for Windows x64 and Windows on Arm). The studio finds it by itself in the standard install folders or on PATH; for an unusual folder set `H3R_BLENDER` to its `blender.exe`. Blender runs headless in the background and never touches an open Blender. Without Blender the 3D-layout tools are switched off and say so clearly; everything else works. The layout clip drives the shot through H3R-VIDEO's exact-layout mode, which needs the Union ControlNet file (`MODELS.md`).

## 8. First run
1. Start ComfyUI (port 8188, or the port you set), `ollama serve` (standard port 11434), then Hermes.
2. First message, for the setup check: *"Check my computer for Mickmumpitz Studio. ComfyUI is in C:\…\ComfyUI and runs on port 8188."*
   The setup agent reads the hardware, checks ComfyUI, node packs and models, and saves a profile for the studio. On smaller cards it
   also offers smaller model files (int8 video VAE at 24 GB VRAM or less, w4a8 video model at 16 GB or less; not tested in Mickmumpitz Studio yet,
   downloaded only after your yes); the studio then uses them by itself when the standard file is missing and tells you.
3. Then: *"Let's make a 30-second film: Lena (the example character) meets her grandmother at the harbour at dawn. Two shots with dialogue."*
   The agent asks at most three questions, plans the shots, shows you the plan and renders only after your OK.
4. Results land in `H3R_STUDIO_HOME/<movie>/`.

## Limits of this beta
a clean ComfyUI install on Windows only (Linux: your own ComfyUI) · one GPU · only local servers · the voice and face checks need sections 3–4 · video upscaling needs the optional Kandinsky 6 files or your own runner, picture upscaling your own runner (section 7) ·
the 360-location tools are beta · the dry mode is not usable without our test files · tested with Qwen4 35B-A3B and
Hermes; other LLMs may skip steps.
