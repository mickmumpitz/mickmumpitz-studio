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
    try:
        import h3r_ffmpeg
        p, _w = h3r_ffmpeg.find(home or os.environ.get("H3R_STUDIO_HOME"))
        if p:
            return p
    except Exception:  # noqa: BLE001
        pass
    env = os.environ.get("H3R_FFMPEG")
    if env and os.path.isfile(env):
        return env
    exe = os.path.join(BIN_DIR, _platform_dir(), "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if os.path.isfile(exe):
        if os.name != "nt" and not os.access(exe, os.X_OK):
            try:
                os.chmod(exe, 0o755)
            except OSError:
                pass
        return exe
    return shutil.which("ffmpeg") or (fallback if fallback and os.path.isfile(fallback) else None) or env or fallback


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
