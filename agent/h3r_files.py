"""Files the user brings (photos, sheets, outfit pictures, place pictures, voice / audio, existing clips) for the Mumpitz Studio agent.

Rules, enforced here and not left to the model:
* the original is only read, never changed, moved or deleted; the project gets a COPY under a clean name in <movie>/input/
  (additions only: an existing name gets _v2, _v3 ...); the copy is checked byte for byte against the original
* every file is checked: type (by content, not only the extension), size, resolution / aspect / length, faces (AuraFace setup:
  YuNet detector), so the agent can explain problems in plain words
* a picture, clip or voice of a REAL person needs the user's yes that the person agreed (consent); without it nothing is imported
* formats ComfyUI cannot load are refused with the reason; a conversion (e.g. .mov -> .mp4, .m4a -> .wav, .bmp -> .png)
  happens only when the user said yes (convert=True), and only on the copy
Pure functions; mumpitz_studio_mcp.py wraps them as the import_file tool. Standard library + numpy + cv2 (the vbench venv)."""
import hashlib
import os
import traceback
import sys
import re
import shutil
import subprocess

IMAGE_OK = (".png", ".jpg", ".jpeg", ".webp")
IMAGE_CONVERT = (".bmp", ".tif", ".tiff")
IMAGE_NO = {".heic": "an iPhone HEIC photo", ".heif": "a HEIF photo", ".avif": "an AVIF picture", ".gif": "a GIF",
            ".psd": "a Photoshop file", ".raw": "a camera RAW", ".cr2": "a Canon RAW", ".nef": "a Nikon RAW", ".arw": "a Sony RAW",
            ".dng": "a DNG RAW", ".svg": "a vector drawing", ".pdf": "a PDF"}
AUDIO_OK = (".wav", ".mp3", ".flac")
AUDIO_CONVERT = (".m4a", ".aac", ".ogg", ".opus", ".wma")
VIDEO_OK = (".mp4",)
VIDEO_CONVERT = (".mov", ".webm", ".mkv", ".avi", ".m4v")
MAX_BYTES = {"image": 60 * 2 ** 20, "audio": 200 * 2 ** 20, "video": 4 * 2 ** 30}

# what each kind is for, what it must look like, and whether a real person can be in it
KINDS = {
    "photo": {"media": "image", "min_short": 512, "good_short": 1024, "faces": (1, 1), "person": True,
              "use": "identity photo for create_character (photo=...)"},
    "outfit": {"media": "image", "min_short": 512, "good_short": 1024, "faces": None, "person": True,
               "use": "outfit picture for create_character (outfit_photo=...); then the description holds no clothes"},
    "sheet": {"media": "image", "min_short": 768, "good_short": 1152, "faces": (3, 99), "aspect": (1.4, 2.2), "person": True,
              "use": "a finished character sheet (2x4 panels) for character_from_files"},
    "portraits": {"media": "image", "min_short": 768, "good_short": 1024, "faces": (2, 2), "aspect": (1.2, 2.4), "person": True,
                  "use": "a finished portrait pair (front + three-quarter side by side) for character_from_files"},
    "fullbody": {"media": "image", "min_short": 768, "good_short": 1024, "faces": None, "person": True,
                 "use": "a full-body photo of one character on a plain white backdrop, head to toe: the start picture for make_turnaround"},
    "place": {"media": "image", "min_short": 512, "good_short": 1024, "faces": None, "person": False,
              "use": "a picture of a location: you describe what it shows in the shot's place text (start frames are not in the agent yet)"},
    "audio": {"media": "audio", "min_s": 1.0, "max_s": 30.0, "person": True,
              "use": "a voice line or voice sample; kept in the project (voice lines are not wired into the agent yet)"},
    "clip": {"media": "video", "min_s": 0.5, "max_s": 600.0, "person": True,
             "use": "an existing clip; it can be cut into the movie with assemble_movie (order id = its input id)"},
    # Video references (H3R-VIDEO group 4d): cropped to the render frame and conformed to 24 fps at render time
    "acting": {"media": "video", "min_s": 1.0, "max_s": 20.0, "person": True,
               "use": "your own acting (film yourself): add_shot(..., reference_video=<this id>); the character does your movement "
                      "and timing with her own face and clothes"},
    "layout": {"media": "video", "min_s": 1.0, "max_s": 20.0, "person": False,
               "use": "a layout video (e.g. a Blender gray box): add_shot(..., reference_video=<this id>); the render keeps its camera "
                      "move and where everything stands"},
}
VIDEO_REF_KINDS = ("acting", "layout")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def sniff(path):
    """What the file really is, from its first bytes (an extension can lie)."""
    with open(path, "rb") as f:
        h = f.read(32)
    if h.startswith(b"\x89PNG"):
        return "png"
    if h[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if h[:4] == b"RIFF" and h[8:12] == b"WEBP":
        return "webp"
    if h[:4] == b"RIFF" and h[8:12] == b"WAVE":
        return "wav"
    if h[:4] == b"RIFF" and h[8:12] == b"AVI ":
        return "avi"
    if h[:2] == b"BM":
        return "bmp"
    if h[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if h[:4] == b"fLaC":
        return "flac"
    if h[:3] == b"ID3" or (len(h) > 1 and h[0] == 0xFF and (h[1] & 0xE0) == 0xE0):
        return "mp3"
    if h[:4] == b"OggS":
        return "ogg"
    if h[:4] == b"\x1aE\xdf\xa3":
        return "matroska"
    if h[4:8] == b"ftyp":
        brand = h[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"heis"):
            return "heic"
        if brand == b"avif":
            return "avif"
        if brand.startswith(b"M4A"):
            return "m4a"
        if brand == b"qt  ":
            return "mov"
        return "mp4"
    if h[:4] == b"%PDF":
        return "pdf"
    if h[:4] == b"8BPS":
        return "psd"
    if h[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    return "unknown"


SNIFF_MEDIA = {"png": "image", "jpeg": "image", "webp": "image", "bmp": "image", "tiff": "image", "heic": "image", "avif": "image",
               "gif": "image", "psd": "image", "wav": "audio", "flac": "audio", "mp3": "audio", "ogg": "audio", "m4a": "audio",
               "mp4": "video", "mov": "video", "matroska": "video", "avi": "video"}


# The pack ships no ffmpeg: the setup finds one or installs it after the user's yes (h3r_ffmpeg.py); an older install's bin/ still works.
BIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin")


def _platform_dir():
    import platform
    mach = platform.machine().lower()
    arch = "arm64" if mach in ("arm64", "aarch64") else "x64"
    return ("win-" if os.name == "nt" else "linux-" if sys.platform.startswith("linux") else "other-") + arch


def find_ffmpeg(fallback=None, home=None):
    """The ffmpeg to use (h3r_ffmpeg.find: the H3R_FFMPEG setting, the setup profile, an older install's bin/<platform>/, the films
    folder's _studio/bin/<platform>/, PATH, winget), then fallback. None if none exists. The pack ships no ffmpeg: the setup installs
    it after the user's yes."""
    good = os.path.isfile
    try:
        import h3r_ffmpeg
        good = h3r_ffmpeg._ok                    # exists, outside WindowsApps, and its -version run works
        p, _w = h3r_ffmpeg.find(home or os.environ.get("H3R_STUDIO_HOME"))
        if p:
            return p
    except Exception:  # noqa: BLE001
        pass
    env = os.environ.get("H3R_FFMPEG")
    if env and good(env):
        return env
    exe = os.path.join(BIN_DIR, _platform_dir(), "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if good(exe):
        if os.name != "nt" and not os.access(exe, os.X_OK):
            try:
                os.chmod(exe, 0o755)
            except OSError:
                pass
        return exe
    w = shutil.which("ffmpeg")
    return (w if w and good(w) else None) or (fallback if fallback and good(fallback) else None) or env or fallback


_ENC = {}


def h264_args(ffmpeg, crf):
    """Encoder arguments for an H.264 MP4: libx264 at this crf when that ffmpeg has it; the LGPL builds in the pack have no x264, so
    libopenh264 at a bitrate of about the same quality (crf 16 ~ 24 Mb/s ... crf 23 ~ 8 Mb/s)."""
    if ffmpeg not in _ENC:
        try:
            out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, errors="replace", timeout=60).stdout
        except Exception:
            out = ""
        _ENC[ffmpeg] = "libx264" if " libx264 " in out else "libopenh264" if " libopenh264 " in out else "libx264"
    if _ENC[ffmpeg] == "libx264":
        return ["-c:v", "libx264", "-crf", str(crf)]
    rate = {16: 24, 18: 18, 20: 14, 23: 8}.get(int(crf), 14)
    return ["-c:v", "libopenh264", "-b:v", f"{rate}M", "-maxrate", f"{int(rate * 1.5)}M"]


def _probe_av(path, ffmpeg):
    """duration, video size / fps, whether there is sound, from ffmpeg's own report (ffmpeg -i reads only)."""
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", path], capture_output=True, text=True, errors="replace")
    t = r.stderr
    out = {"duration_s": None, "width": None, "height": None, "fps": None, "has_audio": " Audio:" in t, "has_video": " Video:" in t}
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", t)
    if d:
        out["duration_s"] = round(int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)), 2)
    v = re.search(r"Video: [^\n]*?, (\d{2,5})x(\d{2,5})", t)
    if v:
        out["width"], out["height"] = int(v.group(1)), int(v.group(2))
    f = re.search(r"([\d.]+) fps", t)
    if f:
        out["fps"] = float(f.group(1))
    return out


def _ratio_name(w, h):
    r = w / h
    for name, val in (("16:9", 16 / 9), ("9:16", 9 / 16), ("1:1", 1.0), ("4:3", 4 / 3), ("3:4", 3 / 4), ("3:2", 1.5), ("2:3", 2 / 3)):
        if abs(r - val) / val < 0.03:
            return name
    return f"{r:.2f}:1"


def _dedupe(faces, iou=0.35):
    """The detector sometimes reports one face twice (two overlapping boxes); count each face once."""
    keep = []
    for f in sorted(faces, key=lambda f: -(f["box"][2] - f["box"][0]) * (f["box"][3] - f["box"][1])):
        a = f["box"]
        dup = False
        for g in keep:
            b = g["box"]
            ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
            iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
            inter = ix * iy
            smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
            if smaller > 0 and inter / smaller > iou:   # overlap measured against the smaller box (faces in a sheet never overlap)
                dup = True
                break
        if not dup:
            keep.append(f)
    return keep


def check(path, kind, faces_fn=None, ffmpeg=None):
    """Look at a user file without changing it. Returns {ok, problems (refuse), warnings, needs (questions), info, convert_to}."""
    if kind not in KINDS:
        return {"ok": False, "problems": [f"kind must be one of {sorted(KINDS)}"]}
    spec = KINDS[kind]
    out = {"ok": True, "kind": kind, "file": path, "problems": [], "warnings": [], "info": {}, "convert_to": None, "use": spec["use"]}
    if not os.path.isfile(path):
        out.update(ok=False, problems=[f"I can't find the file {path}. Please check the path (drag the file into the chat or copy its full path)."])
        return out
    size = os.path.getsize(path)
    out["info"]["bytes"] = size
    if size == 0:
        out.update(ok=False, problems=["the file is empty (0 bytes); it was probably not fully copied or downloaded"])
        return out
    ext = os.path.splitext(path)[1].lower()
    real = sniff(path)
    media = SNIFF_MEDIA.get(real)
    out["info"].update(extension=ext, content=real)
    if media != spec["media"]:
        what = {"image": "a picture", "audio": "a sound file", "video": "a video"}
        out.update(ok=False, problems=[f"for '{kind}' I need {what[spec['media']]}, but this file is "
                                       f"{what.get(media, 'something I cannot read') if media else 'something I cannot read'} ({real})."])
        return out
    if size > MAX_BYTES[media]:
        out["problems"].append(f"the file is {size / 2 ** 20:.0f} MB; the limit for {media} is {MAX_BYTES[media] / 2 ** 20:.0f} MB")
    if media == "image":
        if real in ("heic", "avif", "gif", "psd") or ext in IMAGE_NO:
            name = IMAGE_NO.get(ext) or IMAGE_NO.get("." + real, real)
            out["problems"].append(f"this is {name}, which ComfyUI cannot load. Please save it as JPG or PNG (on an iPhone: share the photo "
                                   "and choose 'Save as JPEG', or set Camera > Formats > Most Compatible) and give me that file.")
        elif real in ("bmp", "tiff"):
            out["convert_to"] = ".png"
            out["warnings"].append(f"{real.upper()} works better as PNG; I can save a PNG copy (your original stays as it is). OK?")
        if not out["problems"]:
            import cv2
            import numpy as np
            img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_UNCHANGED)
            if img is None:
                out["problems"].append("the picture cannot be opened; it may be damaged")
            else:
                h, w = img.shape[:2]
                ch = 1 if img.ndim == 2 else img.shape[2]
                out["info"].update(width=w, height=h, aspect=_ratio_name(w, h), channels=ch, bit_depth=img.dtype.itemsize * 8)
                short = min(w, h)
                if short < spec["min_short"]:
                    out["problems"].append(f"the picture is only {w}x{h} pixels; I need at least {spec['min_short']} on the short side, "
                                           f"better {spec['good_short']}. A larger original would help.")
                elif short < spec["good_short"]:
                    out["warnings"].append(f"{w}x{h} works, but {spec['good_short']}+ pixels on the short side gives more face detail")
                if spec.get("aspect"):
                    lo, hi = spec["aspect"]
                    if not lo <= w / h <= hi:
                        out["problems"].append(f"a {kind} is a wide picture (width/height {lo}-{hi}); this one is {w / h:.2f}. "
                                               f"Is this really a {kind}? For a single photo of a person use kind 'photo'.")
                if ch == 4:
                    out["warnings"].append("the picture has a transparent background; it will be put on white")
                if faces_fn and spec.get("faces") is not None:
                    bgr = img if ch == 3 else (cv2.cvtColor(img, cv2.COLOR_GRAY2BGR) if ch == 1 else cv2.cvtColor(img, cv2.COLOR_BGRA2BGR))
                    if bgr.dtype != np.uint8:
                        bgr = (bgr / (bgr.max() or 1) * 255).astype(np.uint8)
                    try:
                        n = len(_dedupe(faces_fn(bgr)))
                        out["info"]["faces"] = n
                        lo, hi = spec["faces"]
                        if n < lo:
                            out["problems"].append("I can't find a face in this picture. For an identity photo I need one person, face clearly "
                                                   "visible, facing the camera or turned slightly, in good light." if kind == "photo"
                                                   else f"I find {n} face(s); a {kind} should show the person {lo}+ times")
                        elif n > hi:
                            if kind == "photo":
                                out.setdefault("needs", []).append(
                                    f"I see {n} faces. Which person is the character? Please crop the photo to that one person and give it "
                                    "to me again, or say 'the largest face' and I use that one.")
                            else:
                                out["warnings"].append(f"I see {n} faces; a {kind} should show one person only")
                    except Exception as e:  # the face models are optional on a user machine
                        out["warnings"].append(f"face check not available here ({type(e).__name__}); I could not count the faces")
    else:
        ok_ext = AUDIO_OK if media == "audio" else VIDEO_OK
        conv_ext = AUDIO_CONVERT if media == "audio" else VIDEO_CONVERT
        native = {"wav": ".wav", "mp3": ".mp3", "flac": ".flac", "mp4": ".mp4"}.get(real)
        if native not in ok_ext:
            if ext in conv_ext or real in ("ogg", "m4a", "mov", "matroska", "avi"):
                out["convert_to"] = ".wav" if media == "audio" else ".mp4"
                out["warnings"].append(f"{(ext or real).lstrip('.').upper()} is not read by every ComfyUI node; I can make a "
                                       f"{out['convert_to'].lstrip('.').upper()} copy (your original stays as it is). OK?")
            else:
                out["problems"].append(f"I can't use this {media} format ({real}). Please export it as "
                                       + ("WAV or MP3." if media == "audio" else "MP4 (H.264)."))
        if ffmpeg and os.path.exists(ffmpeg):
            p = _probe_av(path, ffmpeg)
            out["info"].update({k: v for k, v in p.items() if v is not None})
            dur = p["duration_s"]
            if dur is not None and not spec["min_s"] <= dur <= spec["max_s"]:
                out["problems"].append(f"it is {dur:g} s long; for '{kind}' I need {spec['min_s']:g}-{spec['max_s']:g} s. "
                                       "Please trim it, or tell me which part to use.")
            if media == "video":
                if not p["has_video"]:
                    out["problems"].append("there is no picture in this video file")
                elif p["width"]:
                    out["info"]["aspect"] = _ratio_name(p["width"], p["height"])
                    if min(p["width"], p["height"]) < 480:
                        out["warnings"].append(f"the clip is small ({p['width']}x{p['height']}); it will look soft next to the H3 shots")
                    if out["info"]["aspect"] not in ("16:9",) and kind in VIDEO_REF_KINDS:
                        out["warnings"].append(f"the video is {out['info']['aspect']}; for the render it is cropped to the movie's frame "
                                               "(centre), so keep the action in the middle")
                    elif out["info"]["aspect"] not in ("16:9",):
                        out["warnings"].append(f"the clip is {out['info']['aspect']}; the movie is 16:9, so it will get bars in the cut")
            if media == "audio" and not p["has_audio"]:
                out["problems"].append("there is no sound in this file")
        else:
            out["warnings"].append("ffmpeg not found; I could not measure the length")
    if spec["person"] and media in ("image", "video", "audio"):
        has_face = out["info"].get("faces", 1 if media != "image" else 0) > 0
        if has_face or media == "audio":
            out.setdefault("needs", []).append("CONSENT: does this show (or is this the voice of) a real person? If yes: did that person agree "
                                               "that you use their face / voice for this? I import it only with a yes.")
    out["ok"] = not out["problems"]
    return out


def import_copy(path, dest_dir, clean_name, convert_to=None, ffmpeg=None):
    """Copy (never move) the user's file into dest_dir as <clean_name><ext>; with convert_to, write a converted copy instead.
    The original is opened read-only; its checksum is compared before and after."""
    before = _sha(path)
    os.makedirs(dest_dir, exist_ok=True)
    ext = convert_to or os.path.splitext(path)[1].lower()
    if ext == ".jpeg":
        ext = ".jpg"
    dst = os.path.join(dest_dir, clean_name + ext)
    n = 2
    while os.path.exists(dst):
        dst = os.path.join(dest_dir, f"{clean_name}_v{n}{ext}")
        n += 1
    if convert_to is None:
        shutil.copyfile(path, dst)
        if _sha(dst) != before:
            os.remove(dst)
            raise IOError("the copy does not match the original byte for byte; nothing imported")
    elif convert_to == ".png":
        import cv2
        import numpy as np
        img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_UNCHANGED)
        ok, buf = cv2.imencode(".png", img)
        if not ok:
            raise IOError("PNG conversion failed")
        buf.tofile(dst)
    else:
        args = ["-c:a", "pcm_s16le"] if convert_to == ".wav" else [*h264_args(ffmpeg, 16), "-pix_fmt", "yuv420p", "-c:a", "aac"]
        r = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-i", path, *args, dst], capture_output=True, text=True)
        if r.returncode or not os.path.exists(dst):
            raise IOError("conversion failed: " + r.stderr[-300:])
    if _sha(path) != before:
        raise IOError("the original changed during import (it must never happen); please tell the pack author")
    return dst


# ------------------------------------------------------------------ memory: does the GPU share the computer's memory?
# One answer for the studio, the setup and the installer, with the reason. (A computer whose GPU shares the system memory reported
# two nvidia-smi lines, a numeric total for the GPU and "[N/A]" for a second device; the old reading parsed both, failed on the
# second and so saw neither unified memory nor graphics memory.) The GPU's own free memory is reported as a second pool next to
# the system's commit, never folded into one number.
def parse_smi(text):
    """nvidia-smi "memory.free, memory.total" rows (MiB, noheader, nounits) -> [[free or None, total or None], ...]."""
    rows = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        vals = [x.strip() for x in line.split(",")]
        num = [float(v) if v.replace(".", "", 1).isdigit() else None for v in (vals + [""])[:2]]
        rows.append(num)
    return rows


def ram_total_gb():
    try:
        import psutil
        return psutil.virtual_memory().total / 2 ** 30
    except Exception:  # noqa: BLE001
        pass
    if sys.platform == "win32":
        try:
            import ctypes

            class _MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("tp", "ap", "tpf", "apf", "tv", "av", "aev")]
            ms = _MS()
            ms.dwLength = ctypes.sizeof(_MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                return ms.tp / 2 ** 30
        except Exception:  # noqa: BLE001
            return None
    try:
        return next(int(x.split()[1]) for x in open("/proc/meminfo") if x.startswith("MemTotal")) / 2 ** 20
    except Exception:  # noqa: BLE001
        return None


def native_arm():
    """True on an Arm processor (also when this Python runs emulated on Windows on Arm)."""
    import platform
    arch = (os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine() or "").lower()
    return arch in ("arm64", "aarch64") or platform.machine().lower() in ("arm64", "aarch64")


_CUDA_INT = []


def cuda_integrated():
    """The CUDA driver's own answer (device attribute INTEGRATED): True / False, or None when the driver cannot be asked.
    Asked only when nvidia-smi gives nothing; read once per process."""
    if _CUDA_INT:
        return _CUDA_INT[0]
    val = None
    try:
        import ctypes
        lib = ctypes.WinDLL("nvcuda.dll") if sys.platform == "win32" else ctypes.CDLL("libcuda.so.1")
        if lib.cuInit(0) == 0:
            n = ctypes.c_int(0)
            if lib.cuDeviceGetCount(ctypes.byref(n)) == 0:
                val = False
                for i in range(n.value):
                    dev, v = ctypes.c_int(0), ctypes.c_int(0)
                    if lib.cuDeviceGet(ctypes.byref(dev), i) == 0 and lib.cuDeviceGetAttribute(ctypes.byref(v), 18, dev) == 0 and v.value:
                        val = True
    except Exception:  # noqa: BLE001
        val = None
    _CUDA_INT.append(val)
    return val


def unified_memory(rows, ram_gb=None, arm=False, override=None, profile_unified=None, integrated=None):
    """(unified, how) from: H3R_UNIFIED (1/0, wins), the setup profile ("unified_memory": true), a device that reports no memory
    of its own ([N/A]), an NVIDIA GPU next to an Arm processor, a GPU total between 85 % and 102 % of the computer's RAM (a shared
    pool is never larger than the RAM: a 96 GB card next to 62 GB RAM is its own memory) when the CUDA driver also says the GPU is
    integrated (not asked or no answer: a card of its own), and (without nvidia-smi) the driver's INTEGRATED attribute. integrated: True / False / None, or a function
    asked only when needed."""
    ov = str(override).strip().lower() if override not in (None, "") else ""
    if ov in ("1", "true", "yes", "on"):
        return True, "set with H3R_UNIFIED=1"
    if ov in ("0", "false", "no", "off"):
        return False, "set with H3R_UNIFIED=0"
    if profile_unified is True:
        return True, "the setup found unified memory (setup profile)"
    ask = integrated if callable(integrated) else (lambda: integrated)
    if not rows:
        if ask():
            return True, "the graphics driver reports an integrated GPU"
        return False, "no NVIDIA GPU found"
    if any(r[1] is None for r in rows):
        return True, "a GPU device reports no memory of its own ([N/A])"
    if arm:
        return True, "an NVIDIA GPU next to an Arm processor"
    tot = max(r[1] for r in rows) / 1024
    if ram_gb and 0.85 * ram_gb <= tot <= 1.02 * ram_gb:
        # (a 32 GB card next to 32 GB of RAM is in this range too): the same size alone is not enough, the driver has to say so
        a = ask()
        if a is False:
            return False, f"the GPU has {tot:.0f} GB of its own (the graphics driver reports a separate card)"
        if a is None:
            return False, (f"the GPU has {tot:.0f} GB, about the computer's RAM ({ram_gb:.0f} GB), but the graphics driver could "
                           "not be asked: taken as a card of its own (H3R_UNIFIED=1 says it shares the memory)")
        return True, f"the GPU's memory ({tot:.0f} GB) is about the computer's RAM ({ram_gb:.0f} GB) and the driver reports it as integrated"
    return False, f"the GPU has {tot:.0f} GB of its own"


def gpu_memory(profile_unified=None, smi_text=None, timeout=20):
    """{gpu_free, gpu_total (GB, the devices that report numbers, together; None when none does), gpu_max_total (the largest
    single device), unified, unified_how, gpus}."""
    if smi_text is None:
        try:
            smi_text = subprocess.run(["nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits"],
                                      capture_output=True, text=True, timeout=timeout).stdout
        except Exception:  # noqa: BLE001
            smi_text = ""
    rows = parse_smi(smi_text)
    num = [r for r in rows if r[0] is not None and r[1] is not None]
    uni, how = unified_memory(rows, ram_total_gb(), native_arm(), os.environ.get("H3R_UNIFIED"), profile_unified, cuda_integrated)
    return {"gpu_free": round(sum(r[0] for r in num) / 1024, 1) if num else None,
            "gpu_total": round(sum(r[1] for r in num) / 1024, 1) if num else None,
            "gpu_max_total": round(max(r[1] for r in num) / 1024, 1) if num else None,      # the largest single device
            "unified": uni, "unified_how": how, "gpus": len(rows)}


def commit_free_gb():
    """Windows: the commit the system can still hand out, in GB; elsewhere the available RAM; None when unreadable."""
    try:
        if sys.platform == "win32":
            import ctypes

            class _MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("tp", "ap", "tpf", "apf", "tv", "av", "aev")]
            ms = _MS()
            ms.dwLength = ctypes.sizeof(_MS)
            return ms.apf / 2 ** 30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)) else None
        import psutil
        return psutil.virtual_memory().available / 2 ** 30
    except Exception:  # noqa: BLE001
        return None


def memory_line(profile_unified=None):
    """One plain line for status / doctor: unified or not (and why), the GPU's pool and the system's free memory."""
    g = gpu_memory(profile_unified)
    cf = commit_free_gb()
    out = {"unified": ("yes" if g["unified"] else "no") + f" ({g['unified_how']})",
           "gpu_pool": None if g["gpu_free"] is None else f"{g['gpu_free']:.1f} of {g['gpu_total']:.1f} GB free (as the GPU reports it)",
           "system_free": None if cf is None else f"{cf:.1f} GB" + (" (Windows commit)" if sys.platform == "win32" else " (available RAM)")}
    if profile_unified is not None:      # the setup profile's finding next to what the hardware says now
        hw = gpu_memory(None)
        out["setup_profile"] = "unified memory" if profile_unified else "not unified"
        out["hardware_now"] = ("unified" if hw["unified"] else "not unified") + f" ({hw['unified_how']})"
        if bool(hw["unified"]) != bool(profile_unified):
            out["mismatch"] = ("The setup profile and the hardware reading differ; the memory check follows "
                               + ("the profile (unified)" if profile_unified else "the hardware reading")
                               + ". If this computer changed, run the setup's recommend and save_profile again.")
    return out


# ------------------------------------------------------------------ tool errors: the whole story in errors.log
# A tool error used to come back as "Type: message" only, with no traceback anywhere: the cause could not be found afterwards.
_SECRET_KEY = re.compile(r"key|token|secret|passw|auth|cookie|credential", re.I)
_SECRET_VAL = re.compile(r"\b(hf_[A-Za-z0-9]{8,}|sk-[A-Za-z0-9_-]{8,}|gh[pous]_[A-Za-z0-9]{8,}|Bearer\s+\S+)")
ERRORS_LOG_MAX = 2 * 1024 * 1024
ERROR_TELL_AGENT = ("A studio error: its details are logged in errors.log (errors_log). Tell the user plainly what failed (the error line) "
                    "and offer to send them that log file. Do not guess causes (antivirus, user accounts, permissions, the computer) "
                    "that the error and the log do not show.")


def scrub_args(a, depth=0):
    """Tool arguments for a log: secret-looking keys and values hidden, long texts cut."""
    if depth > 4:
        return "..."
    if isinstance(a, dict):
        return {k: ("<hidden>" if _SECRET_KEY.search(str(k)) else scrub_args(v, depth + 1)) for k, v in a.items()}
    if isinstance(a, (list, tuple)):
        return [scrub_args(v, depth + 1) for v in list(a)[:30]]
    if isinstance(a, str):
        s = _SECRET_VAL.sub("<hidden>", a)
        return s if len(s) <= 400 else s[:400] + "..."
    return a


def error_where(exc, n=3):
    """The last n frames of exc as 'file:line:function'."""
    try:
        return [f"{os.path.basename(f.filename)}:{f.lineno}:{f.name}" for f in traceback.extract_tb(exc.__traceback__)[-n:]]
    except Exception:  # noqa: BLE001
        return []


def log_error(path, tool, args, exc):
    """Append the time, the tool, its arguments (no secrets) and the full traceback to path (errors.log; the old one moves to
    errors_prev.log past 2 MB). A folder that cannot be written: the system temp folder. -> {error_where, errors_log}."""
    import datetime as _dt
    import json as _json
    import tempfile as _tf
    text = (f"===== {_dt.datetime.now().isoformat(timespec='seconds')}  tool: {tool}\n"
            f"args: {_json.dumps(scrub_args(args or {}), ensure_ascii=False, default=str)}\n"
            + _SECRET_VAL.sub("<hidden>", "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))) + "\n")
    for p in (path, os.path.join(_tf.gettempdir(), "h3r_errors.log")):
        if not p:
            continue
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            if os.path.isfile(p) and os.path.getsize(p) > ERRORS_LOG_MAX:
                os.replace(p, os.path.join(os.path.dirname(p), "errors_prev.log"))
            with open(p, "a", encoding="utf-8") as f:
                f.write(text)
            return {"error_where": error_where(exc), "errors_log": p}
        except OSError:
            continue
    return {"error_where": error_where(exc), "errors_log": None}


def started_program(exc):
    """The program a failed start was for (an OSError raised while starting a subprocess), or None."""
    if not isinstance(exc, OSError):
        return None
    prog, tb = None, exc.__traceback__
    while tb is not None:
        if tb.tb_frame.f_code.co_name == "_execute_child":
            loc = tb.tb_frame.f_locals
            a = loc.get("executable") or loc.get("args")
            if isinstance(a, (list, tuple)):
                a = a[0] if a else None
            if isinstance(a, bytes):
                a = a.decode(errors="replace")
            if a:
                a = str(a).strip()
                prog = a[1:a.index('"', 1)] if a.startswith('"') and '"' in a[1:] else (a if os.path.exists(a) else a.split(" ")[0])
        tb = tb.tb_next
    return prog


def error_answer(path, tool, args, exc):
    """The tool answer for an unexpected error: the error line, where it happened, the log, and what to tell the user. A program
    that could not be started (ffmpeg above all) is named plainly."""
    info = log_error(path, tool, args, exc)
    out = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "error_where": info["error_where"], "errors_log": info["errors_log"],
           "tell_agent": ERROR_TELL_AGENT}
    prog = started_program(exc)
    if prog:
        ff = "ffmpeg" in os.path.basename(prog).lower()
        out["error"] = (f"{'ffmpeg' if ff else 'the program'} at {prog} can't be run on this computer ({type(exc).__name__}: {exc})")
        out["tell_agent"] = (("Tell the user plainly that ffmpeg could not be started, and offer the setup's ffmpeg_setup: it checks "
                              "that an ffmpeg really runs and offers an install after a yes. " if ff else
                              "Tell the user plainly which program could not be started. ")
                             + "Offer to send errors.log; do not guess other causes.")
    return out


_DOTDOT = re.compile(r"(^|[\\/])\.\.([\\/]|$)")


def norm_paths(x):
    """Every path-like text in an answer without '..' parts (a 'characters\\S01\\..\\Woman' once reached the chat)."""
    if isinstance(x, dict):
        return {k: norm_paths(v) for k, v in x.items()}
    if isinstance(x, list):
        return [norm_paths(v) for v in x]
    if isinstance(x, str) and "\n" not in x and len(x) < 1000 and _DOTDOT.search(x):
        pre = "MEDIA:" if x.startswith("MEDIA:") else ""
        body = x[len(pre):]
        if os.path.isabs(body) or re.match(r"^[A-Za-z]:[\\/]", body):
            return pre + os.path.normpath(body)
    return x
