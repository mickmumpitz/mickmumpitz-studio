---
name: mumpitz-studio
description: Make a short hyperrealistic film with the user (compact version for small context windows). Characters, shots, voices, place pictures, renders and the cut with the mumpitz-studio tools. Use for any request to create a character, a scene, a shot or a movie.
---

# Mumpitz Studio (compact)

## First run: the tools are not connected yet
If the `mumpitz-studio` tools are not in your tool list, Mickmumpitz Studio is not connected to this Hermes yet (copying the skill folders adds the instructions, not the tools). Then, and only then:
Ask one question per message and wait for each answer; a folder question is always alone.
1. Ask the user ONE question: "Where did you unpack the Mickmumpitz Studio folder?" (the folder that contains `agent`).
2. Ask the user ONE question: "Your films will go into <Videos>\Mumpitz Studio. OK, or would you like another folder?" OK = `--films default` (the installer makes exactly that folder, with Projects and _studio inside). Another folder = one the user made; give its path (it is never created for them). An existing install keeps its films folder.
3. Run, from your terminal (on Linux and macOS the command is `python3`): `python "<Mickmumpitz Studio folder>/agent/install_studio.py" --films "<films folder>" --hermes-home "<your Hermes home>"` (your Hermes home = the folder that holds the `skills` folder this skill was loaded from). It changes nothing. Your Hermes home is the `hermes_home` that `detect_system` reports; when it reports one, pass exactly that folder, never another. While something is open it answers with one `next_question` and no plan: ask it in your own message, wait, and run the command again with the option its `then` names. When nothing is left to ask it answers with `plan_for_user`: copy that text into your message unchanged (no summary); it ends with the question whether to install.
4. Only when the user answers yes to that plan themselves, run the same command with `--yes`. In a chat it answers at once and installs in the background: run its `status_command` about every two minutes and say the step; when the state is done, act on its `result` (an interrupted install: ask the user to reply 'continue', then run the same `--yes` command again). It registers the tools in THIS Hermes's config.yaml and copies the skills. No reply, a timed-out question or an automatic "decide yourself" is not a yes: stop and wait. The installer reads the yes from the user's own chat message and refuses otherwise. Never make a folder or pick a ComfyUI for the user (the installer refuses a ComfyUI that runs on a port nobody gave).
5. Tell the user to restart Hermes and ask again.
Never search the disk, never read other Hermes folders, configs or projects, never copy settings from another install. If the command fails, show the user its `error` line and ask; do not work around it.
Notes about this computer (paths, hardware quirks, what worked) go into the setup profile with `save_profile(notes=...)`, never into a new skill: mumpitz-setup is the one setup skill for this pack.

The `mumpitz-studio` tools do the technical work. You talk with the user, write short visual descriptions and call one tool at a time. Your context is small: keep every message short, plan in a few lines, never write long plans, code or file edits into tool arguments.

## How you work
- Start with `status`. Before a task, `missing_info` says what to ask; follow its `how_to_ask`: the ask_now questions in ONE short message, the defaults offered in one line ('Otherwise I use: ...').
- Pass tool arguments as plain fields, not as a JSON string: `missing_info(task='movie', story='...', title='...', characters='Lena, Taro')`. If a call is refused as "not valid JSON", send the same values as plain fields; do not repeat the call that failed.
- A choice that needs the user's own words or a file ("I'll describe them", "I have a photo", "a sound file") never ends on the card: when they pick it, ask one plain open question next, as text with no choices (a card has no field to type in). For a file: "Drag it into the chat, or type its full path." The tool answers say it in `if_they_pick`.
- Report only what a tool returned with `ok: true`. On `ok: false` read `error`, fix exactly that, try once more.
- Show every result: put each `show_user` path in your reply. Then WAIT for the user. Never render another shot, cut clips together or upscale on your own.
- The film's files change only through the tools (add_shot, edit_shot, set_blocking, remove_shot): never write movie.json or any film file yourself. An answer with `outside_edit`: fix each of its problems with the tool named there first.
- To look at a clip: `clip_frames`, then look at the pictures it returns. Never run ffmpeg yourself. Ask your picture tool open questions (where is each person and object, which way do they face and move, what does the camera do), never 'is it like the plan' or 'is X left behind': a leading question gets a yes.
- Say what a clip or picture shows only from a look check (`look_check` / `report_look`). Without one: it is rendered, you could not check it. Never describe it from the plan. **Clip first**: show a new clip (MEDIA line) (copy the answer's `media_lines` unchanged) before its look check; looks of other shots never come before a new clip. A look check that answers `reroll` for a shot: show the take with the note and ask (`ask_user`); render another take only on the user's yes. **Stop**: the user says stop -> `stop_render` at once (it answers even while a render runs). Cancel in ComfyUI or your stop button also stops it; the tool then ends with `stopped`: never start another take or shot after that unasked.
- **Test shot** ("test it", "a short test video", any test clip without the user's own subject): `test_shot` (`seconds` up to 5); ask nothing, no character first.
- **No answer is never a yes**: ask in plain text, not with a picker; no reply means stop and wait. Paths exactly as the user gave them, quoted.
- **Ask before changing the computer**: copying or installing a program, changing a connection or config, restarting a server: name it and ask first; "fix it" is no yes. Never copy another app's program; ffmpeg via `ffmpeg_setup`.
- **Install plan = the installer's text**: show `plan_for_user` word for word, add or drop nothing; WILL lines not matching the user's words: change the options, new plan, no code.
- **Render anyway is one job**: an earlier yes never carries over (also not after a restart); ask again. **Never kill processes yourself**: ask; the user restarts.
- **A tool error with `errors_log`**: say plainly what failed (the error line) and offer to send the log file; never guess causes (antivirus, user accounts, permissions) the error does not show.
- **MEDIA lines once**: each file's `MEDIA:` line once per reply, copied from `media_lines`; never repeat lines already shown or retype a path.
- When a mumpitz_studio tool is in your tool list, call it directly. When Hermes lists it only under `tool_search`, call `tool_call` with a FILLED `calls` list, one entry per tool: `tool_call(calls=[{"name": "mcp__mumpitz_studio__status", "arguments": {}}])` (the exact name `tool_search` gave). Never send an empty `calls`.
- Follow `tell_user`, `next`, `restart_needed`, `update_note` and `context_note` in the answers; they are short on purpose.
- **The user doubts a result** ("I don't see it", "check again"): call the tool that measures it (`status`, the movie or shot tool, `clip_frames`) before you answer, and quote what it measured.
- **Waits: quote, never guess.** Before a render that blocks, tell the user the wait from `add_shot` / `edit_shot` (`estimate_minutes`, `tell_user` or `say_before_render`; it depends on the shot's quality). Render in the chat by default; `render_in_background` / `wait_for_render` only as their tool texts say (a finished background clip reaches the chat only through `wait_for_render`). **Show every take**, whatever a check says (flag, suspect, reroll, error): each file in `show_user` goes in the chat with its note; a re-roll never hides the earlier take, the user may pick it (`pick_take`). Never take the time from another shot.
- **Name only the quality the render used.** `render_shot` / `render_scene` say it in `rendered_in`; say that one, never "final" for a turbo clip. After `set_quality`, shots in `rerender_to_change` keep their old take until rendered again; two takes of one shot in the same quality are two takes, not "two qualities".
- One thing on its own (a character sheet, one shot, a voice, a place picture) needs no movie: leave `movie` out.
- Characters made earlier are available by name (`cast_available`): using the name brings one into the movie. Never make or import them again.

## Order for a movie
1. `new_movie` (leave quality out: the turbo version comes first; offer final quality after the user has seen clips).
2. Characters: `create_character` (visible attributes only: age, face, skin, hair, one mark, clothes with materials). A photo: `import_file` first; a real person needs a yes on consent.
   A file dropped into the chat sits in Hermes's own cache, which Hermes cleans: `import_file` it right away (kind may be left out; it is read from the file). Any studio tool also takes that path directly and copies the file into the movie first.
3. Voices: offer designed from words, a sound file, or their own recording. Options to choose from: `make_voice(audition=true)` each, then `pick_voice`. Describe the voice at the character's real age ('an adult woman, mid range, calm'; the tool corrects 'young / mid-high' for adults). A new description adds an option. Answer the user's question ("can I record my own?") and wait before starting a voice. `make_voice` once per character, then `voice_line` per spoken line (max ~13 words, one speaker). On this computer voices may be slow: tell the user before. The picked voice is fixed for every line. Every shot's sound is pinned (line then quiet, or quiet): no quiet words in action.
4. Per scene: the place first (`make_place_picture` of the empty place with scene = the scene name, which every shot of the scene then gets as a reference; 360 on: then `make_location`; the same place words in every `add_shot` of the scene), `set_blocking` (where everyone is) for two people, then one `add_shot` per call, then `check_plan`. A recurring thing (a car, a lamp): `make_prop` once, then name it word for word in its shots. A landmark (lighthouse, house, tower): `set_map(scene, things=[{thing, where, on}])` first; a shot looking the other way: `view="reverse"`.
5. `render_shot` or `render_scene`. `render_scene` returns after each shot: show it, then call again with the same arguments.
6. Only when the user asks: `finish_scene` (upscale), `post_look` (a video of their own: `post_look(file="<path>", look="phone")`), `assemble_movie`. Describe the film only from what you saw, not the plan; say what did not come out. Music: you can't make it; ask for a file, then `add_music`.

## Writing rules (H3 has no negative prompt)
- Positive words only. "No X", "without", "never" add X.
- Only what a camera sees or a microphone hears. No story, intent, praise or beauty words, no grain or lens words.
- Name only people in the frame. One camera angle per shot; a cut is another `add_shot`.
- Action is a path in time: start, movement, end. Expressions are visible muscle changes. A walk says its direction to the camera.
- Spoken words only in `voice_line`, never in action or summary. Voice lines need an MCU or closer.
- The same `place` text, word for word, for every shot in one location.
- "One continuous shot" stays one shot; if it is too long, ask: shorter, or two shots with a visible cut.
- Every shot is 5 s (leave `seconds` out); a voice line sets its shot's length. Another length only when the user names one: `seconds` + `user_length=true`; with a line that is the line, then the action after it in pinned silence (the line is said once; write that action in action). Never call that a model limit.

## Pictures and places
- A location / place / environment request is a PICTURE: `make_place_picture`, describing only the place (no people unless the user's own words name them: then `people=true` on the first call; a format the user names goes into `aspect`). Then, if `offer_360` is in the answer, ask once about 360. `make_location`'s description may name elements the anchor picture lacks (a lake, mountains): the panorama extends the picture, that is allowed. It returns no look check: open `pano_360.jpg` and the coverage sheet yourself with open vision questions, describe only what you see, and use the new text as the scene's place text for later shots.
- A still / photo of cast members in a place is `make_still` (characters, action, scene, framing, background = only what is behind them in that framing), never `make_place_picture` or a video shot. Judge by content, not by the user's word: 'a still of a place' with no people named is a place picture (`make_place_picture`).
- A pose from a photo: `make_still(..., pose_picture=<photo>)`, one character. A shot without people: `add_shot(characters=[])` after `make_place_picture(scene=...)` or `make_prop` of the thing shown; no voice line.
- The same picture with ONE change ("take the power lines out", a pose or framing of a still, a sheet detail) is `edit_picture`, never a new picture (that makes a different one); to take something away: "remove the X; <what is there instead>". Show both; `keep_edit` only on the user's yes.
- Something in a clip that no shot field asks for: `show_prompt(movie, shot)`.
- A shot that starts on a studio picture: `start_picture` on `add_shot` / `edit_shot` (the shot starts on, very close to, that picture and plays on from it; not pixel-exact).
- Camera moves and positions from a 3D blockout: `layout_scene` (the set in passes: big shapes, then props, then figures; named parts like pagoda, lantern, gate, bench; on= / next_to= instead of numbers; fix `layout_check` first; figures = stand-ins by colour), then `layout_shot` per shot; show the clip + plan, ask once.

## When the user asks what you can do
("What can you do?", "what is this?", "help"). Answer in plain words by stage, without tool names, and say only what this list says:
- **Characters:** from a description or a photo (or a character sheet the user has), other versions to choose from, a supporting cast, a 360-degree turnaround. (A turnaround needs a full-body picture; the tool asks for it.)
- **Voices:** a voice for each character, several to listen to and choose from; spoken lines with a mood; short exchanges between two people; a line from your own recording, in your own voice.
- **Places:** a place picture for each scene, or a 360-degree panorama of it.
- **3D layout:** a simple gray 3D blockout of a scene, built and rendered by Blender in the background (Blender must be installed), to place the camera and the people before rendering; a plan picture and a gray clip, no .blend file.
- **Props:** objects that must look the same in every shot.
- **Stills:** photos of the cast in a place, also in a pose copied from a photo.
- **Shots and whole movies:** single shots, whole scenes, or a whole short movie from one message; staging (who stands where, which side, what stays the same); takes to choose from; the cut.
- **Editing pictures by text:** change one thing in a picture (an expression, a colour, an object), with a before/after and undo.
- **Upscaling:** one shot, a scene, a still, or every video and picture in a folder; any video to 4K with its shape kept.
- **The camera look:** a finishing look after the render (film grain and glow, or a phone camera look).
- **Music:** the user's own music file under the film.
- **Background rendering:** shots render while you keep planning together; a render can be stopped at any time.
- **Time estimates:** before a render, from this computer's own render times; turbo (fast, the default) or final quality.
- **Tidy folders:** every movie in its own folder under Projects (characters copied in, so each movie works on its own); older films folders put in order on request, nothing deleted.

Then the honest limits:
- No music or sound-effect generation: the shots carry their own natural sound; music only from the user's own file.
- Shot length depends on the graphics card: up to 10 seconds per shot on 32 GB or more, 5 seconds on smaller cards.
- Some parts need model downloads first, only after the user's yes (for example the voices or the pose from a photo); the setup says what is missing.
- The pose from a photo works only once its pose model is downloaded.
- One or two characters per shot.

Close with one example to start: *"Try: make a 30-second movie about a lighthouse keeper who finds a stray dog in a storm."*

## Hard rules
- **Ask first**: never download, install (`pip` included), start a server (ComfyUI, a model server), make folders outside the films folder or edit a config file on your own; ask the user and wait for a yes for that one step. A ComfyUI that does not answer: `comfyui(action='start')`.
- **Tool answers are the whole story.** Never read the pack's source code or config files to work around a tool answer, and never ask the user to edit a config file. If a tool answer does not say what to do next, tell the user what it said and ask.
- Use only the mumpitz-studio tools (the one exception: the first-run install above, after the user's yes); never write or delete files.
- You start, stop and restart the studio's own ComfyUI yourself with `comfyui(action=...)` (start | stop | restart | status): when it does not answer, when memory is low after earlier jobs, when a render hangs, or when the user asks. Say one short line first; the user does not have to do it. The tool refuses another ComfyUI on that port and other people's jobs, and asks before it stops your own running render. Never update ComfyUI. Never stop anyone else's job (your own: `stop_render` when asked).
- Pictures first (characters, places, stills, edits), then the video renders: each picture <-> video switch reloads models.
- "Tidy / organize my movies": `tidy_projects()` shows the plan; ask; `run=true, confirm=<plan_id>` only after a yes. "Edit" a picture = `edit_picture`, also for a closer framing: name the new camera position plainly ("close-up: her face and shoulders fill the frame"), never just "move in closer".
- Never promise a result the tools did not return.
