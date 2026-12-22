"""Connect the Mumpitz Setup + Studio agents to Hermes (one script, standard library only).

What it does (only after --yes; without it, it prints the plan and changes nothing):
  1. makes a Python environment for the agents (python -m venv) in a local, never-synced app-data folder (local_data_dir):
     %LOCALAPPDATA%/H3R/h3r_env on Windows, $XDG_DATA_HOME/h3r (default ~/.local/share/h3r)/h3r_env elsewhere; --env overrides
  2. installs the packages the studio's checks need into THAT environment only, at exact tested versions (PACKAGES, TORCH),
     chosen per machine (packages_for): torch CUDA 13.0 from the official PyTorch index with an NVIDIA GPU (Windows x64, Linux
     x64 / Arm64), the CPU build otherwise and on Windows on Arm (no CUDA build exists there); the plan also says which ComfyUI
     build fits the machine (comfyui_for);
     --no-packages skips this (the setup agent alone needs none)
  3. adds the two MCP servers mumpitz-setup and mumpitz-studio to Hermes' config.yaml (a dated backup is written first; an existing
     mumpitz-setup / mumpitz-studio entry is left alone and reported; the entries of the old name h3r-setup / h3r-studio, from
     older installs, are replaced by the new ones, and only they)
  4. copies the skills (mumpitz-setup, mumpitz-studio, h3r-workflows) into <Hermes home>/skills/mumpitz/ (a changed older copy is
     moved to <Hermes home>/mumpitz_backups/skills_<date>/ first, never deleted; not inside skills/, where Hermes would load it)
  5. checks both servers answer (MCP handshake + tool list) with the new environment
  6. makes the voice environment h3r_voice_env next to the agent's one (Qwen3-TTS; pinned versions per machine, voice_steps) and
     checks it loads; --no-voices skips it. The voice MODELS (about 9 GB) come from the setup agent (check_models / download_models)
It never deletes anything, needs no admin rights, downloads nothing except the pip packages of step 2, and touches only
its own folder, the local app-data folder of the environments (local_data_dir), the Hermes config.yaml and the Hermes skills
folder. It creates no other folder outside its own folder and the Hermes home: the films folder is made by the user and
passed with --films. Restart Hermes afterwards.

    python install_studio.py                      # show the plan (JSON)
    python install_studio.py --yes                # do it
Options: --hermes-home DIR (default: HERMES_HOME, else %LOCALAPPDATA%\\hermes on Windows, ~/.hermes elsewhere)
         --films DIR (required: a folder the user made for the films; it is never created here)
         --comfy-port 8188  --env DIR (default: <local_data_dir>/h3r_env)  --no-packages  --allow-downloads (lets the setup agent download models,
         it still asks before each one)  --keep-llm auto|never|always (unload the agent's LLM before renders; default: an existing install's value, else auto)
"""
import argparse
import datetime as dt
import json
import filecmp
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
# Exact versions from the environments these checks ran in: the studio env (Python 3.12) for numpy, opencv, onnxruntime,
# pillow, transformers and torch; faster-whisper from the env the spoken-word check ran in; soundfile from the voice env.
PACKAGES = ["numpy==2.5.4", "opencv-python==5.0.0.93", "onnxruntime==1.31.1", "pillow==13.0.0", "faster-whisper==1.2.1",
            "transformers==5.22.2", "soundfile==0.14.0",
            "psutil==7.2.2"]        # psutil: h3r_comfy.py (start / stop / restart of the studio's own ComfyUI)
TORCH = "torch==2.14.1"
TORCH_CUDA_INDEX = "https://download.pytorch.org/whl/cu130"      # our tested build: 2.14.1+cu130
SKILLS = ("mumpitz-setup", "mumpitz-studio", "h3r-workflows")
OLD_SKILLS = ("h3r-setup", "h3r-studio")          # the agent was renamed Mumpitz Studio; old copies are ours too
SKILLS_SRC = (os.path.join(os.path.dirname(HERE), "skills") if os.path.isdir(os.path.join(os.path.dirname(HERE), "skills"))
              else os.path.join(HERE, "skills"))   # the repo layout: <pack>/skills (where skill installers look); older packs: next to this file
SKILL_DIR = "mumpitz"                             # <Hermes home>/skills/mumpitz/<skill>; older installs: skills/h3r/
OLD_SERVERS = ("h3r-setup", "h3r-studio")          # config.yaml entries of older installs
BACKUPS = "mumpitz_backups"                        # <Hermes home>/mumpitz_backups (older installs: h3r_backups)
STAMP = dt.datetime.now().strftime("%Y%m%d_%H%M")
ENV_NEED_GB = 6          # one Python environment with its packages, measured (h3r_env 6.1 GB, h3r_voice_env 5.6 GB)


TORCH_CPU_INDEX = "https://download.pytorch.org/whl/cpu"
COMFY_RELEASES = "https://github.com/Comfy-Org/ComfyUI/releases/latest/download/"
COMFY_MIN = "0.45.0"                                              # CHARACTER-CREATOR / H3R-360 need H3-Image (0.45+)


def local_data_dir():
    """Local app-data folder for the environments (a venv inside the synced package folder got copied between computers).
    Windows: %LOCALAPPDATA%/H3R; Linux / DGX Spark / macOS: $XDG_DATA_HOME/h3r, default ~/.local/share/h3r."""
    if os.name == "nt":
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local"), "H3R")
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"), "h3r")


SYNC_MARKERS = ("synologydrive", "onedrive", "dropbox", "google drive", "googledrive", "my drive", "icloud", "nextcloud",
                "pcloud", "box sync", "seadrive", "tresorit", "megasync")


def synced(path):
    """True when the path is inside a cloud-synced folder. A Python environment there gets copied to other machines and comes back
    after a clean-up (an empty h3r_env kept returning through Synology Drive)."""
    low = os.path.abspath(path).replace("\\", "/").lower()
    return any(f"/{m}" in low for m in SYNC_MARKERS)


def native_arch():
    """The machine's own CPU architecture. An x64 Python on a Windows Arm PC runs emulated and reports AMD64; IsWow64Process2
    tells the truth (0xAA64 = ARM64)."""
    import platform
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


def _pack_ffmpeg():
    """An older install's ffmpeg in bin/<platform>/ next to this script (the pack ships none now); used before one on PATH."""
    import platform
    mach = platform.machine().lower()
    d = ("win-" if os.name == "nt" else "linux-") + ("arm64" if mach in ("arm64", "aarch64") else "x64")
    exe = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin", d, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if os.name != "nt" and os.path.isfile(exe) and not os.access(exe, os.X_OK):
        try:                         # a zip unpack leaves that ffmpeg without its exec bit (644)
            os.chmod(exe, os.stat(exe).st_mode | 0o755)
        except OSError:
            pass
    return exe if os.path.isfile(exe) else None


def _any_ffmpeg():
    """An ffmpeg already on this computer (an older install's bin, PATH, winget), or None: the setup agent installs one after the
    user's yes."""
    try:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import h3r_ffmpeg
        return h3r_ffmpeg.find(os.environ.get("H3R_STUDIO_HOME"), pack_dir=HERE)[0]
    except Exception:  # noqa: BLE001
        return _pack_ffmpeg() or shutil.which("ffmpeg")


def machine():
    """OS, CPU, the Python running this script, the NVIDIA GPU (nvidia-smi) and ffmpeg."""
    import platform
    m = {"os": {"nt": "windows"}.get(os.name, sys.platform.split("0")[0].replace("darwin", "macos")),
         "cpu": native_arch(), "python": sys.version.split()[0],
         "python_arch": {"aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine().lower(), platform.machine().lower()),
         "gpu": None, "driver": None, "vram_gb": None, "ffmpeg": _any_ffmpeg()}
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            out = subprocess.run([smi, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=20).stdout.strip().splitlines()
            if out:
                name, drv, mem = (x.strip() for x in (out[0].split(",") + ["", ""])[:3])
                m.update(gpu=name, driver=drv, vram_gb=round(float(mem) / 1024) if mem.replace(".", "").isdigit() else None)
        except Exception:
            pass
    # an NVIDIA GPU next to an Arm CPU shares the system memory (DGX Spark / unified-memory systems); nvidia-smi may
    # still report a memory.total (a carve-out of the shared pool), which is not memory of its own.
    m["unified_memory"] = bool(m["gpu"]) and (m["cpu"] == "arm64" or m["vram_gb"] is None)
    try:                                 # the same answer as the studio and the setup (a second device line, H3R_UNIFIED, RAM size)
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import h3r_files as _hf
        g = _hf.gpu_memory()
        if str(g["unified_how"]).startswith("set with H3R_UNIFIED"):      # the user's own setting wins, also to switch it off
            m["unified_memory"] = bool(g["unified"])
        else:
            m["unified_memory"] = bool(m["gpu"]) and g["unified"] or m["unified_memory"]
        m["unified_how"] = g["unified_how"]
    except Exception:  # noqa: BLE001
        pass
    return m


def packages_for(m):
    """(torch spec, pip index or None, other packages, notes) for this machine. Pins = our tested versions; where a pinned
    package has no build for the machine, the nearest one that has, said in notes."""
    pk = list(PACKAGES)
    notes = []
    win_arm = m["os"] == "windows" and m["cpu"] == "arm64"
    if win_arm:
        # Windows on Arm (checked on PyPI + download.pytorch.org): no CUDA torch exists; the CPU build is enough here
        # (torch runs the same-voice check and the Whisper fallback). opencv-python 5.0.0.93 has no Arm build, 5.1.0.95 has.
        # faster-whisper needs ctranslate2, which has no Windows Arm build: asr_words.py falls back to transformers Whisper.
        pk = [x for x in pk if not x.startswith(("faster-whisper", "opencv-python"))] + ["opencv-python==5.1.0.95"]
        notes.append("Windows on Arm: torch is the CPU build (no CUDA build exists for Windows on Arm; it only runs the "
                     "same-voice check, the CPU is fine).")
        notes.append("Windows on Arm: opencv-python 5.1.0.95 instead of the tested 5.0.0.93 (no Arm build of that one).")
        notes.append("Windows on Arm: faster-whisper is left out (its engine ctranslate2 has no Windows Arm build). The "
                     "spoken-word check runs the same Whisper model through transformers on the CPU instead (slower). It "
                     "never downloads by itself: the setup lists the model (openai/whisper-medium, about 3 GB) with the "
                     "other downloads, after your yes.")
        return TORCH, TORCH_CPU_INDEX, pk, notes
    if m["gpu"] and m["cpu"] in ("amd64", "arm64") and m["os"] in ("windows", "linux"):
        return TORCH, TORCH_CUDA_INDEX, pk, [f"NVIDIA {m['gpu']}: torch CUDA 13.0 build from the official PyTorch index."]
    return TORCH, TORCH_CPU_INDEX, pk, ["No NVIDIA GPU found: torch CPU build (the checks run on the CPU)."]


# Voices (Qwen3-TTS) get their own environment (once none was made and make_voice failed with "No module named qwen_tts"):
# qwen-tts pins transformers 4.57.3, the studio env has 5.22.2. Versions = our tested voice env.
VOICE_TORCH = ["torch==2.11.0", "torchaudio==2.11.0"]
VOICE_PACKAGES = ["qwen-tts==0.1.1", "transformers==4.57.3", "accelerate==1.12.0", "librosa==1.0.1", "soundfile==0.14.0",
                  "onnxruntime==1.32.0", "einops==0.8.2", "numpy==2.5.5", "scipy==1.18.1"]
# Windows on Arm (PyPI + download.pytorch.org checked): torchaudio, sox and soxr have no builds. qwen-tts and librosa go in
# without their dependency lists, the rest by name; qwen_tts_worker.py stands in for the three (the 12 Hz voice models never use
# torchaudio or sox; resampling goes through scipy). torch = the CPU build the studio env uses there (no CUDA build exists).
VOICE_ARM_NODEPS = ["qwen-tts==0.1.1", "librosa==1.0.1"]
VOICE_ARM_PACKAGES = ["transformers==4.57.3", "accelerate==1.12.0", "soundfile==0.14.0", "onnxruntime==1.32.0", "einops==0.8.2",
                      "numpy==2.5.5", "scipy==1.18.1", "numba==0.68.1", "scikit-learn==1.9.1", "joblib==1.6.0", "decorator==5.3.2",
                      "pooch==1.9.0", "lazy-loader==0.6", "msgpack==1.2.4"]


def voice_steps(m, py):
    """(pip commands for the voice environment on this machine, notes)."""
    pip = [py, "-m", "pip", "install"]
    if m["os"] == "windows" and m["cpu"] == "arm64":
        return ([("voice torch", pip + [TORCH, "--index-url", TORCH_CPU_INDEX]),
                 ("voice packages", pip + ["--no-deps", *VOICE_ARM_NODEPS]),
                 ("voice dependencies", pip + [TORCH, *VOICE_ARM_PACKAGES])],
                ["Windows on Arm: the voices run on the CPU (about 20 s per take; no CUDA torch exists for Windows on Arm). "
                 "torchaudio, sox and soxr have no Arm builds: the voice worker stands in for them (not needed by these models)."])
    idx = TORCH_CUDA_INDEX if (m["gpu"] and m["cpu"] in ("amd64", "arm64") and m["os"] in ("windows", "linux")) else TORCH_CPU_INDEX
    return ([("voice torch", pip + [*VOICE_TORCH, "--index-url", idx]),
             ("voice packages", pip + [*VOICE_PACKAGES, *VOICE_TORCH])],
            [] if idx == TORCH_CUDA_INDEX else ["No NVIDIA GPU found: the voices run on the CPU (about 20 s per take)."])


# ------------------------------------------------------------------ half-built environments
ENV_OK_MARK = "h3r_env_ok.json"
_HEALTH = r"""
import csv, importlib.metadata as md, json, os, site, sys
bad, junk = [], []
for dist in md.distributions():
    try:                                   # RECORD itself: dist.files skips missing files on Python 3.12+
        rows = list(csv.reader((dist.read_text("RECORD") or "").splitlines()))
    except Exception:
        rows = []
    for row in rows:
        s = row[0] if row else ""
        if not s or s.endswith(".pyc") or "__pycache__" in s or s.startswith(".."):
            continue
        if not os.path.exists(str(dist.locate_file(s))):
            bad.append(dist.metadata["Name"]); break
for sp in site.getsitepackages():
    try:
        junk += [os.path.join(sp, x) for x in os.listdir(sp) if x.startswith("~")]
    except OSError:
        pass
print(json.dumps({"python": sys.version.split()[0], "broken": sorted(set(bad)), "debris": junk}))
"""


def env_health(py):
    """A Python environment as it is on disk: {runs, broken: [packages with missing files], debris: [pip's ~ leftovers]}.
    An interrupted pip leaves exactly these (e.g. an env build stopped half way)."""
    if not os.path.isfile(py):
        return {"runs": False, "exists": False, "broken": [], "debris": []}
    try:
        r = subprocess.run([py, "-I", "-c", _HEALTH], capture_output=True, text=True, timeout=300)
        d = json.loads((r.stdout.strip().splitlines() or ["{}"])[-1])
        return {"runs": True, "exists": True, "broken": d.get("broken") or [], "debris": d.get("debris") or []}
    except Exception as e:  # noqa: BLE001
        return {"runs": False, "exists": True, "broken": [], "debris": [], "error": f"{type(e).__name__}: {e}"}


def repair_env(env, done):
    """Before installing into an environment that exists: one that does not run is moved aside (env_broken_<time>, never deleted)
    and made again; pip's ~ leftovers are removed; packages with missing files are reinstalled. -> the packages to force."""
    env = os.path.abspath(env)
    py = env_python(env)
    if not os.path.isdir(env):
        return []
    h = env_health(py)
    if not h["runs"]:
        aside = env + "_broken_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        os.rename(env, aside)
        done.append(f"the environment {env} was half made and did not start: moved to {aside}, made again")
        return []
    for j in h["debris"]:
        shutil.rmtree(j, ignore_errors=True) if os.path.isdir(j) else (os.path.exists(j) and os.remove(j))
    if h["debris"]:
        done.append(f"removed {len(h['debris'])} leftover(s) of an interrupted package install in {env}")
    if h["broken"]:
        done.append(f"packages with missing files in {env} are installed again: " + ", ".join(h["broken"]))
    return h["broken"]


def mark_env_ok(env, what, req=None):
    try:
        with open(os.path.join(env, ENV_OK_MARK), "w", encoding="utf-8") as f:
            json.dump({"ok": True, "what": what, "when": dt.datetime.now().isoformat(timespec="seconds"),
                       **({"req": req} if req else {})}, f)
    except OSError:
        pass


def req_stamp(torch_spec, torch_idx, pk):
    """The agent environment's package set (torch, its index, the packages) as one short hash."""
    import hashlib
    return hashlib.sha256(json.dumps([torch_spec, torch_idx, sorted(pk)]).encode()).hexdigest()[:16]


def env_req_same(env, stamp):
    """True when the environment was made with exactly this package set (an older install has no record: False)."""
    try:
        return json.load(open(os.path.join(env, ENV_OK_MARK), encoding="utf-8")).get("req") == stamp
    except (OSError, ValueError):
        return False


def install_voices(env, m, done):
    """Make the voice environment and install its packages (pinned); then check it loads. Never deletes."""
    py = env_python(env)
    _job_step("voice environment")
    if os.path.isfile(py) and voice_check(py)["ok"]:
        done.append(f"voice environment {env} already works")
        mark_env_ok(env, "voices")
        return {"ok": True, "env": env}
    force = repair_env(env, done)                    # a half-built voice env is repaired, never trusted
    if force:
        r = subprocess.run([py, "-m", "pip", "install", "--force-reinstall", "--no-deps", *force], capture_output=True, text=True)
    if not os.path.isfile(py):
        subprocess.run([sys.executable, "-m", "venv", env], check=True)
        done.append(f"made the voice environment {env}")
    for label, cmd in voice_steps(m, py)[0]:
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            tail = r.stdout[-1200:] + r.stderr[-1200:]
            return {"ok": False, "env": env, "pip_output": tail,
                    "error": f"pip install ({label}) failed; show the user the last ERROR line of pip_output. Everything else is set "
                             "up; only spoken lines wait. Running the same command again continues (what is done stays done)."}
    c = voice_check(py)
    if not c["ok"]:
        return {"ok": False, "env": env, "error": "the voice environment does not load: " + c["error"]}
    done.append(f"voice packages installed in {env} (torch {c.get('torch')}, GPU: {c.get('cuda')})")
    mark_env_ok(env, "voices")
    return {"ok": True, "env": env}


def voice_check(py):
    try:
        r = subprocess.run([py, "-X", "utf8", "-I", os.path.join(HERE, "qwen_tts_worker.py"), "--check"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=300)
        last = (r.stdout.strip().splitlines() or ["{}"])[-1]
        d = json.loads(last) if last.startswith("{") else {}
        return {"ok": bool(d.get("ok")), **d, "error": None if d.get("ok") else (r.stderr or r.stdout)[-400:]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def comfyui_for(m):
    """Which ComfyUI build fits this machine (checked against the ComfyUI releases and install docs)."""
    gpu, os_, cpu = m["gpu"], m["os"], m["cpu"]
    c = {"min_version": COMFY_MIN}
    if not gpu:
        c.update(build=None, why="No NVIDIA GPU found. The H3 models need an NVIDIA GPU with CUDA; this machine can run the agent "
                 "but not the renders. Suggest a cloud GPU or another PC for ComfyUI.")
    elif os_ == "windows" and cpu == "arm64":
        c.update(build="Windows portable, NVIDIA ARM64", link=COMFY_RELEASES + "ComfyUI_windows_portable_nvidia_arm64.7z",
                 size="about 1.9 GB packed",
                 why="Windows on Arm with an NVIDIA GPU. This build ships an Arm64 Python 3.14 and NVIDIA's own CUDA PyTorch "
                     "(a nightly from pypi.nvidia.com). The normal NVIDIA portable and ComfyUI Desktop are x64 builds and would "
                     "run without the GPU here. Newer and less tested than the x64 build: if it fails, report the error.",
                 not_these=["ComfyUI_windows_portable_nvidia.7z (x64)", "ComfyUI Desktop (x64)"])
    elif os_ == "windows":
        old = any(t in gpu for t in ("GTX 10", "GTX 9", "GTX 7", "TITAN X", "Quadro P"))
        if old:
            c.update(build=None, why=f"{gpu} is a GTX 10 series or older card: too old and too small for the H3 models.")
        else:
            c.update(build="ComfyUI Desktop or the Windows portable, NVIDIA",
                     link="https://www.comfy.org/download  or  " + COMFY_RELEASES + "ComfyUI_windows_portable_nvidia.7z",
                     size="portable about 2 GB packed",
                     why="Windows x64 with an NVIDIA GPU: Python 3.13 + PyTorch CUDA 13.0. Desktop = a normal installer; portable "
                         "= one folder. Update the NVIDIA driver if it doesn't start.")
    elif os_ == "linux":
        c.update(build="manual install (git) with PyTorch CUDA 13.0",
                 link="https://github.com/Comfy-Org/ComfyUI  (torch: pip install torch --index-url " + TORCH_CUDA_INDEX + ")",
                 why=f"Linux on {cpu} with an NVIDIA GPU: there is no portable build; the PyTorch CUDA 13.0 index has builds for "
                     "x86-64 and Arm64. Python 3.12 to 3.14.")
    else:
        c.update(build=None, why="macOS has no NVIDIA GPU: the H3 models can't run here.")
    return c


COMFY_API = "https://api.github.com/repos/Comfy-Org/ComfyUI/releases/latest"
COMFY_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com", "api.github.com")


def _github_opener():
    """urllib opener that checks EVERY redirect target against COMFY_HOSTS (GitHub sends release downloads on to its CDN)."""
    import urllib.parse
    import urllib.request

    class Guard(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            u = urllib.parse.urlparse(newurl)
            if u.scheme != "https" or u.hostname not in COMFY_HOSTS:
                raise urllib.error.URLError(f"redirect to {u.scheme}://{u.hostname} refused (not a GitHub download host)")
            return super().redirect_request(req, fp, code, msg, headers, newurl)
    import urllib.error  # noqa: F401  (used inside Guard)
    return urllib.request.build_opener(Guard)


def comfy_asset_name(m):
    """The official portable build for this machine, or None (no automatic clean install)."""
    if m["os"] != "windows" or not m["gpu"]:
        return None
    return "ComfyUI_windows_portable_nvidia_arm64.7z" if m["cpu"] == "arm64" else "ComfyUI_windows_portable_nvidia.7z"


def comfy_release_asset(name):
    """name, tag, size, sha256, url of the latest ComfyUI release asset (GitHub API; read only)."""
    import urllib.request
    req = urllib.request.Request(COMFY_API, headers={"User-Agent": "h3r-install", "Accept": "application/vnd.github+json"})
    rel = json.load(_github_opener().open(req, timeout=30))
    for x in rel.get("assets", []):
        if x["name"] == name:
            dig = str(x.get("digest") or "")
            return {"name": name, "tag": rel.get("tag_name"), "bytes": x["size"], "url": x["browser_download_url"],
                    "sha256": dig.split(":", 1)[1] if dig.startswith("sha256:") else None}
    return None


def pe_arch(exe):
    """CPU an .exe is built for (PE header): amd64 / arm64 / x86 / None."""
    try:
        with open(exe, "rb") as f:
            f.seek(0x3C)
            off = int.from_bytes(f.read(4), "little")
            f.seek(off + 4)
            mach = int.from_bytes(f.read(2), "little")
        return {0x8664: "amd64", 0xAA64: "arm64", 0x14C: "x86"}.get(mach)
    except OSError:
        return None


# ---- the pack's own ComfyUI node folders (an update can change one, and nothing else puts it into ComfyUI)
NODE_PREFIX = "ComfyUI-H3R-"
NODE_SKIP = ("__pycache__", ".git")


def node_dirs():
    """Where node folders of the pack's own (ComfyUI-H3R-*) may be, in this order: H3R_NODES_DIR, <pack>/workflows/custom_nodes,
    then custom_nodes/ or comfy_nodes/ next to the agent folder. This pack ships none (the H3R nodes are part of
    ComfyUI-Mickmumpitz-Nodes); the search stays for a folder the user names."""
    up = os.path.dirname(HERE)
    return [d for d in (os.environ.get("H3R_NODES_DIR") or "", os.path.join(up, "workflows", "custom_nodes"),
                        os.path.join(up, "custom_nodes"), os.path.join(up, "comfy_nodes")) if d]


def nodes_source():
    """The first of node_dirs() that holds an H3R node folder, or None."""
    for d in node_dirs():
        if os.path.isdir(d) and any(x.startswith(NODE_PREFIX) for x in os.listdir(d)):
            return d
    return None


def _sha(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _node_files(root):
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in NODE_SKIP]
        for f in fn:
            if not f.endswith((".pyc", ".pyo")) and "_prev_" not in f:     # in-house backups never ship
                yield os.path.relpath(os.path.join(dp, f), root)


def comfy_for_nodes(comfyui_arg, films):
    """The ComfyUI code folder for the node sync: --comfyui, else the folder the setup saved (films/h3r_setup_choices.json).
    Never a guess across drives: None when neither is known."""
    if comfyui_arg:
        c = find_comfy(comfyui_arg)
        return c.get("comfyui_folder") if c.get("found") else None
    try:
        rec = os.path.join(films, "_studio", "h3r_setup_choices.json")
        rec = rec if os.path.isfile(rec) else os.path.join(films, "h3r_setup_choices.json")
        with open(rec, encoding="utf-8") as f:
            d = json.load(f).get("comfyui_folder")
        return d if d and os.path.isfile(os.path.join(d, "main.py")) else None
    except (OSError, ValueError, TypeError):
        return None


def node_plan(comfy_root):
    """Per pack node folder: files that are new or differ by hash (files the user added are never touched or listed)."""
    src = nodes_source()
    if not src:
        return {"ok": False, "error": "no H3R node folders found; searched: " + ", ".join(show_path(d) for d in node_dirs())
                + " (H3R_NODES_DIR sets another folder)"}
    dst_root = os.path.join(comfy_root, "custom_nodes")
    packs = []
    for name in sorted(x for x in os.listdir(src) if x.startswith(NODE_PREFIX) and os.path.isdir(os.path.join(src, x))):
        s, d = os.path.join(src, name), os.path.join(dst_root, name)
        new, changed, same = [], [], 0
        for rel in sorted(_node_files(s)):
            dp = os.path.join(d, rel)
            if not os.path.isfile(dp):
                new.append(rel)
            elif _sha(dp) != _sha(os.path.join(s, rel)):
                changed.append(rel)
            else:
                same += 1
        packs.append({"pack": name, "installed": os.path.isdir(d), "new": new, "changed": changed, "unchanged": same})
    return {"ok": True, "source": src, "custom_nodes": dst_root, "packs": packs,
            "to_copy": sum(len(x["new"]) + len(x["changed"]) for x in packs)}


def sync_nodes(comfy_root, plan, done):
    """Copy the new / changed files. First a backup of every pack folder that changes, OUTSIDE custom_nodes (a backup inside would
    load as a second node pack): <ComfyUI>/h3r_node_backups/<pack>_prev_<stamp>. Nothing is deleted."""
    bak_root = os.path.join(comfy_root, "h3r_node_backups")
    copied = []
    for pk in plan["packs"]:
        files = pk["new"] + pk["changed"]
        if not files:
            continue
        s, d = os.path.join(plan["source"], pk["pack"]), os.path.join(plan["custom_nodes"], pk["pack"])
        if pk["installed"]:
            bak = os.path.join(bak_root, f"{pk['pack']}_prev_{STAMP}")
            shutil.copytree(d, bak, ignore=shutil.ignore_patterns(*NODE_SKIP))
            done.append(f"backup of {d} -> {bak}")
        for rel in files:
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            shutil.copy2(os.path.join(s, rel), os.path.join(d, rel))
            copied.append(f"{pk['pack']}/{rel}")
    if copied:
        done.append(f"node files copied into {plan['custom_nodes']}: " + ", ".join(copied))
    return copied


def _projects():
    """h3r_projects (beside this script; python -I leaves the script's folder off the path)."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import h3r_projects
    return h3r_projects


def show_path(text):
    """(A test showed the Windows user name in the plan): home paths in a text the USER sees as
    %LOCALAPPDATA% / %APPDATA% / ~ (Linux: ~). Commands and the agent's own steps keep the real paths."""
    if not isinstance(text, str):
        return text
    pairs = [(os.environ.get("LOCALAPPDATA"), "%LOCALAPPDATA%"), (os.environ.get("APPDATA"), "%APPDATA%"),
             (os.path.expanduser("~"), "~")]
    for p, label in sorted([x for x in pairs if x[0] and len(x[0]) > 3], key=lambda x: -len(x[0])):
        for v in dict.fromkeys((p, p.replace("\\", "/"), p.replace("/", "\\"))):
            text = re.sub(re.escape(v) + r"(?![A-Za-z0-9_.-])", lambda _m, s=label: s, text, flags=re.I)
    return text


USER_TEXT_KEYS = ("say_to_user", "plan_for_user", "tell_user", "ask_user", "ask", "confirm_line", "what", "fix", "advice", "note",
                  "problems", "warnings", "notes")


def show_paths(x, key=None):
    """show_path on every user-facing text of an answer (by key); other values unchanged."""
    if isinstance(x, dict):
        return {k: show_paths(v, k) for k, v in x.items()}
    if isinstance(x, list):
        return [show_paths(v, key) for v in x]
    return show_path(x) if key in USER_TEXT_KEYS else x


def protected_comfy(root):
    """A ComfyUI folder that serves one of the protected ports gets no node files: the port it runs on, else None.
    Read from the process list only (those ports are never asked)."""
    if not _inhouse():
        return None
    try:
        hit = [x["port"] for x in _running_comfy(os.path.normcase(os.path.abspath(root))) if x.get("port") in NEVER_PROBE]
    except Exception:  # noqa: BLE001
        return None
    return hit[0] if hit else None


def node_step(a, films, done, interactive, fresh=False):
    """Report always; copy only with --update-nodes and (--yes or a typed y in a real terminal). fresh = a ComfyUI this run just
    set up: nothing there to overwrite, so the pack's node folders go in with --yes alone (no manual copy step for the user)."""
    root = comfy_for_nodes(a.comfyui, films) if (a.comfyui or films) else None
    src = nodes_source()
    if not root:
        return {"ok": None, "note": "ComfyUI folder not known (give it with --comfyui). By hand: copy each folder "
                + (f"from {src} " if src else "") + "starting with ComfyUI-H3R- into ComfyUI/custom_nodes, then restart ComfyUI."}
    plan = node_plan(root)
    if not plan["ok"] or not plan["to_copy"]:
        return {**plan, "note": plan.get("error") or "the H3R node folders in ComfyUI are up to date"}
    _pp = protected_comfy(root)
    if _pp:
        return {**plan, "ok": True, "copied": [], "note": f"not copied: the ComfyUI in {root} runs on port {_pp}, which this "
                "install never changes"}
    lines = [f"{x['pack']}: {len(x['new'])} new, {len(x['changed'])} changed ({', '.join((x['new'] + x['changed'])[:6])})"
             for x in plan["packs"] if x["new"] or x["changed"]]
    # (An existing install kept an old ComfyUI-H3R-Looks, so the 2x upscale used much more memory): a run
    # with the user's yes updates the pack's own node folders by default (backup first, nothing deleted); --no-update-nodes keeps them
    go = bool((a.update_nodes or fresh or not getattr(a, "no_update_nodes", False)) and a.yes)
    if a.update_nodes and not a.yes and interactive:
        # the question goes to stderr: stdout stays one JSON document for the agent
        sys.stderr.write("Node files to update in " + plan["custom_nodes"] + ":\n  " + "\n  ".join(lines)
                         + "\nBack up and copy these files? [y/N] ")
        sys.stderr.flush()
        try:
            go = (sys.stdin.readline() or "").strip().lower() in ("y", "yes")
        except (EOFError, OSError):          # no real terminal (Windows NUL counts as one): no answer = no
            go = False
    if not go:
        return {**plan, "ok": True, "copied": [], "changes": lines,
                "note": ("Not copied yet. The run with the user's yes updates them (a backup first, nothing deleted; "
                         "--no-update-nodes keeps them), then restart ComfyUI.")}
    copied = sync_nodes(root, plan, done)
    return {**plan, "ok": True, "copied": copied, "changes": lines, "note": "Node files updated: restart ComfyUI."}


NODE_HOSTS = ("codeload.github.com",)
NODE_ZIP = "https://codeload.github.com/{repo}/zip/{commit}"


def third_party_list():
    try:
        with open(os.path.join(HERE, "setup", "third_party_nodes.json"), encoding="utf-8") as f:
            return json.load(f)["packs"]
    except (OSError, ValueError, KeyError):
        return []


def third_party_plan(comfy_root, m=None):
    """Which pinned third-party packs are missing from custom_nodes (by folder name, case ignored, also a folder that only
    starts with the name, e.g. a Manager '...-main' folder). m = machine(): packs with only_if that does not fit are skipped."""
    custom = os.path.join(comfy_root, "custom_nodes")
    have = [x.lower() for x in os.listdir(custom)] if os.path.isdir(custom) else []
    missing, skipped, present, outdated = [], [], [], []
    for p in third_party_list():
        f = p["folder"].lower()
        if any(h == f or h.startswith(f + "-") or h.startswith(f + "_") for h in have):
            present.append(p["pack"])
            here = next(os.path.join(custom, h0) for h0 in os.listdir(custom)
                        if h0.lower() == f or h0.lower().startswith((f + "-", f + "_")))
            v = pack_version(here)
            if p.get("version") and (not v or _vtuple(v) < _vtuple(p["version"])):    # older than the tested one
                outdated.append({**p, "installed_version": v or "unknown", "path": here})
        elif p.get("only_if") == "nvidia_x64" and m is not None and not (m.get("gpu") and m.get("cpu") != "arm64"):
            skipped.append(p["pack"])
        else:
            missing.append(p)
    return {"custom_nodes": custom, "missing": missing, "present": present, "skipped": skipped, "outdated": outdated}


def _vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:3]) or (0,)


def pack_version(folder):
    """A node pack's own version (pyproject.toml), or None."""
    try:
        with open(os.path.join(folder, "pyproject.toml"), encoding="utf-8", errors="replace") as f:
            m = re.search(r"""^\s*version\s*=\s*["']([^"']+)["']""", f.read(), re.M)
        return m.group(1) if m else None
    except OSError:
        return None


def update_third_party(comfy_root, py, packs, done, fetch=None, run=None):
    """An older pinned pack (third_party_plan outdated): its folder is MOVED to <ComfyUI>/h3r_node_backups/<folder>_prev_
    <stamp> (outside custom_nodes, so it no longer loads; never deleted), then the tested version is installed as for a new pack.
    If the install fails, the old folder is moved back. Only after the user's yes (the setup asks)."""
    bak_root = os.path.join(comfy_root, "h3r_node_backups")
    os.makedirs(bak_root, exist_ok=True)
    res = []
    for p in packs:
        src = p["path"]
        bak = os.path.join(bak_root, f"{os.path.basename(src)}_prev_{STAMP}")
        try:
            os.replace(src, bak)
        except OSError as e:
            res.append({"pack": p["pack"], "ok": False, "error": f"the old folder could not be moved aside ({e}); nothing changed",
                        "fix": "close ComfyUI (it may hold the folder), then try again"})
            continue
        done.append(f"old {p['pack']} ({p.get('installed_version')}) moved to {bak}")
        r = install_third_party(comfy_root, py, [{k: v for k, v in p.items() if k not in ("path", "installed_version")}], done,
                                fetch=fetch, run=run)[0]
        if not r.get("ok") and not os.path.exists(src):
            try:
                os.replace(bak, src)
                r["restored"] = "the old folder is back in custom_nodes"
            except OSError:
                r["restored"] = f"the old folder stays in {bak}"
        r.update(backup=bak, was=p.get("installed_version"))
        res.append(r)
    return res


def _fetch_zip(url, dst, opener=None):
    import urllib.parse
    import urllib.request
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or u.hostname not in NODE_HOSTS:
        raise ValueError(f"download host {u.hostname} is not allowed")
    req = urllib.request.Request(url, headers={"User-Agent": "h3r-install"})
    with (opener or urllib.request.build_opener()).open(req, timeout=120) as r, open(dst, "wb") as f:
        shutil.copyfileobj(r, f, 8 << 20)


def zip_size(url, opener=None, timeout=6):
    """The size in bytes the download server states for url (Content-Length of a HEAD request), or None when it states none
    (codeload often streams without one) or cannot be reached. Nothing is downloaded."""
    import urllib.parse
    import urllib.request
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or u.hostname not in NODE_HOSTS:
        return None
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "h3r-install"})
        with (opener or urllib.request.build_opener()).open(req, timeout=timeout) as r:
            n = r.headers.get("Content-Length")
        return int(n) if n and str(n).isdigit() and int(n) > 0 else None
    except Exception:  # noqa: BLE001
        return None


def requirements_for(pack_entry, req_path):
    """The pack's requirements.txt, or a filtered copy without the packages pip_skip names (next to it, requirements_h3r.txt).
    ComfyUI-Mickmumpitz-Nodes lists ultralytics (AGPL-3.0) for detector nodes no H3R workflow uses; it is imported only when such a
    node runs, so the pack loads without it."""
    skip = {s.lower() for s in pack_entry.get("pip_skip") or []}
    if not skip or not os.path.isfile(req_path):
        return req_path
    import re as _re
    keep = [ln for ln in open(req_path, encoding="utf-8", errors="replace").read().splitlines()
            if _re.split(r"[\s<>=!~;\[]", ln.strip(), maxsplit=1)[0].lower() not in skip]
    out = os.path.join(os.path.dirname(req_path), "requirements_h3r.txt")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(keep) + "\n")
    return out


def write_markers(pack_entry, dst):
    """marker files a pack reads (skip_download_model: the detector never downloads its YOLO models by itself). Written into the pack
    folder and into custom_nodes: the pinned commit looks one folder above the pack (its 'pack_root' is custom_nodes)."""
    for name in pack_entry.get("marker_files") or []:
        for d in (dst, os.path.dirname(dst)):
            try:
                open(os.path.join(d, name), "a", encoding="utf-8").close()
            except OSError:
                pass


def install_third_party(comfy_root, py, packs, done, fetch=None, run=None):
    """Fetch each pack at its pinned commit, unpack it into custom_nodes/<folder> (never over an existing folder), then install
    its requirements.txt into ComfyUI's own Python. Returns per-pack results; one failed pack never stops the others."""
    import tempfile
    import zipfile
    fetch, run = fetch or _fetch_zip, run or subprocess.run
    custom = os.path.join(comfy_root, "custom_nodes")
    os.makedirs(custom, exist_ok=True)
    res = []
    for p in packs:
        dst = os.path.join(custom, p["folder"])
        r = {"pack": p["pack"], "folder": dst, "commit": p["commit"][:12]}
        if os.path.exists(dst):
            # on an update an existing pack never got its markers, so the detector could still fetch its YOLO
            # models; an empty marker file is written for it too, and a skipped package installed from before is named
            write_markers(p, dst)
            r2 = {**r, "ok": True, "note": "already there; left alone" + (" (marker files written)" if p.get("marker_files") else "")}
            left = []
            for pkg in p.get("pip_skip") or []:
                if py:
                    try:
                        q = run([py, "-s", "-m", "pip", "show", "--disable-pip-version-check", pkg], capture_output=True, text=True,
                                timeout=120)
                        if q.returncode == 0 and (q.stdout or "").strip():
                            left.append(pkg)
                    except Exception:  # noqa: BLE001
                        pass
            if left:
                r2["installed_before"] = left
                r2["tell_user"] = (f"{', '.join(left)} is still installed in this ComfyUI from an earlier setup. No H3R workflow needs it "
                                   f"(it is not installed by this pack: its licence is AGPL). To remove it, after your yes: \"{py}\" -s -m pip "
                                   f"uninstall -y {' '.join(left)}")
            res.append(r2)
            continue
        # unpack on the target's own drive (a move across drives fails on Windows), next to custom_nodes, never inside it
        # plain makedirs: mkdtemp's owner-only ACL (Python 3.12+ on Windows) can lock even the owner out on some drives
        import uuid
        tmp = os.path.join(os.path.dirname(os.path.abspath(custom)), f".h3r_tmp_{uuid.uuid4().hex[:10]}")
        os.makedirs(tmp)
        try:
            z = os.path.join(tmp, "pack.zip")
            fetch(NODE_ZIP.format(repo=p["repo"], commit=p["commit"]), z)
            with zipfile.ZipFile(z) as zf:
                names = zf.namelist()
                top = names[0].split("/")[0]
                if not names or any(n.startswith(("/", "\\")) or ".." in n.split("/") or n.split("/")[0] != top for n in names):
                    raise ValueError("unexpected archive layout")
                zf.extractall(tmp)
            os.replace(os.path.join(tmp, top), dst)
            r["ok"] = True
            write_markers(p, dst)
            req = requirements_for(p, os.path.join(dst, "requirements.txt"))
            if p.get("pip_skip"):
                r["not_installed"] = list(p["pip_skip"])
            if os.path.isfile(req) and py:
                cmd = [py, "-s", "-m", "pip", "install", "--disable-pip-version-check", "-r", req] + list(p.get("pip_extra") or [])
                q = run(cmd, capture_output=True, text=True, timeout=3600)
                if q.returncode != 0:
                    r.update(ok=False, error=("its Python packages did not install: " + (q.stderr or q.stdout or "")[-400:]),
                             fix=f"run: \"{py}\" -s -m pip install -r \"{req}\"" + (" " + " ".join(p["pip_extra"]) if p.get("pip_extra") else ""))
                else:
                    r["requirements"] = "installed"
            elif os.path.isfile(req):
                r.update(ok=False, error="ComfyUI's own Python was not found, so its packages were not installed")
            done.append(f"node pack {p['pack']} ({p['commit'][:12]}) into {dst}" + ("" if r["ok"] else " (packages failed)"))
        except Exception as e:  # noqa: BLE001
            r.update(ok=False, error=f"{type(e).__name__}: {e}"[:300],
                     fix=f"by hand: download https://github.com/{p['repo']} and put the folder into {custom} as {p['folder']}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        res.append(r)
    return res


def _present_upkeep(root, a):
    """Packs already in custom_nodes that need marker files or have skipped packages (older installs: the markers were only
    written for new installs). Works on the folder that is there (also a Manager '-main' folder); never fetches anything."""
    custom = os.path.join(root, "custom_nodes")
    have = os.listdir(custom) if os.path.isdir(custom) else []
    todo = []
    for p in third_party_list():
        if not (p.get("marker_files") or p.get("pip_skip")):
            continue
        f = p["folder"].lower()
        hit = next((h for h in have if h.lower() == f or h.lower().startswith(f + "-") or h.lower().startswith(f + "_")), None)
        if hit and os.path.isdir(os.path.join(custom, hit)):
            todo.append({**p, "folder": hit})
    if not todo:
        return []
    return install_third_party(root, find_comfy(root).get("python"), todo, [], fetch=lambda *_: (_ for _ in ()).throw(
        RuntimeError("upkeep never fetches")))


def node_packs_step(a, films, m, done, fresh=False):
    """Third-party packs: report always; install with --install-node-packs --yes, or with --yes alone for a ComfyUI this run set up."""
    root = comfy_for_nodes(a.comfyui, films) if (a.comfyui or films) else None
    if not root:
        return {"ok": None, "note": "ComfyUI folder not known (give it with --comfyui)"}
    plan = third_party_plan(root, m)
    upkeep = _present_upkeep(root, a) if a.yes else []
    if not plan["missing"]:
        return {"ok": True, "present": plan["present"], "skipped": plan["skipped"], "note": "all node packs the workflows use are there",
                **({"upkeep": upkeep} if upkeep else {}),
                **({"tell_user": " ".join(r["tell_user"] for r in upkeep if r.get("tell_user"))}
                   if any(r.get("tell_user") for r in upkeep) else {})}
    names = [p["pack"] for p in plan["missing"]]
    if not ((getattr(a, "install_node_packs", False) or fresh) and a.yes):
        return {"ok": True, "missing": names, "installed": [],
                "ask_user": (f"ComfyUI lacks {len(names)} node pack(s) the H3R workflows use: {', '.join(names)}. Shall I install them "
                             "(the versions we tested, from GitHub, plus their Python packages into ComfyUI's own Python)?"),
                "then": "after a yes: run the same command again with --install-node-packs --yes, then restart ComfyUI"}
    info = find_comfy(root)
    res = install_third_party(root, info.get("python"), plan["missing"], done)
    bad = [r for r in res if not r.get("ok")]
    return {"ok": not bad, "installed": [r["pack"] for r in res if r.get("ok")], "results": res, "skipped": plan["skipped"],
            "note": "Restart ComfyUI so it loads them." + (f" {len(bad)} failed: see results (each says what to do)." if bad else "")}


# ---- the user's yes, recorded (fresh-user test): with nobody answering, Hermes's question tool answers itself ("decide
# yourself"); the setup agent then made a films folder, searched the disk, picked another user's running ComfyUI and ran this script
# with --allow-downloads --yes, and the script accepted it. Now a run without --yes prints the plan and remembers its options; --yes
# installs only when the options are the same and the user's own newest chat message, written after that plan, is a yes. Nothing to
# type but "yes": 2 hours, other options = a new plan. (Earlier versions asked the user to type a code back.)
CONFIRM_HOURS = 2
CONFIRM_KEYS = ("comfyui", "new_comfyui", "films", "new_films", "env", "allow_downloads", "install_node_packs", "comfy_port", "keep_llm",
                "no_voices", "move_skill", "update_nodes", "no_update_nodes", "hermes_home", "replace_entry", "compress_at")


PLAN_RULE = ("show plan_for_user to the user word for word, with nothing added or removed. It is the installer's own text. If a "
             "WILL line does not match what the user said, do not ask for the yes: change the options and run the installer again "
             "for a new plan.")


def will_lines(a, est, plan, cfg, home, update, voice_env, pk_download=False, comfy_line=None):
    """Every decision this run will carry out, in plain words, made from the options themselves (never from the agent's words):
    WILL REPLACE / WILL KEEP / WILL DOWNLOAD / WILL CHANGE."""
    out = []
    rep = list(dict.fromkeys(getattr(a, "replace_entry", None) or []))
    foreign = {x["entry"]: x for x in est.get("foreign", [])}
    ours = set(est.get("ok", [])) | {x["entry"] for x in est.get("repoint", [])}
    for n in rep:
        if n in foreign:
            out.append(f"WILL REPLACE: the Hermes entry {n} that this installer did not write (it starts: {foreign[n]['starts']}) "
                       "with the studio's own entry; config.yaml is backed up first.")
        elif n in ours:
            out.append(f"WILL KEEP: the Hermes entry {n}: it is already this installer's own, so replacing it changes nothing "
                       "(already ours, kept).")
    for n, x in foreign.items():
        if n not in rep:
            out.append(f"WILL KEEP: the Hermes entry {n} that this installer did not write, unchanged.")
    keep_ok = [n for n in est.get("ok", []) if n not in rep]
    if keep_ok:
        out.append("WILL KEEP: the Hermes entr" + ("ies " if len(keep_ok) > 1 else "y ") + " and ".join(keep_ok) + " (already this "
                   "installer's own; only the settings named below change).")
    for x in est.get("repoint", []):
        out.append(f"WILL CHANGE: the Hermes entry {x['entry']} starts the pack in {fwd(HERE)} instead of {x['from']} (its settings "
                   "stay; config.yaml is backed up first).")
    if not foreign and not est.get("ok") and not est.get("repoint"):
        out.append(f"WILL CHANGE: Hermes gets the entries mumpitz-setup and mumpitz-studio in {cfg} (config.yaml is backed up first).")
    if pk_download:
        out.append(f"WILL DOWNLOAD: Python packages for the agent's environment into {plan.get('python_env')} (torch and the "
                   "studio's packages, up to about 6 GB, from the Python package servers).")
    if voice_env and not (update and os.path.isfile(env_python(voice_env))):
        out.append(f"WILL DOWNLOAD: Python packages for the voices' environment into {voice_env} (about 6 GB).")
    if comfy_line:                                   # the exact file, version and size (said once, here)
        out.append("WILL DOWNLOAD: " + comfy_line.replace("A clean ComfyUI will be set up in ", "a clean ComfyUI into ", 1))
    elif getattr(a, "new_comfyui", None) and plan.get("comfyui", {}).get("build"):
        out.append(f"WILL DOWNLOAD: a clean ComfyUI ({plan['comfyui']['build']}) into {a.new_comfyui}.")
    if getattr(a, "install_node_packs", False) and plan.get("node_packs_missing"):
        out.append("WILL DOWNLOAD: the node packs " + ", ".join(x["pack"] for x in plan["node_packs_missing"]) + " from GitHub.")
    out.append("WILL DOWNLOAD: no model files in this install. " + ("The setup agent asks before each model file later."
               if getattr(a, "allow_downloads", False) else "Model downloads stay off."))
    if getattr(a, "compress_at", None):
        out.append(f"WILL CHANGE: Hermes shortens long chats from {a.compress_at} tokens on (config.yaml, backed up first).")
    for s in getattr(a, "move_skill", None) or []:
        out.append(f"WILL CHANGE: the skill {s} moves to a backup folder (nothing is deleted).")
    out.append(f"WILL CHANGE: the H3R skills in {fwd(os.path.join(home, 'skills'))} are installed or updated (older copies go to a "
               "backup).")
    return out


def _confirm_core(a, home):
    core = {}
    for k in CONFIRM_KEYS:
        v = getattr(a, k, None)
        if k in ("comfyui", "new_comfyui", "films", "env") and v:
            v = os.path.normcase(os.path.abspath(v))
        core[k] = v
    core["hermes_home"] = os.path.normcase(os.path.abspath(home))
    return core


def _confirm_file(home):
    return os.path.join(home, ".h3r_install_confirm.json")


def plan_sha(plan_text):
    """The fingerprint of the exact plan text the user is shown."""
    import hashlib
    return hashlib.sha256(str(plan_text).replace("\r\n", "\n").encode("utf-8")).hexdigest()


def make_confirm(home, core, plan_text=None):
    """Remember this plan (its options and the exact text the user is shown) in the Hermes home; an earlier one is replaced.
    True, or None when it can't be written."""
    try:
        with open(_confirm_file(home), "w", encoding="utf-8") as f:
            json.dump({"core": core, "plan_sha": plan_sha(plan_text) if plan_text is not None else None,
                       "made": dt.datetime.now().isoformat(timespec="seconds"), "made_ts": time.time()}, f)
    except OSError:
        return None
    return True


def check_confirm(home, core, given=None):
    """None when the last plan had exactly these options, is young enough, and the user's own newest message since then is a
    yes (or a person typed yes at a console prompt); else why not. given: the old --confirm code, no longer used."""
    try:
        rec = json.load(open(_confirm_file(home), encoding="utf-8"))
    except (OSError, ValueError):
        return ("no plan is stored for this Hermes home: either none was made here, or it was installed already. Make the plan "
                "again (run without --yes), show it to the user and wait for their yes")
    if rec.get("core") != core:
        return "the options differ from the plan the user saw (run without --yes again and show the new plan)"
    try:
        age = (dt.datetime.now() - dt.datetime.fromisoformat(rec["made"])).total_seconds() / 3600
    except (KeyError, ValueError):
        age = 99
    if age > CONFIRM_HOURS:
        return f"the plan is older than {CONFIRM_HOURS} hours (run without --yes again and show the new plan)"
    # (A test chat: the agent confirmed a plan the user never saw): the yes must be the user's OWN message written after the
    # plan, or typed by a person at a console prompt
    said = user_said_yes(home, rec.get("made_ts") or 0)
    if said is True:
        return None
    if said is None and _interactive():
        try:
            typed = input("Install this plan? Type yes to install: ")
        except EOFError:
            typed = ""
        return None if is_yes(typed) else "not confirmed at the prompt"
    if said is None:
        return ("the user's yes could not be read from their own messages (no chat history readable here). Run the same command "
                "yourself in a terminal; it asks you to type yes")
    return ("the user's newest message since the plan is not a yes. Show the user the plan and wait until THEY answer yes in the "
            "chat; a question, a change or no reply is not a yes")


_YES_RE = re.compile(r"\b(yes|yep|yeah|yup|ok|okay|go|go ahead|do it|install|proceed|confirm|confirmed|continue|sure|correct|"
                     r"looks good|all good|sounds good|fine|ja|jo|jawohl|passt|los)\b", re.I)
_NO_RE = re.compile(r"\b(no|nope|not|don't|dont|do not|stop|wait|cancel|change|instead|but|nein|nicht|aber|warte)\b|\?", re.I)


def is_yes(text):
    """A plain yes: a yes word and nothing that takes it back or asks something (no, not, but, change, wait, a question mark)."""
    s = " ".join(str(text or "").split())
    return bool(s) and len(s) <= 200 and bool(_YES_RE.search(s)) and not _NO_RE.search(s)


def user_said_yes(home, since):
    """True when the user's newest own message in this Hermes home's chat store (state.db, read-only) written after `since` is
    a plain yes; False when the store is readable and it is not (or there is none yet); None when there is no readable store.
    Only that answer is used: no message text is printed or kept."""
    p = os.path.join(home, "state.db")
    if not os.path.isfile(p):
        return None
    try:
        import sqlite3
        con = sqlite3.connect(f"file:{os.path.abspath(p)}?mode=ro", uri=True, timeout=5)
        try:
            rows = con.execute("SELECT content FROM messages WHERE role = 'user' AND timestamp >= ? ORDER BY id DESC LIMIT 1",
                               (float(since) - 5,)).fetchall()
            # the chat program's question card: the user's own answer is stored in its tool result ("answered"; a timed-out
            # question is "unanswered" and never counts)
            try:            # a store without tool names still has the user's own messages
                cards = con.execute("SELECT content FROM messages WHERE role = 'tool' AND tool_name = 'clarify' AND timestamp >= ? "
                                    "ORDER BY id DESC LIMIT 1", (float(since) - 5,)).fetchall()
            except Exception:  # noqa: BLE001
                cards = []
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return None
    if rows:
        return is_yes(rows[0][0])
    for c in cards:
        try:
            ans = [x.get("user_response") for x in json.loads(c[0] or "{}").get("responses") or [] if x.get("status") == "answered"]
        except (ValueError, AttributeError):
            ans = []
        if ans:
            return is_yes(ans[-1] if isinstance(ans[-1], str) else json.dumps(ans[-1]))
    return False


# ------------------------------------------------------------------ the install as a background job
JOB_FILE = "h3r_install_job.json"
_JOB = {"path": None}


def _interactive():
    """A person at a real console (Windows: the NUL device also says isatty, so a chat's or a background job's stdin is not one)."""
    try:
        if not (sys.stdin is not None and sys.stdin.isatty()):
            return False
        if sys.platform == "win32":
            import ctypes
            import msvcrt
            mode = ctypes.c_uint()
            return bool(ctypes.windll.kernel32.GetConsoleMode(msvcrt.get_osfhandle(sys.stdin.fileno()), ctypes.byref(mode)))
        return True
    except Exception:  # noqa: BLE001
        return False


def _job_path(home):
    return os.path.join(home, JOB_FILE)


def _job_read(home):
    try:
        return json.load(open(_job_path(home), encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _job_write(home, rec):
    p = _job_path(home)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=1)
    os.replace(tmp, p)


def _job_step(label):
    """The step the background install is on (read by --status)."""
    p = _JOB["path"]
    if not p:
        return
    try:
        rec = json.load(open(p, encoding="utf-8"))
        rec["step"], rec["step_since"] = label, dt.datetime.now().isoformat(timespec="seconds")
        rec["pid"] = os.getpid()                         # the child itself: alive exactly while it works
        rec.setdefault("steps", []).append(label)
        _job_write(os.path.dirname(p), rec)
    except (OSError, ValueError):
        pass


def _pid_alive(pid):
    if not pid:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return ctypes.GetLastError() == 5                 # access denied: it exists
            code = ctypes.c_ulong()
            ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
            k32.CloseHandle(h)
            return bool(ok) and code.value == 259                 # STILL_ACTIVE
        except Exception:  # noqa: BLE001
            return True                                  # unknown: never start a second install over a running one
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def job_state(home):
    """The background install of this Hermes home: None, or its record with state running / interrupted / done / failed."""
    rec = _job_read(home)
    if rec and rec.get("state") == "running" and not _pid_alive(rec.get("pid")):
        time.sleep(1.5)                                  # it may just be writing its result: read again
        rec = _job_read(home) or rec
        if rec.get("state") == "running" and not _pid_alive(rec.get("pid")):
            rec["state"] = "interrupted"
    return rec


def start_job(home, core):
    """Run this same command again as a detached process (it outlives the chat's tool call) and answer at once."""
    log = os.path.join(home, "h3r_install_job.log")
    cmd = [sys.executable, os.path.abspath(__file__), *sys.argv[1:], "--job-child"]
    kw = {}
    if sys.platform == "win32":
        flags = 0x00000008 | 0x00000200                  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        kw["creationflags"] = flags | 0x01000000         # + CREATE_BREAKAWAY_FROM_JOB (the chat's tool may kill its job)
    else:
        kw["start_new_session"] = True
    rec = {"state": "running", "core": core, "started": dt.datetime.now().isoformat(timespec="seconds"), "step": "starting",
           "log": log, "pid": None}
    _job_write(home, rec)
    lf = open(log, "a", encoding="utf-8")
    try:
        p = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, close_fds=True, **kw)
    except OSError:
        kw.pop("creationflags", None)
        if sys.platform == "win32":
            kw["creationflags"] = 0x00000008 | 0x00000200   # breakaway not allowed here
        p = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, close_fds=True, **kw)
    rec["pid"] = p.pid
    cur = _job_read(home) or {}
    if not cur.get("pid"):                               # the child may have written its own record already: never overwrite it
        cur.update(pid=p.pid)
        _job_write(home, {**rec, **cur})
    return rec


def _status_cmd():
    args, skip = [], False
    for x in sys.argv[1:]:
        if skip:
            skip = False
            continue
        if x in ("--yes", "--job-child", "--foreground"):
            continue
        if x == "--confirm":
            skip = True
            continue
        if x.startswith("--confirm="):
            continue
        args.append(f'"{x}"' if " " in x else x)
    return f'"{sys.executable}" "{os.path.abspath(__file__)}" --status ' + " ".join(args)


# (A test chat: after the user confirmed, the model called no tool and wrote a made-up tool result as its message;
# the install ran only when the user asked whether it had run)
YES_NEXT = ("When the user answers yes: your very next step is this same command with --yes added, no other tool and no message "
            "first. Never write a tool result or its output yourself: only the real command installs, and you say what it answered. "
            "The installer reads the yes from the user's own message; a question, a change or no reply is not a yes.")


def status_answer(home):
    """--status: what the background install is doing, for the chat to say and act on."""
    rec = job_state(home)
    if not rec:
        return {"state": "none", "ok": True, "DO_THIS_NOW": "No install has run from this Hermes home. Follow the setup guide."}
    st = rec.get("state")
    out = {"state": st, "started": rec.get("started"), "step": rec.get("step"), "steps_done": rec.get("steps", [])}
    if st == "running":
        out["DO_THIS_NOW"] = (f"The install is still running (now: {rec.get('step')}). Tell the user in one line, wait about two "
                              "minutes, then run this --status command again. Never start the install a second time meanwhile.")
    elif st == "interrupted":
        out["DO_THIS_NOW"] = ("The install was interrupted (the computer restarted or the process was stopped). Tell the user and ask "
                              "them to reply 'continue'. On their reply run the same --yes command again: "
                              "it continues where it stopped (what is done stays done; half-made parts are repaired).")
    else:
        out["result"] = rec.get("result")
        out["DO_THIS_NOW"] = ("The install has finished. Act on result exactly as on the installer's own answer: result.next says "
                              "what to tell the user and what comes next.")
    out["ok"] = st != "failed"
    return out


def _running_comfy(folder):
    """ComfyUI servers running right now from this folder: [{pid, port, user, mine}] (main.py of the folder in the command line).
    Empty when nothing runs or the processes can't be read."""
    folder = os.path.normcase(os.path.abspath(folder))
    out, me = [], None
    try:
        import getpass
        me = getpass.getuser()
    except Exception:  # noqa: BLE001
        pass
    rows = []
    try:
        if os.name == "nt":
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "Get-CimInstance Win32_Process -Filter \"Name like 'python%' and CommandLine like '%main.py%'\" | ForEach-Object { $o = $_ | "
                                "Invoke-CimMethod -MethodName GetOwner -ErrorAction SilentlyContinue; "
                                "'{0}`t{1}`t{2}`t{3}' -f $_.ProcessId, $o.User, $_.ExecutablePath, $_.CommandLine }"],
                               capture_output=True, text=True, timeout=30)
            for ln in r.stdout.splitlines():
                parts = ln.split("\t", 3)
                if len(parts) == 4:     # the python's own path anchors a relative main.py (Windows gives no working folder)
                    rows.append((parts[0], parts[1] or None, parts[3] + " \x00exe=" + parts[2]))
        else:
            import pwd
            for pid in os.listdir("/proc"):
                if not pid.isdigit():
                    continue
                try:
                    cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")
                    if "main.py" not in cmd:
                        continue
                    try:
                        cwd = os.readlink(f"/proc/{pid}/cwd")
                    except OSError:
                        cwd = ""
                    uid = os.stat(f"/proc/{pid}").st_uid
                    rows.append((pid, pwd.getpwuid(uid).pw_name, cmd + " \x00cwd=" + cwd))
                except (OSError, KeyError):
                    continue
    except Exception:  # noqa: BLE001
        return []
    for pid, user, cmd in rows:
        if "main.py" not in cmd:
            continue
        m = re.search(r"(\S*main\.py)", cmd)
        cwd = cmd.split("\x00cwd=", 1)[1] if "\x00cwd=" in cmd else ""
        exe = cmd.split("\x00exe=", 1)[1].strip() if "\x00exe=" in cmd else ""
        mp = m.group(1).strip("\"'") if m else ""
        if mp and not os.path.isabs(mp) and not cwd and exe:
            mp = _main_from_exe(mp, exe) or mp
        if mp and not os.path.isabs(mp) and not cwd:      # unverifiable; never resolved against the installer's folder
            continue
        full = os.path.normcase(os.path.abspath(os.path.join(cwd, mp) if cwd and not os.path.isabs(mp) else mp)) if mp else ""
        if not full or not (full == os.path.join(folder, "main.py") or full.startswith(folder + os.sep)):
            continue
        pm = re.search(r"--port[ =](\d+)", cmd)
        out.append({"pid": int(pid), "port": int(pm.group(1)) if pm else 8188, "user": user,
                    "mine": (user is None or me is None or user.split("\\")[-1].lower() == me.lower())})
    # a server started by a launcher has no main.py in its own command line (a test: :8196 runs launch_mick.py): ask every listening
    # port; a ComfyUI names its main.py and --base-directory in /system_stats
    # (Another tool's ComfyUI runs "main.py" from its own folder; the relative path was resolved against the
    # INSTALLER's working folder, which was ours, so its server was offered as ours). A port counts as this folder's only when its
    # folder is verified: an absolute main.py / --base-directory in its own /system_stats, or a relative one resolved from the
    # listening process itself (Linux: /proc/<pid>/cwd; Windows: its python). Others are remembered in OTHER_COMFY, never offered.
    seen = {x["port"] for x in out}
    del OTHER_COMFY[:]
    for port in _listening_ports():
        if port in seen or port < 1024:
            continue
        dirs = _served_by(port)
        if not dirs:
            OTHER_COMFY.append({"port": port, "pid": _port_pid(port), "folder": None})
            continue
        if any(d == folder or d.startswith(folder + os.sep) for d in dirs):
            user = _port_owner(port)
            out.append({"pid": _port_pid(port), "port": port, "user": user,
                        "mine": (user is None or me is None or user.split("\\")[-1].lower() == me.lower())})
        else:
            OTHER_COMFY.append({"port": port, "pid": _port_pid(port), "folder": dirs[0]})
    return out


OTHER_COMFY = []      # ComfyUIs found running from another folder (folder) or from one that could not be read (None)


def _port_pid(port):
    """The process id listening on this port, or None when it can't be read."""
    try:
        if os.name == "nt":
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                f"(Get-NetTCPConnection -LocalPort {int(port)} -State Listen | Select-Object -First 1).OwningProcess"],
                               capture_output=True, text=True, timeout=30)
            s = r.stdout.strip()
            return int(s) if s.isdigit() else None
        hexport = f"{int(port):04X}"
        inodes = set()
        for f in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                for ln in open(f).read().splitlines()[1:]:
                    c = ln.split()
                    if len(c) > 9 and c[3] == "0A" and c[1].rsplit(":", 1)[1] == hexport:
                        inodes.add(c[9])
            except OSError:
                continue
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                for fd in os.listdir(f"/proc/{pid}/fd"):
                    link = os.readlink(f"/proc/{pid}/fd/{fd}")
                    if link.startswith("socket:[") and link[8:-1] in inodes:
                        return int(pid)
            except OSError:
                continue
    except Exception:  # noqa: BLE001
        pass
    return None


def _port_cwd(port):
    """The working folder of the process listening on this port (Linux /proc/<pid>/cwd), or None."""
    if os.name == "nt":
        return None
    pid = _port_pid(port)
    if not pid:
        return None
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return None


def _llama_pausable():
    """Can the studio pause the chat model's llama-server? 'keyed' (it asks for a key: 401/403 without one), 'fixed' (one
    model, no router), 'router', or None (no llama-server answers). Asks /models without any key; never reads one."""
    import urllib.error
    import urllib.request
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        import h3r_llm
        lp = h3r_llm.llamacpp_port()
    except Exception:  # noqa: BLE001
        return None
    if not lp:
        return None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(lp)}/models", timeout=3) as r:
            j = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return "keyed" if e.code in (401, 403) else None
    except Exception:  # noqa: BLE001
        return None
    items = [x for x in (j.get("data") or j.get("models") or []) if isinstance(x, dict)]
    return ("router" if any(x.get("status") for x in items) else "fixed") if items else None


def llm_render_line(keep_llm, server=...):
    """(The plan once said 'stays loaded during renders (decided automatically)' next to never -> auto): the
    sentence about the agent's LLM during renders, matching H3R_UNLOAD_LLM and, for auto, whether its server can be paused."""
    if keep_llm == "never":
        return "the agent's LLM stays loaded during renders (your choice: never pause it)."
    if keep_llm == "always":
        return "the agent's LLM is paused before every render (your choice: always)."
    s = _llama_pausable() if server is ... else server
    line = ("the agent's LLM is paused for a render only when the render needs its memory and its server allows it "
            "(decided automatically).")
    if s == "keyed":
        line += (" Its server (llama-server) asks for a key, so the studio cannot pause it: when a render would not fit, the "
                 "studio says so before it starts and asks.")
    elif s == "fixed":
        line += (" Its server (llama-server) runs one fixed model, so the studio cannot pause it: when a render would not fit, "
                 "the studio says so before it starts and asks.")
    return line


def _inhouse():
    """In-house mode as in mumpitz_studio_mcp (H3R_PUBLIC=0 or the H3R_INHOUSE.txt marker): the ports this install never changes are
    never asked."""
    env = os.environ.get("H3R_PUBLIC", "").strip()
    if env:
        return env == "0"
    up = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    root = up if os.path.isdir(os.path.join(up, "workflows")) else os.path.dirname(up)      # the pack folder, or the project folder
    return os.path.isfile(os.environ.get("H3R_INHOUSE_MARKER") or os.path.join(root, "H3R_INHOUSE.txt"))


NEVER_PROBE = (8188, 8193, 8199)
COMFY_CMD_RE = re.compile(r"main\.py|comfy", re.I)


def _listening_ports():
    """TCP ports listened on by processes whose command line looks like ComfyUI (main.py or 'comfy' in it): only those are
    asked for /system_stats (never knock on every local port of a user's machine)."""
    out = set()
    try:
        if os.name == "nt":
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "$l = Get-NetTCPConnection -State Listen | Where-Object { $_.LocalAddress -in '127.0.0.1','0.0.0.0','::','::1' }; "
                                "$ids = $l.OwningProcess | Sort-Object -Unique; "
                                "$p = Get-CimInstance Win32_Process | Where-Object { $ids -contains $_.ProcessId -and "
                                "$_.CommandLine -match 'main\\.py|comfy' }; "
                                "$l | Where-Object { ($p.ProcessId) -contains $_.OwningProcess } | ForEach-Object { $_.LocalPort }"],
                               capture_output=True, text=True, timeout=30)
            out = {int(x) for x in r.stdout.split() if x.strip().isdigit()}
        else:
            listen = {}
            for f in ("/proc/net/tcp", "/proc/net/tcp6"):
                try:
                    rows = open(f).read().splitlines()[1:]
                except OSError:
                    continue
                for ln in rows:
                    c = ln.split()
                    if len(c) > 9 and c[3] == "0A":
                        listen[c[9]] = int(c[1].rsplit(":", 1)[1], 16)        # socket inode -> port
            for pid in os.listdir("/proc"):
                if not pid.isdigit():
                    continue
                try:
                    cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")
                    if not COMFY_CMD_RE.search(cmd):
                        continue
                    for fd in os.listdir(f"/proc/{pid}/fd"):
                        link = os.readlink(f"/proc/{pid}/fd/{fd}")
                        if link.startswith("socket:[") and link[8:-1] in listen:
                            out.add(listen[link[8:-1]])
                except OSError:
                    continue
    except Exception:  # noqa: BLE001
        return []
    if _inhouse():
        out -= set(NEVER_PROBE)
    return sorted(out)


def _port_owner(port):
    """The user owning the process that listens on this port (None when it can't be read)."""
    try:
        if os.name == "nt":
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                f"$c = Get-NetTCPConnection -LocalPort {int(port)} -State Listen | Select-Object -First 1; "
                                "$p = Get-CimInstance Win32_Process -Filter \"ProcessId=$($c.OwningProcess)\"; "
                                "($p | Invoke-CimMethod -MethodName GetOwner).User"], capture_output=True, text=True, timeout=30)
            return r.stdout.strip() or None
        import pwd
        hexport = f"{int(port):04X}"
        for f in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                for ln in open(f).read().splitlines()[1:]:
                    c = ln.split()
                    if len(c) > 7 and c[3] == "0A" and c[1].rsplit(":", 1)[1] == hexport:
                        return pwd.getpwuid(int(c[7])).pw_name
            except (OSError, KeyError, ValueError):
                continue
    except Exception:  # noqa: BLE001
        pass
    return None


def _main_from_exe(rel, exe):
    """(':8188 up, pid 26764' read as 'ComfyUI is not running'): a relative main.py ('ComfyUI\\main.py',
    'main.py') resolved from the python that runs it: the portable's python_embeded sits next to ComfyUI, a venv's python two
    folders below the code. None when no candidate holds that file."""
    d = os.path.dirname(os.path.abspath(exe))
    for root in (os.path.dirname(d), d, os.path.dirname(os.path.dirname(d)), os.path.join(os.path.dirname(d), "ComfyUI")):
        f = os.path.join(root, rel)
        if os.path.isfile(f):
            return os.path.abspath(f)
    return None


def _port_exe(port):
    """The executable of the process listening on this port (Windows), or None."""
    if os.name != "nt":
        return None
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"$c = Get-NetTCPConnection -LocalPort {int(port)} -State Listen | Select-Object -First 1; "
                            "(Get-CimInstance Win32_Process -Filter \"ProcessId=$($c.OwningProcess)\").ExecutablePath"],
                           capture_output=True, text=True, timeout=30)
        return r.stdout.strip() or None
    except Exception:  # noqa: BLE001
        return None


SERVED_TIMEOUT_S = 4     # 0.8 s missed a busy ComfyUI


def _served_by(port):
    """The folders a ComfyUI on this port runs from (main.py's folder and --base-directory), from its own /system_stats."""
    import urllib.request
    argv = None
    for host in ("127.0.0.1", "localhost"):          # a server listening on ::1 only answers on localhost
        try:
            with urllib.request.urlopen(f"http://{host}:{port}/system_stats", timeout=SERVED_TIMEOUT_S) as r:
                argv = (json.loads(r.read().decode("utf-8", "replace")).get("system") or {}).get("argv") or []
            break
        except Exception:  # noqa: BLE001
            continue
    if argv is None:
        return []
    dirs = []
    exe = None
    for i, x in enumerate(argv):
        if str(x).endswith("main.py"):
            x = str(x)
            if not os.path.isabs(x):                  # relative to the server's own folder, not to the installer's
                exe = exe or _port_exe(port)
                rx = _main_from_exe(x, exe) if exe else None
                if not rx:                            # Linux: the listening process's own working folder
                    cwd = _port_cwd(port)
                    rx = os.path.join(cwd, x) if cwd else None
                if not rx:                            # not verifiable: never guessed from the installer's folder
                    continue
                x = rx
            dirs.append(os.path.dirname(os.path.abspath(x)))
        bd = argv[i + 1] if x == "--base-directory" and i + 1 < len(argv) else (
            str(x).split("=", 1)[1] if str(x).startswith("--base-directory=") else None)
        if bd and os.path.isabs(bd):                 # a relative one is not verifiable either
            dirs.append(os.path.abspath(bd))
    return [os.path.normcase(d) for d in dirs]


def find_comfy(folder):
    """An existing ComfyUI in folder (portable, Desktop or git): its code folder, version, Python and that Python's CPU."""
    folder = os.path.abspath(folder)
    for root in (folder, os.path.join(folder, "ComfyUI"), os.path.join(folder, "ComfyUI_windows_portable", "ComfyUI")):
        if os.path.isfile(os.path.join(root, "main.py")):
            ver = None
            try:
                txt = open(os.path.join(root, "comfyui_version.py"), encoding="utf-8").read()
                import re
                mm = re.search(r"__version__\s*=\s*['\"]([^'\"]+)", txt)
                ver = mm.group(1) if mm else None
            except OSError:
                pass
            base = os.path.dirname(root)
            pys = [os.path.join(base, "python_embeded", "python.exe"), os.path.join(root, ".venv", "Scripts", "python.exe"),
                   os.path.join(root, "venv", "Scripts", "python.exe"), os.path.join(root, "venv", "bin", "python")]
            py = next((x for x in pys if os.path.isfile(x)), None)
            starts = sorted(x for x in os.listdir(base) if x.lower().startswith("run_") and x.lower().endswith(".bat")) \
                if os.path.isdir(base) else []
            return {"found": True, "comfyui_folder": root, "version": ver, "python": py,
                    "python_cpu": pe_arch(py) if py and py.endswith(".exe") else None,
                    "start_with": [os.path.join(base, x) for x in starts]}
    return {"found": False}


def _vt(v):
    return tuple(int(x) for x in str(v).split(".")[:3] if x.isdigit())


def _models_dirs(root):
    """ComfyUI's models folder plus the base_path folders of its extra_model_paths.yaml (models the user keeps elsewhere)."""
    dirs = [os.path.join(root, "models")]
    yml = os.path.join(root, "extra_model_paths.yaml")
    if os.path.isfile(yml):
        for mm in re.finditer(r"^\s*base_path:\s*['\"]?([^'\"\n#]+)", open(yml, encoding="utf-8", errors="replace").read(), re.M):
            b = mm.group(1).strip()
            b = b if os.path.isabs(b) else os.path.join(root, b)
            for c in (b, os.path.join(b, "models")):
                if os.path.isdir(c) and os.path.abspath(c) not in dirs:
                    dirs.append(os.path.abspath(c))
    return [d for d in dirs if os.path.isdir(d)]


def scan_models(root, m):
    """Which of the pack's model files an existing ComfyUI already has: in place, in another folder, wrong size, missing.
    Read-only (sizes only, no hashing: the files can be 20 GB)."""
    try:
        man = json.load(open(os.path.join(HERE, "setup", "models_manifest.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return None
    key = f"{m['os']}_{m['cpu']}"
    files = [f for f in man["files"] if not ((f.get("only_on") and f["only_on"] != key) or (f.get("not_on") and f["not_on"] == key))]
    dirs = _models_dirs(root)
    by_name = {}
    names = {os.path.basename(n.replace("\\", "/")) for f in files for n in [f["file"]] + list(f.get("aliases") or [])}
    for d in dirs:
        for r, _ds, fs in os.walk(d):
            for n in fs:
                if n in names:
                    by_name.setdefault(n, []).append(os.path.join(r, n))
    alts = {}                                       # smaller files the same workflows load (manifest smaller_alternatives, same_workflow)
    for a in man.get("smaller_alternatives", []):
        if a.get("same_workflow") and a.get("replaces"):
            alts.setdefault(a["replaces"], []).append(a)
    out = {"models_dirs": dirs, "present": [], "wrong_folder": [], "wrong_size": [], "missing": []}
    for f in files:
        rel = f["file"].replace("\\", "/").split("/")
        want = [os.path.join(d, f["folder"], *n.replace("\\", "/").split("/")) for n in [f["file"]] + list(f.get("aliases") or [])
                for d in dirs]                        # an earlier name of the same file counts
        here = next((w for w in want if os.path.isfile(w)), None)
        item = {"file": f["file"], "folder": f["folder"], "group": f["group"], "gb": round(f["bytes"] / 1024 ** 3, 1),
                "optional": bool(f.get("optional")), "login": bool(f.get("needs_login"))}
        small = None
        if not here:
            for a in alts.get(f["id"], []):
                ap = next((p for p in (os.path.join(d, a["folder"], *a["file"].split("/")) for d in dirs) if os.path.isfile(p)), None)
                if ap and os.path.getsize(ap) == a["bytes"]:
                    small = a
                    break
        if small:
            out["present"].append({**item, "file": small["file"], "gb": round(small["bytes"] / 1e9, 1),
                                   "note": f"the smaller version of {f['file']}, not tested in Mickmumpitz Studio yet"})
        elif here and os.path.getsize(here) == f["bytes"]:
            out["present"].append(item)
        elif here:
            out["wrong_size"].append({**item, "path": here})
        else:
            other = [x for n in [f["file"]] + list(f.get("aliases") or []) for x in by_name.get(n.replace("\\", "/").split("/")[-1], [])
                     if os.path.getsize(x) == f["bytes"]]
            if other:
                out["wrong_folder"].append({**item, "path": other[0], "belongs_in": os.path.join(dirs[0], f["folder"])})
            else:
                out["missing"].append(item)
    _miss = out["missing"] + out["wrong_size"]
    need = [x for x in _miss if x["group"] in ("video", "studio") and not x["optional"]]
    need_c = [x for x in _miss if x["group"] == "creator"]
    later = {}                                    # every other set the setup asks about later, each on its own yes
    for x in _miss:
        if x not in need and x not in need_c:
            later.setdefault("login" if x["login"] else x["group"], []).append(x)
    _set_names = {"upscale_k6": "2x video upscale (Kandinsky 6)", "pose": "pose from a picture",
                  "optional": "the SILVER + DMAD variant LoRAs (off by default; turbo and final render without them)",
                  "extra": "orbit shots and layout control", "login": "the Amateur Hour look LoRA (optional; your own download, "
                  "it needs your Civitai login)", "video": "optional video files", "studio": "optional studio files"}
    say = [f"Models already in this ComfyUI: {len(out['present'])} of {len(files)} pack files "
           f"({round(sum(x['gb'] for x in out['present']), 1)} GB), so they won't be downloaded again."]
    smalls = [x for x in out["present"] if x.get("note")]
    if smalls:
        say.append("Smaller versions already there (used instead of the standard files; not tested in Mickmumpitz Studio yet): "
                   + ", ".join(x["file"] for x in smalls) + ".")
    if out["wrong_folder"]:
        say.append(f"{len(out['wrong_folder'])} file(s) are there but in another folder (ComfyUI won't find them there): "
                   + "; ".join(f"{os.path.basename(x['path'])} -> {x['belongs_in']}" for x in out["wrong_folder"][:4])
                   + ". The user can move them; nothing is moved automatically.")
    if out["wrong_size"]:
        say.append(f"{len(out['wrong_size'])} file(s) have the right name but another size (unfinished or another version); "
                   "they are left alone.")
    say.append(f"Still needed for video renders (turbo and final): {len(need)} file(s), {round(sum(x['gb'] for x in need), 1)} GB"
               + (f"; for making characters from text: {len(need_c)} more, {round(sum(x['gb'] for x in need_c), 1)} GB." if need_c else "."))
    if later:
        say.append("Offered later, each set with its own question (a yes for one set is never a yes for another): "
                   + "; ".join(f"{_set_names.get(g, g)}: {len(v)} file(s), {round(sum(x['gb'] for x in v), 1)} GB" for g, v in later.items())
                   + f". Everything together: {round(sum(x['gb'] for x in _miss), 1)} GB.")
    out["sets_later"] = {g: round(sum(x["gb"] for x in v), 1) for g, v in later.items()}
    out["say"] = say
    return out


def comfy_verdict(info, m):
    """Plain sentences about an existing ComfyUI for this machine."""
    if not info.get("found"):
        return ["No ComfyUI found in that folder (no main.py). Ask the user to check the path."], False
    say, ok = [f"ComfyUI found: {info['comfyui_folder']}, version {info['version'] or 'unknown'}."], True
    if info["version"] and _vt(info["version"]) < _vt(COMFY_MIN):
        say.append(f"It is older than {COMFY_MIN}, which H3R needs. Updating it is your choice; a clean one next to it also works.")
        ok = False
    if m["os"] == "windows" and m["cpu"] == "arm64" and info.get("python_cpu") and info["python_cpu"] != "arm64":
        say.append("It is an x64 build: on this Windows on Arm PC it can't use the GPU. A clean NVIDIA ARM64 build is recommended.")
        ok = False
    return say, ok


def install_comfy(folder, asset, done):
    """Download the official portable into the user's folder, check size + sha256, unpack with Windows' tar. Never deletes."""
    import hashlib
    import urllib.parse
    import urllib.request
    u0 = urllib.parse.urlparse(asset["url"])
    if u0.scheme != "https" or u0.hostname not in COMFY_HOSTS:
        return {"ok": False, "error": f"unexpected download host in {asset['url']}"}
    if not asset.get("sha256"):
        return {"ok": False, "error": "GitHub gives no sha256 for this ComfyUI file, so it can't be verified and was not downloaded. "
                f"The user can download it by hand from {asset['url']} (or comfy.org) and unpack it into {folder}; then run "
                "again with --comfyui \"" + folder + "\"."}
    dst = os.path.join(folder, asset["name"])
    part = dst + ".part"
    if not (os.path.isfile(dst) and os.path.getsize(dst) == asset["bytes"]):
        have = os.path.getsize(part) if os.path.exists(part) else 0
        req = urllib.request.Request(asset["url"], headers={"User-Agent": "h3r-install", **({"Range": f"bytes={have}-"} if have else {})})
        with _github_opener().open(req, timeout=60) as r:
            if have and r.status != 206:
                have = 0
            with open(part, "ab" if have else "wb") as f:
                while True:
                    b = r.read(8 << 20)
                    if not b:
                        break
                    f.write(b)
        if os.path.getsize(part) != asset["bytes"]:
            return {"ok": False, "error": "download incomplete; run again to resume (the .part file is kept)"}
        os.replace(part, dst)
    if True:                                       # sha256 is required (checked above)
        h = hashlib.sha256()
        with open(dst, "rb") as f:
            for b in iter(lambda: f.read(16 << 20), b""):
                h.update(b)
        if h.hexdigest() != asset["sha256"].lower():
            bad = dst + ".bad"
            if not os.path.exists(bad):
                os.replace(dst, bad)
            return {"ok": False, "error": "the download is not the official file (sha256 differs); it was not unpacked"}
    done.append(f"downloaded {asset['name']} ({asset['tag']}), size and sha256 checked")
    # Windows' own tar.exe (bsdtar / libarchive) reads .7z; a GNU tar earlier on the PATH (Git) does not
    sys_tar = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tar.exe")
    tar = sys_tar if os.path.isfile(sys_tar) else shutil.which("tar")
    r = subprocess.run([tar, "-xf", dst, "-C", folder], capture_output=True, text=True) if tar else None
    if not r or r.returncode != 0:
        return {"ok": False, "error": "could not unpack it automatically" + (f": {r.stderr[-300:]}" if r else " (no tar)") +
                f". Ask the user to unpack {dst} into {folder} (right-click > Extract All, or 7-Zip)."}
    info = find_comfy(folder)
    if not info.get("found"):
        return {"ok": False, "error": f"unpacking finished but no ComfyUI appeared in {folder}. Ask the user to unpack {dst} there "
                "(right-click > Extract All, or 7-Zip), then run again with --comfyui \"" + folder + "\""}
    done.append(f"unpacked into {folder}; the downloaded archive stays at {dst} (the user may delete it)")
    return {"ok": True, **info}


def hermes_home(arg):
    if arg:
        return os.path.abspath(os.path.expanduser(arg))
    if os.environ.get("HERMES_HOME", "").strip():
        return os.path.abspath(os.path.expanduser(os.environ["HERMES_HOME"]))
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "hermes")
    return os.path.join(os.path.expanduser("~"), ".hermes")


def _default_hermes_root():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "hermes")
    return os.path.join(os.path.expanduser("~"), ".hermes")


def _home_of_gateway(cmd, env):
    """The Hermes home a gateway process serves: its HERMES_HOME, else its --profile / -p under the default root, else the root."""
    if env.get("HERMES_HOME"):
        return os.path.abspath(os.path.expanduser(env["HERMES_HOME"]))
    for i, x in enumerate(cmd):
        if x in ("--profile", "-p") and i + 1 < len(cmd):
            return os.path.join(_default_hermes_root(), "profiles", cmd[i + 1])
        if x.startswith("--profile="):
            return os.path.join(_default_hermes_root(), "profiles", x.split("=", 1)[1])
    return _default_hermes_root()


def gateway_homes():
    """The Hermes homes with a running Hermes gateway (other chats use them), best effort: {normcase path}."""
    out = set()
    procs = []
    try:
        import psutil
        for pr in psutil.process_iter(["cmdline"]):
            try:
                cmd = pr.info.get("cmdline") or []
                if any("hermes" in str(x).lower() for x in cmd) and any(str(x).lower() == "gateway" for x in cmd):
                    try:
                        env = pr.environ()
                    except Exception:  # noqa: BLE001
                        env = {}
                    procs.append((cmd, env))
            except Exception:  # noqa: BLE001
                continue
    except ImportError:
        if os.path.isdir("/proc"):
            for d in os.listdir("/proc"):
                if not d.isdigit():
                    continue
                try:
                    cmd = [x for x in open(f"/proc/{d}/cmdline", "rb").read().decode("utf-8", "replace").split("\0") if x]
                    if any("hermes" in x.lower() for x in cmd) and "gateway" in [x.lower() for x in cmd]:
                        env = dict(kv.split("=", 1) for kv in open(f"/proc/{d}/environ", "rb").read().decode("utf-8", "replace").split("\0")
                                   if "=" in kv)
                        procs.append((cmd, env))
                except OSError:
                    continue
    for cmd, env in procs:
        out.add(os.path.normcase(os.path.abspath(_home_of_gateway([str(x) for x in cmd], env))))
    return out


def profile_installs(home):
    """(The studio was installed in a named Hermes profile; an update run without HERMES_HOME read the
    default profile's config, found no install and proposed a new films folder and port 8188): the Hermes profiles under home whose
    config.yaml has a mumpitz entry -> [(profile name, profile home)]."""
    out = []
    pdir = os.path.join(home, "profiles")
    if not os.path.isdir(pdir):
        return out
    for n in sorted(os.listdir(pdir)):
        c = os.path.join(pdir, n, "config.yaml")
        try:
            if os.path.isfile(c) and existing_install(open(c, encoding="utf-8-sig").read()):
                out.append((n, os.path.join(pdir, n)))
        except OSError:
            continue
    return out


def env_python(env):
    return os.path.join(env, "Scripts", "python.exe") if sys.platform == "win32" else os.path.join(env, "bin", "python")


def fwd(p):
    return p.replace("\\", "/")


def server_block(py, films, port, allow_downloads, keep_llm, voice_py=None, compact=False, hermes_home=None):
    q = lambda s: "'" + str(s).replace("'", "''") + "'"
    setup_args = ["-X", "utf8", "-I", fwd(os.path.join(HERE, "mumpitz_setup_mcp.py"))] + (["--allow-downloads"] if allow_downloads else [])
    studio_args = ["-X", "utf8", "-I", fwd(os.path.join(HERE, "mumpitz_studio_mcp.py")), "--live"]
    return "\n".join([
        "  # Mumpitz Setup + Studio agents (added by install_studio.py " + STAMP + ")",
        "  mumpitz-setup:",
        f"    command: {q(fwd(py))}",
        "    args: [" + ", ".join(q(a) for a in setup_args) + "]",
        "    env:",
        "      PYTHONIOENCODING: 'utf-8'",
        f"      H3R_RENDER_PORT: '{int(port)}'",          # the setup's doctor checks the ComfyUI the studio renders on
        f"      H3R_STUDIO_HOME: {q(fwd(films))}",
        *([f"      HERMES_HOME: {q(fwd(hermes_home))}"] if hermes_home else []),
        "    timeout: 900",
        "  mumpitz-studio:",
        f"    command: {q(fwd(py))}",
        "    args: [" + ", ".join(q(a) for a in studio_args) + "]",
        "    env:",
        "      PYTHONIOENCODING: 'utf-8'",
        f"      H3R_RENDER_PORT: '{int(port)}'",
        f"      H3R_STUDIO_HOME: {q(fwd(films))}",
        f"      H3R_UNLOAD_LLM: {q(keep_llm)}",
        # Hermes passes a filtered environment to MCP servers; with a Hermes profile the studio and the setup
        # read the DEFAULT profile's config (wrong LLM unload, llm_context offered to edit the wrong file). The profile's home goes in.
        *([f"      HERMES_HOME: {q(fwd(hermes_home))}"] if hermes_home else []),
        *([f"      H3R_QTTS_PY: {q(fwd(voice_py))}"] if voice_py else []),
        *(["      H3R_COMPACT: '1'"] if compact else []),
        "    timeout: 10800",
    ]) + "\n"


def existing_install(text):
    """What an earlier run of this installer already settled, read from its config.yaml entries (mumpitz-setup / mumpitz-studio):
    env (the agent's Python environment folder), films, comfy_port, keep_llm, allow_downloads. {} when there is no such entry."""
    import re
    blocks = {}
    for name in ("mumpitz-setup", "mumpitz-studio") + OLD_SERVERS:
        mm = re.search(rf"(?m)^  {name}:[ \t]*\r?\n((?:(?:    .*)?\r?\n)+)", text or "")
        if mm:
            blocks[name.replace("h3r-", "mumpitz-")] = blocks.get(name.replace("h3r-", "mumpitz-")) or mm.group(1)
    if not blocks:
        return {}
    unq = lambda s: s.strip().strip("'\"").replace("''", "'")
    out = {}
    st = blocks.get("mumpitz-studio") or blocks.get("mumpitz-setup") or ""
    c = re.search(r"(?m)^    command:\s*(.+?)\s*$", st)
    if c:
        py = os.path.normpath(unq(c.group(1)))
        d = os.path.dirname(py)
        if os.path.basename(d).lower() in ("scripts", "bin"):
            out["env"] = os.path.dirname(d)
    f = re.search(r"(?m)^      H3R_STUDIO_HOME:\s*(.+?)\s*$", st)
    if f:
        out["films"] = os.path.normpath(unq(f.group(1)))
    pt = re.search(r"(?m)^      H3R_RENDER_PORT:\s*(.+?)\s*$", st)
    if pt and unq(pt.group(1)).isdigit():
        out["comfy_port"] = int(unq(pt.group(1)))          # an update once proposed 8188 over the entry's 8199
    k = re.search(r"(?m)^      H3R_UNLOAD_LLM:\s*(.+?)\s*$", st)
    if k and unq(k.group(1)) in ("auto", "never", "always"):
        out["keep_llm"] = unq(k.group(1))
    if "mumpitz-setup" in blocks:
        out["allow_downloads"] = "--allow-downloads" in blocks["mumpitz-setup"]
    return out


COMPACT_WINDOW = 98304     # chat windows up to 96K tokens get the compact texts (the full skill alone is ~13K tokens)


def chat_window(home):
    """The chat model's context window in tokens, read key-free (h3r_llm: the server's /props, /slots or /api/ps, else the managed
    server's log or ini), or None. H3R_CHAT_WINDOW overrides it (tests, or a user who knows it)."""
    env = os.environ.get("H3R_CHAT_WINDOW", "").strip()
    if env:
        return int(env) if env.isdigit() and int(env) > 0 else None
    old = os.environ.get("HERMES_HOME")
    try:
        os.environ["HERMES_HOME"] = home
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        import h3r_llm
        for _src, root in h3r_llm.candidates():
            r = h3r_llm.probe(root, timeout=2) or {}
            if r.get("n_ctx"):
                return int(r["n_ctx"])
        return h3r_llm.window_from_files()[0]
    except Exception:  # noqa: BLE001
        return None
    finally:
        if old is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = old


def update_keep_llm(text, keep_llm, change):
    """An explicit --keep-llm on an existing mumpitz-studio entry sets only its H3R_UNLOAD_LLM (change = the plan's
    "H3R_UNLOAD_LLM: never -> auto", None when there is nothing to change). Returns (text, note)."""
    if not change:
        return text, None
    new, note = set_studio_env(text, "H3R_UNLOAD_LLM", keep_llm)
    return new, (change if new != text else note)


def set_studio_env(text, key, value, entry="mumpitz-studio"):
    """an existing mumpitz-studio entry (the installer leaves the entries alone) still gets this one env key set
    (value) or removed (None). Only inside that entry's env: block; anything unusual -> unchanged + a note."""
    import re
    lines = text.splitlines(keepends=True)
    start = next((i for i, l in enumerate(lines) if re.match(rf"""^(\s+)['"]?{re.escape(entry)}['"]?\s*:\s*$""", l)), None)
    if start is None:
        return text, None
    ind = len(lines[start]) - len(lines[start].lstrip(" "))
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() and not lines[i].lstrip().startswith("#")
                and len(lines[i]) - len(lines[i].lstrip(" ")) <= ind), len(lines))
    env = next((i for i in range(start + 1, end) if re.match(r"^\s+env\s*:\s*$", lines[i])), None)
    if env is None:
        return text, f"the {entry} entry has no env: block; add {key} by hand" if value is not None else None
    eind = len(lines[env]) - len(lines[env].lstrip(" "))
    eend = next((i for i in range(env + 1, end) if lines[i].strip() and len(lines[i]) - len(lines[i].lstrip(" ")) <= eind), end)
    kids = [i for i in range(env + 1, eend) if lines[i].strip()]
    kind = (len(lines[kids[0]]) - len(lines[kids[0]].lstrip(" "))) if kids else eind + 2
    have = next((i for i in kids if re.match(rf"^\s+{key}\s*:", lines[i])), None)
    new = None if value is None else " " * kind + f"{key}: '{value}'\n"
    if have is not None:
        if new is None:
            del lines[have]
        elif lines[have].strip() == new.strip():
            return text, None
        else:
            lines[have] = new
    elif new is not None:
        lines.insert(eend, new)
    else:
        return text, None
    return "".join(lines), (f"mumpitz-studio env: {key} set to '{value}'" if value is not None else f"mumpitz-studio env: {key} removed")


def _skill_head(path):
    try:
        txt = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return None, "", None
    import hashlib
    nm = re.search(r"^name:\s*(\S+)", txt, re.M)
    ds = re.search(r"^description:\s*(.+)$", txt, re.M)
    sha = hashlib.sha256(txt.replace("\r\n", "\n").encode("utf-8")).hexdigest()
    return (nm.group(1).strip("'\"") if nm else None), (ds.group(1) if ds else ""), sha


def known_skill_shas():
    """Every SKILL.md version this pack has shipped (setup/known_skill_versions.json) plus the current files."""
    out = set()
    try:
        out |= set(json.load(open(os.path.join(HERE, "setup", "known_skill_versions.json"), encoding="utf-8"))["sha256"])
    except (OSError, ValueError, KeyError):
        pass
    for d in [os.path.join(SKILLS_SRC, s) for s in SKILLS] + [os.path.join(HERE, "skills_variants", "mumpitz-studio-compact")]:
        n, _, sha = _skill_head(os.path.join(d, "SKILL.md"))
        if sha:
            out.add(sha)
    return out


def changed_installed_skills(home):
    """The installed H3R skills (skills/mumpitz/<name>) whose SKILL.md matches no version this pack shipped: changed
    here, by the user or by the agent. The update still replaces them and keeps the changed copy in the backups folder."""
    known, out = known_skill_shas(), []
    for s in SKILLS:
        _n, _d, sha = _skill_head(os.path.join(home, "skills", SKILL_DIR, s, "SKILL.md"))
        if sha and sha not in known:
            out.append(s)
    return out


def scan_skills(home):
    """The Hermes skills folder, seen from this pack:
    stale  = our own skill (mumpitz-setup / mumpitz-studio / h3r-workflows, or the old names h3r-setup / h3r-studio, by name) outside
             skills/mumpitz/<name>, unchanged from a version we shipped (a hand copy, the old h3r-studio-compact folder, the skills/h3r/
             folder of an older install): moved to a backup on --yes, it would shadow the installed one;
    edited = the same, but changed by someone: left alone, reported;
    rivals = any other skill whose name or description mentions H3R or Mickmumpitz (for example one the agent wrote itself while
             setting up): reported; moved to a backup only with --move-skill <folder> (the user's choice)."""
    root = os.path.join(home, "skills")
    known, out = known_skill_shas(), {"stale": [], "edited": [], "rivals": []}
    if not os.path.isdir(root):
        return out
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if not d.startswith(".")]
        if "SKILL.md" not in fns:
            continue
        rel = os.path.relpath(dp, root)
        parts = rel.replace("\\", "/").split("/")
        name, desc, sha = _skill_head(os.path.join(dp, "SKILL.md"))
        if len(parts) == 2 and parts[0] == SKILL_DIR and parts[1] in SKILLS:
            continue                                     # the installed copies themselves
        item = {"folder": rel, "path": dp, "name": name, "description": desc[:160]}
        if name in SKILLS + OLD_SKILLS:                  # also skills/h3r/h3r-studio etc. of an older install
            out["stale" if sha in known else "edited"].append(item)
        elif re.search(r"(?i)\bh3r\b|h3r[-_ ]|mickmumpitz", f"{name or ''} {desc}"):
            out["rivals"].append(item)
    return out


def manual_downloads():
    """Model files the setup cannot download (the site needs the user's login): file, size, page, folder, what for, optional."""
    try:
        mf = json.load(open(os.path.join(HERE, "setup", "models_manifest.json"), encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError):
        return []
    return [{"file": f["file"], "gb": round(f["bytes"] / 1e9, 2), "page": f.get("page") or f.get("candidate_url"), "folder": f["folder"],
             "for": f.get("optional_why") or f.get("role") or "", "optional": bool(f.get("optional"))}
            for f in mf if f.get("needs_login")]


def launch_port(folder):
    """The port a ComfyUI's own start scripts give (--port N) in its folder or one level up (portable: run_*.bat next
    to ComfyUI/), or None when none or several differ."""
    import glob
    if not folder:
        return None
    found = set()
    for d in {folder, os.path.dirname(os.path.abspath(folder))}:
        for f in glob.glob(os.path.join(d, "*.bat")) + glob.glob(os.path.join(d, "*.sh")) + glob.glob(os.path.join(d, "*.ps1")) + \
                glob.glob(os.path.join(d, "*.cmd")):
            try:
                txt = open(f, encoding="utf-8", errors="replace").read(200000)
            except OSError:
                continue
            for m in re.finditer(r"--port[ =]+(\d{2,5})", txt):
                found.add(int(m.group(1)))
    return found.pop() if len(found) == 1 else None


def hermes_tool_cap(cfg_text, exe=None):
    """(Tested with Hermes 0.21.3): seconds after which this Hermes ends a tool call, or None when an MCP server's own
    'timeout' lifts that deadline (newer Hermes) or nothing can be told. Order: an explicit timeouts.tools.concurrent_batch /
    sequential_call in config.yaml; else Hermes's own code (from 'hermes --version': Install directory) - when its MCP tool
    registration does not pass the server timeout on, the generic 420 s deadline applies."""
    import glob
    sec = re.search(r"(?ms)^timeouts\s*:\s*\n(.*?)(?=^\S|\Z)", cfg_text or "")
    if sec:
        vals = [float(v) for v in re.findall(r"(?m)^\s+(?:concurrent_batch|sequential_call)\s*:\s*([0-9.]+)\s*$", sec.group(1))]
        if vals:
            v = min(vals)
            return None if v <= 0 or v >= 3600 else v
    exe = exe or shutil.which("hermes")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=90).stdout
    except Exception:
        return None
    m = re.search(r"Install directory:\s*(.+)", out)
    if not m or not os.path.isdir(m.group(1).strip()):
        return None
    root = m.group(1).strip()
    files = glob.glob(os.path.join(root, "tools", "mcp", "*.py")) + glob.glob(os.path.join(root, "tools", "mcp_*.py"))
    if not files:
        return None
    for f in files:
        try:
            if re.search(r"""execution_timeout\s*=\s*config\.get\(\s*['"]timeout['"]""", open(f, encoding="utf-8", errors="replace").read()):
                return None
        except OSError:
            pass
    return 420.0


COMPRESS_AT_SUGGEST = 24000                     # tokens; a reload then reads at most about this much again


def chat_model_split(home):
    """(GB on the card, GB in all) when part of the agent's Ollama chat model is off the video card, else None."""
    old = os.environ.get("HERMES_HOME")
    try:
        os.environ["HERMES_HOME"] = home
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        import h3r_llm
        for _src, root in h3r_llm.candidates():
            try:
                ps = h3r_llm._get(root.rstrip("/") + "/api/ps", 2).get("models") or []
            except Exception:  # noqa: BLE001
                continue
            for x in ps:
                size, vram = float(x.get("size") or 0), float(x.get("size_vram") or 0)
                if size and vram < 0.95 * size:
                    return round(vram / 2 ** 30, 1), round(size / 2 ** 30, 1)
        return None
    except Exception:  # noqa: BLE001
        return None
    finally:
        if old is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = old


def compress_at_of(text):
    """Compression.threshold_tokens in config.yaml text, or None."""
    import re
    inside = False
    for l in (text or "").splitlines():
        if re.match(r"^compression\s*:\s*$", l):
            inside = True
            continue
        if l.strip() and not l.startswith((" ", "\t", "#")):
            inside = False
        m = re.match(r"^\s+threshold_tokens\s*:\s*(\d+)\s*(#.*)?$", l) if inside else None
        if m:
            return int(m.group(1))
    return None


def set_compress_at(text, n):
    """Compression.threshold_tokens: n in config.yaml text (the user's choice in the plan). Changes only that line, adds it
    to an existing compression block, or adds the block at the end."""
    import re
    lines = text.splitlines(keepends=True)
    start = next((i for i, l in enumerate(lines) if re.match(r"^compression\s*:\s*$", l)), None)
    if start is None:
        sep = "" if not text or text.endswith("\n") else "\n"
        return text + sep + f"compression:\n  threshold_tokens: {int(n)}\n", f"Hermes shortens long chats from {int(n)} tokens on (compression added)"
    end = len(lines)
    for i in range(start + 1, len(lines)):
        l = lines[i]
        if l.strip() and not l.startswith((" ", "\t", "#")):
            end = i
            break
    ind = next((re.match(r"^(\s+)", l).group(1) for l in lines[start + 1:end] if re.match(r"^\s+[A-Za-z_]", l)), "  ")
    for i in range(start + 1, end):
        if re.match(r"^\s+threshold_tokens\s*:", lines[i]):
            if re.match(rf"^\s+threshold_tokens\s*:\s*{int(n)}\s*$", lines[i]):
                return text, None
            lines[i] = f"{ind}threshold_tokens: {int(n)}\n"
            return "".join(lines), f"Hermes shortens long chats from {int(n)} tokens on (compression.threshold_tokens changed)"
    lines.insert(start + 1, f"{ind}threshold_tokens: {int(n)}\n")
    return "".join(lines), f"Hermes shortens long chats from {int(n)} tokens on (compression.threshold_tokens added)"


def drop_old_connect_timeout(text):
    """Earlier installs wrote 'connect_timeout: 60' into the h3r entries; newer Hermes calls the key deprecated and 60 is its own
    default. Removes exactly that line inside mumpitz-setup / mumpitz-studio; any other value (the user's own) stays."""
    import re
    out, inside, ind, gone = [], False, 0, 0
    for l in text.splitlines(keepends=True):
        m = re.match(r"""^(\s+)['"]?([A-Za-z0-9_.-]+)['"]?\s*:\s*$""", l)
        if m and (not inside or len(m.group(1)) <= ind):
            inside, ind = m.group(2) in ("mumpitz-setup", "mumpitz-studio") + OLD_SERVERS, len(m.group(1))
        elif l.strip() and not l.startswith(" "):
            inside = False
        if inside and re.match(r"^\s+connect_timeout\s*:\s*60\s*$", l):
            gone += 1
            continue
        out.append(l)
    return "".join(out), (f"removed {gone} old 'connect_timeout: 60' line(s) from the h3r entries" if gone else None)


def drop_old_entries(text):
    """Remove the config.yaml entries h3r-setup / h3r-studio that installs before the rename wrote (the server
    files they start are gone), with the comment line our installer put above them; and rename the toolset names mcp-h3r-setup /
    mcp-h3r-studio (a platform_toolsets list) to the new ones. Everything else stays byte for byte (entries such as h3r-studio-live
    that someone wrote by hand are not ours and stay). Returns (text, [removed entry names])."""
    import re
    lines = text.splitlines(keepends=True)
    out, gone, i = [], [], 0
    while i < len(lines):
        m = re.match(r"""^(\s+)['"]?(h3r-setup|h3r-studio)['"]?\s*:\s*(#.*)?$""", lines[i].rstrip("\r\n"))
        if not m:
            out.append(lines[i])
            i += 1
            continue
        ind = len(m.group(1))
        j = i + 1
        while j < len(lines) and (not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip(" ")) > ind):
            j += 1
        while j > i + 1 and not lines[j - 1].strip():          # blank lines after the block stay
            j -= 1
        if out and re.match(r"^\s+# H3R Setup \+ Studio agents \(added by install_studio\.py", out[-1]):
            out.pop()
        gone.append(m.group(2))
        i = j
    new = "".join(out)
    new = re.sub(r"(?<![\w-])mcp-h3r-(setup|studio)(?![\w-])", r"mcp-mumpitz-\1", new)
    return new, gone


def patch_config(text, block):
    """Insert the block under a top-level mcp_servers: key (or add the key). Returns (new_text, note). Fails safe: when an h3r entry
    exists (any indentation, quoted or not) or the section has a form this text edit does not understand, nothing is changed."""
    import re
    text, gone = drop_old_entries(text)
    lines = text.splitlines(keepends=True)
    have = sorted({m.group(1) for l in lines for m in [re.match(r"""^\s+['"]?(mumpitz-setup|mumpitz-studio)['"]?\s*:""", l)] if m})
    if have and gone:
        return text, f"removed the old entries {gone}; already in config.yaml: {have} (left as it is)"
    if have:
        return text, f"already in config.yaml: {have} (left as it is; remove them by hand to let the installer write new ones)"
    tops = [i for i, l in enumerate(lines) if re.match(r"^mcp_servers\s*:", l)]
    if len(tops) > 1:
        return text, "NOT CHANGED: config.yaml has mcp_servers twice; add the two entries by hand (see SETUP.md)"
    if not tops:
        sep = "" if (not text or text.endswith("\n")) else "\n"
        return text + sep + "\nmcp_servers:\n" + block, "added an mcp_servers section at the end" + (
            f" (replacing the old entries {gone})" if gone else "")
    idx = tops[0]
    rest = lines[idx].split(":", 1)[1].split("#", 1)[0].strip()
    if rest not in ("", "{}"):
        return text, "NOT CHANGED: mcp_servers is written in one line ({...}); add the two entries by hand (see SETUP.md)"
    if rest == "{}":
        lines[idx] = "mcp_servers:\n"
    child = next((l for l in lines[idx + 1:] if l.strip() and not l.lstrip().startswith("#")), "")
    ind = len(child) - len(child.lstrip(" ")) if child.startswith(" ") else 2
    if ind != 2:                                     # re-indent the block (2-space base) to the file's own indentation
        step = ind // 2 if ind % 2 == 0 else None
        if not step:
            return text, f"NOT CHANGED: unusual indentation ({ind} spaces) under mcp_servers; add the two entries by hand (see SETUP.md)"
        block = "".join(" " * (step * (len(l) - len(l.lstrip(" ")))) + l.lstrip(" ") for l in block.splitlines(keepends=True))
    lines.insert(idx + 1, block)
    return "".join(lines), "added under the existing mcp_servers section" + (f" (replacing the old entries {gone})" if gone else "")


_OUR_FILES = {"mumpitz-setup": "mumpitz_setup_mcp.py", "mumpitz-studio": "mumpitz_studio_mcp.py"}


def _block_span(lines, name):
    """(first, end) line indices of the config.yaml entry `name` (its key line .. its last indented line), or None."""
    import re
    for i, l in enumerate(lines):
        m = re.match(r"""^(\s+)['"]?""" + re.escape(name) + r"""['"]?\s*:\s*(#.*)?$""", l.rstrip("\r\n"))
        if m:
            ind, j = len(m.group(1)), i + 1
            while j < len(lines) and (not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip(" ")) > ind):
                j += 1
            while j > i + 1 and not lines[j - 1].strip():
                j -= 1
            return i, j
    return None


def _unq(s):
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] == "'":
        return s[1:-1].replace("''", "'")
    if len(s) >= 2 and s[0] == s[-1] == '"':
        return s[1:-1]
    return s


def entry_info(text, name):
    """The config.yaml entry `name` read as lines: command, args, env, the .py it starts, whether this installer wrote it
    (it starts our server file), the pack folder it starts. None when there is no such entry."""
    import re
    lines = (text or "").splitlines(keepends=True)
    sp = _block_span(lines, name)
    if not sp:
        return None
    blk = lines[sp[0] + 1:sp[1]]
    ci = min((len(l) - len(l.lstrip(" ")) for l in blk if l.strip()), default=4)
    cmd = cmd_i = args_i = args_end = None
    args, env, in_env, in_args = [], {}, False, False
    for k, l in enumerate(blk):
        s = l.rstrip("\r\n")
        if not s.strip() or s.lstrip().startswith("#"):
            continue
        ind = len(s) - len(s.lstrip(" "))
        if in_args:          # "args:" as a block list ("- item" lines, at the key's indent or deeper), as Hermes rewrites it
            m = re.match(r"^\s*-\s+(.*?)\s*$", s)
            if m and ind >= ci:
                args.append(_unq(m.group(1)))
                args_end = k
                continue
            in_args = False
        if ind <= ci:
            in_env = False
            m = re.match(r"^\s+command:\s*(.+?)\s*$", s)
            if m:
                cmd, cmd_i = _unq(m.group(1)), k
            m = re.match(r"^\s+args:\s*\[(.*)\]\s*$", s)
            if m:
                args = [_unq(x.group(0)) for x in re.finditer(r"'(?:[^']|'')*'|\"[^\"]*\"|[^,\s][^,]*", m.group(1))]
                args_i = args_end = k
            elif re.match(r"^\s+args:\s*$", s):
                args, args_i, args_end, in_args = [], k, k, True
            if re.match(r"^\s+env:\s*$", s):
                in_env = True
        elif in_env:
            m = re.match(r"^\s+([A-Za-z_][A-Za-z0-9_]*):\s*(.*?)\s*$", s)
            if m:
                env[m.group(1)] = _unq(m.group(2))
    script = next((x for x in args if x.lower().endswith(".py")), None)
    ours = bool(script) and script.replace("\\", "/").rsplit("/", 1)[-1] == _OUR_FILES[name]
    return {"command": cmd, "args": args, "env": env, "script": script, "ours": ours,
            "pack_dir": os.path.dirname(os.path.abspath(script)) if script else None, "span": sp, "cmd_i": cmd_i, "args_i": args_i,
            "args_end": args_end if args_end is not None else args_i}


def entries_status(text):
    """Which of our entries start this pack (ok), another pack folder (repoint), or are not ours (foreign)."""
    here = os.path.normcase(os.path.abspath(HERE))
    st = {"ok": [], "repoint": [], "foreign": []}
    for n in ("mumpitz-setup", "mumpitz-studio"):
        e = entry_info(text, n)
        if not e:
            continue
        if not e["ours"]:
            st["foreign"].append({"entry": n, "starts": " ".join([e["command"] or "?", *e["args"]])[:200]})
        elif os.path.normcase(e["pack_dir"]) != here:
            st["repoint"].append({"entry": n, "from": fwd(e["pack_dir"])})
        else:
            st["ok"].append(n)
    return st


def repoint_entries(text, py=None):
    """Our entries that start another pack folder (or another Python) are pointed at this pack; only the command / args
    lines change, the env keys stay. Returns (text, [notes])."""
    q = lambda s: "'" + str(s).replace("'", "''") + "'"
    notes = []
    for n in ("mumpitz-setup", "mumpitz-studio"):
        lines = text.splitlines(keepends=True)
        e = entry_info(text, n)
        if not e or not e["ours"] or e["args_i"] is None:
            continue
        base = e["span"][0] + 1
        new_script = fwd(os.path.join(HERE, _OUR_FILES[n]))
        if py and e["cmd_i"] is not None and e["command"] and \
                os.path.normcase(os.path.abspath(e["command"])) != os.path.normcase(os.path.abspath(py)):
            k = base + e["cmd_i"]           # (first: one line, so the args lines below keep their place)
            ind = lines[k][:len(lines[k]) - len(lines[k].lstrip(" "))]
            eol = "\r\n" if lines[k].endswith("\r\n") else "\n"
            lines[k] = ind + "command: " + q(fwd(py)) + eol
            notes.append(f"{n} now uses the Python {fwd(py)} (was {fwd(e['command'])})")
        if os.path.normcase(os.path.abspath(e["script"])) != os.path.normcase(os.path.abspath(new_script)):
            k = base + e["args_i"]
            ind = lines[k][:len(lines[k]) - len(lines[k].lstrip(" "))]
            eol = "\r\n" if lines[k].endswith("\r\n") else "\n"
            lines[k] = ind + "args: [" + ", ".join(q(new_script if x == e["script"] else x) for x in e["args"]) + "]" + eol
            del lines[k + 1:base + e["args_end"] + 1]      # a block list becomes the one line above
            notes.append(f"{n} now starts {new_script} (was {fwd(e['script'])})")
        text = "".join(lines)
    return text, notes


def replace_foreign(text, names, block):
    """Entries the user agreed to replace (--replace-entry) get this installer's own entry in their place."""
    out_notes = []
    blines = block.splitlines(keepends=True)
    for n in names or []:
        e = entry_info(text, n)
        if e and e["ours"]:
            out_notes.append(f"{n}: already this installer's own entry, kept (nothing replaced)")
        if not e or e["ours"]:
            continue
        lines = text.splitlines(keepends=True)
        i, j = e["span"]
        bi, bj = _block_span(blines, n)
        ind0 = len(lines[i]) - len(lines[i].lstrip(" "))
        step = max(1, ind0 // 2)
        fresh = ["".join(" " * (step * (len(l) - len(l.lstrip(" ")))) + l.lstrip(" ")) for l in blines[bi:bj]]
        lines[i:j] = fresh
        text = "".join(lines)
        out_notes.append(f"{n}: the entry that started '{e['starts'] if 'starts' in e else (e['command'] or '?')}' was replaced "
                         "(the user agreed)")
    return text, out_notes


def pack_studio_release(folder=None):
    """The release name users see (STUDIO_RELEASE, e.g. "1"), or None for a studio from before the first release."""
    import re
    try:
        m = re.search(r'(?m)^STUDIO_RELEASE = "([^"]+)"', open(os.path.join(folder or HERE, "mumpitz_studio_mcp.py"),
                                                                 encoding="utf-8").read())
        return m.group(1) if m else None
    except OSError:
        return None


def pack_studio_version(folder=None):
    import re
    try:
        m = re.search(r'(?m)^STUDIO_VERSION = "([^"]+)"', open(os.path.join(folder or HERE, "mumpitz_studio_mcp.py"),
                                                                 encoding="utf-8").read())
        return m.group(1) if m else None
    except OSError:
        return None


def mcp_check(py, script, extra_env, args=None):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", **extra_env}
    try:
        p = subprocess.Popen([py, *(args if args is not None else ["-X", "utf8", "-I", script])], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env)
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}]
        out, err = p.communicate("\n".join(json.dumps(m) for m in msgs) + "\n", timeout=120)
        resp = [json.loads(l) for l in out.splitlines() if l.strip().startswith("{")]
        tools = next((r["result"]["tools"] for r in resp if r.get("id") == 2 and "result" in r), None)
        ver = next((r["result"].get("serverInfo", {}).get("version") for r in resp if r.get("id") == 1 and "result" in r), None)
        return {"ok": tools is not None, "tools": len(tools or []), "version": ver,
                "error": None if tools is not None else (err or out)[-400:]}
    except Exception as e:
        return {"ok": False, "tools": 0, "error": f"{type(e).__name__}: {e}"}


def main():
    if "--status" in sys.argv[1:]:
        hh = None
        for i, x in enumerate(sys.argv):
            if x == "--hermes-home" and i + 1 < len(sys.argv):
                hh = sys.argv[i + 1]
            elif x.startswith("--hermes-home="):
                hh = x.split("=", 1)[1]
        print(json.dumps(status_answer(hermes_home(hh)), indent=1))
        return 0
    if "--job-child" not in sys.argv[1:]:
        rc = _main()
        return rc
    import io
    buf, real = io.StringIO(), sys.stdout
    sys.stdout = buf
    try:
        rc = _main()
        err = None
    except BaseException as e:  # noqa: BLE001
        rc, err = 1, f"{type(e).__name__}: {e}"
    finally:
        sys.stdout = real
    text = buf.getvalue()
    real.write(text)
    home = os.path.dirname(_JOB["path"]) if _JOB["path"] else None
    if home:
        rec = _job_read(home) or {}
        try:
            res = json.loads(text[text.index("{"):]) if "{" in text else {}
        except ValueError:
            res = {"output": text[-3000:]}
        if err:
            res = {**res, "ok": False, "error": err + "; run the same command again (it continues)"}
        rec.update(state="done" if rc == 0 and not err else "failed", result=res,
                   ended=dt.datetime.now().isoformat(timespec="seconds"), step="finished")
        _job_write(home, rec)
        if rc == 0 and not err:
            try:
                os.remove(_confirm_file(home))           # the code is used up only when its plan has finished
            except OSError:
                pass
    return rc


def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true", help="install the plan the user said yes to (their own chat message after the plan)")
    ap.add_argument("--status", action="store_true", help="what the background install is doing")
    ap.add_argument("--foreground", action="store_true", help="install in this process, not as a background job")
    ap.add_argument("--job-child", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--confirm", help="no longer needed (earlier versions asked for a code); ignored")
    ap.add_argument("--answered", action="append", default=[], metavar="KEY",
                    help="a question of the plan the user answered without a new option (its 'then' names the key): not asked again")
    ap.add_argument("--hermes-home")
    ap.add_argument("--comfy-port", type=int, default=8188)
    ap.add_argument("--films", help="the films folder: 'default' = <Videos>/Mumpitz Studio (made by the installer on --yes, after "
                                    "the user's OK), or a folder the USER made (its path; never created here)")
    ap.add_argument("--env", default=os.path.join(local_data_dir(), "h3r_env"))
    ap.add_argument("--no-packages", action="store_true")
    ap.add_argument("--allow-downloads", action="store_true")
    ap.add_argument("--install-node-packs", action="store_true",
                    help="install the missing third-party node packs (pinned versions) into the ComfyUI, with --yes")
    # (Installs ran with --keep-llm never; a later --keep-llm auto was taken for "no flag" and the old never stayed):
    # no default, so an explicit flag is told apart from none
    ap.add_argument("--keep-llm", choices=("auto", "never", "always"), default=None)
    ap.add_argument("--comfyui", help="an existing ComfyUI folder the user named")
    ap.add_argument("--new-comfyui", help="an empty folder the user made: a clean ComfyUI is set up there")
    ap.add_argument("--no-voices", action="store_true", help="skip the voice environment (spoken lines then wait)")
    ap.add_argument("--new-films", action="store_true", help="the user said, in their own words, to use the --films folder instead "
                                                             "of the earlier install's films folder")
    ap.add_argument("--replace-entry", action="append", choices=("mumpitz-setup", "mumpitz-studio"),
                    help="an entry of that name in config.yaml that this installer did not write: replace it (the user agreed)")
    ap.add_argument("--compress-at", type=int, help="Hermes shortens long chats from this many tokens on "
                                                    "(compression.threshold_tokens in config.yaml; the user's choice in the plan)")
    ap.add_argument("--move-skill", action="append", help="a listed H3R-related skill folder (relative to the skills folder) the "
                                                          "user wants moved to a backup; repeatable")
    # (A 65k context filled up): compact = short tool descriptions, short results, the short studio skill.
    # auto = on for a machine without an NVIDIA GPU (there the local LLM usually gets a small context window).
    ap.add_argument("--compact", choices=("auto", "on", "off"), default="auto")
    ap.add_argument("--update-nodes", action="store_true",
                    help="copy new / changed files of the pack's ComfyUI-H3R-* node folders into ComfyUI (backup first; with --yes)")
    ap.add_argument("--no-update-nodes", action="store_true",
                    help="keep the H3R node folders in ComfyUI as they are (a run with --yes updates them by default)")
    ap.add_argument("--nodes-only", action="store_true", help="only the node step (report; copy with --update-nodes --yes)")
    a = ap.parse_args()
    if a.nodes_only:
        done = []
        r = node_step(a, os.path.abspath(a.films) if a.films else None, done, _interactive())
        print(json.dumps({"done": done, "nodes": {k: v for k, v in r.items() if k != "packs"}, "ok": r.get("ok") is not False,
                          "next": r.get("note")}, indent=1))
        return 0 if r.get("ok") is not False else 1
    home = hermes_home(a.hermes_home)
    cfg = os.path.join(home, "config.yaml")
    # a re-run keeps what the earlier install settled (its config.yaml entries) unless the user gives something new
    try:
        prev = existing_install(open(cfg, encoding="utf-8-sig").read()) if os.path.isfile(cfg) else {}
    except OSError:
        prev = {}
    in_profile, profile_problem = None, None
    tools_home = os.environ.get("HERMES_HOME", "").strip()
    if a.hermes_home and tools_home and os.path.normcase(os.path.abspath(os.path.expanduser(tools_home))) != os.path.normcase(home):
        profile_problem = (f"The Hermes home given ({home}) is not the one these setup tools run in ({tools_home}). Never guess the "
                           "Hermes home: run again without --hermes-home (the setup tools' own is used), or ask the user which Hermes "
                           "they use the studio in.")
    pins = profile_installs(home) if not prev and not profile_problem else []   # the install may live in a Hermes profile
    explicit_home = bool(a.hermes_home or os.environ.get("HERMES_HOME", "").strip())
    if pins and explicit_home:
        # the agent once passed the ROOT Hermes home while the studio lived in a profile -> a second install there
        profile_problem = ("The earlier Mumpitz Studio install is in the Hermes profile " + ", ".join(f"'{n}'" for n, _ in pins)
                           + f", not in {home}. Ask the user which Hermes they use the studio in; to update that install, run "
                           "again with --hermes-home "" + fwd(pins[0][1]) + """ + (" (or the other profile's folder)" if len(pins) > 1 else "")
                           + ". Only on the user's word: a new, second install here.")
        pins = []
    if not prev and not explicit_home:
        if len(pins) == 1:
            in_profile = pins[0][0]
            home = pins[0][1]
            cfg = os.path.join(home, "config.yaml")
            prev = existing_install(open(cfg, encoding="utf-8-sig").read())
        elif len(pins) > 1:
            profile_problem = ("Mumpitz Studio is installed in more than one Hermes profile (" + ", ".join(n for n, _ in pins) + "). "
                               "Ask the user which one to update, then run again with --hermes-home \"" + fwd(pins[0][1]).rsplit("/", 1)[0]
                               + "/<that profile>\"")
    kept = []
    port_flag = any(x == "--comfy-port" or x.startswith("--comfy-port=") for x in sys.argv[1:])
    if prev.get("comfy_port") and not port_flag:
        a.comfy_port = prev["comfy_port"]; kept.append(f"ComfyUI port {prev['comfy_port']}")
    films_gone = None
    if prev.get("films") and not a.films and not os.path.isdir(prev["films"]):
        films_gone = prev["films"]                       # asked, never silently replaced
    if prev.get("env") and os.path.abspath(a.env) == os.path.abspath(ap.get_default("env")) and \
            os.path.abspath(prev["env"]) != os.path.abspath(a.env):
        a.env = prev["env"]; kept.append(f"Python environment {prev['env']}")
    if prev.get("films") and not a.films and not films_gone:
        a.films = prev["films"]; kept.append(f"films folder {prev['films']}")
    keep_explicit = a.keep_llm is not None
    if not keep_explicit:                            # no flag: an existing value stays as it is
        a.keep_llm = prev.get("keep_llm") or "auto"
        if prev.get("keep_llm") and prev["keep_llm"] != "auto":
            kept.append(f"LLM during renders: {prev['keep_llm']}")
    # an explicit flag on an existing entry: only that one env key changes (config.yaml gets its dated backup first)
    llm_change = (f"H3R_UNLOAD_LLM: {prev.get('keep_llm') or '(not set)'} \u2192 {a.keep_llm}"
                  if keep_explicit and prev and prev.get("keep_llm") != a.keep_llm else None)
    if prev.get("allow_downloads") and not a.allow_downloads:
        a.allow_downloads = True; kept.append("model downloads allowed")
    voice_env = None if a.no_voices else os.path.join(os.path.dirname(os.path.abspath(a.env)), "h3r_voice_env")
    py = env_python(os.path.abspath(a.env))
    films_default = str(a.films or "").strip().lower() == "default"      # <Videos>/Mumpitz Studio for new installs
    films = _projects().default_home() if films_default else (os.path.abspath(a.films) if a.films else None)
    # (A picker question timed out unanswered and the agent went on with a films folder it made up.) A folder other than the
    # earlier install's, while that one is still there: a question, never acted on, unless the user said so (--new-films).
    films_mismatch = None
    if prev.get("films") and films and os.path.isdir(prev["films"]) and not getattr(a, "new_films", False) and \
            os.path.normcase(os.path.normpath(films)) != os.path.normcase(os.path.normpath(prev["films"])):
        films_mismatch = (os.path.normpath(prev["films"]), os.path.normpath(films))
    if films_default and a.yes and not films_mismatch and not os.path.isdir(films):
        _projects().make_home(films)                     # the user said OK to this exact folder; Projects + _studio inside
    plan = {"hermes_home": home, "config": cfg, "config_exists": os.path.isfile(cfg),
            "python_env": os.path.abspath(a.env), "env_exists": os.path.isfile(py),
            "films_folder": films, "comfyui_port": a.comfy_port,
            "skills_to": os.path.join(home, "skills", SKILL_DIR), "setup_downloads_allowed": a.allow_downloads,
            "llm_unload": a.keep_llm, "python_used_for_venv": sys.executable,
            **({"kept_from_earlier_install": kept} if kept else {}),
            **({"update_note": "This is an update: it keeps your " + ", your ".join(
                [k for pre in ("films folder", "ComfyUI folder", "ComfyUI port") for k in kept if k.startswith(pre)])
                + " from the earlier install."} if any(k.startswith(("films folder", "ComfyUI folder", "ComfyUI port")) for k in kept)
               else {}),
            **({"hermes_profile": f"the earlier install is in the Hermes profile '{in_profile}'; this updates that one ({home})"}
               if in_profile else {}),
            **({"env_change": f"Your current Python environment is {prev['env']}; this plan makes a new one at {os.path.abspath(a.env)} "
                              "(about 6 GB, the voices another 6 GB)."}
               if prev.get("env") and os.path.normcase(os.path.abspath(prev["env"])) != os.path.normcase(os.path.abspath(a.env)) else {}),
            **({"llm_unload_change": llm_change} if llm_change else {})}
    m = machine()
    # an NVIDIA GPU with unified memory (no own VRAM reported) got the full texts; auto now = on without a
    # graphics card of 24 GB or more of its own (no GPU, unified memory, smaller cards): there the local LLM shares memory with renders
    # and voices, and its context window can shrink.
    big_card = bool(m.get("gpu")) and not m.get("unified_memory") and (m.get("vram_gb") or 0) >= 24
    # (A 64K chat window compacted at the 4th user turn; the full skill alone took ~13K tokens): a small
    # chat window also gets the short texts and skill, whatever the card
    win = chat_window(home) if a.compact == "auto" else None
    small_win = bool(win) and win <= COMPACT_WINDOW
    compact = a.compact == "on" or (a.compact == "auto" and (not big_card or small_win))
    plan["compact"] = {"on": compact, "why": ("--compact on" if a.compact == "on" else "--compact off" if a.compact == "off" else
                                              f"the chat model's context window is {win:,} tokens (up to {COMPACT_WINDOW:,}): short "
                                              "tool texts and the short skill, so the chat lasts longer before it is compacted"
                                              if small_win else
                                              "a graphics card with 24 GB or more of its own: the full tool texts and skill" if big_card
                                              else "no graphics card with 24 GB of its own (none, unified memory or smaller): short "
                                                   "tool texts and the short skill, so the local model's context lasts"),
                       **({"chat_window": win} if win else {})}
    torch_spec, torch_idx, pk, pk_notes = packages_for(m)
    plan["machine"] = m
    plan["comfyui"] = comfyui_for(m)
    if voice_env:
        v_steps, v_notes = voice_steps(m, env_python(voice_env))
        plan["voices"] = {"env": voice_env, "pip": [" ".join(c[3:]) for _, c in v_steps], "notes": v_notes}
    if not a.no_packages:
        plan["packages"] = pk + [torch_spec]
        plan["torch_from"] = torch_idx
        plan["package_notes"] = pk_notes
    problems = []
    fixes = []                       # problems the agent may fix itself after the user's yes: ask -> run -> then
    if m["os"] == "windows" and m["cpu"] == "arm64" and m["python_arch"] != "arm64":
        problems.append(f"This is a Windows on Arm PC, but this Python ({m['python']}) is the x64 version running emulated: its "
                        "packages would be x64 too. Ask the user to install the Windows ARM64 Python 3.12 or 3.13 from python.org "
                        "(\"Windows installer (ARM64)\") and run this script with it.")
    if m["os"] == "windows" and m["cpu"] == "arm64" and not ((3, 12) <= sys.version_info[:2] <= (3, 13)):
        problems.append(f"Python {m['python']}: on Windows on Arm the packages have builds for Python 3.12 and 3.13 only. Ask the "
                        "user to install Python 3.13 (Windows installer ARM64) from python.org; the other Python can stay. Then run "
                        "this script again WITH THAT PYTHON: py -3.13 \"" + os.path.abspath(__file__) + "\" (the environment is "
                        "built with the Python that runs this script; plain `python` may still start the old one). Check first: "
                        "py -3.13 --version")
    if m["os"] == "windows" and m["cpu"] == "arm64" and (m["python_arch"] != "arm64" or
                                                         not ((3, 12) <= sys.version_info[:2] <= (3, 13))):
        me = os.path.abspath(__file__)
        if shutil.which("winget"):
            fixes.append({
                "ask": "May I install Python 3.13 for Windows on Arm? It is the official installer from python.org (about 30 MB), "
                       "installed with Windows' own winget for your user only (no admin rights). Your other Python stays. "
                       "Installing it means you accept the Python licence (PSF). This also accepts the winget source terms "
                       "(Microsoft Store / winget community repository).",
                "run": "winget install --id Python.Python.3.13 --exact --architecture arm64 --scope user "
                       "--accept-package-agreements --accept-source-agreements",
                "check": "py -3.13 --version   (if py is not found yet: \"%LOCALAPPDATA%/Programs/Python/Python313-arm64/python.exe\" "
                         "--version)",
                "then": f"py -3.13 \"{me}\"   (if py is not found yet: \"%LOCALAPPDATA%/Programs/Python/Python313-arm64/python.exe\" "
                        f"\"{me}\"). From now on start every install_studio.py command with that same Python."})
        else:
            fixes.append({
                "ask": "winget is not available here. Please install Python 3.13 yourself: python.org > Downloads > Windows > "
                       "'Windows installer (ARM64)'. Tell me when it's done.",
                "run": None, "check": "py -3.13 --version",
                "then": f"py -3.13 \"{me}\""})
    if profile_problem:
        problems.append(profile_problem)
    if not films and a.yes:
        problems.append("no films folder given: ask the user to make an (empty) folder for the films wherever they want it, "
                        "then pass its path with --films")
    elif films and not os.path.isdir(films) and not films_default:
        problems.append(f"the films folder {films} does not exist: this installer never creates folders for the user. "
                        "Ask the user to make it (or to give the right path), then run again")
    if sys.version_info < (3, 11):
        problems.append(f"Python {sys.version.split()[0]} is too old: run this with Python 3.11 or newer")
    if not os.path.isdir(home):
        problems.append(f"no Hermes home at {home}: is Hermes installed? Give the folder with --hermes-home")
    for s in SKILLS:
        if not os.path.isfile(os.path.join(SKILLS_SRC, s, "SKILL.md")):
            problems.append(f"skill {s} missing in {SKILLS_SRC}")
    if compact and not os.path.isfile(os.path.join(HERE, "skills_variants", "mumpitz-studio-compact", "SKILL.md")):
        problems.append(f"the short studio skill is missing: {os.path.join(HERE, 'skills_variants', 'mumpitz-studio-compact', 'SKILL.md')}")
    # an update keeps the ComfyUI the earlier setup saved in the films folder (no "do you have ComfyUI" again)
    if prev and not a.comfyui and not a.new_comfyui and a.films and a.films != "default":
        _kc = comfy_for_nodes(None, os.path.abspath(a.films))
        if _kc:
            a.comfyui = _kc
            kept.append(f"ComfyUI folder {fwd(_kc)}")
            plan["kept_from_earlier_install"] = kept
            plan["update_note"] = ("This is an update: it keeps your " + ", your ".join(
                [k for pre in ("films folder", "ComfyUI folder", "ComfyUI port") for k in kept if k.startswith(pre)]) + " from the earlier install.")
    # ComfyUI: an existing one (checked) or a clean one (the official portable for this machine, set up in the user's folder)
    cinfo, csay, casset = None, [], None
    if a.comfyui:
        cinfo = find_comfy(a.comfyui)
        csay, _ = comfy_verdict(cinfo, m)
        port_given = port_flag or bool(prev.get("comfy_port"))       # the existing entry's port counts as given
        ours = _running_comfy(cinfo.get("comfyui_folder") or a.comfyui)
        if port_given and any(s_["port"] == a.comfy_port and s_["mine"] for s_ in ours):
            ours = [s_ for s_ in ours if s_["port"] == a.comfy_port or not s_["mine"]]   # the given port runs from this folder
        for o in OTHER_COMFY:          # never offered, never used
            if port_given and o["port"] == a.comfy_port:
                problems.append(f"Port {a.comfy_port} is served by a ComfyUI " + (f"from another folder ({o['folder']})" if o["folder"]
                                else "whose folder could not be read") + f", not by the one in {a.comfyui}. Ask the user which port "
                                "their own ComfyUI uses, then run again with --comfy-port <that port>.")
            elif o["folder"]:
                csay = csay + [f"Another ComfyUI runs on port {o['port']} from {o['folder']}; it is not this one and is left alone."]
            else:
                csay = csay + [f"A ComfyUI runs on port {o['port']}, but its folder could not be read (process "
                               f"{o['pid'] if o['pid'] else 'unknown'}); it is not counted as this one and is left alone."]
        for srv in ours:
            if not srv["mine"]:
                problems.append(f"The ComfyUI in {a.comfyui} is running right now as another user ({srv['user']}, port {srv['port']}). "
                                "It is not this user's: never install into it or use it. Ask the user for their own ComfyUI folder, "
                                "or set up a clean one in an empty folder they make.")
            elif not (port_given and srv["port"] == a.comfy_port):
                problems.append(f"The ComfyUI in {a.comfyui} is running right now on port {srv['port']} (process "
                                f"{srv['pid'] if srv['pid'] else 'id not readable'}), and "
                                "no one gave that port. It may be serving someone or something else. Ask the user: may H3R use this "
                                f"running ComfyUI? Only on their yes, run again with --comfy-port {srv['port']}.")
            else:
                csay = csay + [f"This ComfyUI is running now on port {srv['port']}; H3R will use that server."]
        # (H3R_RENDER_PORT 8188 was written without asking or checking): a ComfyUI that is not running gets
        # its port from its own start scripts (--port N); else the plan says plainly that 8188 is assumed and asks the user.
        if not port_given and not _running_comfy(cinfo.get("comfyui_folder") or a.comfyui):
            sp = launch_port(cinfo.get("comfyui_folder") or a.comfyui)
            if sp and sp != a.comfy_port:
                a.comfy_port = sp
                csay = csay + [f"Its start script uses port {sp}; H3R will use port {sp}."]
            elif sp:
                csay = csay + [f"Its start script uses port {sp}."]
            else:
                plan["ask_port"] = (f"ComfyUI is not running, so its port could not be checked. H3R will use {a.comfy_port} (ComfyUI's "
                                    "standard). Ask the user whether they start ComfyUI on another port; if so, run again with "
                                    "--comfy-port <their port>.")
        if cinfo.get("found"):
            cinfo["models"] = scan_models(cinfo["comfyui_folder"], m)
            if cinfo["models"]:
                csay = csay + cinfo["models"]["say"]
        plan["comfyui_existing"] = cinfo
    elif a.new_comfyui:
        nf = os.path.abspath(a.new_comfyui)
        name = comfy_asset_name(m)
        if not os.path.isdir(nf):
            problems.append(f"The ComfyUI folder {nf} does not exist. Ask the user to make it (an empty folder), then run again.")
        elif find_comfy(nf).get("found"):
            problems.append(f"There is already a ComfyUI in {nf}. Use --comfyui \"{nf}\" for it, or ask for an empty folder.")
        elif not name:
            problems.append("This installer sets up a clean ComfyUI on Windows with an NVIDIA GPU only. "
                            + ("On Linux it needs a ComfyUI the user already has (0.44 or newer): ask for its folder and run again "
                               "with --comfyui \"<folder>\". If they have none, they install ComfyUI themselves (docs.comfy.org) and tell "
                               "you the folder. Do not build or install ComfyUI yourself (a fresh-user test: a hand-built ComfyUI skipped "
                               "every size, version and yes check)." if sys.platform.startswith("linux") else
                               "Here: follow PACK/workflows/AGENT_INSTALL.md section 1 with the user."))
        else:
            try:
                casset = comfy_release_asset(name)
            except Exception as e:  # noqa: BLE001
                problems.append(f"Could not read the ComfyUI releases from GitHub ({type(e).__name__}); check the internet connection.")
            if casset and not casset.get("sha256"):
                problems.append(f"GitHub gives no sha256 for {name}, so the download can't be verified. Ask the user to download it "
                                f"by hand from {casset['url']} and unpack it into {nf}; then run again with --comfyui \"{nf}\".")
                casset = None
            if casset:
                plan["comfyui_download"] = casset
                csay = [f"A clean ComfyUI will be set up in {nf}: the official {name} ({casset['tag']}, "
                        f"{round(casset['bytes'] / 1e9, 1)} GB) from github.com/Comfy-Org/ComfyUI, checked by size and sha256, "
                        "then unpacked there. You start it yourself afterwards."]
            elif not any("GitHub" in x for x in problems):
                problems.append(f"{name} is not in the latest ComfyUI release; follow PACK/workflows/AGENT_INSTALL.md section 1.")
    env_default = os.path.abspath(a.env) == os.path.abspath(os.path.join(local_data_dir(), "h3r_env"))
    env_say = ("(about 6 GB; the voices' own environment, about 6 GB more, goes next to it: about "
               "12 GB together)" if voice_env else "(about 6 GB)")
    # measured on a Linux install: h3r_env 6.1 GB, h3r_voice_env 5.6 GB (the plan said about 3 GB each)
    _new_envs = (0 if os.path.isfile(env_python(os.path.abspath(a.env))) else 1) + \
                (1 if voice_env and not os.path.isfile(env_python(voice_env)) else 0)
    if _new_envs:
        _d = os.path.abspath(a.env)
        while _d and not os.path.isdir(_d) and os.path.dirname(_d) != _d:
            _d = os.path.dirname(_d)
        try:
            _free = shutil.disk_usage(_d).free / 2 ** 30
        except OSError:
            _free = None
        _need = ENV_NEED_GB * _new_envs + 2
        plan["env_disk"] = {"folder": _d, "free_gb": None if _free is None else round(_free, 1), "needed_gb": _need}
        if _free is not None and _free < _need:
            problems.append(f"The Python environments need about {_need} GB on the drive of {_d}, but only {_free:.1f} GB are free. "
                            "Ask the user to free space there or to name another folder for them (--env \"<folder>/h3r_env\").")
    # One question each, in the user's words, with exactly what to do with the answer (short for local LLMs).
    q = []
    if not (a.comfyui or a.new_comfyui):
        q.append({"ask": "Do you already have ComfyUI on this computer, or should I set up a clean one for H3R?",
                  "then": "existing: ask for its folder and add --comfyui \"<folder>\". clean: ask them to make an empty folder for "
                          "it, tell you the path, and add --new-comfyui \"<folder>\""})
    if films_mismatch:
        q.append({"ask": f"Your films are in \"{films_mismatch[0]}\" from the earlier install; this run names \"{films_mismatch[1]}\". "
                         "Keep the earlier folder, or use the new one from now on?",
                  "then": f"keep: --films \"{films_mismatch[0]}\". the new one, in the user's own words: add --new-films"})
        problems.append(f"The films folder given (\"{films_mismatch[1]}\") is not the one of the earlier install "
                        f"(\"{films_mismatch[0]}\"). Nothing was changed. Ask the user in plain text which one to use and wait for "
                        "their own answer; never pick one yourself.")
    elif films_gone:
        q.append({"ask": f"Your films folder from the earlier install, {films_gone}, is not there any more. Was it moved or renamed "
                         "(then tell me where it is now), or should your films start in a new folder, "
                         f"{_projects().default_home()}?",
                  "then": "moved: add --films \"<its new path>\". new folder: add --films default"})
    elif not a.films:
        q.append({"ask": f"Your films will go into {_projects().default_home()} (a Projects folder for the movies, _studio for "
                         "the studio's own files). OK, or would you like another folder?",
                  "then": "OK: add --films default. Another folder: ask them to make it, tell you the path, then add --films "
                          "\"<that path>\""})
    if synced(a.env):
        q.append({"ask": f"I'll put the agent's Python environment {env_say} in {os.path.abspath(a.env)}. That folder is synced, "
                         "so it would also be copied to your other computers. Keep it there, or use another folder?",
                  "then": "keep: nothing to add. another folder: ask for its path and add --env \"<that folder>/h3r_env\""})
    elif env_default and not prev.get("env"):
        q.append({"ask": f"I'll put the agent's Python environment {env_say} in {os.path.abspath(a.env)}. Is that OK?",
                  "then": "yes: nothing to add. no: ask them to make a folder for it and add --env \"<that folder>/h3r_env\""})
    manual = manual_downloads()
    if manual:
        plan["manual_downloads"] = manual
    _man = ("" if not manual else " " + " ".join(
        f"One file it cannot fetch, because the site needs your login: {x['file']} ({x['gb']} GB, {x['for']}" + (", optional" if
        x["optional"] else "") + f"); download it yourself from {x['page']} into ComfyUI's models/{x['folder']} folder." for x in manual))
    if not a.allow_downloads:
        q.append({"ask": ("Downloads are switched off for this install. Switch them on? The setup agent still asks before each file."
                          if prev else "May the setup agent download the models for you? It still asks before each file.") + _man,
                  "then": "yes: add --allow-downloads. no: nothing to add"})
    if m.get("gpu") and m.get("vram_gb") is None and not m.get("unified_memory"):
        q.append({"ask": "Does your computer have unified memory (like DGX Spark) or a graphics card with 80 GB or more?",
                  "then": "yes: add --keep-llm never. no or not sure: nothing to add"})
    if not m["ffmpeg"]:
        q.append({"ask": ("ffmpeg is not on this computer yet (it cuts and joins the clips). After this install the setup agent "
                          "offers to install it, with its size and licence, after your yes. Fine?"),
                  "then": "nothing to add (the setup agent's doctor offers ffmpeg_setup)"})
    if plan.get("ask_port"):
        q.append({"ask": plan["ask_port"], "then": "another port: add --comfy-port <port>. the standard one: nothing to add"})
    plan["ask_user"] = q
    HOW_TO_ASK = ("Ask each question in plain text in your reply, one per message, never with a picker or choice tool, "
                  "and wait for the user's own answer. A question with no answer (timed out) is never a yes: stop and wait. "
                  "Folders exactly as the user gave them, in double quotes on the command line.")
    if q:
        plan["how_to_ask"] = HOW_TO_ASK
    plan["comfyui_note"] = ("Part 2: recommend comfyui.build with its link and reason; if the user already has a ComfyUI, check it is "
                            "this kind (on Windows on Arm: the ARM64 one) and at least comfyui.min_version.")
    if not a.yes or problems:
        # Local LLMs follow short, ordered instructions best: the first keys say exactly what to do next.
        c = plan["comfyui"]
        try:
            _ctext0 = open(cfg, encoding="utf-8-sig").read() if os.path.isfile(cfg) else ""
        except OSError:
            _ctext0 = ""
        est0 = entries_status(_ctext0)
        # (An update's plan read like a new install): an update opens with one headline and leaves out
        # what does not change
        update = bool(prev) and not (est0["foreign"] and not est0["repoint"] and not est0["ok"])
        if update:
            new_v = pack_studio_version() or "?"
            old_v = next((pack_studio_version(os.path.join(x["from"])) for x in est0["repoint"]), None) or (new_v if est0["ok"] else None)
            # the build numbers decide; the user sees the release name ("1"), never a build number
            new_r = pack_studio_release() or "the new version"
            old_r = next((pack_studio_release(os.path.join(x["from"])) for x in est0["repoint"]), None) if old_v != new_v else new_r
            plan["update_from"], plan["update_to"] = (old_r or "an earlier test version") if old_v else None, new_r
            plan["update_from_build"], plan["update_to_build"] = old_v, new_v
            say = [(f"This is an update from {'Mumpitz Studio ' + old_r if old_r else 'an earlier test version of Mumpitz Studio'} to "
                    f"{new_r}" if old_v and old_v != new_v else
                    f"This installs Mumpitz Studio {new_r} again over your install" if old_v else
                    f"This is an update to Mumpitz Studio {new_r}") + ": your films, ComfyUI, port and Python environments stay; "
                   "only what is listed below changes."]
            if not plan.get("env_exists") or plan.get("env_change"):
                say.append(f"The agent's Python environment goes to {plan['python_env']} (about 6 GB of packages).")
            elif not a.no_packages and not env_req_same(os.path.abspath(a.env), req_stamp(torch_spec, torch_idx, pk)):
                # said plainly, with the size; 'downloads off' is about models
                say.append("The agent's Python environment stays, but its packages are checked and installed where they are "
                           "missing or changed (torch and the studio's packages: up to about 6 GB from the Python package "
                           "servers, nothing when they are already there)."
                           + ("" if a.allow_downloads else " 'Downloads off' covers models only; these packages still come "
                                                           "from the package servers."))
            if not est0["repoint"] and not est0["ok"]:
                say.append(f"Hermes gets the studio's entries in {cfg} (a backup is made first) and the H3R skills.")
            else:
                say.append("The H3R skills are updated.")
        else:
            say = [f"Your computer: {m['os']} on {m['cpu']}, GPU: {m['gpu'] or 'no NVIDIA GPU found'}.",
                   f"ComfyUI for this computer: {c.get('build') or 'none (see why)'}. {c['why']}",
                   f"The agent's Python environment goes to {plan['python_env']} (about 6 GB of packages).",
                   f"Your films go to {films or '(not chosen yet)'}.",
                   f"Hermes gets two new entries in {cfg} (a backup is made first) and the H3R skills."]
        if kept:
            say.append("Kept from your earlier install: " + "; ".join(kept) + ".")
        if plan.get("env_change"):
            say.append(plan["env_change"])
        if plan.get("hermes_profile"):
            say.append(f"Your earlier install is in the Hermes profile '{in_profile}'; this updates that one.")
        try:
            _ctext = open(cfg, encoding="utf-8-sig").read() if os.path.isfile(cfg) else ""
        except OSError:
            _ctext = ""
        est = entries_status(_ctext)
        if est["repoint"]:
            plan["entries_repoint"] = est["repoint"]
            olds = sorted({x["from"] for x in est["repoint"]})
            say.append(f"Your studio entries in Hermes now start the pack in {', '.join(olds)}; the update points them at {fwd(HERE)} "
                       "(config.yaml is backed up first; your settings in them stay).")
        foreign_open = [x for x in est["foreign"] if x["entry"] not in (a.replace_entry or [])]
        for x in foreign_open:
            plan["ask_user"].append({"ask": f"Hermes already has an entry named {x['entry']} that this installer did not write (it "
                                            f"starts: {x['starts']}). Replace it with the studio's own entry? (config.yaml is backed "
                                            "up first)",
                                     "then": f"yes: add --replace-entry {x['entry']}. no: stop here; nothing is changed, and do not "
                                             "run the installer again to ask the same"})
        if foreign_open:
            plan["entries_foreign"] = foreign_open
        tools_home_n = os.path.normcase(os.path.abspath(os.path.expanduser(tools_home))) if tools_home else None
        try:
            gw = gateway_homes()
        except Exception:  # noqa: BLE001
            gw = set()
        if os.path.normcase(os.path.abspath(home)) in gw and os.path.normcase(os.path.abspath(home)) != tools_home_n:
            plan["gateway_note"] = (f"Heads-up: the Hermes in {home} is running right now for other chats. Mumpitz Studio will appear "
                                    "there too. If that is not where you want it, say so and nothing is changed.")
            say.append(plan["gateway_note"])
        if m.get("gpu") and not update:
            say.append(f"Graphics memory: {'shared with the system (unified)' if m.get('unified_memory') else str(m.get('vram_gb')) + ' GB'}"
                       f" - {llm_render_line(a.keep_llm)}")
        # third-party node packs: listed with their licences before any yes
        croot = (comfy_for_nodes(a.comfyui, films) if (a.comfyui or films) else None)
        tp = third_party_plan(croot, m) if croot else None
        if tp and tp["missing"]:
            plan["node_packs_missing"] = [{"pack": x["pack"], "license": x.get("license"), "source": f"https://github.com/{x['repo']}",
                                           "commit": x["commit"][:12], **({"note": x["license_note"]} if x.get("license_note") else {})}
                                          for x in tp["missing"]]
            say.append("ComfyUI lacks node packs the workflows use: " + "; ".join(f"{x['pack']} ({x.get('license', '?')})"
                                                                              for x in tp["missing"]) + ".")
            if not getattr(a, "install_node_packs", False):
                plan["ask_user"].append({"ask": "ComfyUI lacks node packs the workflows use: "
                                                + "; ".join(f"{x['pack']} ({x.get('license', '?')})" for x in tp["missing"])
                                                + ". Shall I install them (the tested versions from GitHub, plus their Python "
                                                "packages into ComfyUI's own Python)?",
                                         "then": "yes: add --install-node-packs. no: nothing to add"})
        elif a.new_comfyui and casset:
            plan["node_packs_missing"] = [{"pack": x["pack"], "license": x.get("license"), "source": f"https://github.com/{x['repo']}"}
                                          for x in third_party_list()
                                          if not (x.get("only_if") == "nvidia_x64" and not (m.get("gpu") and m.get("cpu") != "arm64"))]
            say.append("The clean ComfyUI then gets the node packs the workflows use (tested versions from GitHub): "
                       + "; ".join(f"{x['pack']} ({x['license']})" for x in plan["node_packs_missing"]) + ".")
        sk = scan_skills(home)
        plan["skills_found"] = sk
        chg = changed_installed_skills(home)
        if chg:                                          # said before the update, not only "older skill moved" after it
            plan["skills_changed_here"] = chg
            say.append("The installed skill" + ("s " if len(chg) > 1 else " ") + ", ".join(chg) + (" were" if len(chg) > 1 else
                       " was") + " changed on this computer (by you or the agent). The update replaces "
                       + ("them" if len(chg) > 1 else "it") + " with the new version and keeps the changed copy in the backups "
                       "folder, so nothing is lost; anything still needed from it can be added again afterwards.")
        if sk["stale"]:
            say.append("Old copies of the H3R skills (" + ", ".join(x["folder"] for x in sk["stale"]) + ") are moved to a backup, "
                       "so each skill is there once.")
        for x in sk["edited"] + sk["rivals"]:
            say.append(f"Another skill about H3R is installed: {x['folder']} ({x['name']}: {x['description'][:90]}). It may compete "
                       "with the H3R skills. Do you want it moved to a backup? (nothing is deleted)")
            plan["ask_user"].append({"ask": f"Another skill about H3R is installed in Hermes: {x['folder']} ({x['name']}). It may "
                                            "compete with the H3R skills. Move it to a backup? (nothing is deleted)",
                                     "then": f"yes: add --move-skill \"{x['folder']}\". no: nothing to add"})
        try:                                             # a slow chat model reload after each render, as a choice
            cur_at = compress_at_of(open(os.path.join(home, "config.yaml"), encoding="utf-8").read())
        except OSError:
            cur_at = None
        if a.compress_at:
            plan["compress_at"] = a.compress_at
            say.append(f"Hermes will shorten long chats from {a.compress_at} tokens on (compression.threshold_tokens in "
                       "config.yaml, backed up first).")
        elif cur_at is None:
            split = chat_model_split(home)
            if split:
                say.append(f"Part of the chat model runs on the processor ({split[0]} of {split[1]} GB on the card). Each render "
                           "takes it off the card, and when it comes back it reads the whole chat again at processor speed (minutes "
                           f"for a long chat). Hermes can shorten long chats earlier, from {COMPRESS_AT_SUGGEST} tokens on, so a "
                           "reload reads less; older parts of the chat are then kept as a summary.")
                plan["ask_user"].append({"ask": f"Part of the chat model runs on the processor ({split[0]} of {split[1]} GB on the "
                                                "card), so after each render it reads the whole chat again slowly. Shall Hermes "
                                                f"shorten long chats from {COMPRESS_AT_SUGGEST} tokens on (older parts are kept as "
                                                "a summary)?",
                                         "then": f"yes: add --compress-at {COMPRESS_AT_SUGGEST}. no: nothing to add"})
        if not a.no_packages:
            say += [n for n in pk_notes if "Windows on Arm" in n or "No NVIDIA" in n]
        if voice_env and not (update and os.path.isfile(env_python(voice_env))):
            say.append((f"The voices get their own Python environment in {voice_env} (about 6 GB of packages). "
                        + " ".join(plan["voices"]["notes"])).strip())
        say += csay
        say = list(dict.fromkeys(say))                   # no line twice ("This ComfyUI is running now ..." came twice)
        # (A chat: the user said "keep them" three times; the agent showed its own plan line "the entries stay" while the command
        # replaced them.) The plan states every decision first, made from the options themselves.
        _cl = next((x for x in say if x.startswith("A clean ComfyUI will be set up in ")), None)
        will = will_lines(a, est, plan, cfg, home, update, voice_env, comfy_line=_cl,
                          pk_download=not a.no_packages and not env_req_same(os.path.abspath(a.env), req_stamp(torch_spec, torch_idx, pk)))
        plan["decisions"] = will
        # each thing once: what a WILL line already says (the Hermes entries, the skills, the environments' folders, the clean
        # ComfyUI) is left out of the plain lines
        _wtxt = " ".join(will)
        _dup = (("Hermes gets two new entries in ", "Hermes gets the studio's entries in ", "The H3R skills are updated.")
                + (("The agent's Python environment goes to ",) if "for the agent's environment into" in _wtxt else ())
                + (("A clean ComfyUI will be set up in ", "ComfyUI for this computer: ") if _cl else ()))
        _vprefix = f"The voices get their own Python environment in {voice_env} (about 6 GB of packages)."
        _say = []
        for x in say:
            if x.startswith(_dup):
                continue
            if voice_env and x.startswith(_vprefix) and "for the voices' environment into" in _wtxt:
                x = x[len(_vprefix):].strip()            # its notes stay, the folder and size are in the WILL line
                if not x:
                    continue
            _say.append(x)
        say = _say
        _head = ["- " + say[0]] if update and say else []          # an update keeps its headline as the plan's first line
        # (questions first, one per run): an answer that adds no option ("yes, that folder is fine") is passed back as
        # --answered <key>, so the same question is not asked again; another wording or other options = a new key
        import hashlib as _hl
        for _q in plan["ask_user"]:
            _q["key"] = _hl.sha1(str(_q.get("ask")).encode("utf-8")).hexdigest()[:6]
            _q["then"] = str(_q.get("then") or "").replace("nothing to add", f"add --answered {_q['key']}")
            if "--answered" not in _q["then"] and "stop here" not in _q["then"]:
                _q["then"] += f". An answer that needs none of these options: add --answered {_q['key']}"
        plan["ask_user"] = [_q for _q in plan["ask_user"] if _q["key"] not in (a.answered or [])]
        asking = bool(plan["ask_user"]) and not problems and not fixes
        ready = not problems and not fixes and not foreign_open and not plan["ask_user"]
        yes_line = "Shall I install this? Reply yes to start; anything you want changed, tell me first."
        plan_text = show_path("\n".join(_head + ["- " + x for x in will] + ["- " + x for x in say[len(_head):]]))
        if ready:
            ready = bool(make_confirm(home, _confirm_core(a, home), plan_text))
        if ready:
            plan_text += "\n\n" + yes_line
        if plan["ask_user"]:                             # questions added after the first ones (node packs, chat length, ...)
            plan["how_to_ask"] = HOW_TO_ASK
        _n = len(plan["ask_user"])
        out = {"DO_THIS_NOW": ("For each item in fixes: say its ask to the user and wait. On yes: run its run command, then its "
                               "check, then its then command. On no: stop." if fixes else
                               "Tell the user each line of problems in plain words and stop. Run this script again when they say it's fixed."
                               if problems else
                               # (A test: the whole plan was shown again after every answer, five times for four questions.) Questions
                               # first; the plan comes once, when nothing is left to ask.
                               ("Do not show a plan yet. Ask the user next_question.ask as plain text in your own message (no picker "
                                "or choice tool), add nothing but one short line on why you ask if it helps, and wait for their own "
                                "answer. Then run the same command again (no --yes) with the option its 'then' names. "
                                + (f"About {_n} questions are left; " if _n > 1 else "This is the last question; ")
                                + "the full plan comes once, after the last answer." if asking else
                                "1. Show plan_for_user to the user word for word, with nothing added or removed, in your own chat "
                                "message as plain text: no summary, no rewording, never inside a picker, menu or choice tool (those "
                                "time out and the user never reads the plan). It ends with the question whether to install. "
                                "2. Wait for the user's own answer. A change they ask for: run the same command again (no --yes) with "
                                "it and show the new plan. 3. " + YES_NEXT)),
               "problems": [show_path(x) for x in problems],
               "fixes": show_paths(fixes),
               **({"next_question": show_paths(plan["ask_user"][:1])[0], "questions_left": _n} if asking else
                  {"say_to_user": [show_path(x) for x in say[:len(_head)] + will + say[len(_head):]] + ([yes_line] if ready else []),
                   "plan_for_user": plan_text, "plan_rule": PLAN_RULE,
                   "questions": show_paths(plan["ask_user"])}),
               **({} if asking else {"details": plan})}
        print(json.dumps(out, indent=1))
        return 1 if problems else 0
    core = _confirm_core(a, home)
    job = job_state(home)
    if not a.job_child and job and job.get("core") == core and job.get("state") == "running":
        print(json.dumps({"state": "running", "step": job.get("step"), "ok": True, "status_command": _status_cmd(),
                          "DO_THIS_NOW": "This plan is already being installed in the background. Do not start it again: run "
                                         "status_command about every two minutes and tell the user the step."}, indent=1))
        return 0
    why = check_confirm(home, core, a.confirm)
    if why and job and job.get("core") == core and job.get("state") in ("done", "failed"):
        print(json.dumps({**status_answer(home), "note": "this plan was already installed; its result is above"}, indent=1))
        return 0 if job.get("state") == "done" else 1
    if why:
        print(json.dumps({"DO_THIS_NOW": "Stop. Run the same command without --yes, show the user the plan, and wait for THEIR own "
                                         "yes. No reply or an automatic answer is not a yes.",
                          "problems": [f"--yes refused: {why}. The installer runs only after the user said yes to the plan in their "
                                       "own reply."], "ok": False}, indent=1))
        return 1
    # (The env build timed out inside one tool call and the one-time confirmation was gone): the plan stays confirmed
    # until this plan has finished; a chat (no terminal) gets the install as a background job it checks with --status
    long_steps = (not a.no_packages or bool(voice_env) or bool(casset)
                  or os.environ.get("H3R_INSTALL_BACKGROUND") == "1")      # the switch: tests of the background job
    if long_steps and not a.job_child and not a.foreground and not _interactive():
        _envs_there = (os.path.isfile(py) and (not voice_env or os.path.isfile(env_python(voice_env)))   # an update
                       and (a.no_packages or env_req_same(os.path.abspath(a.env), req_stamp(torch_spec, torch_idx, pk))))
        rec = start_job(home, core)
        print(json.dumps({"state": "running", "ok": True, "pid": rec["pid"], "status_command": _status_cmd(),
                          "tell_user": ("The update has started in the background. The Python environments are there already; "
                                        "checking their packages usually takes a few minutes. I'll keep you posted." if _envs_there else
                                        "The install has started in the background. Building the Python environments takes about "
                                        "15 to 45 minutes; I'll keep you posted."),
                          "DO_THIS_NOW": "Tell the user tell_user. Then run status_command about every two minutes, say its step in "
                                         "one line, and when its state is done act on its result. If it says interrupted, ask the "
                                         "user to reply 'continue' and run this same command again."}, indent=1))
        return 0
    if a.job_child:
        _JOB["path"] = _job_path(home)
        _job_step("started")

    done = []
    # 1 + 2: environment and packages
    _job_step("agent environment")
    force = repair_env(a.env, done)                     # a half-built environment is repaired, never trusted
    if not os.path.isfile(py):
        subprocess.run([sys.executable, "-m", "venv", os.path.abspath(a.env)], check=True)
        done.append("made the Python environment")
    _stamp = req_stamp(torch_spec, torch_idx, pk)
    if not a.no_packages and not force and os.path.isfile(py) and env_req_same(os.path.abspath(a.env), _stamp):
        done.append("the agent environment already has this package set: nothing installed")
    elif not a.no_packages:
        steps = ([("repair", [py, "-m", "pip", "install", "--force-reinstall", "--no-deps", *force])] if force else [])
        for label, cmd in steps + [("torch", [py, "-m", "pip", "install", torch_spec, "--index-url", torch_idx]),
                                   ("packages", [py, "-m", "pip", "install", *pk])]:
            _job_step(f"agent environment: {label}")
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode != 0:
                tail = r.stdout[-1500:] + r.stderr[-1500:]
                net = re.search(r"getaddrinfo failed|NameResolutionError|NewConnectionError|unreachable network|timed out|"
                                r"Temporary failure in name resolution|ConnectTimeout|SSLError|ProxyError", tail, re.I)
                err = (f"pip install ({label}) failed: this computer could not reach the package server (no internet connection, "
                       "or a proxy/firewall blocks it). Ask the user to check the connection, then run the SAME command again "
                       "(safe: what is done stays done)." if net else
                       f"pip install ({label}) failed; show the user the last ERROR line of pip_output.")
                print(json.dumps({"done": done, "pip_output": tail, "ok": False,
                                  "error": err + " config.yaml and skills are not changed yet."}, indent=1))
                return 1
        done.append(f"installed {torch_spec} from {torch_idx} and " + ", ".join(pk) + (" | " + " ".join(pk_notes) if pk_notes else ""))
        mark_env_ok(os.path.abspath(a.env), "agent", req=_stamp)
    _job_step("Hermes settings and skills")
    # 3: Hermes config
    text = open(cfg, encoding="utf-8").read() if os.path.isfile(cfg) else ""
    text0 = text
    blk = server_block(py, films, a.comfy_port, a.allow_downloads, a.keep_llm, env_python(voice_env) if voice_env else None,
                       compact=compact, hermes_home=home)
    text, rnotes = replace_foreign(text, a.replace_entry, blk)        # only entries the user agreed to replace
    new, note = patch_config(text, blk)
    if new == text:                                  # entries already there: only the compact switch follows this run
        new, pnotes = repoint_entries(new, py)       # entries of an earlier pack folder start this pack now
        if pnotes or rnotes:
            note = "; ".join(rnotes + pnotes) + "; other entry settings kept"
        new, note2 = set_studio_env(new, "H3R_COMPACT", "1" if compact else None)     # on top of the repoint
        if note2:
            note += "; " + note2
        new, note6 = update_keep_llm(new, a.keep_llm, llm_change)     # an explicit --keep-llm updates the entry
        if note6:
            note += "; " + note6
        for ent in ("mumpitz-studio", "mumpitz-setup"):     # an existing install also gets its Hermes home (profiles)
            new, note4 = set_studio_env(new, "HERMES_HOME", fwd(home), entry=ent)
            if note4:
                note += "; " + note4
    new, note3 = drop_old_connect_timeout(new)
    if note3:
        note += "; " + note3
    if getattr(a, "compress_at", None):                  # the user's choice in the plan
        new, note7 = set_compress_at(new, a.compress_at)
        if note7:
            note += "; " + note7
    cap = hermes_tool_cap(new)                       # a Hermes that cuts tool calls at 420 s -> long renders go to the background
    new, note5 = set_studio_env(new, "H3R_TOOL_CAP_S", str(int(cap)) if cap else None)
    if note5:
        note += "; " + note5
    if cap:
        note += f"; this Hermes ends a tool call after {int(cap)} s: renders that take longer run in the background by themselves"
    config_changed = new != text0
    if config_changed:
        if os.path.isfile(cfg):
            bak = f"{cfg}.before_mumpitz_{STAMP}"
            shutil.copy2(cfg, bak)
            done.append(f"backup of config.yaml: {bak}")
        with open(cfg, "w", encoding="utf-8", newline="") as f:
            f.write(new)
    done.append("config.yaml: " + note)
    est = entries_status(new)                      # skills and code change together or not at all
    if est["foreign"] or est["repoint"]:
        print(json.dumps({"done": done, "entries": est, "ok": False,
                          "error": "The Hermes entries do not start this pack (" + "; ".join(
                              [f"{x['entry']} is not this installer's" for x in est["foreign"]]
                              + [f"{x['entry']} starts {x['from']}" for x in est["repoint"]])
                          + "). The skills were NOT updated, so skills and studio stay one version. Show the user this; run the plan "
                            "again (without --yes) to see what to do."}, indent=1))
        return 1
    # 4: skills
    dst_root = os.path.join(home, "skills", SKILL_DIR)
    skills_changed = False
    old_dirs = os.path.join(home, "skills")                # backups that older installers left inside the skills folder
    for d in (sorted(os.listdir(old_dirs)) if os.path.isdir(old_dirs) else []):
        if d.startswith("_h3r_prev_"):
            to = os.path.join(home, BACKUPS, d)
            if not os.path.exists(to):
                os.makedirs(os.path.dirname(to), exist_ok=True)
                shutil.move(os.path.join(old_dirs, d), to)
                done.append(f"old skill backup {d} moved out of the skills folder to {to} (Hermes would load it as a skill)")
    sk = scan_skills(home)
    for it in sk["stale"]:
        # a hand copy (the script's manual way), the old h3r-studio-compact folder or skills/h3r/ of an older install
        to = os.path.join(home, BACKUPS, f"old_skill_folders_{STAMP}", it["folder"])
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.move(it["path"], to)
        done.append(f"old copy of {it['name']} ({it['folder']}) moved to {to}: the installed copy in skills/{SKILL_DIR} replaces it")
    old_cat = os.path.join(home, "skills", "h3r")         # the skills folder of an older install, empty now
    if os.path.isdir(old_cat) and not os.listdir(old_cat):
        os.rmdir(old_cat)
        done.append("the empty old skills folder skills/h3r was removed (its skills are now in skills/" + SKILL_DIR + ")")
    for it in sk["edited"]:
        done.append(f"WARNING: {it['folder']} is a changed copy of {it['name']}; it is left as it is, but Hermes sees the skill twice. "
                    "Ask the user whether to move it to a backup (run again with --move-skill \"" + it["folder"] + "\").")
    for f in a.move_skill or []:
        it = next((x for x in sk["rivals"] + sk["edited"] if os.path.normcase(x["folder"]) == os.path.normcase(f)), None)
        if not it:
            done.append(f"--move-skill {f}: not one of the listed H3R-related skills; nothing moved")
            continue
        to = os.path.join(home, BACKUPS, f"moved_skills_{STAMP}", it["folder"])
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.move(it["path"], to)
        done.append(f"skill {it['folder']} moved to {to} (the user's choice; nothing deleted)")
    left = [x for x in sk["rivals"] if x["folder"] not in (a.move_skill or [])]
    if left:
        done.append("other skills about H3R that may compete with mumpitz-setup / mumpitz-studio: " + ", ".join(
            f"{x['folder']} ({x['name']})" for x in left) + ". Ask the user whether to move them to a backup (--move-skill <folder>).")
    chg = changed_installed_skills(home)
    for s in SKILLS:
        dst, src = os.path.join(dst_root, s), os.path.join(SKILLS_SRC, s)
        if s == "mumpitz-studio" and compact:                  # the short studio skill, under the same name
            src = os.path.join(HERE, "skills_variants", "mumpitz-studio-compact")   # outside skills/: a hand copy of skills/ never gets two mumpitz-studio
        if os.path.exists(dst):
            if _same_tree(src, dst):
                continue                                  # unchanged: no copy, no backup
            # outside Hermes' skills folder: a backup in there would be loaded as a second, older skill
            prev = os.path.join(home, BACKUPS, f"skills_{STAMP}", s)
            os.makedirs(os.path.dirname(prev), exist_ok=True)
            shutil.move(dst, prev)
            if s in chg:                                  # tell the user their / the agent's changes are kept there
                done.append(f"NOTE for the user: the skill {s} had been changed on this computer; the new version replaces it and "
                            f"the changed copy is kept at {prev}")
            else:
                done.append(f"older skill {s} moved to {prev}")
        shutil.copytree(src, dst)
        skills_changed = True
    done.append(f"skills copied to {dst_root}" if skills_changed else f"skills in {dst_root} already up to date")
    # 5: check
    env = {"H3R_STUDIO_HOME": films, "H3R_RENDER_PORT": str(a.comfy_port)}
    checks = {}
    for n in ("mumpitz-setup", "mumpitz-studio"):   # start what config.yaml starts (not just this pack's files)
        e = entry_info(new, n)
        if e and e["ours"] and e["command"]:
            checks[n] = mcp_check(e["command"], None, {**env, **e["env"]}, args=[x for x in e["args"] if x != "--live"])
            checks[n]["starts"] = fwd(e["script"])
        else:
            checks[n] = mcp_check(py, os.path.join(HERE, _OUR_FILES[n]), env)
    want = pack_studio_version()
    got = checks["mumpitz-studio"].get("version")
    if want and checks["mumpitz-studio"].get("ok") and got != want:
        checks["mumpitz-studio"].update(ok=False, build_started=got, build_pack=want,     # no build number in the text
                                        error="the studio Hermes starts is another version than this pack's: the entry in "
                                              "config.yaml starts another studio. Show the user this.")
    servers_ok = all(c["ok"] for c in checks.values())
    manual = note.startswith("NOT CHANGED")
    ok = servers_ok and not manual
    # 6: voices (after the agent setup: a failed voice install never blocks the rest; the studio finds h3r_voice_env next to its
    # own environment, so an older config.yaml without H3R_QTTS_PY works too)
    voices = None
    if voice_env:
        try:
            voices = install_voices(voice_env, m, done)
        except Exception as e:  # noqa: BLE001
            voices = {"ok": False, "env": voice_env, "error": f"{type(e).__name__}: {e}; run the same command again"}
    # 6b: the pack's ComfyUI node folders (report; copy only with --update-nodes)
    try:
        nodes = node_step(a, films, done, _interactive())
    except Exception as e:  # noqa: BLE001
        nodes = {"ok": False, "note": f"node step failed: {type(e).__name__}: {e}"}
    # 7: ComfyUI (last: a slow or failed download never blocks the agent setup)
    comfy = None
    if casset:
        _job_step("ComfyUI")
        try:
            comfy = install_comfy(os.path.abspath(a.new_comfyui), casset, done)
        except Exception as e:  # noqa: BLE001
            comfy = {"ok": False, "error": f"{type(e).__name__}: {e}; run again to resume"}
    elif cinfo:
        comfy = {"ok": comfy_verdict(cinfo, m)[1], **cinfo}
    _had_choices = bool(films) and os.path.isfile(os.path.join(films, "_studio", "h3r_setup_choices.json"))
    if comfy is not None and films:
        os.makedirs(os.path.join(films, "_studio"), exist_ok=True)
        with open(os.path.join(films, "_studio", "h3r_setup_choices.json"), "w", encoding="utf-8") as f:   # read again in part 2
            json.dump({"comfyui": "clean" if casset else "existing", **{k: v for k, v in comfy.items() if k != "ok"}}, f, indent=1)
    if casset and comfy is not None and comfy.get("ok") and films:
        try:                                              # the clean ComfyUI exists only now: its node folders come in this run
            nodes = node_step(a, films, done, False, fresh=True)
        except Exception as e:  # noqa: BLE001
            nodes = {"ok": False, "note": f"node step failed: {type(e).__name__}: {e}"}
    packs = None
    try:                                                  # third-party node packs (a clean ComfyUI has none and no Manager)
        packs = node_packs_step(a, films, m, done, fresh=bool(casset and comfy is not None and comfy.get("ok")))
    except Exception as e:  # noqa: BLE001
        packs = {"ok": False, "note": f"node pack step failed: {type(e).__name__}: {e}"}
    if not ok:
        nxt = ("config.yaml was not changed: show the user the note above and the two entries in SETUP.md to add by hand."
               if manual else "A server did not answer: show the user server_check.error.")
    else:
        steps = []
        if voices is not None and not voices.get("ok"):
            steps.append("Voices: show the user voices.error (spoken lines wait; everything else works).")
        if packs and packs.get("ask_user"):
            steps.append("Node packs: ask the user node_packs.ask_user; after a yes run the same command with --install-node-packs --yes.")
        elif packs and packs.get("ok") is False:
            steps.append("Node packs: show the user node_packs.results (each failed pack says what to do).")
        if comfy is not None and not comfy.get("ok"):
            steps.append("ComfyUI: show the user comfyui.error (it says what to do).")
        elif comfy is not None:
            start = (comfy.get("start_with") or [None])[0]
            steps.append("ComfyUI is ready. Ask the user to start it" + (f" (double-click {start})" if start else "") +
                         " and to tell you the address it shows. Then continue with Part 2 step 5.")
        if config_changed or skills_changed:
            # Hermes may already run the new tools (a reload); ask for a restart only when the studio still runs the old one
            _nv = pack_studio_release() or "the new version"     # what the studio's status shows
            # (A chat: after part 2 was done, a second run asked again for a restart and "continue at part 2": a loop.)
            # (A test: "Continue the Mumpitz Setup at part 2" ran this installer again: the skill never says what part 2 is)
            _cont = ("Continue the Mumpitz Setup: the install is done, go on with Step 1" if not _had_choices else
                     "Continue the Mumpitz Setup where it stopped (the install is done; do not start a step again that is done)")
            steps.insert(0, f"Call the studio's status and read its version. If it says Mumpitz Studio {_nv} and no tool answers "
                            "that the studio was updated on disk, nothing needs a restart: ask the user to start a new chat (the "
                            f"skills are read when a chat starts) and to write: {_cont}. Otherwise ask "
                            "the user to quit Hermes completely, including its background service, start it again, and then write: "
                            f"{_cont}. Don't reload or reconnect the tools yourself. Ask for this once.")
        if nodes.get("copied"):
            steps.append("Node files were updated: ask the user to restart ComfyUI.")
        elif nodes.get("changes"):
            steps.append("The H3R node folders in ComfyUI are older than the pack (nodes.changes): ask the user whether to update "
                         "them; yes = run again with --nodes-only --update-nodes --yes, then restart ComfyUI.")
        nxt = " ".join(steps) or ("The installer has nothing left to do: setup finished for this step. Say so plainly. No restart is "
                                  "needed; don't run the installer again. Go on with the next part of the guide that is not done yet.")
    # ok and next come last: they stay visible when the output is cut to its last lines
    print(json.dumps({"done": done, "server_check": checks, "voices": voices, "comfyui": comfy,
                      "nodes": {k: v for k, v in nodes.items() if k != "packs"}, "node_packs": packs, "ok": ok,
                      "setup_finished": bool(ok and nxt.startswith("The installer has nothing left to do")), "next": nxt}, indent=1))
    if ok and not a.job_child:
        try:
            os.remove(_confirm_file(home))               # foreground: used up when its plan has finished
        except OSError:
            pass
    return 0 if ok else 1


def _same_tree(a, b):
    """True when folder b has exactly the files of folder a with the same content (skills: no needless backup)."""
    for root, dirs, files in os.walk(a):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        rel = os.path.relpath(root, a)
        other = os.path.normpath(os.path.join(b, rel))
        if not os.path.isdir(other):
            return False
        theirs = {f for f in os.listdir(other) if os.path.isfile(os.path.join(other, f))}
        if set(files) != theirs:
            return False
        if any(not filecmp.cmp(os.path.join(root, f), os.path.join(other, f), shallow=False) for f in files):
            return False
    return True


if __name__ == "__main__":
    sys.exit(main())
