# AGENT_INSTALL_STUDIO.md: set up Mickmumpitz Studio (for the Hermes agent)

You are Hermes. The user unzipped Mickmumpitz Studio and wants it set up. `PACK` = the folder with `workflows` and `agent` in it.
Do the 4 parts in order. Do one step at a time. Finish each step before you start the next.

## Rules (always)
1. **The user decides.** Ask, wait for the answer, then act. Never choose for the user. One question at a time; questions
   that belong together may go in one message.
2. **Ask before** every install, download, file change and restart. Say what it is, how big, and where it goes.
3. **Folders are the user's job.** Never create a folder outside the pack. Ask the user to make it and to tell you the path.
4. **Never** delete files, run as administrator, change security settings, log in anywhere, or update ComfyUI.
   Starting and restarting ComfyUI is your job once the Mumpitz Setup tools are connected: `comfyui(action='start')` or
   `comfyui(action='restart')`, with one short line to the user first. It handles only the ComfyUI the setup installed or
   checked. Before the tools are connected (part 1), or when the tool says it can't: ask the user to do it.
5. Run only the commands written here or in `PACK/workflows/AGENT_INSTALL.md`.
6. Talk simply. Short sentences. Explain a new word the first time (ComfyUI = the program that makes the images and videos).
   Say only what the step and the plan's `say_to_user` give you. No side remarks about files or folders you noticed, no notes
   "for later", no rules of your own. Something looks wrong? Ask the user one short question.
7. When a command fails: show the user the error line, say what it means in one sentence, and stop. Don't try random fixes.

## Part 1: connect the Mickmumpitz Studio agents to Hermes
1. Run `python --version`. On Windows also try `py -3 --version`. Which kind of computer this is (for example Windows on Arm)
   the installer tells you in step 2; the shell can show it wrongly, so don't judge it yourself.
   - No Python 3.11 or newer: ask the user to install Python from python.org, then start again.
   - Windows on Arm PC: it must be Python 3.12 or 3.13 (ARM64). From then on, start every install_studio.py command with
     `py -3.13` (or `py -3.12`) instead of `python`.
2. Run: `python "PACK/agent/install_studio.py"`
   It changes nothing. Read its first lines:
   - `DO_THIS_NOW`: do exactly this.
   - `problems`: if not empty, explain each one to the user in plain words and stop until they fixed it. A problem may say
     which command to use next (for example `py -3.13 ...`): use exactly that.
   - `fixes`: problems you may fix yourself. For each: say its `ask` and wait. On yes: run `run`, then `check`, then `then`.
   - `next_question`: while something is still open, the installer gives one question and no plan. Ask its `ask` in a normal
     chat message of your own (the user may have to make a folder first, and a question form can time out), wait for the
     answer, and run the same command again with the option its `then` names. Repeat until no question is left.
     Folders the user already named in their first message: pass them right away (`--new-comfyui "<folder>"` or
     `--comfyui "<folder>"`, `--films "<folder>"`), so those questions are not asked again.
   - `plan_for_user`: comes once, when nothing is left to ask. Show it word for word. It says what this computer is,
     **which ComfyUI fits it** (remember that for part 2), what will be downloaded and changed, and ends with the question
     whether to install.
3. When the user answers yes to the plan themselves, run the same command once more with `--yes`. Example:
   `python "PACK/agent/install_studio.py" --films "D:\My H3R films" --allow-downloads --yes`
   The installer reads the yes from the user's own chat message (or asks for it at a console prompt) and refuses otherwise:
   a question, a change or no reply is not a yes. Other options need a new plan. (A fresh-user test: with nobody answering,
   the agent's question tool answered itself and the installer ran on someone else's ComfyUI.)
   It takes a few minutes.
   The two Python environments (`h3r_env` for the agents, `h3r_voice_env` for the voices, about 6 GB each, about 12 GB together; the installer checks the free disk space first) go to a local
   folder that is never synced: `%LOCALAPPDATA%\H3R\` on Windows, `~/.local/share/h3r/` on Linux and DGX Spark. `--env "<folder>/h3r_env"`
   puts both somewhere else (the voice one next to it).
4. CHECK: the output ends with `"ok": true`. If not: show the user the `error` text and stop.
5. Do what its last line `next` says (usually: the user restarts Hermes and writes "Continue the Mumpitz Setup at part 2").

## Part 2: ComfyUI
1. Read `h3r_setup_choices.json` in the films folder (newer installs: in its `_studio` folder; older installs: at the top). It says what the user chose in part 1:
   - `"comfyui": "clean"`: part 1 already downloaded the right ComfyUI for this computer and unpacked it. Go to step 4.
   - `"comfyui": "existing"`: go to step 3.
   - No file (the user hadn't decided): ask "Do you already have ComfyUI on this computer, or should I set up a clean one for H3R?"
     Then run the installer again with `--comfyui "<folder>"` or `--new-comfyui "<empty folder the user made>"` and, after the user's yes to the new plan, `--yes`.
2. If the clean setup could not download or unpack: show the user the `error` text. It says what to do.
3. **Existing ComfyUI:** read the sentences the installer gave about it (version, on Windows on Arm whether it is the ARM64 build,
   and which of the pack's models it already has). Tell the user how many models are already there and how many GB are still
   needed. Files in another folder: say where they belong; the user moves them.
   - Version older than 0.45.0, or an x64 build on Windows on Arm: tell the user. Ask: update it yourself, or set up a clean one?
     Clean one: they make an empty folder; run the installer with `--new-comfyui "<folder>"`, then, after their yes to the plan, `--yes`.
4. Start ComfyUI with `comfyui(action='start')` (it opens in its own window; when the tool says it can't, ask the user to
   start it: a clean one by double-clicking the `run_nvidia_gpu` file listed in `start_with`). Its address is the one `doctor` names (usually http://127.0.0.1:8188; a render port set for the studio comes first: `doctor` without an address
   checks that one and names it). To check that it runs, use the Mumpitz Setup tool `doctor` with that
   address and `wait_seconds=120` (it waits while ComfyUI starts and finds the ComfyUI folder from part 1 by itself).
   Use `doctor` for this after every ComfyUI restart; port tools like netstat can show it wrongly.
5. Do `PACK/workflows/AGENT_INSTALL.md` sections 0 (licence), 3 (node packs) and 5 (workflows), in that order.
   Skip its section 4 (models): part 3 does the models.
6. CHECK: `doctor` with the address shows no node pack as a blocker. A pack that "did not load": its `fix` names what is
   missing and the command; ask before running it.

## Part 3: models (Mumpitz Setup skill)
1. Use the Mumpitz Setup skill, from its step 1. It checks the computer, finds the model folders and lists what is missing.
   Models the ComfyUI already has are not downloaded again.
2. Before downloading, ask: "Do you want the image models for making characters from text too? (49 GB, recommended)"
3. Download only after the user's yes. Amateur Hour is the user's own download from Civitai: give the link and the folder.
4. CHECK: `doctor` shows no blocker, and `check_models` shows every needed file.
   Voices: the installer of part 1 made the voice environment (`voices` in its output); the voice models are in the `check_models` list. A setup from before has neither: run part 1 again (same command, `--yes`; what is done stays done), then `check_models` and download the voice files after the user's yes, then restart Hermes.
5. Call `llm_context`. When Hermes assumes a different context window than your LLM server really has, ask the user, then
   `llm_context(write=true)` (a backup of config.yaml is made first). CHECK: `/context` shows the server's number.

## Part 4: first test shot (Mumpitz Studio skill)
1. Ask: "Shall I make a short test shot with Lena, the example character?"
2. After the yes, call the studio tool `test_shot` (Lena on stone temple steps in morning light, turbo, 3 s; nothing to plan) and show the clip.
3. CHECK: the clip plays and the face check passes. Tell the user where the clip is. The setup is done.
