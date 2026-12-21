"""Mumpitz Setup: an MCP server that walks a user through installing Mickmumpitz Studio's models (Hermes or any MCP client).

What it does, in the order the skill uses it:
  detect_system      reads the GPU, memory, disk and OS (nvidia-smi, the OS); says what it could not read so the agent asks
  set_folders        the user's ComfyUI folder (and extra model folders); checks they exist
  recommend          a profile from the hardware: which files, which settings (canvas size, draft/final, clip length), warnings
  check_models       which of the needed files are already there (name + exact size)
  download_models    downloads the missing files the user confirmed; background, resumable, size-checked; never overwrites
  download_status    progress
  save_profile       writes the chosen settings where the Mumpitz Studio agent reads them

Safety:
  * Downloads are OFF unless the server is started with --allow-downloads AND the call has confirm=true.
  * Only files in setup/models_manifest.json with verified=true, only from huggingface.co (redirects to its CDN are followed), plus the YuNet face detector from opencv/opencv_zoo on GitHub (sha256 pinned).
  * Files are written only into <models>/<manifest folder>/, as <name>.part first; an existing file is never replaced.
  * After the download the size AND the sha256 from the manifest must match; otherwise the file is not installed (.bad).
  * No tokens are stored or printed (HF_TOKEN is only read from the environment for the request header).
  * Node packs are installed or updated only with confirm=true after the user's yes (pinned commits, their requirements into
    ComfyUI's own Python). ComfyUI itself is never updated; the tool says what is missing.

Run:  python -X utf8 mumpitz_setup_mcp.py [--allow-downloads]     (stdlib only)
Env:  H3R_STUDIO_HOME (where save_profile writes, default <project>/09_STUDIO), H3R_SETUP_MANIFEST (another manifest, for tests)
"""
import ctypes
import datetime as dt
import json
import os
import platform
import re
import shutil
import hashlib
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
# the pack folder (<pack>/agent is this folder, next to <pack>/workflows): studio home default <PROJ>/09_STUDIO
PROJ = os.path.dirname(HERE)
_home_env = os.environ.get("H3R_STUDIO_HOME", "")
if _home_env.startswith("${"):                       # an unexpanded ${H3R_STUDIO_HOME} from the Hermes config = not set
    _home_env = ""
HOME = os.path.abspath(_home_env or os.path.join(PROJ, "09_STUDIO"))
MANIFEST = os.environ.get("H3R_SETUP_MANIFEST", os.path.join(HERE, "setup", "models_manifest.json"))
ALLOW_DOWNLOADS = "--allow-downloads" in sys.argv
ALLOWED_HOSTS = {"huggingface.co"} | ({os.environ["H3R_SETUP_TEST_HOST"]} if os.environ.get("H3R_SETUP_TEST_HOST") else set())
# (No face check without YuNet): the publisher's own GitHub file, only with the manifest's sha256
ALLOWED_URL_PREFIXES = ("https://github.com/opencv/opencv_zoo/raw/",)


def _url_allowed(e):
    host = urllib.parse.urlparse(e["url"]).netloc
    return host in ALLOWED_HOSTS or (bool(e.get("sha256")) and any(e["url"].startswith(x) for x in ALLOWED_URL_PREFIXES))
MODEL_FOLDERS = ("diffusion_models", "text_encoders", "vae", "loras", "model_patches", "latent_upscale_models",
                 "face_commercial", "upscale_models", "h3r_asr", "h3r_tts")  # face_commercial: AuraFace + YuNet for the studio's identity check
# h3r_asr: the Whisper model of the spoken-word check (asr_words.py looks there); h3r_tts: the Qwen3-TTS voice
# models (the studio's make_voice / voice_line look there)
GB = 1024 ** 3

STATE = {"comfyui": None, "models_dirs": [], "system": None, "profile": None, "ffmpeg": None}
JOBS = {}          # file -> {"state", "done", "total", "error"}
LOCK = threading.Lock()


def _manifest():
    return json.load(open(MANIFEST, encoding="utf-8"))


def _fast(man=None):
    """Faster low-precision files for Blackwell GPUs (manifest fast_alternatives): {id: entry with the group / role of the
    standard file}. They come in addition to the standard file (the H3R workflows and the fallback load that one)."""
    man = man or _manifest()
    std = {f["id"]: f for f in man["files"]}
    return {a["id"]: {**a, "group": std[a["replaces"]]["group"], "role": f"faster version for Blackwell GPUs of: {std[a['replaces']]['role']}"}
            for a in man.get("fast_alternatives", []) if a.get("id") and a.get("replaces") in std}


def _alts(man=None):
    """Smaller files the H3R workflows can load in place of a standard one: {alt id: entry with the group / role of the one it replaces}."""
    man = man or _manifest()
    std = {f["id"]: f for f in man["files"]}
    out = {}
    for a in man.get("smaller_alternatives", []):
        if a.get("same_workflow") and a.get("id") and a.get("replaces") in std:
            r = std[a["replaces"]]
            out[a["id"]] = {**a, "group": r["group"], "role": f"smaller version of: {r['role']} (not tested in Mickmumpitz Studio yet)",
                            "replaces_file": r["file"]}
    return out


def _entries(man=None):
    """Standard files + the smaller alternatives, by id."""
    man = man or _manifest()
    return {**{f["id"]: f for f in man["files"]}, **_alts(man), **_fast(man)}


def _native_arch():
    """The machine's own CPU. An x64 Python on a Windows Arm PC runs emulated and says AMD64; IsWow64Process2 says ARM64."""
    arch = platform.machine().lower()
    if os.name == "nt":
        try:
            import ctypes
            proc, native = ctypes.c_ushort(), ctypes.c_ushort()
            if ctypes.windll.kernel32.IsWow64Process2(ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(proc),
                                                     ctypes.byref(native)):
                arch = {0xAA64: "arm64", 0x8664: "amd64", 0x14C: "x86"}.get(native.value, arch)
        except Exception:
            pass
    return {"aarch64": "arm64", "x86_64": "amd64"}.get(arch, arch)


def _machine_key():
    return f"{platform.system().lower()}_{_native_arch()}"         # e.g. windows_arm64, windows_amd64, linux_arm64


def _fits(f):
    """Manifest files marked only_on / not_on a machine (the spoken-word check's model differs on Windows on Arm)."""
    k = os.environ.get("H3R_SETUP_MACHINE") or _machine_key()     # H3R_SETUP_MACHINE: tests only
    return not ((f.get("only_on") and f["only_on"] != k) or (f.get("not_on") and f["not_on"] == k))


def _gb(b):
    return round(b / GB, 1)


# The model sets, as the user hears them. A set outside DEFAULT_SETS is offered on its own, with its size, and only its own yes
# downloads it (a chat: the plan said "video: 1 file, 0.2 GB", the user said "download models", and the setup then asked for
# 11 files, 19.5 GB, with the upscaler and the pose files in them).
MODEL_SETS = {"video": "video renders (turbo and final)", "studio": "the voices and the spoken-word check",
              "creator": "making characters from text", "extra": "orbit shots and layout control (extras)",
              "upscale_k6": "2x video upscale (Kandinsky 6, optional)", "pose": "pose from a picture (optional)",
              "optional": "the SILVER + DMAD variant LoRAs (switched off by default; turbo and final render without them)"}
DEFAULT_SETS = ("video", "studio", "creator")


# ================================================================== detect
def _ram_bytes():
    try:
        if os.name == "nt":
            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys
        if sys.platform == "darwin":
            return int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip())
        with open("/proc/meminfo") as f:
            return int(re.search(r"MemTotal:\s+(\d+)", f.read()).group(1)) * 1024
    except Exception:
        return None


def _gpus():
    """[{name, vram_gb or None, driver, compute}] from nvidia-smi; [] when there is none."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        out = subprocess.check_output([exe, "--query-gpu=name,memory.total,driver_version,compute_cap", "--format=csv,noheader,nounits"],
                                      text=True, timeout=20)
    except Exception:
        return []
    gpus = []
    for line in out.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) < 4:
            continue
        try:
            vram = round(float(p[1]) / 1024, 1)
        except ValueError:
            vram = None          # unified-memory systems (GB10 / DGX Spark class) report [N/A]
        try:
            cc = float(p[3])
        except ValueError:
            cc = None
        gpus.append({"name": p[0], "vram_gb": vram, "driver": p[2], "compute": cc})
    return gpus


def detect_system():
    """Read what can be read; list what the agent must ask the user."""
    gpus = _gpus()
    ram = _ram_bytes()
    s = {"os": f"{platform.system()} {platform.release()}", "cpu_arch": _native_arch(), "ram_gb": _gb(ram) if ram else None,
         "gpus": gpus, "ask_user": []}
    try:                                     # one answer with the studio and the installer (h3r_files.gpu_memory), with its reason
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import h3r_files as _hf
        _gm = _hf.gpu_memory()
        s["unified_memory"], s["unified_how"] = _gm["unified"], _gm["unified_how"]
        s["gpu_pool"] = _gm["gpu_free"] is not None and f"{_gm['gpu_free']:.1f} of {_gm['gpu_total']:.1f} GB free" or None
    except Exception:  # noqa: BLE001
        pass
    if not gpus:
        s["ask_user"].append("No NVIDIA GPU was found (nvidia-smi missing or no card). Ask which graphics card the computer has.")
    elif any(g["vram_gb"] is None for g in gpus):
        s["ask_user"].append("The GPU reports no memory of its own: probably unified memory (DGX Spark / unified-memory systems). Confirm with the user.")
    if ram is None:
        s["ask_user"].append("System memory (RAM) could not be read. Ask how much RAM the computer has.")
    try:                                     # (an install once went into another Hermes profile): the home these tools run in
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import install_studio as _ins
        s["hermes_home"] = _ins.fwd(_ins.hermes_home(None))
        s["hermes_home_note"] = ("Pass exactly this folder to install_studio.py as --hermes-home. Never take it from a skills folder "
                                 "or guess it.")
    except Exception:  # noqa: BLE001
        pass
    known = _choices().get("comfyui_folder")
    if known and os.path.isdir(known):
        s["comfyui_from_installer"] = known
        s["ask_user"].append(f"ComfyUI is in {known} (from the installer): call set_folders with it; no need to ask again.")
    else:
        s["ask_user"].append("Ask where ComfyUI is installed (the folder that contains 'models'), then call set_folders.")
    STATE["system"] = s
    return s


def set_folders(comfyui, extra_models_dirs=None):
    """The ComfyUI folder; extra model folders from extra_model_paths.yaml are found automatically."""
    root = os.path.abspath(os.path.expandvars(os.path.expanduser(comfyui)))
    cands = [root, os.path.join(root, "ComfyUI")]
    base = next((c for c in cands if os.path.isdir(os.path.join(c, "models"))), None)
    if not base:
        return {"ok": False, "error": f"no 'models' folder in {root} or {root}\\ComfyUI. Ask the user for the folder that contains ComfyUI's 'models' folder."}
    dirs = [os.path.join(base, "models")]
    yml = os.path.join(base, "extra_model_paths.yaml")
    found = []
    if os.path.exists(yml):
        for m in re.finditer(r"^\s*base_path:\s*['\"]?([^'\"\n#]+)", open(yml, encoding="utf-8", errors="replace").read(), re.M):
            p = m.group(1).strip()
            p = p if os.path.isabs(p) else os.path.join(base, p)
            if os.path.isdir(p):
                found.append(os.path.abspath(p))
    for p in (extra_models_dirs or []) + found:
        p = os.path.abspath(p)
        if os.path.isdir(p) and p not in dirs:
            dirs.append(p)
    old = STATE.get("comfyui")
    STATE.update(comfyui=base, models_dirs=dirs)
    free = shutil.disk_usage(dirs[0]).free
    changed = bool(old) and os.path.normcase(os.path.abspath(old)) != os.path.normcase(base)      # never silent
    return {"ok": True, "comfyui": base, "models_dirs": dirs, "download_target": dirs[0], "free_disk_gb": _gb(free),
            "from_extra_model_paths": found,
            **({"changed_from": old, "tell_user": f"The setup now looks at the ComfyUI folder {base} instead of {old}, for this "
                                                  "chat. If that was not what you wanted, I'll switch it back."} if changed else {})}


# ================================================================== recommend
TIERS = [
    # min usable GB, name, settings, notes. Facts: the pack is tested on 32 GB (RTX 5090) and 96 GB (RTX PRO 6000) only.
    # Lower rows follow community reports and are NOT tested by us.
    (48, "large", {"scale": "1.0x  native (trained)", "quality": "final", "max_seconds": 10, "creator_size": "full"},
     ["Tested class (RTX PRO 6000, 96 GB). About 2-3 min per 5 s clip."]),
    (32, "standard", {"scale": "1.0x  native (trained)", "quality": "final", "max_seconds": 10, "creator_size": "full"},
     ["Tested class (RTX 5090, 32 GB). About 2-3 min per 5 s clip in final quality."]),
    (24, "medium", {"scale": "1.0x  native (trained)", "quality": "draft", "max_seconds": 5, "creator_size": "full"},
     ["Not tested by us. Community: int8 model on a 24 GB card renders 1344x768 in about 3 min with 8-step turbo.",
      "Part of the model lives in system RAM: 64 GB RAM recommended."]),
    (16, "low", {"scale": "0.75x  preview", "quality": "draft", "max_seconds": 5, "creator_size": "draft"},
     ["Not tested by us. Community: 16 GB cards take about 5 min per 5 s clip at 1 MP with int8 + NVFP4 + 8-step turbo (CUDA 13 drivers; much slower on older CUDA).",
      "64 GB system RAM is required: the models are bigger than the card and spill into RAM.",
      "Canvas 0.75x (1008x576 at 16:9). Try 1.0x once it runs; go to 0.5x if it runs out of memory."]),
    (12, "minimum", {"scale": "0.5x  draft", "quality": "draft", "max_seconds": 5, "creator_size": "draft"},
     ["Not tested by us. Community: 12 GB cards work at about 0.5 MP with 8-step turbo, 2-5 min per clip, with 32-64 GB RAM (64 GB fixes the slow-downs).",
      "Canvas 0.5x (672x384) first, 0.75x if it fits. Character sheets will be slow (about 2 min each).",
      "Smaller GGUF models exist but need a node pack and a different workflow that the pack does not have yet."]),
]


LLM_CTX_ROOM_GB = 6       # GPU memory kept free next to the LLM's weights for its context (KV cache, 64-128K tokens)


def _llm_file_gb():
    """(model, GB) of the agent's Ollama model as Hermes names it, or None (another server, Ollama not running). Reads only."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import h3r_llm
        name = h3r_llm.hermes_model()
        port = h3r_llm.ollama_port()
        if not name or not port:
            return None
        tags = h3r_llm._get(f"http://127.0.0.1:{port}/api/tags", 5).get("models", [])
        hit = next((m for m in tags if m.get("name") in (name, name + ":latest") or m.get("model") == name), None)
        return (name, float(hit["size"]) / GB) if hit and hit.get("size") else None
    except Exception:  # noqa: BLE001
        return None


def recommend(vram_gb=None, ram_gb=None, unified_memory=False, blackwell=None, wants_characters=True, free_disk_gb=None,
              use_smaller_files=False, use_fast_models=False):
    """Pick a profile. Missing numbers are taken from detect_system. use_smaller_files = the user said yes to the smaller files
    offered for this group (they replace the standard ones in the download list)."""
    s = STATE.get("system") or detect_system()
    g = (s["gpus"] or [{}])[0]
    vram = vram_gb if vram_gb is not None else g.get("vram_gb")
    ram = ram_gb if ram_gb is not None else s.get("ram_gb")
    unified = unified_memory or bool(s.get("unified_memory")) or (bool(s["gpus"]) and g.get("vram_gb") is None)
    if blackwell is None:
        blackwell = bool(g.get("compute") and g["compute"] >= 10)
    if unified and ram:
        usable = round(ram * 0.75, 1)            # the OS and the agent's LLM share the same memory
    else:
        usable = vram
    if usable is None:
        return {"ok": False, "error": "GPU memory unknown. Ask the user for the graphics card and its memory (GB), then call recommend(vram_gb=...)."}
    warnings, blockers = [], []
    if not s["gpus"] and vram_gb is None:
        blockers.append("No NVIDIA GPU detected. Mickmumpitz Studio needs an NVIDIA card (AMD and Mac are not supported by this pack).")
    # a card reports a little less than its size (the RTX 5090 32 GB reports 31.8 GB and fell into "medium, not tested"):
    # a discrete card within 1 GB of a row's size counts as that size
    row = next((t for t in TIERS if usable + (0 if unified else 1.0) >= t[0]), None)
    if row is None:
        return {"ok": True, "tier": "not supported", "usable_gb": usable,
                "advice": "Below 12 GB of GPU memory the H3 video model does not run well locally. Suggest a cloud GPU (24 GB or more) or a bigger card.",
                "blockers": blockers}
    _, tier, settings, notes = row
    settings = dict(settings)
    if ram is not None:
        if ram < 32:
            blockers.append(f"{ram} GB RAM is too little: the models alone are over 40 GB. 64 GB recommended, 32 GB minimum.")
        elif ram < 64 and tier in ("low", "minimum", "medium"):
            warnings.append(f"{ram} GB RAM works but will be slow: 64 GB is recommended on this card.")
    if not blackwell:
        warnings.append("This card is not an RTX 50 / Blackwell: the NVFP4 text encoder still works but without its speed-up.")
    # the agent's own language model shares the memory
    bgr = None
    if unified:
        llm = "The agent's language model and ComfyUI share the unified memory; that fits on 128 GB. Keep the LLM at 27-32B."
    elif (vram or 0) >= 80:
        llm = "The agent's language model (about 20 GB) can stay loaded next to ComfyUI."
    else:
        llm = ("The agent's language model and the video model do not fit on the card together: the LLM must be unloaded while a clip "
               "renders (Ollama keep_alive 0). The Mumpitz Studio agent does this when the profile says so.")
        settings["unload_llm_during_render"] = True
        bgr = _bg_review_once(force=True)  # the chat's background review can reload the model during a render
        # (A 36 GB qwen4 on a 32 GB card: at best 20.7 GB on the GPU, the chat crawled): between renders the
        # whole LLM should fit on the card, leaving room for its context
        fit = max(0, round((vram or 0) - LLM_CTX_ROOM_GB))
        llm += (f" For quick answers the LLM's file should be at most about {fit} GB on this {round(vram or 0)} GB card (the rest is "
                "for the chat's context): a 27-35B model in 4-bit (about 17-21 GB) fits a 32 GB card.")
        cur = _llm_file_gb()
        if cur and cur[1] > fit:
            warnings.append(f"The agent's model {cur[0]} is {cur[1]:.0f} GB, more than fits on this {round(vram or 0)} GB card: part of it "
                            "runs on the processor and its answers get several times slower (a test: 4 words per second). A smaller "
                            f"version (at most about {fit} GB) keeps the chat quick; the choice is the user's.")
    man = _manifest()
    groups = {"video", "studio"} | ({"creator"} if wants_characters else set())
    files = [f for f in man["files"] if f["group"] in groups and _fits(f)]
    offer = [a for a in _alts(man).values() if tier in a.get("offer_on", []) and any(f["id"] == a["replaces"] for f in files)]
    if use_smaller_files and offer:
        swap = {a["replaces"]: a for a in offer}
        files = [swap.get(f["id"], f) for f in files]
    # Blackwell GPUs (compute capability 10.x / 12.x: RTX 50 series and similar) get the faster low-precision
    # models offered once; other cards never (slower there). The yes adds the files and the switch the studio reads.
    fast = [a for a in _fast(man).values() if blackwell and a.get("offered") and a["group"] in groups] if blackwell else []
    cv = _local_version(STATE["comfyui"]) if STATE.get("comfyui") else None      # a ComfyUI too old to load it: not offered
    too_old = [a for a in fast if cv and _ver(cv) < _ver(a.get("min_comfyui", "0"))]
    fast = [a for a in fast if a not in too_old]
    # (The w6a8 file was already in diffusion_models, the setup still offered to download it): a faster
    # file that is already on this computer is offered as a switch, not as a download
    here = {a["id"] for a in fast if _find(a)[0]}
    if use_fast_models and fast:
        settings["fast_models"] = {a["switch"]: a["value"] for a in fast}
        files = files + [a for a in fast if a["id"] not in {f["id"] for f in files}]
    total = sum(f["bytes"] for f in files)
    disk = free_disk_gb
    if disk is None and STATE["models_dirs"]:
        disk = _gb(shutil.disk_usage(STATE["models_dirs"][0]).free)
    if disk is not None and disk * GB < total * 1.1:
        blockers.append(f"Not enough disk space: the models need {_gb(total)} GB, {disk} GB are free on the models drive.")
    prof = {"tier": tier, "usable_gb": usable, "unified_memory": unified, "blackwell": blackwell, "settings": settings,
            "files": [f["id"] for f in files], "made": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
    STATE["profile"] = prof
    return {"ok": True, "tier": tier, "usable_gb": usable, "settings": settings,
            "settings_in_plain_words": _plain(settings),
            "files": [{"file": f["file"], "what": f["role"], "gb": _gb(f["bytes"]), "downloadable": bool(f.get("verified"))} for f in files],
            "total_download_gb": _gb(total), "notes": notes, "warnings": warnings, "blockers": blockers, "agent_llm": llm,
            **({"background_review": bgr} if bgr else {}),
            "smaller_files": {"using": bool(use_smaller_files and offer),
                              "offered": [{"id": a["id"], "file": a["file"], "gb": _gb(a["bytes"]), "instead_of": a["replaces_file"],
                                           "saves_gb": _gb(next(f["bytes"] for f in man["files"] if f["id"] == a["replaces"]) - a["bytes"]),
                                           "note": a["note"]} for a in offer],
                              "ask_user": ("" if not offer or use_smaller_files else
                                           "Offer the smaller files in one message: which files, how many GB they save, that they use less "
                                           "memory and are NOT tested in Mickmumpitz Studio yet (the result may look a little different). "
                                           "If the user says yes, call recommend again with use_smaller_files=true; the downloads then "
                                           "take the smaller files instead.")},
            "fast_models": {**({"not_offered": f"ComfyUI {cv} is too old for the faster model (needs "
                                                 f"{too_old[0].get('min_comfyui')} or newer); offer it again after a ComfyUI update"}
                               if too_old else {}),
                            "using": bool(use_fast_models and fast),
                            "offered": [{"id": a["id"], "file": a["file"], "gb": _gb(a["bytes"]), "next_to": a["replaces_file"],
                                         "why": a.get("say", ""), "on_this_computer": a["id"] in here} for a in fast],
                            "ask_user": ("" if not fast or use_fast_models else
                                         "This is a Blackwell GPU (RTX 50 series or similar) and the faster version of the video model is "
                                         "already on this computer (" + ", ".join(a["file"] for a in fast) + "), but the studio does not use "
                                         "it yet. Ask once, in one message: shall the studio use it from now on? " + "; ".join(
                                             a.get("say", "") for a in fast) + ". Nothing is downloaded; the standard file stays. If the "
                                         "user says yes, call recommend again with use_fast_models=true, then save_profile."
                                         if all(a["id"] in here for a in fast) else
                                         "This is a Blackwell GPU (RTX 50 series or similar). Ask once, in one message: shall I download "
                                         "the faster version of the video model (" + ", ".join(f"{a['file']}, {_gb(a['bytes'])} GB" for a in fast)
                                         + "): " + "; ".join(a.get("say", "") for a in fast) + ". It comes in addition to the standard "
                                         "file, which stays. If the user says yes, call recommend again with use_fast_models=true, then "
                                         "download_models and save_profile; the studio then uses it whenever the file is there.")}}


def _plain(st):
    return [f"Video size: {st['scale'].split()[0]} of H3's native canvas" + ("" if st["scale"].startswith("1.0") else " (smaller and faster; less face detail)"),
            "Best quality this computer can run: " + ("final (F9N recipe, 20 steps)" if st["quality"] == "final" else "turbo (8 steps, about 2x faster)")
            + ". Shots always render as the turbo version first; the studio then offers final quality, and keeps a quality only when the user says so",
            f"Longest clip: {st['max_seconds']} s" + (" (5 s is the tested length)" if st["max_seconds"] > 5 else ""),
            "Character sheets: " + ("full 16 MP" if st["creator_size"] == "full" else "draft size (faster, a bit less skin detail)")]


# ================================================================== doctor: what is missing, in plain words; never fixes anything itself
REQS = os.path.join(HERE, "setup", "workflow_requirements.json")
# Modes as in mumpitz_studio_mcp: public by default; in-house (H3R_PUBLIC=0 or the marker file) refuses 8188 / 8193 / 8199 even without --forbid-ports.
_pub_env = os.environ.get("H3R_PUBLIC", "").strip()
PUBLIC = (_pub_env != "0") if _pub_env else not os.path.isfile(
    os.environ.get("H3R_INHOUSE_MARKER") or os.path.join(PROJ, "H3R_INHOUSE.txt"))
FORBID = {int(x) for x in (sys.argv[sys.argv.index("--forbid-ports") + 1].split(",") if "--forbid-ports" in sys.argv else []) if x}
if not PUBLIC:
    FORBID |= {8188, 8193, 8199}


def _ver(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:3]) or (0,)


def _local_version(base):
    for p in (os.path.join(base, "comfyui_version.py"), os.path.join(base, "ComfyUI", "comfyui_version.py")):
        if os.path.exists(p):
            m = re.search(r"__version__\s*=\s*['\"]([^'\"]+)", open(p, encoding="utf-8", errors="replace").read())
            if m:
                return m.group(1)
    return None


def _get(url, timeout=20):
    """Read-only GET to a local ComfyUI (doctor only)."""
    u = urllib.parse.urlparse(url)
    if u.hostname not in ("127.0.0.1", "localhost"):
        raise PermissionError("only a ComfyUI on this computer (127.0.0.1)")
    if (u.port or 80) in FORBID:
        raise PermissionError(f"port {u.port} is off limits on this machine")
    return json.loads(urllib.request.urlopen(url, timeout=timeout).read())


def _wrong_folder(entry):
    """The file exists somewhere else under the models folders (e.g. in checkpoints/ instead of diffusion_models/)."""
    names = {os.path.basename(n.replace("\\", "/")) for n in _names(entry)}
    hits = []
    for d in STATE["models_dirs"]:
        for root, _dirs, files in os.walk(d):
            for name in names & set(files):
                p = os.path.join(root, name)
                if os.path.getsize(p) == entry["bytes"] and os.path.normcase(os.path.dirname(p)) != os.path.normcase(
                        os.path.dirname(os.path.join(d, entry["folder"], *entry["file"].replace("\\", "/").split("/")))):
                    hits.append(p)
            if len(hits) > 2:
                return hits
    return hits


_BG_SEEN = {"updated": None}


def _studio_background():
    """What the studio's background render did since this setup server last said it (its _studio/background_state.json),
    once per change: a chat that called only setup tools repeated an old "still rendering" after the shot was kept."""
    try:
        rec = json.load(open(_sysf("background_state.json"), encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not rec.get("updated") or rec["updated"] == _BG_SEEN["updated"]:
        return None
    first = _BG_SEEN["updated"] is None
    _BG_SEEN["updated"] = rec["updated"]
    done = [d["line"] + (f" (finished {d['at']})" if d.get("at") else "") for d in rec.get("done") or []]
    if first and not rec.get("running"):              # a render that ended long before this server started is old news
        try:
            import datetime as _dt
            if not done or (_dt.datetime.now() - _dt.datetime.fromisoformat(rec["updated"])).total_seconds() > 3 * 3600:
                return None
        except Exception:  # noqa: BLE001
            return None
    now = (f"{rec['running']} is rendering now" + (f", then {', '.join(rec['waiting'])}" if rec.get("waiting") else "")
           if rec.get("running") else "nothing is rendering in the background now")
    return {"tell_user": "Background render in the studio: " + ("; ".join(done) + "; " if done else "") + now + ".",
            "tell_agent": "This is the studio's own record of the background render: use it, not an earlier state from the chat "
                          "(the studio's status tool gives the details)."}


def _sysf(name):
    """The films folder's system files live in <home>/_studio; one still at the old place (the top of the home) is
    moved there the first time it is used."""
    new = os.path.join(HOME, "_studio", name)
    old = os.path.join(HOME, name)
    if os.path.isdir(HOME):
        try:
            os.makedirs(os.path.dirname(new), exist_ok=True)
            if not os.path.exists(new) and os.path.isfile(old):
                os.replace(old, new)
        except OSError:
            return old if os.path.exists(old) and not os.path.exists(new) else new
    return new


def _choices():
    """What the installer recorded in the films folder (h3r_setup_choices.json): the ComfyUI it set up or checked."""
    try:
        return json.load(open(_sysf("h3r_setup_choices.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _auto_folders():
    """set_folders from the installer's record when the agent has not called it yet. Returns a note or None."""
    if STATE["comfyui"]:
        return None
    folder = _choices().get("comfyui_folder")
    if folder and os.path.isdir(folder) and set_folders(folder).get("ok"):
        return f"ComfyUI folder taken from the installer's record: {STATE['comfyui']}"
    return None


def _comfy_python():
    """ComfyUI's own Python (portable python_embeded, or a venv next to main.py); None when not found."""
    base = STATE["comfyui"] or ""
    rec = _choices().get("python")
    cands = ([rec] if rec else []) + [os.path.join(os.path.dirname(base), "python_embeded", "python.exe"),
                                      os.path.join(base, ".venv", "Scripts", "python.exe"), os.path.join(base, "venv", "Scripts", "python.exe"),
                                      os.path.join(base, ".venv", "bin", "python"), os.path.join(base, "venv", "bin", "python")]
    return next((c for c in cands if c and os.path.isfile(c)), None)


PIP_NAMES = {"cv2": "opencv-python", "PIL": "pillow", "skimage": "scikit-image", "sklearn": "scikit-learn", "yaml": "pyyaml"}
COMFY_OWN = {"comfy", "comfy_extras", "comfy_api", "folder_paths", "nodes", "server", "node_helpers", "execution", "latent_preview",
             "app", "utils", "model_management"}


def _missing_modules(pack_dir):
    """Top-level imports of a node pack that ComfyUI's Python cannot find (read-only: find_spec, the pack's code is not run)."""
    py = _comfy_python()
    if not py or not os.path.isdir(pack_dir):
        return None, py
    local = {os.path.splitext(f)[0] for f in os.listdir(pack_dir)}
    mods = set()
    for f in os.listdir(pack_dir):
        if f.endswith(".py"):
            for m in re.finditer(r"^(?:import|from)\s+([A-Za-z_][\w]*)", open(os.path.join(pack_dir, f), encoding="utf-8",
                                                                             errors="replace").read(), re.M):
                mods.add(m.group(1))
    mods -= local | COMFY_OWN | set(sys.builtin_module_names) | {"__future__"}
    mods = {m for m in mods if m not in getattr(sys, "stdlib_module_names", ())}
    if not mods:
        return [], py
    code = "import importlib.util,sys\nfor m in sys.argv[1:]:\n    print(m, importlib.util.find_spec(m) is not None)"
    try:
        out = subprocess.run([py, "-s", "-c", code, *sorted(mods)], capture_output=True, text=True, timeout=60).stdout
    except Exception:
        return None, py
    return [ln.split()[0] for ln in out.splitlines() if ln.endswith(" False")], py


def _hints(p):
    h = p["folder_hint"]
    return [h] if isinstance(h, str) else list(h)


def _agent_llm():
    """Which LLM server and model the studio will use (the same lookup as the studio): address and model name only."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import h3r_llm
        model = h3r_llm.hermes_model()
        for src, root in h3r_llm.candidates():
            r = h3r_llm.probe(root, timeout=2)
            if r:
                return {"server": root, "kind": r.get("kind"), "found_via": src, "model": model,
                        "plain": f"the agent's model {model or '(not named in config.yaml)'} on {r.get('kind')} at {root}"}
        return {"server": None, "model": model}
    except Exception as e:
        return {"server": None, "error": f"{type(e).__name__}"}


def _chat_model_split(llm):
    """'x of y GB on the card' when part (5 % or more, less than half) of the agent's Ollama model is off the card."""
    try:
        if not llm.get("server") or llm.get("kind") != "ollama":
            return None
        import urllib.request
        ps = json.loads(urllib.request.urlopen(str(llm["server"]).rstrip("/") + "/api/ps", timeout=3).read()).get("models") or []
        for x in ps:
            size, vram = float(x.get("size") or 0), float(x.get("size_vram") or 0)
            if size and 0.5 * size <= vram < 0.95 * size:
                return f"{vram / 2 ** 30:.1f} of {size / 2 ** 30:.1f} GB on the card"
    except Exception:  # noqa: BLE001
        return None
    return None


def _chat_model_on_cpu(llm):
    """'x of y GB on the card' when the agent's Ollama model is loaded mostly off the video card, else None (read-only)."""
    try:
        if not llm.get("server") or llm.get("kind") != "ollama":
            return None
        import urllib.request
        ps = json.loads(urllib.request.urlopen(str(llm["server"]).rstrip("/") + "/api/ps", timeout=3).read()).get("models") or []
        for x in ps:
            size, vram = float(x.get("size") or 0), float(x.get("size_vram") or 0)
            if size and vram < 0.5 * size:
                return f"{vram / 2 ** 30:.1f} of {size / 2 ** 30:.1f} GB on the card"
    except Exception:  # noqa: BLE001
        return None
    return None


def _port_of(url):
    """The port of an http address (80 when none is given)."""
    m = re.match(r"^\w+://[^/:]+(?::(\d+))?", str(url or "").strip())
    return int(m.group(1)) if m and m.group(1) else 80


def _configured_address():
    """The address the studio renders on, from this profile's H3R_RENDER_PORT (the setting the studio reads): (url, where
    from) or (None, None) when nothing is configured."""
    port = str(os.environ.get("H3R_RENDER_PORT") or "").strip()
    if port.isdigit():
        return f"http://127.0.0.1:{int(port)}", "the studio's render port setting (H3R_RENDER_PORT)"
    try:                                  # an entry written before the setup got the port: the studio's own entry
        ins = _installer()
        cfg = os.path.join(ins.hermes_home(None), "config.yaml")
        port = ins.existing_install(open(cfg, encoding="utf-8").read()).get("comfy_port")
        if port:
            return f"http://127.0.0.1:{int(port)}", "the studio's render port in Hermes's config.yaml (H3R_RENDER_PORT)"
    except Exception:  # noqa: BLE001
        pass
    return None, None


_WF_WORDS = {"VIDEO": "video renders (turbo and final)", "TURNAROUND": "character turnarounds", "CHARACTER-CREATOR": "new characters"}
_OPTIONAL_WF_WORDS = {"UPSCALE-K6": "the 2x video upscale (Kandinsky 6)"}


def _blocks_sentence(pack, workflows):
    w = [_WF_WORDS.get(x, f"the {x} workflow") for x in workflows]
    return f"{' and '.join(w)[:1].upper() + ' and '.join(w)[1:]} won't work without {pack}."


def doctor(comfyui_url=None, workflows=None, wait_seconds=0):
    """Check this ComfyUI for Mickmumpitz Studio: version, node packs, model files (also in a wrong folder), the setup profile.
    comfyui_url (optional; leave it out normally): a RUNNING ComfyUI is asked read-only which nodes it has. Without it the
    studio's configured address is used (H3R_RENDER_PORT), named in comfyui_address. Pass one only when the user gave it.
    wait_seconds (0-180): after a restart, keep asking the address that long until ComfyUI answers."""
    auto = _auto_folders()
    if not STATE["comfyui"]:
        return {"ok": False, "error": "I don't know the ComfyUI folder yet: ask the user for it (the folder with 'models' in it), "
                                      "then call set_folders(comfyui=\"<that folder>\") and doctor again."}
    req = json.load(open(REQS, encoding="utf-8"))
    wanted = workflows or [k for k, w in req["workflows"].items() if w.get("used_by_agent")]
    problems, good = [], []
    version, classes, server = _local_version(STATE["comfyui"]), None, None
    found_from = None
    conf_url, _conf_from = _configured_address()
    if not comfyui_url:                   # the address the studio renders on, not a guess
        comfyui_url, found_from = conf_url, _conf_from
    if comfyui_url:
        url = comfyui_url.rstrip("/")
        until = time.time() + max(0, min(float(wait_seconds or 0), 180))
        while True:
            try:
                st = _get(url + "/system_stats")
                version = st.get("system", {}).get("comfyui_version") or version
                classes = set(_get(url + "/object_info", timeout=120))
                server = "reachable"
                break
            except PermissionError as e:
                return {"ok": False, "error": str(e)}
            except Exception as e:
                if time.time() + 5 < until:
                    time.sleep(5)
                    continue
                why = getattr(e, "reason", e)
                refused = "refused" in str(why).lower() or isinstance(why, ConnectionRefusedError)
                server = (f"not reachable at {url} ({'nothing listens there yet' if refused else type(why).__name__}). "
                          "ComfyUI is not started, or still starting: after new node packs the first start can take several minutes. "
                          "Ask the user to say when the ComfyUI window shows 'To see the GUI go to: <address>', then call doctor "
                          "again with exactly that address (or with wait_seconds=120). Don't check ports yourself. "
                          "The checks below are from the folder only.")
                break
    custom = os.path.join(STATE["comfyui"], "custom_nodes")
    names = os.listdir(custom) if os.path.isdir(custom) else []
    folders = [f.lower() for f in names]
    old_h3r = sorted(n for n in names if n.lower().startswith("comfyui-h3r-"))
    if old_h3r:                # the stand-alone H3R node folders of earlier packs: the same node names as Mickmumpitz-Nodes 1.7.3
        problems.append({"severity": "probably", "what": "old node folder(s) in custom_nodes: " + ", ".join(old_h3r) + ". Their nodes are "
                         "part of ComfyUI-Mickmumpitz-Nodes 1.7.3 now; with both there, ComfyUI loads the same nodes twice",
                         "fix": "Ask the user to move them out of custom_nodes (for example into <ComfyUI>/h3r_node_backups; do not "
                                "delete them), then to restart ComfyUI. I never move or delete them myself."})
    new_enough = []
    pack_probs = {}                 # one problem per node pack, with the workflows that need it (not one per workflow)
    for wname in wanted:
        w = req["workflows"].get(wname)
        if not w:
            problems.append({"what": f"unknown workflow {wname}", "fix": f"one of {sorted(req['workflows'])}"})
            continue
        if version and _ver(version) < _ver(w["min_comfyui"]):
            problems.append({"severity": "blocker", "workflow": wname, "what": f"ComfyUI {version} is too old for {wname} (needs {w['min_comfyui']}+)",
                             "fix": "Update ComfyUI (portable: run update/update_comfyui.bat; Desktop app: it updates itself; git: git pull). "
                                    "Back up your custom_nodes folder first. I don't update anything myself."})
        elif version:
            new_enough.append(wname)
        else:
            problems.append({"severity": "check", "workflow": wname, "what": "I could not read the ComfyUI version",
                             "fix": "Start ComfyUI and give me the address its window shows, or look at the version in its Settings > About"})
        for pk in w.get("packs", []):
            p = req["packs"][pk]
            on_disk = any(h in f for h in _hints(p) for f in folders)
            missing_cls = sorted(set(p["node_classes"]) - classes) if classes is not None else None
            if pk in pack_probs:
                pack_probs[pk]["workflows"].append(wname)
            elif classes is not None and missing_cls:
                fix = _pack_fix(pk, p)
                if on_disk:
                    pdir = os.path.join(custom, next(n for n in names if any(h in n.lower() for h in _hints(p))))
                    miss, py = _missing_modules(pdir)
                    _pin = _pinned(pk) or {}
                    _have = _installer().pack_version(pdir) if _pin.get("version") else None
                    if _pin.get("version") and (not _have or _ver(_have) < _ver(_pin["version"])):    # an older pack
                        miss = []
                        fix = (f"An older version ({_have or 'unknown'}) of {_pin['pack']} is installed; these nodes came with "
                               f"{_pin['version']}. Ask the user: may I update it (the tested version from GitHub, plus its Python "
                               "packages; the old folder is moved to <ComfyUI>/h3r_node_backups first, nothing deleted)? After a yes: "
                               "update_node_packs(confirm=true). Then restart it: comfyui(action='restart').")
                    if miss:
                        pips = " ".join(PIP_NAMES.get(m, m) for m in miss)
                        req_txt = os.path.join(pdir, "requirements.txt")
                        pin = _pinned(pk) or {}
                        if pin.get("pip_skip"):           # e.g. ultralytics (AGPL): never pulled in through the pack's requirements
                            req_txt = _installer().requirements_for(pin, req_txt)
                        cmd = (f"\"{py}\" -s -m pip install -r \"{req_txt}\"" if os.path.isfile(req_txt)
                               else f"\"{py}\" -s -m pip install {pips}")
                        fix = (f"It is in the folder but ComfyUI's Python lacks {', '.join(miss)} (pip package: {pips}). Ask the user: "
                               f"may I install it into ComfyUI's own Python? On yes run: {cmd}  Then restart it: comfyui(action='restart').")
                    else:
                        fix = ("It is in the folder but failed to load. Ask the user to look at the ComfyUI window right after start: "
                               f"the lines around '{os.path.basename(pdir)}' / 'IMPORT FAILED' say why. Paste them to troubleshoot.")
                pack_probs[pk] = {"severity": "blocker", "workflows": [wname], "what": f"node pack {pk} is " + (
                    "in custom_nodes but did not load" if on_disk else "missing") + f" (nodes {', '.join(missing_cls)})", "fix": fix}
            elif classes is None and not on_disk:
                pack_probs[pk] = {"severity": "probably", "workflows": [wname], "what": f"node pack {pk} not found in custom_nodes",
                                  "fix": _pack_fix(pk, p) + " (Start ComfyUI and run the doctor with its address for an exact check.)"}
            else:
                line = f"{pk} " + ("loaded" if classes is not None else "folder present")
                _pin = _pinned(pk) or {}
                if _pin.get("version") and on_disk and pk not in pack_probs:     # it loads, but it is older than the tested one
                    try:
                        _pd = os.path.join(custom, next(n for n in names if any(h in n.lower() for h in _hints(p))))
                        _have = _installer().pack_version(_pd)
                    except Exception:  # noqa: BLE001
                        _have = None
                    if _have and _ver(_have) < _ver(_pin["version"]):
                        line += f" ({_have}; the tested version is {_pin['version']})"
                        pack_probs[pk] = {"severity": "probably", "workflows": [wname],
                                          "what": f"node pack {pk} {_have} loads, but it is older than the tested {_pin['version']}",
                                          "fix": ("Ask the user: may I update it to the tested version (from GitHub, plus its Python "
                                                  "packages; the old folder is moved to <ComfyUI>/h3r_node_backups first, nothing "
                                                  "deleted)? After a yes: update_node_packs(confirm=true). Then restart it: comfyui(action='restart').")}
                if line not in good:
                    good.append(line)
        for cls in w.get("core_node_classes", []):
            if classes is not None and cls not in classes:
                problems.append({"severity": "blocker", "workflow": wname, "what": f"core node {cls} is missing",
                                 "fix": f"This ComfyUI is too old for {wname}: update ComfyUI to {w['min_comfyui']}+."})
    for pk, pp in pack_probs.items():      # what does not work without it, from workflow_requirements.json
        req_by = [wn for wn in pp["workflows"] if req["workflows"].get(wn, {}).get("used_by_agent")]
        if req_by:
            pp["required_by"] = req_by
            pp["blocks"] = _blocks_sentence(pk, req_by)
            if pp.get("severity") == "probably" and "not found in custom_nodes" in pp.get("what", ""):
                pp["severity"] = "blocker"      # not in the folder at all: the studio's jobs need it (ComfyUI running: exact check)
    problems += list(pack_probs.values())
    # (A test: "all node packs loaded" while the pack was older than the 2x upscale needs; it showed only when the user asked
    # for an upscale): an optional feature the check above skips still says up front that its node pack is too old.
    if not workflows:
        for wn, w in req["workflows"].items():
            if wn in wanted:
                continue
            for pk in w.get("packs", []):
                p = req["packs"].get(pk) or {}
                mv = p.get("min_version")
                _base = re.sub(r" \([^)]*\)$", "", pk)          # "<pack> (upscale)" is the same folder as "<pack>"
                if not mv or any(re.sub(r" \([^)]*\)$", "", k_) == _base for k_ in pack_probs) or any(
                        pr.get("optional_feature") == wn and pk in pr.get("what", "") for pr in problems):
                    continue                               # no version needed, or the pack is listed above with the same fix
                try:
                    pd = next((os.path.join(custom, n_) for n_ in names if any(h in n_.lower() for h in _hints(p))), None)
                    have = _installer().pack_version(pd) if pd else None
                except Exception:  # noqa: BLE001
                    have = None
                if have and _ver(have) < _ver(mv):
                    what = _OPTIONAL_WF_WORDS.get(wn, f"the {wn} workflow")
                    problems.append({"severity": "optional", "optional_feature": wn, "workflow": wn,
                                     "what": f"node pack {pk} {have} is older than the {mv} that {what} needs (an optional feature)",
                                     "fix": (f"Nothing else needs it. Say it once; only when the user wants {what}: ask, then "
                                             "update_node_packs(confirm=true), then restart it: comfyui(action='restart').")})
    if new_enough:
        good.insert(0, f"ComfyUI {version} is new enough for " + ("all checked workflows" if len(new_enough) == len(wanted) else ", ".join(new_enough)))
    files = []
    if STATE["models_dirs"]:
        groups = {g for wn in wanted for g in req["workflows"].get(wn, {}).get("model_groups", [])}
        extra_ids = {i for wn in wanted for i in req["workflows"].get(wn, {}).get("extra_models", [])}
        for f in _manifest()["files"]:
            if f["group"] not in groups or (f["group"] == "extra" and f["id"] not in extra_ids):
                continue
            p, size = _find(f)
            if p and size == f["bytes"]:
                continue
            alt_ok = next((a["file"] for a in _alts().values() if a["replaces"] == f["id"] and _find(a)[1] == a["bytes"]), None)
            if not p and alt_ok:
                good.append(f"{f['file']}: the smaller version {alt_ok} is there (not tested in Mickmumpitz Studio yet)")
                continue
            item = {"file": f["file"], "folder": f["folder"], "gb": _gb(f["bytes"])}
            if p:
                item["state"] = f"present but {size} bytes instead of {f['bytes']}: incomplete or another version"
                item["fix"] = "Let the setup download it again into a new file after you deleted or renamed the old one (I never delete it)."
            else:
                elsewhere = _wrong_folder(f)
                if elsewhere:
                    item["state"] = "in the wrong folder"
                    item["fix"] = f"Move {elsewhere[0]} into {os.path.join(STATE['models_dirs'][0], f['folder'])} (ComfyUI only looks there)."
                else:
                    item["state"] = "missing"
                    item["fix"] = "download it (check_models / download_models)" if f.get("verified") else _manual(f)
                    item.update(_login_facts(f, "missing"))
            files.append(item)
    opt_ids = {f["file"]: f.get("optional_why") for f in _manifest()["files"] if f.get("optional")}
    opt = [dict(x, optional=opt_ids[x["file"]]) for x in files if x["file"] in opt_ids]
    files = [x for x in files if x["file"] not in opt_ids]
    if files:
        problems.append({"severity": "blocker", "what": f"{len(files)} model file(s) not ready", "files": files})
    if opt:   # the optional Amateur Hour LoRA is not a blocker
        problems.append({"severity": "optional", "what": f"{len(opt)} optional model file(s) not here (renders work without them)",
                         "files": opt})
    prof = os.path.exists(_sysf("setup_profile.json"))
    notes = []
    if prof:
        try:
            notes = json.load(open(_sysf("setup_profile.json"), encoding="utf-8")).get("notes") or []
        except (OSError, ValueError):
            notes = []
    _nc = _h3r_nodes_check()
    _np = _nc["plan"] if _nc.get("ok") and _nc["plan"].get("to_copy") else None
    h3r_nodes = _nc.get("state") or {}
    if _nc.get("known") and not _nc.get("ok"):     # never silent: the looks, upscale and 360 workflows need these folders
        problems.append({"severity": "probably", "what": "the studio's own node folders (ComfyUI-H3R-*) could not be checked: "
                         + str(_nc.get("error")),
                         "fix": ("Tell the user plainly: the looks, upscale and 360 workflows need them. The pack folder may be "
                                 "incomplete (unzip it again, keep its folders together); H3R_NODES_DIR can name the node folder.")})
    if _np:                    # the pack's own node folders in ComfyUI are missing or older (a 2x upscale then needs much more memory)
        problems.append({"severity": "probably", "what": "the studio's own nodes (the ComfyUI-H3R-* folders) in ComfyUI are missing or older than the pack (" + ", ".join(
            x["pack"] + (" not installed" if not x["installed"] else " older") for x in _np["packs"] if x["new"] or x["changed"])
            + f"; {_np['to_copy']} file(s))",
                         "fix": ("Ask the user: may I update them (the old ones are backed up first, nothing deleted)? After a "
                                 "yes: update_h3r_nodes(confirm=true). Then restart it: comfyui(action='restart').")})
    for x in _changed_pack_skills():
        problems.append({"severity": "hint", "what": f"the skill {x['skill']} was changed on this computer (by the user or the agent)"
                         + ("; its description differs from the pack's, so it may be picked less often" if x["description_changed"] else ""),
                         "fix": ("Tell the user plainly. The next pack update replaces it with the pack's version and keeps the changed copy "
                                 "in the backups folder. Don't edit the pack's skills yourself.")})
    for x in _other_h3r_skills():
        own = x.get("kind") == "rivals"
        problems.append({"severity": "hint", "what": (f"Hermes wrote a skill of its own about the studio: {x['folder']} ({x['name']})"
                                                      if own else f"another copy of a studio skill is installed: {x['folder']} ({x['name']})"),
                         "fix": (("Tell the user plainly: Hermes saves notes like this by itself while it works; this one may compete "
                                  "with the pack's skills (mumpitz-setup / mumpitz-studio) and can hold notes about the user. "
                                  if own else "Tell the user plainly: Hermes sees this skill twice and may pick the wrong copy. ")
                                 + f"Ask: may I move it to a backup (nothing is deleted)? After a yes: move_skill(folder=\"{x['folder']}\", "
                                 "confirm=true); then the user restarts Hermes.")})
    if not prof:
        problems.append({"severity": "hint", "what": "no setup profile saved yet",
                         "fix": "finish the setup with save_profile so the studio uses settings that fit this computer"})
    llm = _agent_llm()
    _cpu = _chat_model_on_cpu(llm)
    _part = None if _cpu else _chat_model_split(llm)
    if _part:                  # (e.g. 20.7 of 34 GB on a 32 GB card, ~17 min per reload of a long conversation)
        problems.append({"severity": "hint", "what": f"part of the chat model runs on the processor ({_part})",
                         "fix": ("each render takes the chat model off the card, and every time it comes back it reads the "
                                 "conversation again at processor speed (minutes for a long chat). A smaller version of the model "
                                 "(a stronger quantization) or a shorter context window makes it fit on the card. Meanwhile the "
                                 "studio renders a scene's shots in one batch here, so the model comes back once.")})
    if _cpu:                   # (e.g. 0 of 42 layers on the card, the first answer took > 10 min)
        problems.append({"severity": "probably", "what": f"the chat model runs on the processor ({_cpu}), so answers are very slow",
                         "fix": ("the video card is full (often ComfyUI still holds models from an earlier chat): ask the user to "
                                 "close ComfyUI and start it again, or to close other programs on the card; then start a new chat")})
    if not llm.get("server"):
        problems.append({"severity": "hint", "what": "the studio found no LLM server of the agent (Hermes's own, config.yaml "
                         "model.base_url, or Ollama on 11434)", "fix": "start the model server the agent uses (for Ollama: open the "
                         "Ollama app); the studio frees it before renders and uses it for its look checks"})
    # renders write videos and temporary files to the ComfyUI and films drives
    _seen_dev = set()
    for _lbl, _dir in (("ComfyUI", STATE["comfyui"]), ("films", HOME if HOME and os.path.isdir(HOME) else None)):
        try:
            if not _dir:
                continue
            _dev = os.stat(_dir).st_dev
            if _dev in _seen_dev:
                continue
            _seen_dev.add(_dev)
            _free = shutil.disk_usage(_dir).free / 1024 ** 3
        except OSError:
            continue
        if _free < 20:
            problems.append({"severity": "blocker" if _free < 5 else "probably",
                             "what": f"only {_free:.1f} GB free on the drive of the {_lbl} folder ({_dir})",
                             "fix": "renders write videos and temporary files there: ask the user to free space (at least 20 GB) "
                                    "before the first render; never delete or move files yourself"})
    addr = None
    if comfyui_url:                       # which address was checked and where it came from, for a confirm card
        u_ = comfyui_url.rstrip("/")
        addr = {"url": u_, "from": found_from or "the address you gave", "answers": server == "reachable"}
        if conf_url and not found_from and _port_of(u_) != _port_of(conf_url):
            addr["not_the_studio"] = (f"{u_} is not the ComfyUI the studio renders on ({conf_url}): these results say nothing "
                                      "about the studio's renders. Check the studio's own with doctor and no address.")
            problems.insert(0, {"severity": "check", "what": addr["not_the_studio"],
                                "fix": "call doctor again without comfyui_url, unless the user asked for this address"})
        if found_from:
            addr["confirm_with_user"] = (f"I found your ComfyUI setting: {u_} ({'it answers' if server == 'reachable' else 'nothing answers there right now'}). "
                                         "Is that the ComfyUI to use?")
            addr["recommended_answer"] = f"Yes, {u_}"
        if server == "reachable" and any("missing" in str(p.get("what", "")) or "did not load" in str(p.get("what", "")) for p in problems):
            addr["note"] = (f"the node packs above are checked on the ComfyUI at {u_} (folder {STATE['comfyui']}); if the user has "
                            "another ComfyUI with the Mickmumpitz Studio workflows, check that address instead")
    return {"ok": True, "comfyui_version": version, "server": server or "not asked (no address given, none configured)",
            **({"comfyui_address": addr} if addr else {}), **({"h3r_nodes": h3r_nodes} if h3r_nodes else {}), "memory": _memory_line(), "workflows": wanted,
            "agent_llm": llm,
            **({"note": auto} if auto else {}), **({"computer_notes": notes} if notes else {}), "problems": problems, "good": good, "all_clear": not [p for p in problems if p.get("severity") in ("blocker", "probably")],
            "tell_user": "Everything the agent needs is in place." if not problems else
            f"I found {len(problems)} thing(s) to fix. I go through them one by one; I don't install or move anything myself."}


FAILURES = {
    "out_of_memory": {"signs": "'CUDA out of memory', 'Allocation on device', ComfyUI stops in the sampler",
                      "steps": ["Close other GPU programs (games, browsers with video, other ComfyUIs).",
                                "Run recommend again and save_profile with the next smaller canvas (1.0x -> 0.75x -> 0.5x) and draft quality.",
                                "Shorter clips: 5 s instead of 8-10 s.",
                                "Use the smaller files: the int8 video VAE (3.2 GB instead of 5.2 GB); on 16 GB cards also the w4a8 video "
                                "model (11.8 GB instead of 21 GB). Ask the user first (not tested in Mickmumpitz Studio yet); then recommend with "
                                "use_smaller_files=true and download_models. The studio uses them when the standard file is not there.",
                                "On cards under 80 GB the agent's LLM must leave the GPU while ComfyUI renders (the profile does this)."]},
    "missing_nodes": {"signs": "red nodes in the browser, 'Cannot execute because node X does not exist', 'missing node types'",
                      "steps": ["Run doctor with the ComfyUI address: it names the missing pack.",
                                "Install it with install_node_packs (after the user's yes): the tested version, no ComfyUI Manager needed. A new "
                                "portable ComfyUI has no Manager switched on. Then restart ComfyUI.",
                                "Still red after a restart: the pack failed to load; the ComfyUI console shows its error at startup."]},
    "comfyui_too_old": {"signs": "the CHARACTER-CREATOR shows red H3-Image nodes; 'MiniMaxH3ImageConditioning does not exist'; "
                                 "OpenH3-IC / Kandinsky nodes do not load",
                        "steps": ["CHARACTER-CREATOR needs ComfyUI 0.45+, the OpenH3-IC upscaler 0.44+, the video workflow runs from 0.37.",
                                  "Update ComfyUI (portable: update/update_comfyui.bat). Back up custom_nodes first.",
                                  "Some older node packs break after an update: the doctor names them; update them the way they were installed."]},
    "model_wrong_folder": {"signs": "the model list in a loader node is empty or lacks the file; 'value not in list'",
                           "steps": ["Run doctor: it finds files in the wrong folder and says where they belong.",
                                     "diffusion_models (not checkpoints) for the H3 models, text_encoders for Qwen, vae, loras.",
                                     "After moving: press R in the browser (refresh) or restart ComfyUI."]},
    "model_wrong_size": {"signs": "'Error while deserializing header', 'incomplete metadata', 'file too small'",
                         "steps": ["The download was cut off: check_models shows 'present but ... bytes'.",
                                   "Rename or delete the broken file yourself, then download again."]},
    "slow_or_no_blackwell": {"signs": "every clip takes much longer than the table says",
                             "steps": ["NVFP4 is only fast on RTX 50 / Blackwell; on older cards use the int8 text encoder instead.",
                                       "Use draft (TURBO MODE) for trying out, final only for keepers."]},
}


def troubleshoot(problem):
    """Plain-language steps for a common install or render problem. problem: one of the keys, or the error text the user pasted."""
    key = problem if problem in FAILURES else None
    if not key:
        t = str(problem).lower()
        for k, pat in (("out_of_memory", r"out of memory|allocation on device|oom"), ("missing_nodes", r"does not exist|missing node|red node"),
                       ("comfyui_too_old", r"0\.4[0-4]|too old|h3image|minimaxh3image"), ("model_wrong_folder", r"not in list|empty list|can't find the model"),
                       ("model_wrong_size", r"deserializ|header|incomplete|too small"), ("slow_or_no_blackwell", r"slow|takes forever")):
            if re.search(pat, t):
                key = k
                break
    if not key:
        return {"ok": False, "known": sorted(FAILURES), "tell_user": "I don't know this error yet. Please paste the last lines of the ComfyUI console."}
    return {"ok": True, "problem": key, **FAILURES[key]}


# ================================================================== check / download
def _names(entry):
    """The file's name, then the earlier names of the same file (manifest aliases)."""
    return [entry["file"]] + [a for a in entry.get("aliases") or [] if a != entry["file"]]


def _find(entry):
    for name in _names(entry):          # an earlier name of the same file counts (never renamed or moved)
        for d in STATE["models_dirs"]:
            p = os.path.join(d, entry["folder"], *name.replace("\\", "/").split("/"))
            if os.path.exists(p):
                return p, os.path.getsize(p)
    return None, None


def _pack_src(f):
    """The pack's own copy of a file that ships inside the pack (manifest pack_file), or None."""
    rel = f.get("pack_file")
    if not rel:
        return None
    roots = [os.environ.get("H3R_PACK_DIR") or "", os.path.dirname(HERE), os.path.dirname(os.path.dirname(HERE))]
    for r in roots:
        q = os.path.join(r, *rel.split("/")) if r else ""
        if q and os.path.isfile(q):
            return q
    return None


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(16 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _copy_from_pack(f):
    """Copy a missing pack file into <models>/<folder>/, size + sha256 checked.
    Returns (path, None) or (None, why). Never replaces a file; a wrong copy is removed again."""
    src = _pack_src(f)
    if not src:
        return None, f"not found in the pack folder ({f['pack_file']})"
    if os.path.getsize(src) != f["bytes"] or (f.get("sha256") and _sha256(src) != f["sha256"].lower()):
        return None, f"the pack copy {src} is not the expected file (size or sha256 differs)"
    dst = _target(f)
    if os.path.exists(dst):
        return None, "a file with this name is already there; left alone"
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    part = dst + ".part"
    shutil.copyfile(src, part)
    if os.path.getsize(part) != f["bytes"] or (f.get("sha256") and _sha256(part) != f["sha256"].lower()):
        os.remove(part)
        return None, "the copy did not match the pack file; removed again"
    os.replace(part, dst)
    return dst, None


LINK_PLACEHOLDERS = ("_URL_TBD",)     # the ending of a link not known yet; a release must not ship with one


def _real_link(u):
    """A link the setup may name or fetch: http(s), and not a placeholder."""
    return bool(u) and str(u).startswith(("https://", "http://")) and not any(p in str(u) for p in LINK_PLACEHOLDERS)


def _manual(f):
    """How a person gets a file the setup does not download itself. None for files it downloads (verified Hugging Face links)."""
    if (f.get("published") or f.get("pack_file")) and (f.get("url") or f.get("patreon")) and not _pack_src(f):
        # the 360 panorama LoRA is published on Hugging Face (only there for now), not inside the pack
        where = os.path.join(STATE["models_dirs"][0] if STATE["models_dirs"] else "<ComfyUI>/models", f["folder"], *f["file"].split("/"))
        links = [x for x in ((("Hugging Face", f.get("page") or f.get("url"))), ("Patreon", f.get("patreon"))) if _real_link(x[1])]
        got = (" or ".join(f"{n} ({u})" for n, u in links) if links else "the pack's Hugging Face page (the link is in "
               "the pack's README)")
        what = f"the 360 panorama LoRA ({f['file']})" if "360" in str(f.get("role")) else f["file"]
        return (f"Get {what} from {got} and save it as {where} ({_gb(f['bytes'])} GB, sha256 {f['sha256']}). "
                "Until it is there, the 360 locations stay off; everything else works.")
    if f.get("pack_file"):
        where = os.path.join(STATE["models_dirs"][0] if STATE["models_dirs"] else "<ComfyUI>/models", f["folder"], *f["file"].split("/"))
        return f"It ships inside the pack ({f['pack_file']}): copy it to {where} ({_gb(f['bytes'])} GB)."
    if f.get("verified"):
        return None
    where = os.path.join(STATE["models_dirs"][0] if STATE["models_dirs"] else "<ComfyUI>/models", f["folder"], *f["file"].split("/"))
    if f.get("link_verified") and f.get("candidate_url"):
        login = " It needs you to be logged in on Civitai in your browser." if (f.get("needs_login") or "civitai.com" in f["candidate_url"]) else ""
        return (f"Download it by hand from {f['candidate_url']}" + (f" (page: {f['page']})" if f.get("page") else "") + "." + login +
                f" Save it as {where} ({_gb(f['bytes'])} GB, {f['bytes']} bytes" +
                (f", sha256 {f['sha256']}" if f.get("sha256") else "") + "). I check the size when you run check_models again.")
    return ("source not confirmed yet: get this file from the pack's download page" +
            (f" (probably {f['candidate_url']})" if f.get("candidate_url") else "") + f", then put it at {where}")


def _login_facts(f, state):
    """A file only the user can download (the site needs their login): its exact size and how it is got, as data, so the agent
    never calls it something the setup "pulls on demand"."""
    if not f.get("needs_login") or state != "missing":
        return {}
    return {"size_mb": round(f["bytes"] / 1e6), "get": "manual download (login): the user downloads it with their own login "
            f"from {f.get('page') or f.get('candidate_url')}; the setup cannot download it", "optional": bool(f.get("optional"))}


def _set_summary(listed):
    """Every model set with what is still missing here (count, GB), and how it is asked: the listed ones now, the others only on
    their own yes. A yes for one set never counts for another."""
    listed_ids = {o["id"] for o in listed}
    rows = []
    for g, what in MODEL_SETS.items():
        fs = [f for f in _manifest()["files"] if f["group"] == g and _fits(f)]
        if not fs:
            continue
        miss = [f for f in fs if _find(f)[1] != f["bytes"]]
        rows.append({"set": g, "what": what, "missing": len(miss), "missing_gb": _gb(sum(f["bytes"] for f in miss)),
                     "asked": ("in this list" if any(f["id"] in listed_ids for f in fs) else
                               f"separately: check_models(group=\"{g}\") lists it; download only after the user's yes for this set")})
    return rows


def check_models(group=None):
    _auto_folders()
    if not STATE["models_dirs"]:
        return {"ok": False, "error": "I don't know the ComfyUI folder yet: ask the user for it (the folder with 'models' in it), "
                                      "then call set_folders(comfyui=\"<that folder>\") and check_models again."}
    ids = set((STATE.get("profile") or {}).get("files") or [])
    man = _manifest()
    alts = _alts(man)
    out, copied = [], []
    for f in man["files"] + [a for a in list(alts.values()) + list(_fast(man).values()) if a["id"] in ids]:
        if group and f["group"] != group:
            continue
        if not _fits(f):
            continue
        if not group and ids and f["id"] not in ids and not (f.get("pack_file") or f.get("published")):
            continue
        if not group and not ids and f["group"] not in DEFAULT_SETS and not (f.get("pack_file") or f.get("published")):
            continue                               # no profile yet: the default sets only; the others are offered one by one
        p, size = _find(f)
        if not p:                                  # a smaller alternative already in place counts for the standard file
            for a in alts.values():
                if a["replaces"] == f["id"]:
                    ap, asize = _find(a)
                    if ap and asize == a["bytes"]:
                        p, size, f = ap, asize, {**f, "bytes": asize, "note_alt": a["file"]}
                        break
        why_not = None
        if not p and f.get("pack_file"):            # ships inside the pack: copied, not downloaded
            p, why_not = _copy_from_pack(f)
            if p:
                size = os.path.getsize(p)
                copied.append(f"{f['file']} ({f['role']}) into {os.path.dirname(p)}")
        state = "missing" if not p else ("present" if size == f["bytes"] else f"present but {size} bytes instead of {f['bytes']} (an incomplete or different file; left alone)")
        if f.get("note_alt"):
            state = f"present (the smaller version {f['note_alt']}, not tested in Mickmumpitz Studio yet)"
        out.append({"id": f["id"], "file": f["file"], "set": f["group"], "gb": _gb(f["bytes"]), "state": state, "path": p, **_login_facts(f, state),
                    "can_download": state == "missing" and bool(f.get("verified")) and _real_link(f.get("url")),
                    "manual": _manual(f) if state == "missing" else None, **({"pack_copy": why_not} if why_not else {})})
    miss = [o for o in out if o["state"] == "missing"]
    res = {"ok": True, "files": out, "missing": len(miss), "missing_gb": round(sum(o["gb"] for o in miss), 1),
           "downloads_enabled": _downloads_on()}
    if not group:
        res["sets"] = _set_summary(out)
    if copied:
        res["tell_user"] = "Copied from the pack (no download): " + "; ".join(copied) + ". The 360 locations can use it now."
    return res


def _target(entry):
    base = os.path.abspath(STATE["models_dirs"][0])
    if entry["folder"] not in MODEL_FOLDERS:
        raise PermissionError(f"folder {entry['folder']} is not a model folder")
    p = os.path.abspath(os.path.join(base, entry["folder"], *entry["file"].replace("\\", "/").split("/")))
    if not p.startswith(base + os.sep):
        raise PermissionError("target outside the models folder")
    return p


def _fetch(entry):
    key = entry["file"]
    if not _real_link(entry.get("url")):     # a placeholder link is never fetched
        raise PermissionError(f"no download link for {key} yet")
    dst = _target(entry)
    part = dst + ".part"
    try:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        have = os.path.getsize(part) if os.path.exists(part) else 0
        req = urllib.request.Request(entry["url"], headers={"User-Agent": "mumpitz-setup/0.1", **({"Range": f"bytes={have}-"} if have else {})})
        tok = os.environ.get("HF_TOKEN")
        if tok:
            req.add_header("Authorization", f"Bearer {tok}")
        with urllib.request.urlopen(req, timeout=60) as r:
            if have and r.status != 206:
                have = 0                                   # the server ignored the range: start over
            with open(part, "ab" if have else "wb") as f:
                with LOCK:
                    JOBS[key].update(done=have, state="downloading")
                while True:
                    b = r.read(8 * 1024 * 1024)
                    if not b:
                        break
                    f.write(b)
                    with LOCK:
                        JOBS[key]["done"] += len(b)
        size = os.path.getsize(part)
        if size != entry["bytes"]:
            raise IOError(f"size {size} instead of {entry['bytes']}; the .part file is kept, run download_models again to resume")
        if entry.get("sha256"):                        # public safety: the exact file from the manifest, or nothing
            with LOCK:
                JOBS[key]["state"] = "checking"
            h = hashlib.sha256()
            with open(part, "rb") as fh:
                for b in iter(lambda: fh.read(16 << 20), b""):
                    h.update(b)
            if h.hexdigest() != entry["sha256"].lower():
                bad = part[:-5] + ".bad"
                if not os.path.exists(bad):
                    os.replace(part, bad)
                raise IOError("the downloaded file is not the expected one (sha256 differs); it was NOT installed")
        if os.path.exists(dst):
            raise IOError("a file with this name appeared meanwhile; left both alone")
        os.replace(part, dst)
        with LOCK:
            JOBS[key].update(state="done", path=dst)
    except Exception as e:
        with LOCK:
            JOBS[key].update(state="failed", error=f"{type(e).__name__}: {e}")


DL_SWITCH = "setup_downloads.json"


def _downloads_on():
    """Downloads allowed: the server was started with --allow-downloads, or the user switched them on later (allow_downloads)."""
    if ALLOW_DOWNLOADS:
        return True
    try:
        return bool(json.load(open(_sysf(DL_SWITCH), encoding="utf-8")).get("allowed"))
    except (OSError, ValueError):
        return False


def allow_downloads(user_agreed=False):
    """Switch model downloads on for this install, after the user said yes. No config edit and no restart: the setting is kept
    in the films folder (setup_downloads.json). Each download still asks the user first (download_models confirm=true)."""
    if _downloads_on():
        return {"ok": True, "downloads_enabled": True, "tell_user": "Downloads are already switched on."}
    if not user_agreed:
        return {"ok": False, "ask_user": "Downloads are switched off for this install. Shall I switch them on? (Every download "
                "still shows you the files and GB first.)", "then": "after a yes: allow_downloads(user_agreed=true)"}
    if not os.path.isdir(HOME):
        msg = (f"The films folder {HOME} does not exist yet, so the setting has nowhere to go. Ask the user to create it (or give the "
               "right path); then call allow_downloads(user_agreed=true) again.")
        return {"ok": False, "error": msg, "tell_user": msg}
    json.dump({"allowed": True, "when": dt.datetime.now().isoformat(timespec="seconds")},
              open(_sysf(DL_SWITCH), "w", encoding="utf-8"))
    return {"ok": True, "downloads_enabled": True,
            "tell_user": "Downloads are switched on. I will still show you the files and their size before each download.",
            "next": "download_models(files=...) shows the list; confirm=true after the user's yes"}


def download_models(files=None, confirm=False):
    """Start the downloads of missing, verified files (all needed ones, or the given ids/files)."""
    chk = check_models()
    if not chk.get("ok"):
        return chk
    pool = chk["files"]
    unknown, there = [], []
    if files:                                    # named files outside the profile (stills, extras) were skipped silently
        pool, seen = [], set()
        for g in sorted({f["group"] for f in _manifest()["files"]}):
            for o in check_models(group=g).get("files", []):
                if o["id"] not in seen:
                    seen.add(o["id"])
                    pool.append(o)
        known = {o["id"] for o in pool} | {o["file"] for o in pool} | {os.path.basename(o["file"]) for o in pool}
        unknown = [x for x in files if x not in known]
        there = [o["file"] for o in pool if (o["id"] in files or o["file"] in files or os.path.basename(o["file"]) in files) and o["state"] != "missing"]
    todo = [o for o in pool if o["can_download"] and (not files or o["id"] in files or o["file"] in files or os.path.basename(o["file"]) in files)]
    manual = [{"file": o["file"], "how": o["manual"]} for o in pool if o["state"] == "missing" and not o["can_download"]
              and (not files or o["id"] in files or o["file"] in files)]
    gb = round(sum(o["gb"] for o in todo), 1)
    if not todo:
        out = {"ok": not unknown, "started": [], "nothing_to_download": True, "get_by_hand": manual}
        if there:
            out["already_there"] = there
        if unknown:
            out["error"] = (f"unknown file(s) {unknown}: use the ids or file names from check_models (check_models(group=...) lists "
                            "the stills, image and extra files too)")
        return out
    if not _downloads_on():
        return {"ok": False, "downloads_enabled": False,
                "error": ("Downloads are switched off for this install (the user chose that during the install). Show the user the "
                          "list below. If they only asked for the list, stop there. If they want the files downloaded now, ask "
                          "whether to switch downloads on and, after a yes, call allow_downloads(user_agreed=true), then "
                          "download_models again. Never edit config files and never ask the user to edit them; they can also "
                          "download the files by hand (get_by_hand)."),
                "would_download": [o["file"] for o in todo], "gb": gb, "get_by_hand": manual}
    if not confirm:
        by_set = {}
        for o in todo:
            s = o.get("set") or next((f["group"] for f in _manifest()["files"] if f["id"] == o["id"]), "?")
            by_set.setdefault(s, []).append(o)
        sets_line = "; ".join(f"{MODEL_SETS.get(s, s)}: {len(v)} file(s), {round(sum(x['gb'] for x in v), 1)} GB" for s, v in by_set.items())
        return {"ok": False, "error": f"Ask the user first, naming each set: download {sets_line} (together {len(todo)} files, {gb} GB) "
                f"into {STATE['models_dirs'][0]}? Then call again with confirm=true. A yes covers only the sets named here; any "
                "other set is asked on its own.", "would_download": [o["file"] for o in todo], "gb": gb,
                "sets": {s: round(sum(x["gb"] for x in v), 1) for s, v in by_set.items()}}
    man = _entries()
    started = []
    for o in todo:
        e = man[o["id"]]
        if not _url_allowed(e):
            return {"ok": False, "error": f"{e['file']}: host {urllib.parse.urlparse(e['url']).netloc} is not allowed"}
        with LOCK:
            if JOBS.get(e["file"], {}).get("state") == "downloading":
                continue
            JOBS[e["file"]] = {"state": "starting", "done": 0, "total": e["bytes"]}
        threading.Thread(target=_fetch, args=(e,), daemon=True).start()
        started.append(e["file"])
    out = {"ok": True, "started": started, "gb": gb, "get_by_hand": manual,
           "tell_user": "Downloads run in the background. Check with download_status; a stopped download resumes when started again."}
    if there:
        out["already_there"] = there
    if unknown:
        out["unknown"] = unknown
    return out


_RATE = []          # (time, bytes done over all jobs): speed between download_status calls


def download_status():
    """Progress of the background downloads: per file, plus speed, time left and one line for the user (otherwise the
    agent measured speed and ETA itself with shell loops and watchers)."""
    with LOCK:
        jobs = {k: dict(v) for k, v in JOBS.items()}
    for v in jobs.values():
        v["percent"] = round(100 * v["done"] / v["total"], 1) if v.get("total") else None
        v["gb_done"] = _gb(v["done"])
    total = sum(v.get("total") or 0 for v in jobs.values())
    done = sum(min(v["done"], v.get("total") or v["done"]) for v in jobs.values())
    now = time.time()
    _RATE.append((now, done))
    del _RATE[:-30]
    old = next(((t, d) for t, d in _RATE if now - t <= 600 and now - t >= 5), None)
    rate = (done - old[1]) / (now - old[0]) if old and done > old[1] else None
    active = [k for k, v in jobs.items() if v["state"] in ("starting", "downloading", "checking")]
    failed = {k: v.get("error") for k, v in jobs.items() if v["state"] in ("failed", "error")}
    all_done = bool(jobs) and all(v["state"] == "done" for v in jobs.values())
    out = {"ok": True, "jobs": jobs, "all_done": all_done, "files_done": sum(1 for v in jobs.values() if v["state"] == "done"),
           "files_total": len(jobs), "gb_done": _gb(done), "gb_total": _gb(total)}
    if rate:
        out["mb_per_s"] = round(rate / 1e6, 1)
        out["minutes_left"] = round((total - done) / rate / 60)
    if all_done:
        out["tell_user"] = f"All {len(jobs)} downloads are done ({_gb(total)} GB). Next: check_models, then doctor."
    elif failed:
        out["tell_user"] = (f"{len(failed)} download(s) stopped: {'; '.join(f'{k}: {e}' for k, e in failed.items())[:400]}. "
                            "download_models with the same files resumes them.")
    elif active:
        out["tell_user"] = (f"{out['files_done']} of {len(jobs)} files done, {_gb(done)} of {_gb(total)} GB"
                            + (f", about {out['mb_per_s']} MB/s, roughly {out['minutes_left']} min left" if rate else
                               "; ask again in a minute for the speed and the time left") + ".")
    return out


# ================================================================== profile
def _installer():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import install_studio
    return install_studio


def _pinned(pack):
    """The pinned third-party entry for a workflow_requirements pack name, or None ("<pack> (upscale)" = the same pack)."""
    pack = str(pack).split(" (")[0]
    try:
        return next((x for x in _installer().third_party_list() if x["pack"] == pack), None)
    except Exception:
        return None


def _pack_fix(pack, p):
    """The doctor's fix for a missing node pack: the setup can install the pinned version itself (install_node_packs), else the hint."""
    if _pinned(pack):
        return (f"Ask the user: may I install {pack} (the version the pack was tested with, from GitHub, plus its Python packages "
                "into ComfyUI's own Python)? After a yes: install_node_packs(confirm=true). Then restart it: comfyui(action='restart').")
    return f"Install it: {p['get']}. Then restart ComfyUI."


def install_node_packs(confirm=False):
    """Install the third-party node packs the H3R workflows use and ComfyUI lacks: each at the commit the pack was tested with,
    unpacked into custom_nodes (never over an existing folder), its requirements into ComfyUI's own Python."""
    if not STATE.get("comfyui"):
        return {"ok": False, "error": "I don't know the ComfyUI folder yet: call set_folders first (or doctor)."}
    ins = _installer()
    plan = ins.third_party_plan(STATE["comfyui"], ins.machine())
    names = [x["pack"] for x in plan["missing"]]
    if not names:
        return {"ok": True, "missing": [], "present": plan["present"], "skipped": plan["skipped"],
                "tell_user": "All node packs the workflows use are there."}
    if not confirm:
        sizes = {}
        for x in plan["missing"]:      # the server's stated size of each zip (a HEAD request, nothing downloaded), never a guess
            try:
                sizes[x["pack"]] = ins.zip_size(ins.NODE_ZIP.format(repo=x["repo"], commit=x["commit"]))
            except Exception:  # noqa: BLE001
                sizes[x["pack"]] = None
        mb = lambda b: f"{b / 1e6:.1f} MB" if b >= 1e5 else f"{max(1, round(b / 1e3))} KB"  # noqa: E731
        known = [b for b in sizes.values() if b]
        unknown = len(sizes) - len(known)
        total = (f"{mb(sum(known))} in all" if not unknown else
                 (f"{mb(sum(known))} for the ones with a stated size, " if known else "") + f"{unknown} size unknown")
        listed = ", ".join(f"{n} ({mb(sizes[n]) if sizes.get(n) else 'size unknown'})" for n in names)
        blocks = []
        try:
            _rq = json.load(open(REQS, encoding="utf-8"))
            for n in names:
                _wf = [k for k, w in _rq["workflows"].items() if w.get("used_by_agent") and n in w.get("packs", [])]
                if _wf:
                    blocks.append(_blocks_sentence(n, _wf))
        except (OSError, ValueError, KeyError):
            pass
        return {"ok": False, "missing": names, "download_bytes": sizes, **({"blocks": blocks} if blocks else {}), "ask_user": (
                f"ComfyUI lacks {len(names)} node pack(s): {listed}; download {total}. " + (" ".join(blocks) + " " if blocks else "")
                + "Shall I install them (the tested versions from GitHub, plus their Python packages into ComfyUI's own Python, "
                "which download more; a few minutes)?"),
                "then": "after a yes: install_node_packs(confirm=true)",
                **({"if_no": "say once, plainly: " + " ".join(blocks) + " It can be installed later (install_node_packs)."}
                   if blocks else {})}
    py = _comfy_python()
    done = []
    res = ins.install_third_party(STATE["comfyui"], py, plan["missing"], done)
    bad = [r for r in res if not r.get("ok")]
    return {"ok": not bad, "installed": [r["pack"] for r in res if r.get("ok")], "results": res,
            "tell_user": ("Installed: " + ", ".join(r["pack"] for r in res if r.get("ok")) + ". I restart ComfyUI now and check again."
                          if not bad else f"{len(bad)} pack(s) failed; each result says what to do. Restart ComfyUI for the others."),
            "next": "after the restart: doctor(comfyui_url=..., wait_seconds=120)"}


def update_node_packs(confirm=False):
    """Bring an older pinned third-party node pack (e.g. ComfyUI-Mickmumpitz-Nodes before 1.7.2, without the Kandinsky 6
    and Detail Split nodes) to the tested version: the old folder is moved to <ComfyUI>/h3r_node_backups first (never deleted), then
    the tested version is installed with its Python packages (ultralytics stays skipped). Only after the user's yes."""
    if not STATE.get("comfyui"):
        return {"ok": False, "error": "I don't know the ComfyUI folder yet: call set_folders first (or doctor)."}
    ins = _installer()
    port = ins.protected_comfy(STATE["comfyui"])
    if port:
        return {"ok": False, "tell_user": f"This ComfyUI runs on port {port}, which this install never changes."}
    plan = ins.third_party_plan(STATE["comfyui"], ins.machine())
    old = plan.get("outdated") or []
    if not old:
        return {"ok": True, "outdated": [], "tell_user": "The node packs are at the tested versions."}
    lines = [f"{x['pack']} {x['installed_version']} -> {x['version']}" for x in old]
    extra = [x["new_requirements"] for x in old if x.get("new_requirements")]
    if not confirm:
        return {"ok": False, "outdated": lines, "ask_user": (
            "These node packs are older than the versions the workflows need: " + "; ".join(lines) + ". Shall I update them? The "
            "old folder is moved to <ComfyUI>/h3r_node_backups first (nothing is deleted); the new version comes from GitHub, its "
            "Python packages go into ComfyUI's own Python" + (" (" + "; ".join(extra) + ")" if extra else "") + ". ComfyUI should "
            "be closed while I do it."), "then": "after a yes: update_node_packs(confirm=true)"}
    done = []
    res = ins.update_third_party(STATE["comfyui"], _comfy_python(), old, done)
    bad = [r for r in res if not r.get("ok")]
    return {"ok": not bad, "results": res, "done": done,
            "tell_user": ("Updated: " + ", ".join(f"{r['pack']} (was {r.get('was')})" for r in res if r.get("ok"))
                          + ". The old folders are in h3r_node_backups. I restart ComfyUI now and check again."
                          if not bad else f"{len(bad)} update(s) failed; each result says what to do (the old folder was put back)."),
            "next": "after the restart: doctor(comfyui_url=..., wait_seconds=120)"}


def _ffmpeg_mod():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import h3r_ffmpeg
    return h3r_ffmpeg


def _ffmpeg_record(path):
    """Remember the ffmpeg for the studio: in this server's state (save_profile writes it) and in a saved profile right away."""
    STATE["ffmpeg"] = path
    p = _sysf("setup_profile.json")
    try:
        if os.path.isfile(p):
            prof = json.load(open(p, encoding="utf-8"))
            if prof.get("ffmpeg") != path:
                prof["ffmpeg"] = path
                json.dump(prof, open(p + ".tmp", "w", encoding="utf-8"), indent=1)
                os.replace(p + ".tmp", p)
    except (OSError, ValueError):
        pass


def ffmpeg_setup(install=False):
    """ffmpeg for the studio (cuts, joins and checks the clips). Finds one on this computer and records it; when there is none,
    install=true (only after the user's yes to the plan this answer shows: method, size, licence) installs it. The pack ships none."""
    fm = _ffmpeg_mod()
    path, where = fm.find(HOME, STATE.get("comfyui"))
    skipped = [dict(x) for x in getattr(fm, "REJECTED", [])]
    skip_say = (" Skipped: " + "; ".join(f"{x['path']} ({x['why']})" for x in skipped) + ".") if skipped else ""
    if path:
        _ffmpeg_record(path)
        ran = fm.runs(path)[1] if hasattr(fm, "runs") else None
        return {"ok": True, "ffmpeg": path, "where": where, "runs": ran, **({"skipped": skipped} if skipped else {}),
                "tell_user": f"ffmpeg is there ({where}) and runs ({ran}); the studio uses it." + skip_say}
    pl = fm.plan(HOME)
    size = f", about {pl['mb']} MB" if pl.get("mb") else ""
    lic = f"; licence {pl['license']}" if pl.get("license") else ""
    if pl["method"] == "manual":
        return {"ok": False, "missing": True, "tell_user": ("ffmpeg is not on this computer, and I have no ready install for it here. "
                "Please install it yourself: " + pl["manual"] + ". Then tell me, and I check again.")}
    if not install:
        return {"ok": False, "missing": True, "plan": {k: v for k, v in pl.items() if k != "source"},
                **({"skipped": skipped} if skipped else {}),
                "ask_user": (("ffmpeg is not on this computer" if not skipped else "No ffmpeg that runs here was found" + skip_say.rstrip(".")
                              + ".") + " The studio needs it to cut and join the clips. Shall I install it? "
                             f"{pl['what']}{size}{lic}. Nothing needs admin rights. It is used only after it runs here."),
                "then": "after a yes: ffmpeg_setup(install=true)"}
    if not _downloads_on():
        return {"ok": False, "missing": True, "tell_user": ("Downloads are switched off for this setup, so I don't install ffmpeg. "
                "Install it yourself (" + fm.sources()["manual"] + "), or switch downloads on (allow_downloads) and ask me again.")}
    if pl["method"] == "download" and (PUBLIC and not os.path.isdir(HOME)):
        return {"ok": False, "error": "the films folder does not exist yet: it has to be set first (save_profile says how)"}
    r = fm.install(HOME, pl, comfy=STATE.get("comfyui"))
    if r.get("ok"):
        _ffmpeg_record(r["path"])
        return {"ok": True, "ffmpeg": r["path"], "tell_user": "ffmpeg is installed; the studio uses it. Restart Hermes so the studio "
                                                                "picks it up."}
    return {"ok": False, **r, "tell_user": "Installing ffmpeg did not work: " + r.get("error", "") + ". " + r.get("fix", "")}


# Said with every node / workflow result: these tools measure files on disk, not what ComfyUI loaded.
_DISK_ONLY = ("Say only what this result shows: the files on disk. It is not a doctor run and does not show that ComfyUI loaded "
              "anything. To check, call doctor (after the restart) and answer from its result; never report a check you did not "
              "call in this turn.")


def _error_answer(name, args, e):
    """An unexpected tool error: its traceback goes to <home>/_studio/errors.log (the system temp folder without a films
    folder); the answer says where it happened."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import h3r_files as _hf
    return _hf.error_answer(_sysf("errors.log") if os.path.isdir(HOME) else None, name, args, e)


def move_skill(folder, confirm=False):
    """Move a skill the doctor listed (one Hermes wrote itself, or another copy of a studio skill) to a backup folder after the
    user's yes. Nothing is deleted."""
    ins = _installer()
    home = ins.hermes_home(None)
    sk = ins.scan_skills(home)
    listed = sk["rivals"] + sk["edited"] + sk["stale"]
    it = next((x for x in listed if os.path.normcase(x["folder"]) == os.path.normcase(str(folder or ""))), None)
    if not it:
        return {"ok": False, "error": f"{folder} is not one of the skills the doctor listed", "listed": [x["folder"] for x in listed]}
    to = os.path.join(home, ins.BACKUPS, f"moved_skills_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}", it["folder"])
    if not confirm:
        return {"ok": False, "ask_user": f"May I move the skill {it['folder']} ({it['name']}) to {to}? Nothing is deleted; it can be "
                                         "moved back.", "then": f"after a yes: move_skill(folder=\"{it['folder']}\", confirm=true)"}
    os.makedirs(os.path.dirname(to), exist_ok=True)
    shutil.move(it["path"], to)
    return {"ok": True, "moved_to": to, "tell_user": f"The skill {it['folder']} is now in {to} (nothing deleted). Please restart Hermes "
                                                    "so it no longer loads it."}


def _memory_line():
    """Unified memory or not (and how that was decided), the GPU's pool and the system's free memory, measured now."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import h3r_files as _hf
        try:
            pu = json.load(open(_sysf("setup_profile.json"), encoding="utf-8")).get("unified_memory")
        except Exception:  # noqa: BLE001
            pu = None
        return _hf.memory_line(pu)
    except Exception as e:  # noqa: BLE001
        return {"unified": f"not readable ({type(e).__name__})"}


def _h3r_nodes_check():
    """The measured state of the studio's own node folders (ComfyUI-H3R-*) in the ComfyUI the setup knows.
    {"known": False} without a ComfyUI folder, also when the pack ships no node folders of its own ("bundled": False: the H3R
    nodes are then part of ComfyUI-Mickmumpitz-Nodes); {"known": True, "ok": False, "error"} when the pack's node folders were not found
    (the error names the folders searched); else ok with the plan and {folder: "up to date" | "not installed" | "N file(s) ..."}."""
    if not STATE.get("comfyui"):
        return {"known": False}
    try:
        if not _installer().nodes_source():      # this pack ships none: the H3R nodes are in ComfyUI-Mickmumpitz-Nodes
            return {"known": False, "bundled": False}
        plan = _installer().node_plan(STATE["comfyui"])
    except Exception as e:  # noqa: BLE001
        return {"known": True, "ok": False, "error": f"the node check failed ({type(e).__name__}: {e})"}
    if not plan.get("ok") or not plan.get("packs"):
        return {"known": True, "ok": False, "error": plan.get("error") or "the pack holds no ComfyUI-H3R-* node folders"}
    st = {}
    for x in plan["packs"]:
        n = len(x["new"]) + len(x["changed"])
        st[x["pack"]] = ("not installed" if not x["installed"] else "up to date" if not n else
                         f"{n} file(s) older than the pack or missing")
    return {"known": True, "ok": True, "plan": plan, "state": st}


def _h3r_nodes_plan():
    """The pack's ComfyUI-H3R-* node files that are new or differ in the ComfyUI the setup knows, or None."""
    c = _h3r_nodes_check()
    return c["plan"] if c.get("ok") and c["plan"].get("to_copy") else None


def _h3r_nodes_state():
    """Each of the studio's own node folders (ComfyUI-H3R-*) in the ComfyUI the setup knows against the pack's copy:
    {folder: "up to date" | "N file(s) older than the pack" | "not installed"}; {} when unknown (the doctor then lists why)."""
    c = _h3r_nodes_check()
    return c["state"] if c.get("ok") else {}


def update_h3r_nodes(confirm=False):
    """Bring the pack's own node folders (ComfyUI-H3R-*) in ComfyUI up to date: a backup of each changed folder outside
    custom_nodes (<ComfyUI>/h3r_node_backups), then the new / changed files. Nothing is deleted. Only the ComfyUI the setup knows."""
    if not STATE.get("comfyui"):
        return {"ok": False, "error": "I don't know the ComfyUI folder yet: call set_folders first (or doctor)."}
    ins = _installer()
    chk = _h3r_nodes_check()
    if chk.get("bundled") is False:
        return {"ok": True, "nothing_to_copy": True, "tell_agent": _DISK_ONLY,
                "tell_user": ("This pack has no node folders of its own: the H3R nodes are part of ComfyUI-Mickmumpitz-Nodes."),
                "next": "the doctor says whether that node pack is missing (install_node_packs) or older (update_node_packs)"}
    if not chk.get("ok"):              # never "up to date" when the pack's node folders were not even found
        return {"ok": False, "error": chk.get("error"), "tell_agent": _DISK_ONLY,
                "tell_user": "I could not check or update the H3R node folders: " + str(chk.get("error"))}
    plan = chk["plan"]
    if not plan["to_copy"]:
        return {"ok": True, "state": chk["state"], "custom_nodes": plan["custom_nodes"], "tell_agent": _DISK_ONLY,
                "tell_user": "The H3R node folders in ComfyUI are up to date: " + ", ".join(chk["state"]) + " have the same files as the pack."}
    lines = [f"{x['pack']}: {len(x['new'])} new, {len(x['changed'])} changed" for x in plan["packs"] if x["new"] or x["changed"]]
    port = ins.protected_comfy(STATE["comfyui"])
    if port:
        return {"ok": False, "changes": lines, "tell_user": f"This ComfyUI runs on port {port}, which this install never changes."}
    if not confirm:
        return {"ok": False, "changes": lines, "state": chk["state"], "ask_user": (
                "The H3R node folders in ComfyUI are missing or older than the pack (" + "; ".join(lines)
                + "). Shall I update them? The old ones are backed up outside custom_nodes first; nothing is deleted."),
                "then": "after a yes: update_h3r_nodes(confirm=true)"}
    done = []
    copied = ins.sync_nodes(STATE["comfyui"], plan, done)
    after = _h3r_nodes_check()         # measured again on disk after the copy
    st = after.get("state") or {}
    good = after.get("ok") and all(v == "up to date" for v in st.values())
    return {"ok": bool(good), "copied": len(copied), "done": done, "state": st, "tell_agent": _DISK_ONLY,
            "tell_user": (f"Updated {len(copied)} node file(s); the old ones are backed up. On disk now: "
                          + ", ".join(f"{k} {v}" for k, v in st.items()) + ". I restart ComfyUI now and check again."),
            "next": "after the restart: doctor(comfyui_url=..., wait_seconds=120)"}


def _wf_source():
    """The pack's workflow folder (<pack>/workflows) and its H3R workflow files."""
    d = os.path.join(PROJ, "workflows")
    try:
        files = sorted(f for f in os.listdir(d) if f.startswith("261029_MICKMUMPITZ_H3R-") and f.endswith(".json"))
    except OSError:
        files = []
    return d, files


def copy_workflows(confirm=False):
    """Put the pack's workflows into ComfyUI's workflow sidebar: <ComfyUI>/user/default/workflows/H3R. New files are copied; a file
    there that differs is first backed up to <ComfyUI>/h3r_workflow_backups/H3R_prev_<time>; the same file is left alone. Nothing is
    deleted. Only the ComfyUI the setup knows."""
    if not STATE.get("comfyui"):
        return {"ok": False, "error": "I don't know the ComfyUI folder yet: call set_folders first (or doctor)."}
    root = STATE["comfyui"]
    user = os.path.join(root, "user")
    src, files = _wf_source()
    if not files:
        return {"ok": False, "error": f"no H3R workflow files found in {src}", "tell_agent": _DISK_ONLY}
    if not os.path.isdir(user):
        return {"ok": False, "tell_agent": _DISK_ONLY, "tell_user": (
            f"This ComfyUI has no user folder yet ({user}): ComfyUI makes it on its first start, and ComfyUI Desktop keeps it in "
            f"its own data folder. Start ComfyUI once and I copy them; or drag the files from {src} onto the ComfyUI window.")}
    port = _installer().protected_comfy(root)
    if port:
        return {"ok": False, "tell_user": f"This ComfyUI runs on port {port}, which this install never changes."}
    dst = os.path.join(user, "default", "workflows", "H3R")

    def measure():
        new, changed, same = [], [], []
        for f in files:
            q = os.path.join(dst, f)
            (new if not os.path.isfile(q) else same if _sha256(q) == _sha256(os.path.join(src, f)) else changed).append(f)
        return new, changed, same
    new, changed, same = measure()
    if not new and not changed:
        return {"ok": True, "folder": dst, "present": same, "tell_agent": _DISK_ONLY,
                "tell_user": f"ComfyUI's workflow list already has the pack's {len(same)} workflows (folder H3R)."}
    if not confirm:
        return {"ok": False, "new": new, "changed": changed, "folder": dst, "ask_user": (
            f"May I put the pack's workflows into ComfyUI's workflow list (folder H3R): {len(new)} new"
            + (f", {len(changed)} that differ from yours (yours are backed up first)" if changed else "")
            + "? Nothing is deleted."), "then": "after a yes: copy_workflows(confirm=true)"}
    import shutil
    done = []
    if changed:
        bak = os.path.join(root, "h3r_workflow_backups", "H3R_prev_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S"))
        os.makedirs(bak, exist_ok=True)
        for f in changed:
            shutil.copy2(os.path.join(dst, f), os.path.join(bak, f))
        done.append(f"backup of {len(changed)} workflow(s) -> {bak}")
    os.makedirs(dst, exist_ok=True)
    for f in new + changed:
        shutil.copy2(os.path.join(src, f), os.path.join(dst, f))
    n2, c2, s2 = measure()             # measured again on disk
    return {"ok": not n2 and not c2, "copied": len(new) + len(changed), "done": done, "folder": dst, "present": s2,
            "tell_agent": _DISK_ONLY, "tell_user": (f"The {len(s2)} H3R workflows are in ComfyUI's workflow list now (folder H3R). "
                                                    "Reload the ComfyUI page to see them in the Workflows sidebar.")}


def _changed_pack_skills():
    """The pack's skills in this Hermes that match no version the pack shipped: [{skill, description_changed}]."""
    try:
        ins = _installer()
        home = ins.hermes_home(None)
        out = []
        for s in ins.changed_installed_skills(home):
            _n, desc, _sha = ins._skill_head(os.path.join(home, "skills", ins.SKILL_DIR, s, "SKILL.md"))
            mine = {ins._skill_head(os.path.join(ins.SKILLS_SRC, s, "SKILL.md"))[1]}
            var = os.path.join(ins.HERE, "skills_variants")
            if os.path.isdir(var):
                mine |= {ins._skill_head(os.path.join(var, v, "SKILL.md"))[1] for v in os.listdir(var) if v.startswith(s)}
            out.append({"skill": s, "description_changed": desc.strip() not in {x.strip() for x in mine if x}})
        return out
    except Exception:  # noqa: BLE001
        return []


def _other_h3r_skills():
    """Skills in this Hermes's skills folder that may compete with the pack's (a changed copy, or one the agent wrote itself)."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import install_studio as ins
        sk = ins.scan_skills(ins.hermes_home(None))
        return [{"folder": x["folder"], "name": x["name"], "kind": k} for k in ("stale", "edited", "rivals") for x in sk[k]]
    except Exception:  # noqa: BLE001
        return []


NOTES_MAX, NOTE_LEN = 30, 300


def comfyui(action="status", force=False):
    """Start, stop or restart the ComfyUI the setup installed or checked (h3r_setup_choices.json), on the studio's render port.
    Another ComfyUI on that port is left alone; a ComfyUI with jobs in its queue is not stopped without force."""
    import h3r_comfy as hc
    url, _ = _configured_address()
    try:
        port = int(str(url or "").rsplit(":", 1)[1])
    except (IndexError, ValueError):
        port = 8188
    run, wait = hc.queue(port)
    return hc.control(action, hc.choices(_sysf("h3r_setup_choices.json")), port, force=bool(force),
                      own_running=(run or 0) + (wait or 0), log=_sysf("comfyui.log"))


def save_profile(changes=None, notes=None):
    """Write the recommended (or user-adjusted) settings for the Mumpitz Studio agent. notes = short notes about this computer (paths,
    hardware quirks, what worked), kept in the profile and shown by the doctor: the place for them instead of a new skill."""
    prof = STATE.get("profile")
    new_notes = [str(n).strip()[:NOTE_LEN] for n in ([notes] if isinstance(notes, str) else (notes or [])) if str(n).strip()]
    p0 = _sysf("setup_profile.json")
    if not prof and new_notes and not changes and os.path.isfile(p0):      # notes only: added to the saved profile
        old = json.load(open(p0, encoding="utf-8"))
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        old["notes"] = (old.get("notes") or []) + [f"{stamp[:8]}: {n}" for n in new_notes]
        old["notes"] = old["notes"][-NOTES_MAX:]
        os.replace(p0, _sysf(f"setup_profile_prev_{stamp}.json"))
        json.dump(old, open(p0, "w", encoding="utf-8"), indent=1)
        return {"ok": True, "profile": p0, "notes": old["notes"]}
    if not prof:
        return {"ok": False, "error": "call recommend first (notes alone need a saved profile)"}
    st = dict(prof["settings"])
    for k, v in (changes or {}).items():
        if k not in st and k != "unload_llm_during_render":
            return {"ok": False, "error": f"unknown setting {k}; settings are {sorted(st)}"}
        st[k] = v
    if st.get("scale") not in ("0.5x  draft", "0.75x  preview", "1.0x  native (trained)"):
        return {"ok": False, "error": "scale must be '0.5x  draft', '0.75x  preview' or '1.0x  native (trained)'"}
    if st.get("quality") not in ("draft", "final"):
        return {"ok": False, "error": "quality: draft | final"}
    out = {**prof, "settings": st, "comfyui": STATE.get("comfyui"), "models_dirs": STATE.get("models_dirs")}
    if STATE.get("ffmpeg"):
        out["ffmpeg"] = STATE["ffmpeg"]          # the ffmpeg the studio uses (found or installed by ffmpeg_setup)
    try:
        kept = json.load(open(p0, encoding="utf-8")).get("notes") or [] if os.path.isfile(p0) else []
    except (OSError, ValueError):
        kept = []
    stamp0 = dt.datetime.now().strftime("%Y%m%d")
    out["notes"] = (kept + [f"{stamp0}: {n}" for n in new_notes])[-NOTES_MAX:]
    if PUBLIC and (not _home_env or not os.path.isdir(HOME)):     # folder creation is the user's job
        msg = ("No films folder is set for Mumpitz Studio. Ask the user to create a folder for the films wherever they want it, then put its path into H3R_STUDIO_HOME (the mumpitz-studio and mumpitz-setup env in the Hermes config.yaml, or run install_studio.py again with --films) and restart Hermes. The agent never creates this folder itself." if not _home_env else
               f"The films folder {HOME} (H3R_STUDIO_HOME) does not exist. Ask the user to create it, or to give the right path; "
               "the agent never creates it itself.")
        return {"ok": False, "error": msg, "tell_user": msg}
    os.makedirs(HOME, exist_ok=True)                            # in-house fallback <project>/09_STUDIO only
    p = _sysf("setup_profile.json")
    if os.path.exists(p):                                  # additions only: keep the old one
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        os.replace(p, _sysf(f"setup_profile_prev_{stamp}.json"))
    json.dump(out, open(p, "w", encoding="utf-8"), indent=1)
    return {"ok": True, "profile": p, "settings": st, "settings_in_plain_words": _plain(st), "offer_test": {
        "ask_user": ("Shall I make a short test shot with Lena, the pack's example character? One 3-second turbo clip; it shows "
                     "that everything from the character to the video works (a few minutes, longer on smaller computers)."),
        "then": ("after a yes: the studio tool test_shot(). Show the clip and say the minutes and the file from its answer "
                 "(test_shot.minutes, test_shot.file), not a guess.")}}


# ================================================================== the agent's own LLM: real context window -> Hermes
def llm_context(n_ctx=None, write=False, make_alias=False, slots=None):
    """Read the real context window of the LLM server Hermes uses (Hermes's managed llama.cpp server, config.yaml model.base_url,
    or Ollama) and compare it with Hermes's model.context_length. Hermes otherwise trusts the model's nominal maximum, never
    compresses in time and the server rejects the conversation when it is full. write=true (after the user said yes) writes the
    number into config.yaml (a dated backup first). n_ctx = the number you read yourself when the server needs Hermes's key.
    Ollama with no model loaded: read from the model's details and Ollama's own default, nothing is loaded. Below 64K:
    make_alias=true (after the user said yes) makes '<model>-64k', the same model with a 64K window. slots: the server's
    parallel chat slots when n_ctx is its whole window (llama.cpp -np / n_slots): one chat gets n_ctx / slots."""
    if n_ctx and slots and str(slots).isdigit() and int(slots) > 1:
        n_ctx = int(n_ctx) // int(slots)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import h3r_llm
    found, tried, idle = None, [], None
    for src, root in h3r_llm.candidates():
        r = h3r_llm.probe(root)
        tried.append({"where": src, "url": root, "answer": r or "nothing"})
        if r and (r.get("n_ctx") or r.get("needs_key")):
            found = {"where": src, "url": root, **r}
            break
        if r and r.get("kind") == "ollama" and not idle:     # Ollama answers but has no model loaded
            idle = {"where": src, "url": root, **r}
    found = found or idle
    cfg = h3r_llm.config_path()
    text = h3r_llm._read(cfg)
    msec = h3r_llm.model_section(text or "")
    win = None
    if not n_ctx and found and found.get("kind") == "ollama" and not found.get("n_ctx"):    # nothing loaded: read without loading
        win = h3r_llm.ollama_window(found["url"], msec.get("default") or msec.get("model") or "")
        found = {**found, "not_loaded": win}
    if not n_ctx and found and found.get("needs_key"):           # key-free files of Hermes's managed server
        fw, ff = h3r_llm.window_from_files()
        if fw:
            found = {**found, "n_ctx": fw, "read_from": ff, **({"slots": h3r_llm.LAST_SLOTS["slots"]} if h3r_llm.LAST_SLOTS.get("slots") else {})}
    real = int(n_ctx) if n_ctx else (found or {}).get("n_ctx") or (win or {}).get("n_ctx")
    if make_alias and found and found.get("kind") == "ollama":
        mdl = msec.get("default") or msec.get("model") or ""
        try:
            name, made = h3r_llm.ollama_alias(found["url"], mdl)
        except Exception as e:
            return {"ok": False, "error": f"Ollama could not make the 64K name for {mdl}: {type(e).__name__}: {e}"[:300],
                    "tell_user": "Making the 64K version failed; tell the user and ask before trying anything else."}
        return {"ok": True, "alias": name, "made": made, "tell_user": (
                (f"Done: '{name}' is the same model with a {h3r_llm.STUDIO_MIN_CTX // 1024}K window (nothing downloaded). " if made else
                 f"'{name}' already exists with a window of at least {h3r_llm.STUDIO_MIN_CTX // 1024}K; I left it as it is. ")
                + f"Select '{name}' as the model in Hermes, then start a new session."),
                "next": "after the switch: llm_context() again to set Hermes's context length"}
    if real and real < h3r_llm.STUDIO_MIN_CTX and found and found.get("kind") == "ollama" and not write:
        mdl = msec.get("default") or (win or {}).get("model") or "the model"
        return {"ok": True, "server": found, "real_context": real, "too_small": True, "needs_yes": True,
                "tell_user": (f"{mdl} will run with {real:,} tokens here; the studio needs at least {h3r_llm.STUDIO_MIN_CTX:,} (64K). "
                              f"Shall I make '{mdl}-64k', the same model with a 64K window? Nothing is downloaded; you then select it "
                              "in Hermes."), "then": "after a yes: llm_context(make_alias=true)"}
    have = msec.get("context_length")
    have = int(have) if have and str(have).isdigit() else None
    out = {"ok": True, "server": found, "tried": tried if not found else None, "real_context": real, "hermes_context_length": have,
           "config": cfg if text is not None else None}
    if not real:
        if not found:
            out["tell_user"] = ("No model server answered (Hermes's own, config.yaml model.base_url or Ollama). Start the model "
                                "server the agent uses (for Ollama: open the Ollama app), then ask me again.")
            return out
        if (win or {}).get("error") or (win and not win.get("n_ctx")):
            out["tell_user"] = ((win or {}).get("error") or "Ollama does not say which window it will use for this model.") + \
                (" The safe way: make a 64K version of the model (llm_context(make_alias=true) after the user's yes).")
            return out
        out["tell_agent"] = ("The server needs Hermes's key (or nothing answered): read n_ctx yourself (llama.cpp GET /slots or /props on "
                             "the port Hermes uses; Ollama: ollama ps, CONTEXT) and call llm_context(n_ctx=<that number>).")             if (found or {}).get("needs_key") or not found else "No model is loaded right now: send any message, then call again."
        return out
    trained = None
    try:
        trained = h3r_llm.trained_ctx(found, msec.get("default") or msec.get("model"))
    except Exception:  # noqa: BLE001
        pass
    out["trained_context"] = trained
    sl = (found or {}).get("slots")
    if sl and sl > 1 and real:      # one chat gets the server's window divided by its parallel slots
        out["parallel_chats"] = {"slots": sl, "per_chat": real,
                                 # (a server log: "n_slots = 4, n_ctx_slot = 147456, kv_unified = 'true'"): the number is one
                                 # chat's window; with a shared (unified) memory pool the chats open at the same time share it
                                 "say_once": (f"Your model server can run {sl} chats at once. Each chat can use up to {real:,} tokens, "
                                              "and chats open at the same time (for example a second Hermes window) share the server's "
                                              "memory, so they can fill up sooner; one chat at a time gets the most out of it.")}
    server_real = real
    if trained and real > trained:   # a window past the model's trained length: answers degrade or break in a long chat
        real = trained
    if have == real:
        out["tell_user"] = f"Hermes already knows the real context window ({real:,} tokens); it compresses in time."
        return out
    if have and have < real and not (trained and have > trained):
        # (e.g. one chat's window 262,144 = 1,048,576 over 4 slots, Hermes at 147,456): Hermes below one chat's window
        # shortens a long chat a little early and never overflows: nothing to offer
        out["fine"] = True
        out["tell_user"] = (f"Hermes plans with {have:,} tokens, and one chat on your model server can use up to {real:,}"
                            + (f" (its whole window of {server_real * sl:,} shared by {sl} chats)" if sl and sl > 1 else "")
                            + ". That is fine: a long chat is shortened a little earlier than it has to be, and it never overflows. "
                            "Nothing to change.")
        return out
    if trained and real == trained and (server_real > trained or (have or 0) > trained):
        out["tell_user"] = (f"Hermes is set to {f'{have:,}' if have else 'the model maximum'} tokens"
                            + (f" and the server runs {server_real:,}" if server_real != have else "")
                            + f", but the model itself was trained for {trained:,}. Past that a long chat gets worse answers or "
                            f"breaks. Shall I set Hermes to {trained:,} (only Hermes's config.yaml, backup first)?")
    else:
        out["tell_user"] = (f"One chat on your model server can use {real:,} tokens this time"
                            + (f" (its window of {server_real * sl:,} shared by {sl} chats)" if sl and sl > 1 else "")
                            + f", less than the {'model maximum' if not have else f'{have:,}'} Hermes plans with, so a long chat would overflow instead of being shortened. "
                            f"Shall I set Hermes to {real:,} to match (only Hermes's config.yaml, backup first)? The server plans its window "
                            "from free memory at every start; the studio checks it again each time.")
    if not write:
        out["needs_yes"] = True
        return out
    if text is None:
        return {**out, "ok": False, "error": f"no Hermes config.yaml at {cfg}"}
    bak = h3r_llm.backup_config("llmctx")
    new = h3r_llm.set_model_key(text, "context_length", real)
    with open(cfg, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    check = h3r_llm.model_section(new).get("context_length")
    out.update(written=str(check) == str(real), backup=bak, hermes_context_length=real, needs_yes=None,
               tell_user=(f"Done: I set Hermes to {real:,} tokens to match the server, so the chat is shortened in time instead of "
                          "overflowing. Only Hermes's config.yaml changed (backup kept); the server itself is untouched. It is checked again "
                          "at every start. Restart Hermes and start a new chat so it takes effect."))
    return out


# ================================================================== the chat's background review
BG_REVIEW_ASK = ("Ask once, in one message, as a choice: after each answer Hermes re-reads the chat in the background to save "
                 "memories and skills (its background review). On this computer the chat model and the renders share one graphics card, "
                 "so that review can load the chat model onto the card again while a render runs in the background; the render then "
                 "waits for it, or runs out of memory. Keep it (renders may wait or fail while it runs), or turn it off (Hermes no "
                 "longer reviews each chat by itself; the studio works the same)? Only after a clear yes to turning it off: "
                 "background_review(turn_off=true).")


def _bg_review_offer():
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import h3r_llm
        text = h3r_llm._read(h3r_llm.config_path())
        if text is None or h3r_llm.bg_review_state(text)["enabled"] is not True:
            return None
    except Exception:  # noqa: BLE001
        return None
    return {"on": True, "ask_user": BG_REVIEW_ASK}


def _bg_review_once(force=False):
    """The background-review choice once per install (marker bg_review_offer_told.flag in _studio, shared with the studio), from
    recommend, doctor and check_models: an update never ran recommend, so the newer choice never came. force: the profile is not
    saved yet (recommend decides the one-card case itself)."""
    f = _sysf("bg_review_offer_told.flag")
    if os.path.exists(f):
        return None
    if not force:
        try:
            prof = json.load(open(_sysf("setup_profile.json"), encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None
        if not (prof.get("unload_llm_during_render") or (prof.get("settings") or {}).get("unload_llm_during_render")):
            return None
    o = _bg_review_offer()
    if not o:
        return None
    try:
        os.makedirs(os.path.dirname(f), exist_ok=True)
        open(f, "w").write(dt.datetime.now().isoformat(timespec="seconds"))
    except OSError:
        pass
    return o


def background_review(turn_off=False, turn_on=False):
    """Hermes's background review (config.yaml auxiliary.background_review.enabled): read it, or set it after the user's yes
    (turn_off / turn_on; a dated backup of config.yaml first). Never changed without the yes."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import h3r_llm
    cfg = h3r_llm.config_path()
    text = h3r_llm._read(cfg)
    if text is None:
        return {"ok": False, "error": f"no Hermes config.yaml at {cfg}"}
    st = h3r_llm.bg_review_state(text)
    out = {"ok": True, "config": cfg, "enabled": st["enabled"]}
    if st["enabled"] is None:
        out["tell_user"] = ("Hermes's config.yaml writes the background review in a form I can't change safely. To turn it off, set "
                            "auxiliary: background_review: enabled: false in config.yaml yourself, then restart Hermes.")
        return out
    if not (turn_off or turn_on):
        if st["enabled"]:
            out.update(needs_yes=True, then="after a yes: background_review(turn_off=true)", tell_user=(
                "Hermes's background review is on: after each answer it re-reads the chat to save memories and skills. On a "
                "computer with one graphics card it can load the chat model again while a render runs, so the render waits or runs "
                "out of memory. Shall I turn it off? Only Hermes's config.yaml changes (backup first); the studio works the same."))
        else:
            out["tell_user"] = "Hermes's background review is off: it does not re-read the chat after answers."
        return out
    want = bool(turn_on) and not turn_off
    if st["enabled"] == want:
        out["tell_user"] = f"Nothing to change: Hermes's background review is already {'on' if want else 'off'}."
        return out
    new = h3r_llm.set_bg_review(text, want)
    if new is None:
        return {**out, "ok": False, "error": "config.yaml writes these keys in a form this cannot change"}
    bak = h3r_llm.backup_config("bgreview")
    with open(cfg, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    now = h3r_llm.bg_review_state(h3r_llm._read(cfg))["enabled"]
    out.update(enabled=now, written=now == want, backup=bak, tell_user=(
        f"Done: Hermes's background review is {'on' if want else 'off'} now. Only Hermes's config.yaml changed (backup kept). "
        "Restart Hermes so it takes effect."))
    return out


# ================================================================== MCP plumbing
def S(**p):
    req = [k for k, v in p.items() if not v.pop("_opt", False)]
    return {"type": "object", "properties": p, "required": req}


STR, NUM, BOOL = {"type": "string"}, {"type": "number"}, {"type": "boolean"}
o = lambda d: {**d, "_opt": True}
TOOLS = {
    "detect_system": (detect_system, "Read the computer's GPU, memory and OS. Call first. It lists what you must ask the user.", S()),
    "doctor": (doctor, "Check ComfyUI for the pack: version, node packs, model files (also files in a wrong folder), the profile. Lists "
                       "problems with plain fixes; never installs anything. comfyui_url = the address of a RUNNING ComfyUI for an exact node check (without it: the studio's configured address, named in comfyui_address). "
                       "Right after the user (re)started ComfyUI, pass wait_seconds=120: it waits until ComfyUI answers.",
               S(comfyui_url=o(STR), workflows=o({"type": "array", "items": STR}), wait_seconds=o(NUM))),
    "troubleshoot": (troubleshoot, "Steps for a common problem: out_of_memory, missing_nodes, comfyui_too_old, model_wrong_folder, "
                                   "model_wrong_size, slow_or_no_blackwell, or the error text the user pasted.", S(problem=STR)),
    "set_folders": (set_folders, "Tell the setup where ComfyUI is (the folder with 'models'). Extra model folders are found automatically.",
                    S(comfyui=STR, extra_models_dirs=o({"type": "array", "items": STR}))),
    "recommend": (recommend, "Recommend files and settings for this hardware. Pass numbers the user told you (vram_gb, ram_gb) when detection could not read them. "
                             "On smaller cards it offers smaller model files (smaller_files.offered); use_smaller_files=true after the user said yes.",
                  S(vram_gb=o(NUM), ram_gb=o(NUM), unified_memory=o(BOOL), blackwell=o(BOOL), wants_characters=o(BOOL), free_disk_gb=o(NUM),
                    use_smaller_files=o(BOOL), use_fast_models=o(BOOL))),
    "check_models": (check_models, "Which needed model files are already installed (exact size check).", S(group=o(STR))),
    "download_models": (download_models, "Download the missing files. Ask the user first (size in GB); then call with confirm=true. files = ids or file names "
                        "from check_models, any group (stills, image, extras too); without files: the recommended set.",
                        S(files=o({"type": "array", "items": STR}), confirm=o(BOOL))),
    "update_h3r_nodes": (update_h3r_nodes, "Update the pack's own node folders (ComfyUI-H3R-*) in ComfyUI when the doctor or the "
                         "studio says they are older than the pack: backup first, nothing deleted. Ask the user first; then "
                         "confirm=true. ComfyUI needs a restart after.", S(confirm=o(BOOL))),
    "move_skill": (move_skill, "Move a skill the doctor listed (one Hermes wrote itself about the studio, or another copy of a "
                   "studio skill) to a backup folder: nothing deleted. Ask the user first; then confirm=true.",
                   S(folder=o(STR), confirm=o(BOOL))),
    "copy_workflows": (copy_workflows, "Put the pack's workflows into ComfyUI's workflow sidebar (folder H3R in ComfyUI's user "
                       "workflows), so the user does not copy them by hand: a differing file is backed up first, nothing deleted. Ask "
                       "the user first; then confirm=true.", S(confirm=o(BOOL))),
    "install_node_packs": (install_node_packs, "Install the third-party node packs the workflows need and ComfyUI lacks (the doctor "
                           "says which), at the tested versions. Ask the user first; then confirm=true. ComfyUI needs a restart after.",
                           S(confirm=o(BOOL))),
    "allow_downloads": (allow_downloads, "Switch model downloads on for this install when they are off (download_models says so). "
                        "Only after the user said yes: user_agreed=true. No config edit, no restart.", S(user_agreed=o(BOOL))),
    "download_status": (download_status, "Progress of the running downloads: files done, GB, speed, minutes left and a tell_user line. No shell checks needed.", S()),
    "llm_context": (llm_context, "The real context window of the agent's own LLM server vs. what Hermes assumes (config.yaml model.context_length). "
                    "Run in setup and when the server rejects a request as too large. write=true after the user said yes. n_ctx = the "
                    "number you read yourself when the server needs Hermes's key. Works with no model loaded (it never loads one). Below 64K "
                    "it offers a 64K version of the model: make_alias=true after the user said yes. When n_ctx is the server's whole window and it "
                    "runs several chats at once, pass slots (its -np / n_slots).", S(n_ctx=o(NUM), write=o(BOOL), make_alias=o(BOOL), slots=o(NUM))),
    "update_node_packs": (update_node_packs, "An older third-party node pack (doctor says which) to the tested version, after the user's "
                          "yes: the old folder is moved to <ComfyUI>/h3r_node_backups first, nothing deleted.", S(confirm=o(BOOL))),
    "ffmpeg_setup": (ffmpeg_setup, "ffmpeg for the studio (the pack ships none): finds it on this computer and records it; when "
                     "there is none, install=true after the user's yes to the plan it shows (method, size, licence).", S(install=o(BOOL))),
    "background_review": (background_review, "Hermes's background review (re-reads the chat after each answer). On one graphics card "
                          "with a local chat model it can load the model again during a render: recommend offers the choice "
                          "(background_review.ask_user). turn_off=true / turn_on=true only after the user said yes.",
                          S(turn_off=o(BOOL), turn_on=o(BOOL))),
    "comfyui": (comfyui, "Start, stop or restart the ComfyUI the setup installed or checked: action = status | start | stop | "
                         "restart. You do this yourself: after node packs or node files were installed or updated, when ComfyUI is "
                         "not running, or when the user asks; say one short line first, then run doctor again. It refuses another "
                         "ComfyUI on that port; with jobs in its queue it asks first (force=true only after the user's yes). It "
                         "never updates ComfyUI.",
                S(action={"type": "string", "enum": ["status", "start", "stop", "restart"]}, force=o(BOOL))),
    "save_profile": (save_profile, "Save the settings for the Mumpitz Studio agent. changes = user's adjustments, e.g. {\"quality\": \"final\"}. "
                                   "notes = short notes about this computer (paths, hardware quirks, what worked); they go here, never into a new skill.",
                     S(changes=o({"type": "object"}), notes=o({"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]}))),
}


def _reply(i, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": i}
    msg.update({"error": error} if error else {"result": result})
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


_CODE_FILES = [os.path.join(os.path.dirname(os.path.abspath(__file__)), f) for f in
               ("mumpitz_setup_mcp.py", "install_studio.py", os.path.join("setup", "workflow_requirements.json"),
                os.path.join("setup", "models_manifest.json"))]


def _code_stamp(f):
    try:
        st_ = os.stat(f)
        return (st_.st_size, int(st_.st_mtime))
    except OSError:
        return None


def _code_sha(f):
    import hashlib
    try:
        return hashlib.sha256(open(f, "rb").read()).hexdigest()
    except OSError:
        return None


_CODE_AT_START = {f: (_code_stamp(f), _code_sha(f)) for f in _CODE_FILES}
STALE_SETUP = ("The setup was updated on disk while Hermes was running, so these answers would come from the old setup. Tell the "
               "user in plain words: quit Hermes completely, including its background service (closing and reopening the window is not enough: the tools run in the background service), then start Hermes again. Don't disable, reconnect or change the tool connections yourself. Then ask me again. Nothing was changed.")


def _setup_code_changed():
    """(The setup servers once ran old code for hours while the pack on disk was newer): True when a file of the setup
    changed since this process started (size + date first, then the content: a synced copy that only got a new date is fine)."""
    changed = False
    for f, (stamp, sha) in list(_CODE_AT_START.items()):
        now = _code_stamp(f)
        if now == stamp:
            continue
        if _code_sha(f) == sha:
            _CODE_AT_START[f] = (now, sha)
        else:
            changed = True
    return changed


def serve():
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            _reply(None, error={"code": -32700, "message": "parse error"})
            continue
        i, meth, p = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if i is None:
            continue
        if meth == "initialize":
            _reply(i, {"protocolVersion": p.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                       "serverInfo": {"name": "mumpitz-setup", "version": "0.1"}})
        elif meth == "ping":
            _reply(i, {})
        elif meth == "tools/list":
            _reply(i, {"tools": [{"name": k, "description": d, "inputSchema": s} for k, (f, d, s) in TOOLS.items()]})
        elif meth == "tools/call":
            if p.get("name") not in TOOLS:
                _reply(i, error={"code": -32602, "message": f"unknown tool {p.get('name')}"})
                continue
            if _setup_code_changed():
                _reply(i, {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": STALE_SETUP})}], "isError": True})
                continue
            try:
                res, err = TOOLS[p["name"]][0](**(p.get("arguments") or {})), False
                try:                            # a background render's change reaches the chat on setup answers too
                    _sb = _studio_background()
                    if _sb and isinstance(res, dict):
                        res = dict(res, studio_background=_sb)
                    if p["name"] == "doctor" and isinstance(res, dict) and "ffmpeg" not in res:     # ffmpeg found, or the install offer
                        _ff = ffmpeg_setup()
                        res = dict(res, ffmpeg=({"ffmpeg": _ff["ffmpeg"], "where": _ff["where"], "runs": _ff.get("runs"),
                                                 **({"skipped": _ff["skipped"]} if _ff.get("skipped") else {})} if _ff.get("ok") else
                                                {k: _ff[k] for k in ("ask_user", "then", "tell_user") if k in _ff}))
                    if p["name"] in ("doctor", "check_models") and isinstance(res, dict) and "background_review" not in res:
                        _bo = _bg_review_once()       # the choice also reaches an update, once
                        if _bo:
                            res = dict(res, background_review=_bo)
                except Exception:  # noqa: BLE001
                    pass
                try:                            # home paths in what the user sees as ~ / %LOCALAPPDATA%
                    res = _installer().show_paths(res)
                except Exception:  # noqa: BLE001
                    pass
            except Exception as e:
                res, err = _error_answer(p.get("name"), p.get("arguments"), e), True
            _reply(i, {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "isError": err})
        else:
            _reply(i, error={"code": -32601, "message": f"method not found: {meth}"})


if __name__ == "__main__":
    serve()
