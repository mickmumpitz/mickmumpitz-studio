# Mumpitz Studio: the AI agent that makes short films with the Mickmumpitz Studio workflows

A local agent that makes a short film with you, from an idea to a cut. **Hermes** (an open-source agent app) and a **local LLM**
(tested: Qwen4 35B-A3B in Ollama) do the talking; the tools in this folder do the technical work in ComfyUI with the H3R workflows.
A second agent, **Mumpitz Setup**, walks a beginner through installing the pack.

> **Status: beta.** The studio has made complete short films on our machines (one prompt in, 10–15 shots with dialogue out), but this
> stand-alone copy has not yet been run on a fresh computer. It runs on **Windows** only for now. Install the pack (`../workflows`) and
> render a shot by hand first; then follow `SETUP.md`.

## The look
The realism LoRA is the standard. The studio reads what kind of film you ask for; for a stylized (non-photoreal) film it switches the
realism LoRAs off (`new_movie` guesses the look, `set_look` changes it). Amateur Hour (Civitai licence: commercial use for images only)
stays off unless you ask for the amateur look; SILVER / DMAD are optional extras.

## Design: the LLM only writes text and picks a verb
A local LLM loses track of details, so everything mechanical lives in the tools: picture numbers and `<Subject N>`, the THIS SHOT
format, seeds, re-rolls, file names, the face check, the shot length of a spoken line. The model writes plain sentences (a description,
a camera, an action, a place) and calls verbs like `add_shot` or `render_scene`. The tools refuse broken text (negatives, meta wording
like "filmed by…", three people in a shot, an outfit photo plus clothes in the text) with an error that says how to fix it.
When you ask for a spoken shot longer than its line, it keeps that length: the line comes first, then silence to the end of the shot
(`H3R_LINE_PAD=0` switches this off).

Every stage also works on its own: a character sheet, one shot, a voice or a place picture needs no movie (it goes into a standing
project called "Studio"). Characters you made before are the cast of every movie; the agent uses them by name and never makes them again.

**Compact mode** (`H3R_COMPACT=1`) is for local models with a small context window: short tool descriptions, short tool answers and the
short studio skill. The installer switches it on by itself without a graphics card of 24 GB or more of its own, or when the chat model's
context window is 96K tokens or less (`--compact on|off|auto`); a window that shrinks later is named once in the chat.
When the studio files change on disk while Hermes is running, the next tool answer says once that Hermes needs a restart (or `/reload mcp`).

**Your films folder and long jobs.** Every movie has its own folder, `Projects/<Movie>/` in your films folder, and holds everything
it uses: a character from another movie is copied in, so a movie folder can be moved or shared on its own. Characters from your other movies come over only when you name them
(in a shot, a still or a voice line). The studio's own files
sit in `_studio/`. An older films folder is put in this order with `tidy_projects`: the agent first shows the plan (every move and
copy, with the size) and changes nothing until you say yes; it waits while a render runs, and nothing is deleted (left-over files go
to `_archive/`). While a picture or video job runs, the chat shows what it is doing (loading the model, drawing step 3 of 6, ...). If
ComfyUI stops making progress for 5 minutes, the studio stops only its own job, tries once more and tells you; if it stalls again, it
asks you to restart ComfyUI. To stop a render, press Cancel in ComfyUI or tell the agent. On Windows, when ComfyUI still holds memory from earlier jobs and little is left (below 16 GB, `H3R_COMMIT_MIN_GB`), the agent restarts the studio's ComfyUI by itself when nothing is running in it and tells you in one line; a ComfyUI the setup did not record it never touches, there it asks you once: restart it yourself, or try anyway. Picture jobs are faster: reference pictures are sent at a 1024-pixel short edge, and pictures use the same
text encoder as the videos, so it stays loaded. To change a still ("she sits down on the bench", another pose or framing), the earlier
still goes in together with the character sheets; another place or other people make a new still. A pose from a photo (`make_still` with `pose_picture`): the agent first shows the stick figure it read from the photo and makes the still only after your yes; named for a shot, the still becomes that shot's start picture.

## Files
| File | What it is |
|---|---|
| `mumpitz_studio_mcp.py` | the studio MCP server (Hermes talks to it). **Dry run by default**; `--live` renders on your ComfyUI |
| `mumpitz_setup_mcp.py` | the setup MCP server: hardware check, recommendations, model check, downloads (only with your yes) |
| `h3r_llm.py` | shared helper of both servers: finds your LLM server (Ollama or llama.cpp, port from the Hermes config) and reads its real context window |
| `h3r_projects.py` | the films folder layout: one self-contained folder per movie, and the plan / move steps of `tidy_projects` |
| `h3r_watchdog.py` | the stall watchdog: notices a ComfyUI job that has stopped making progress, stops only that job and tries once more |
| `h3r_files.py` | checks and imports your own files (photos, clips, audio): type, size, faces, consent for real people |
| `h3r_turnaround.py`, `h3r_location360.py`, `erp360_core.py` | the turnaround tool and the 360-location tool with its panorama math (360 switches on once its LoRA is in place, see below) |
| `qwen_tts_worker.py`, `asr_words.py`, `speaker_sim.py` | voices (Qwen3-TTS), the spoken-word check (faster-whisper), the same-voice check (WavLM) |
| `check_clip.py`, `face_aura.py` | the clip check after every render: black bars, grid lines, face match (YuNet + AuraFace) |
| `h3i_to_api.py` | converts the CHARACTER-CREATOR workflow to an API job at run time |
| `../skills/mumpitz-studio/SKILL.md` | teaches the LLM the film-making flow, the film grammar and the prompt rules |
| `skills_variants/mumpitz-studio-compact/SKILL.md` | the short version of the studio skill for small context windows (compact mode, see below); kept outside the pack's `skills/` folder, so that folder never holds two studio skills |
| `../skills/mumpitz-setup/SKILL.md` | the install guide for the setup agent |
| `../skills/h3r-workflows/SKILL.md` | what each workflow does, in plain words (for questions and for doing a step by hand) |
| `h3r_ffmpeg.py` | finds ffmpeg for cutting, joining and converting clips (the pack ships none): one already on this computer is used; if there is none, the setup installs it from its original source after your yes (`setup/ffmpeg_sources.json`) |
| `templates/` | the H3R-VIDEO and H3R-VOICE jobs the tools fill in |
| `setup/` | `models_manifest.json` (every model file with its size and link) and `workflow_requirements.json` (ComfyUI version and node packs per workflow) |
| `EXAMPLE_DIALOGUES.md` | three short example conversations (install, a missing detail, your own files) |
| `DISK_SPACE.md` | how much disk the whole agentic pipeline needs |
| `SETUP.md` | **start here**: install Hermes, Ollama, the Python environments, and connect everything |

## The studio tools
| Tool | What it does |
|---|---|
| `status` | dry run or live; whether the render server is up and the GPU free; the settings from the setup profile; which studio version runs, with its date. After an update the agent tells you once which version you now have and what is new; start a new chat to see new tools (your films are kept) |
| `missing_info` | the checklist for a movie, character, shot or voice line: what still has to be asked (at most 3 questions) |
| `new_movie` | starts a movie: title, logline, style preset; guesses the look (realistic / stylized). The look comes from what your story describes, never from the title: a look preset the story doesn't fit (night cinema for a daytime story, for example) is set but asked back in one line. Each new movie asks once: turbo drafts first, or final quality straight away (with the minutes per shot on your computer); until you answer, shots render as turbo drafts |
| `set_quality` | switches a movie between turbo (TURBO MODE, faster) and final (F9N, 20 steps, better); planned shots switch too. Only when you say it should hold for every movie ("always", "from now on") is your choice kept (in `studio_defaults.json` in your films folder): new movies then use it and say so in one line. No choice is saved by itself |
| `set_look` | sets the look: realistic or stylized (a look preset by its name works too), and the optional amateur look |
| `create_character` | makes one version of a character from text or a photo (H3R-CHARACTER-CREATOR) and shows it in the chat; 2–4 versions only when you ask, then it keeps the best face match |
| `pick_character_version` | switches to another version |
| `import_file`, `character_from_files` | brings in your own photos / clips / audio; a character from your own sheet + portrait pair |
| `identity_options` | references vs RefMod vs character LoRA, explained (references are the default) |
| `make_voice`, `voice_line`, `exchange_line` | a voice per character (from a description or your own recording), its lines, and a two-person exchange. With an NVIDIA GPU 3 takes per line, the best one kept; on the CPU 1 take per round |
| `test_voice` | the voices' end-to-end check after the setup: loads the voice model and speaks one test line |
| `set_blocking`, `cross_line`, `check_plan`, `set_continuity` | who stands where, the line of action, a plan check before rendering, what stays the same between shots |
| `add_shot`, `edit_shot` | plans one shot; in a spoken shot where someone walks in, or does other things first and speaks at the end, the walk happens in quiet and the line is said once, at the end |
| `show_prompt` | everything that goes into a shot's prompt, layer by layer, and which tool changes each layer |
| `make_place_picture` | a still picture of a place (location / environment) with CHARACTER-CREATOR's model, about 4 MP; format 16:9 (default: the movie's), 9:16, 4:3, 3:4 or 1:1, also when your description names it; no people unless you ask for them (if a person still shows after the re-roll, it shows you the picture and asks whether to take the person out with an edit) |
| `render_shot`, `render_scene` | renders and checks the clip (also that a camera meant to travel along with the people keeps its distance instead of pushing in); a take the check calls broken is made again once by itself, any further take only on your yes; 2–4 versions of a shot when you ask for choices |
| `pick_take` | switches which version of a shot is kept |
| `stop_render` | stops this agent's own render at once when you say stop (never anyone else's job); the shot stays planned, nothing from the stopped render is kept and its earlier takes stay as they were. A render cancelled in ComfyUI itself is reported the same way ("stopped in ComfyUI, usually someone pressed Cancel there") |
| `wait_for_render` | when you want to wait for a render that runs in the background, the agent waits in the chat and shows each finished clip at once |
| `test_shot` | the H3R test shot: Lena, the example character, turbo, 3 s, no questions; a quick check after the setup |
| `make_turnaround` | an orbit of a character (H3R-TURNAROUND) |
| `review` | a side-by-side preview |
| `assemble_movie` | the cut (also with imported clips) |
| `finish_shot`, `finish_scene` | the 2× video upscale with the pack's H3R-UPSCALE-K6 workflow on the studio's ComfyUI. Optional: it needs ComfyUI 0.45 or newer, the node pack ComfyUI-Mickmumpitz-Nodes 1.7.3 or newer (MIT: Kandinsky 6 VSR, H3R Kandinsky 6 any length, Detail Split) and about 17.45 GB of Kandinsky files (MIT), which the setup agent offers with size and licence and downloads only after your yes; without them the agent names what is missing (node pack, its version or model files), offers the setup agent, and the original takes stay in the cut. The upscale keeps the full detail by default; a lower `H3R_UPSCALE_DETAIL` gives less flicker. Speed and memory: about 11 min per 5-second shot on a 96 GB workstation card; not yet tested on cards with 32 GB or less. The upscale is tested on one computer (96 GB card, 64 GB RAM): a 5 s clip peaks at about 48 GB of system memory (about 43 GB with `--highvram` on big cards); machines with 64 GB of RAM in total are not yet confirmed. An external upscaler command (`H3R_UPSCALE_CMD`, `SETUP.md`, "Upscaling") is used instead when it is set |
| `upscale_image` | upscaling of stills; **needs an external upscaler command** (`SETUP.md`, "Upscaling") |
| `post_look` | the film or phone look after the render (H3R-POST: colour, halation, pro-mist, grain; needs the H3R look nodes of ComfyUI-Mickmumpitz-Nodes 1.7.3 or newer) |
| `notify` | leaves you a message when a long job is done (`outbox.jsonl` in the studio home; Hermes' gateway can forward it to your phone) |
| `tidy_projects` | puts an older films folder in order: shows the plan first, moves only after your yes, deletes nothing |
| `set_scene_state` | what has visibly changed in a scene's place from one shot on (a wrecked room, open windows); added to every later shot of that scene until you change it |
| *(with the 360 LoRA)* location tools | a 360° location per scene (on by itself when the H3R-360 ERP LoRA (from Hugging Face, into `models/loras`) is in a loras folder the setup found; `H3R_LOCATION360=0` / `1` forces it); beta, see `../workflows/README.md` (H3R-360). With a location, `add_shot` / `edit_shot` take `background=` (one sentence about what is visible behind the person, read from the shot's view of the place; camera-direction words are refused) and `location_picture="pano"` (the whole panorama as the location picture instead of the view). |

## The setup tools
`detect_system` (GPU, VRAM, RAM, OS) · `set_folders` (finds `models`, also via `extra_model_paths.yaml`) · `recommend` (a tier from the usable
memory; how big the agent's LLM may be on this card; on Blackwell GPUs, RTX 50 series and similar, it offers once a faster
video model, downloaded only after your yes; if that file is already on this computer, it only asks whether the studio should use it) · `doctor` (ComfyUI version per workflow, node packs, model files, also ones in a wrong folder) · `troubleshoot` (out of memory, red nodes,
ComfyUI too old, wrong folder, cut-off download, slow card) · `check_models` (exact sizes; names the link and the folder of every missing file, also the 360 LoRA on Hugging Face; no download) · `download_models` / `download_status` (only with
`--allow-downloads` **and** your yes in the chat; only from huggingface.co; resumes; never overwrites) · `save_profile` (the settings the studio
uses) · `llm_context` (reads your LLM server's real context window per chat (chats open at the same time share the server's memory) and the model's trained maximum, and flags a setting past it; after your yes it writes it into Hermes' `config.yaml`,
with a backup first, so Hermes compresses long conversations in time) · `comfyui` (start, stop and restart the ComfyUI the setup installed or checked, never another one; the studio agent has the same tool) · `install_node_packs` / `update_node_packs` (the third-party node packs at their tested versions, with their Python packages
into ComfyUI's own Python; only after your yes; an older folder is moved to `h3r_node_backups/`, never deleted) · `copy_workflows` (puts the pack's workflows into ComfyUI's Workflows sidebar, folder `H3R`; a file of yours that differs is backed up first; only after your yes) · `move_skill` (moves a skill the doctor listed, such as one Hermes wrote itself about the studio, to a backup folder; only after your yes, nothing deleted). ComfyUI itself is never updated by the agent; it tells you what is missing.

When a tool fails unexpectedly, the details go to `errors.log` in the films folder's `_studio/` folder (the system temp folder when there is no films folder yet); the agent names the error and offers you that file. Each use of "render anyway" is noted in `_studio/render_anyway.log`.

| Tier | Usable memory | Canvas | Suggested quality | Longest clip | Tested? |
|---|---|---|---|---|---|
| large | ≥ 48 GB | 1.0x | final | 10 s | yes (RTX PRO 6000) |
| standard | 32–47 GB | 1.0x | final | 10 s | yes (RTX 5090) |
| medium | 24–31 GB | 1.0x | draft (TURBO MODE) | 5 s | community numbers only |
| low | 16–23 GB | 0.75x | draft | 5 s | community numbers only |
| minimum | 12–15 GB | 0.5x | draft | 5 s | community numbers only |
| – | < 12 GB | – | – | – | not supported (suggests a cloud GPU) |

Turbo or final is your choice for each video (each new movie asks once; the column is only a hint for this memory size). With unified memory, 75 % of the RAM counts as usable. The studio unloads the LLM during renders only when needed (auto: unified-memory systems and GPUs with ≥ 80 GB keep it loaded). Before each render the studio also checks how much memory is free: when the render would not fit next to the chat model with 8 GB to spare (`H3R_JOB_HEADROOM_GB`), it frees the chat model first and tells you; the chat model comes back with the next answer. `H3R_UNLOAD_LLM=never` keeps the chat model loaded: the check still runs, and a render that would not fit is named once, with the choice to pause the chat model. This works with Ollama and with llama-server in router mode. LM Studio is not covered: on a machine with little memory, close the chat model in LM Studio before you start a render.

## Safety built into the tools
Only local servers (ComfyUI port configurable, default 8188); the agents start, stop and restart only the ComfyUI the setup installed or checked (the `comfyui` tool; never another one on that port, never an update) and never touch other
jobs in its queue; nothing is installed; downloads only through the setup agent, only manifest files, each one after your yes and with a
size (and SHA-256) check; no logins, tokens or passwords stored; files are written only inside the films folder you created and named (`H3R_STUDIO_HOME`); no folders are created on their own; nothing is deleted;
missing optional models are switched off and reported; real people in your photos need your confirmation that you have their consent.
Details: `SETUP.md`, "Safety". When you publish a film, follow the MiniMax licence (for example its disclosure that the content is
machine-generated); the tools don't do that for you.
