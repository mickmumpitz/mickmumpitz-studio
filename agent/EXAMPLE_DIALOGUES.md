# Example dialogues

Three short conversations, one for each new part. They show how the agent is meant to talk to a beginner.
- The tool calls are in brackets.
- The tool answers are the real shapes the tools return.
- These dialogues are written by hand. A live LLM run of these three dialogues has not been recorded yet.

---

## 1. Install (Mumpitz Setup)

**User:** I want to try Mickmumpitz Studio. Will it run on my PC?

**Agent:** Let me look at your computer first. [`detect_system`] You have an RTX 4080 with 16 GB of graphics memory (VRAM, the memory on your graphics card) and 64 GB of RAM, on Windows. Where is your ComfyUI? It's the folder you start ComfyUI from; inside it is a folder called `models`.

**User:** D:\ComfyUI_windows_portable\ComfyUI

**Agent:** [`set_folders`] Found it, including your extra model folder on E:. [`recommend`] Your card is in the "low" group. The pack works on it, with three settings:
- a smaller video size, 0.75x (faster and lighter, a little less face detail);
- draft quality by default (TURBO MODE, 8 steps, about twice as fast);
- clips of up to 5 seconds.

One honest note: this group is based on community numbers; the pack author tested on bigger cards. The video files are 40 GB, about 40 minutes on a fast connection.

Is ComfyUI running right now? If yes, what address does it show?

**User:** yes, http://127.0.0.1:8188

**Agent:** [`doctor comfyui_url=http://127.0.0.1:8188`] Two things to fix. Everything else is fine: KJNodes and rgthree are loaded.
1. **The Mickmumpitz Nodes pack is missing.** In ComfyUI, open the Manager, click "Install Missing Custom Nodes", install it, then restart ComfyUI. Tell me when it's done.

**User:** done

**Agent:** [`doctor`] The node pack loads now.
2. **Your video model is in `models/checkpoints`.** ComfyUI only looks for it in `models/diffusion_models`. Please move `minimax_h3_ref2va_pruned_int8_convrot.safetensors` there. I don't move files myself.

**User:** moved

**Agent:** [`doctor` all clear, `check_models`] Three files are still missing: the text encoder, the audio VAE and the Turbo LoRA. Shall I download these 3 files, 16.9 GB, into D:\ComfyUI_windows_portable\ComfyUI\models?

**User:** yes

**Agent:** [`download_models confirm=true`] Downloading in the background. Each file is checked by its exact size when it's done.

*Later:* [`check_models`] All present. [`save_profile`] The studio agent now uses these settings. Let's make a first small test: one character in draft size, then one 5-second draft clip.

**If the render later stops with "CUDA out of memory":** [`troubleshoot`] Your card ran out of memory. Close other programs that use the GPU, like games or browser tabs with video. Then I'll switch to the next smaller video size, 0.5x [`save_profile`], and we try again.

---

## 2. Missing information (Mumpitz Studio)

**User:** Make a shot of Taro on the pier.

**Agent:** [`missing_info task=shot known={characters:[Taro], place:"the pier"}`] What does Taro do in the shot? Otherwise I'll use a medium close-up at eye height, 5 seconds, final quality.

**User:** he waits and then waves at the ferry. you decide the rest

**Agent:** OK: medium close-up, 5 seconds, final quality (the F9N recipe, 20 steps, about 5 minutes). [`add_shot`] Shot S01 is planned: "Taro waits on the pier, then waves at the arriving ferry." Shall I render it?

**User:** also add his friend Grace and a third guy

**Agent:** [`missing_info` notes: more than two people] One shot can hold at most two people; with three, the faces start to mix. I'll make two shots: Taro and Grace in the first, the third man in the second. Does the third man have a name and a look? Otherwise I'll describe him as a man in his sixties in a work jacket.

---

## 3. A user photo (Mumpitz Studio)

**User:** Use this photo of my dad as the main character: C:\Users\me\Pictures\IMG_2041.HEIC

**Agent:** [`import_file kind=photo`] That's an iPhone HEIC photo, and ComfyUI can't read that format. On the iPhone, share the photo and choose "Save as JPEG" (or set Camera > Formats > Most Compatible), then give me the JPG.

**User:** C:\Users\me\Pictures\dad.jpg

**Agent:** [`import_file`] I see three faces in this photo. Which person is your dad? You can crop the photo to just him, or say "the largest face" and I'll use that one.

**User:** the largest face

**Agent:** [`import_file use_largest_face=true`] Before I import it: this is a real person. Did your dad agree that you use his face for this?

**User:** yes, he's fine with it

**Agent:** [`import_file real_person=true consent=true`] Imported as IN01 (`photo_dad.jpg`) in the movie's input folder. Your original file is unchanged. The picture is 3024x4032 with one clear face; that's good for the identity.

[`missing_info task=character known={name: Dad, photo: IN01}`] All set. Shall I make his character sheet now? About 2 minutes.

**If the user had said no to consent:** [`import_file real_person=true consent=false` gives "refused: consent"] I only use a real person's face with their permission. Once he agrees, give me the photo again. Or we invent a new character who looks a bit like him: tell me his age, hair and clothes.
