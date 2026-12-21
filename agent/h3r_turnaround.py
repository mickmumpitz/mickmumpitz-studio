"""h3r_turnaround.py: a 360-degree character turnaround for the Mumpitz Studio agent (Hermes), as a self-contained module.

The recipe is the pack's H3R-TURNAROUND (workflows/261029_MICKMUMPITZ_H3R-TURNAROUND_1-0.json): REALISM LoRA 0.7 -> ORBIT LoRA 1.0
-> TURBO LoRA 1.0, MiniMax H3 Reference-to-Video at 1:1 768 x 768, 73 frames (3 s at 24 fps), the start image pinned at the first and
the last frame, the ORBIT caption verbatim, TURBO on (euler / beta, 8 steps). Every value is read from the pack workflow at run time
(models, LoRAs and strengths, ORBIT / BACKDROP texts, sampler, scheduler, steps, sigma shift, frames, fps, crf); only the graph shape is
fixed here, as flat core nodes (no subgraphs, no KJ Set/Get, no rgthree), so it runs on any ComfyUI with the MiniMax H3 core nodes.
Tested. The sheet REF IMAGE 2 stays off and the UPSCALE group is not used (not face-safe at
full-body framing).

    make_turnaround("Lena", out_dir, server_url="http://127.0.0.1:8188")             # cast name / character name
    make_turnaround(r"C:\\...\\Grace_fullbody.png", out_dir, server_url=..., name="Grace")
    make_turnaround("Lena", out_dir, movie_dir=r"...\\09_STUDIO\\my-film", ...)       # a studio movie's character folder first

Returns {ok, video_path, video_labeled, contact_sheet, seconds, recipe, notes, ...}; when the character has no full-body photo it
returns {ok: False, needs: ..., tell_user: ...} and renders nothing.
CLI (test): python -X utf8 -I h3r_turnaround.py <character or image> --out <dir> --server http://127.0.0.1:PORT [--seed 101] [--face-check]
Needs numpy + opencv (the studio's venv); the face check uses _tools/check_clip.py (FACE_BACKEND, AuraFace by default)."""
import argparse
import datetime as dt
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
WF_DIR = os.environ.get("H3R_WORKFLOWS_DIR") or (os.path.join(os.path.dirname(HERE), "workflows")   # pack layout: <pack>/workflows
          if os.path.isdir(os.path.join(os.path.dirname(HERE), "workflows")) else os.path.dirname(HERE))
PROJ = os.path.dirname(WF_DIR)
PACK_WF = os.path.join(WF_DIR, "261029_MICKMUMPITZ_H3R-TURNAROUND_1-0.json")
CAST = os.path.join(PROJ, "examples", "_inputs")
CHECK_DIR = HERE                            # check_clip.py ships next to this file
FFMPEG_OLD = ""                                          # in-house x264 build (not part of the pack); H3R_FFMPEG sets another
if os.path.dirname(os.path.abspath(__file__)) not in sys.path:     # -I: h3r_files.py lives next to this file
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import h3r_files as hf                                   # noqa: E402  one ffmpeg lookup (H3R_FFMPEG, pack bin/, PATH, old path)
FFMPEG = hf.find_ffmpeg(FFMPEG_OLD)
# Modes, the same rule as mumpitz_studio_mcp / h3r_location360: public is the default (the user's own ComfyUI, often :8188, is allowed).
# In-house = H3R_PUBLIC=0 or the marker file (never shipped): never queue on the in-house servers.
INHOUSE_MARKER = os.environ.get("H3R_INHOUSE_MARKER") or os.path.join(PROJ, "H3R_INHOUSE.txt")
_pub_env = os.environ.get("H3R_PUBLIC", "").strip()
PUBLIC = (_pub_env != "0") if _pub_env else not os.path.isfile(INHOUSE_MARKER)
FORBIDDEN_PORTS = () if PUBLIC else (8188, 8193, 8199)
if not PUBLIC and not os.environ.get("H3R_FFMPEG") and os.path.isfile(FFMPEG_OLD):
    FFMPEG = FFMPEG_OLD                                  # in-house: the x264 build as before (the pack's LGPL builds use OpenH264)
SIZE = {"1:1": (768, 768)}                   # "1:1 (Square)" at "1.0x native (trained)": the orbit LoRA's training size
VIEWS = (0, 9, 18, 27, 36, 45, 54, 63)       # the pack's 8-view sheet: one frame every 45 degrees of the 73-frame orbit
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")
SECONDS_PER_ORBIT = {True: 40, False: 180}   # orbit test on a 96 GB workstation card: 25-36 s TURBO on, 168 s TURBO off (plus model load)
NEEDS_TEXT = ("one full-body photo of {who} on a plain white backdrop: H3R-IMAGE, studio preset, 1:1, the whole figure from head to "
              "shoes in the middle of the frame with a little floor below the shoes, standing relaxed with the arms down, facing the camera")


# ------------------------------------------------------------------ the pack recipe, read from the workflow file
def _node(nodes, title=None, ntype=None, nid=None):
    for n in nodes:
        if nid is not None and n["id"] != nid:
            continue
        if ntype and n["type"] != ntype:
            continue
        if title and not (n.get("title") or "").startswith(title):
            continue
        return n
    raise KeyError(f"pack workflow: no node {title or ntype or nid}")


def pack_recipe(wf_path=PACK_WF):
    """Every render value of H3R-TURNAROUND from the pack JSON (top level + the RENDER and OUTPUT subgraphs)."""
    wf = json.load(open(wf_path, encoding="utf-8"))
    top = wf["nodes"]
    sg = {s["name"]: s["nodes"] for s in wf.get("definitions", {}).get("subgraphs", [])}
    render, output = sg["RENDER"], sg["OUTPUT · decode, views, file names"]
    links = {l[0]: l for l in wf["links"]}

    def src(n, inp="model"):
        i = next(i for i in n.get("inputs", []) if i["name"] == inp)
        return links[i["link"]][1]

    realism, orbit, turbo = _node(top, "REALISM LoRA"), _node(top, "ORBIT LoRA"), _node(top, "TURBO LoRA")
    unet = _node(top, ntype="UNETLoader")
    chain_ok = src(realism) == unet["id"] and src(orbit) == realism["id"] and src(turbo) == orbit["id"]
    vaes = [n for n in top if n["type"] == "VAELoader"]
    r2v = _node(render, ntype="MiniMaxH3ReferenceToVideo")
    steps_expr = _node(render, "resolution → steps")["widgets_values"][0]
    save = _node(top, "RESULT · orbit")
    rec = {
        "unet": unet["widgets_values"][:2],
        "clip": _node(top, ntype="CLIPLoader")["widgets_values"][:3],
        "vae": next(n for n in vaes if "video" in n["widgets_values"][0])["widgets_values"][0],
        "audio_vae": next(n for n in vaes if "audio" in n["widgets_values"][0])["widgets_values"][0],
        "loras": [(n["widgets_values"][0], float(n["widgets_values"][1]), n.get("mode", 0) == 0) for n in (realism, orbit, turbo)],
        "lora_chain_ok": chain_ok,
        "orbit_text": _node(top, "ORBIT (keep", "PrimitiveStringMultiline")["widgets_values"][0],
        "backdrop_text": _node(top, "BACKDROP", "PrimitiveStringMultiline")["widgets_values"][0],
        "subject_example": _node(top, "SUBJECT", "PrimitiveStringMultiline")["widgets_values"][0],
        "prompt_order": _node(render, "prompt order")["widgets_values"][0],
        "resolution": _node(top, "RESOLUTION")["widgets_values"][:2],
        "length": int(r2v["widgets_values"][3]),
        "ref_image_size": r2v["widgets_values"][4],
        "turbo_default": bool(_node(top, "TURBO?")["widgets_values"][0]),
        "turbo": {"steps": int(steps_expr) if str(steps_expr).strip().isdigit() else 8,
                  "scheduler": _node(render, ntype="BasicScheduler", nid=73)["widgets_values"][0],
                  "sampler": _node(render, ntype="KSamplerSelect", nid=74)["widgets_values"][0],
                  "shift": _node(render, "TURBO · sigma shift")["widgets_values"][:2]},
        "normal": {"steps": int(_node(render, "NORMAL · 50 steps")["widgets_values"][1]),
                   "scheduler": _node(render, "NORMAL · 50 steps")["widgets_values"][0],
                   "sampler": _node(render, "NORMAL · sampler")["widgets_values"][0],
                   "shift": _node(render, "NORMAL · sigma shift")["widgets_values"][:2]},
        "fps": int(_node(output, ntype="CreateVideo")["widgets_values"][0]),
        "crf": int(save["widgets_values"][4]),
        "pins": sorted(int(n["widgets_values"][0]) for n in render if n["type"] == "MiniMaxH3AddGuide"),   # pack: [-1, 0]
        "sheet_ref_bypassed": _node(top, "REF IMAGE 2")["mode"] == 4,
    }
    return rec


def recipe_name(rec, turbo=True):
    """Plain label: recipe + sampler + steps (never codes)."""
    s = rec["turbo"] if turbo else rec["normal"]
    lo = {os.path.basename(n).split(".")[0]: w for n, w, on in rec["loras"] if on}
    real = next((w for n, w in lo.items() if "realism" in n), None)
    parts = [f"realism {real:g}" if real is not None else None, "orbit LoRA", "TURBO LoRA" if turbo else None]
    return (f"H3R-TURNAROUND - {' + '.join(p for p in parts if p)} - {s['sampler']} / {s['scheduler']} - {s['steps']} steps")


# ------------------------------------------------------------------ which picture to start from
def _slug(s):
    s = re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")
    return s[:40]


def _is_image(p):
    return isinstance(p, str) and os.path.isfile(p) and p.lower().endswith(IMG_EXT)


def find_start_image(character_or_image, movie_dir=None):
    """(path, how) or (None, what was looked at). Order: an image path; the studio movie's character (movie.json 'fullbody' field of the
    picked version or the character, then a *fullbody* / *full_body* / *full-body* picture in characters/<key>/); the pack cast
    (examples/_inputs/<Name>_fullbody.png). A crop from a sheet (*_from_sheet*) is never used: in tests the sheet's grey backdrop
    and small soft face come along (identity 0.01 vs 0.19)."""
    if _is_image(character_or_image):
        return character_or_image, "the given picture"
    name = str(character_or_image).strip()
    looked = []
    if movie_dir:
        key = _slug(name)
        mj = os.path.join(movie_dir, "movie.json")
        if os.path.isfile(mj):
            try:
                c = json.load(open(mj, encoding="utf-8")).get("characters", {}).get(key) or {}
                c = json.loads(json.dumps(c).replace('"./', json.dumps(movie_dir.replace("\\", "/") + "/")[:-1]))  # ./ = the movie folder
                v = (c.get("versions") or [None])[max(0, int(c.get("picked") or 1) - 1)] if c.get("versions") else {}
                for cand in ((v or {}).get("fullbody"), c.get("fullbody")):
                    if _is_image(cand):
                        return cand, "movie.json (fullbody)"
            except Exception as e:  # noqa: BLE001
                looked.append(f"movie.json unreadable ({type(e).__name__})")
        cdir = os.path.join(movie_dir, "characters", key)
        hits = [p for p in glob.glob(os.path.join(cdir, "**", "*"), recursive=True)
                if p.lower().endswith(IMG_EXT) and re.search(r"full[-_ ]?body", os.path.basename(p).lower())
                and "from_sheet" not in p.lower()]
        if hits:
            return max(hits, key=os.path.getmtime), f"character folder {cdir}"
        looked.append(f"{cdir} (*fullbody*)")
    for nm in dict.fromkeys([name, name[:1].upper() + name[1:]]):
        p = os.path.join(CAST, f"{nm}_fullbody.png")
        if os.path.isfile(p):
            return p, "pack cast (examples/_inputs)"
    looked.append(os.path.join(CAST, f"{name}_fullbody.png"))
    return None, looked


def inspect_start(path):
    """Size, squareness and backdrop of the start picture (notes only; nothing is refused here)."""
    import cv2
    import numpy as np
    im = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if im is None:
        return {"error": "the picture cannot be read"}
    h, w = im.shape[:2]
    b = max(2, int(0.05 * min(h, w)))
    border = np.concatenate([im[:b].reshape(-1, 3), im[-b:].reshape(-1, 3), im[:, :b].reshape(-1, 3), im[:, -b:].reshape(-1, 3)])
    luma = float((border @ np.array([0.114, 0.587, 0.299])).mean())
    out = {"size": [w, h], "border_luma": round(luma, 1), "notes": []}
    if abs(w / h - 1) > 0.05:
        out["notes"].append(f"the start picture is {w}x{h}, not square: the orbit renders 1:1, so it is fitted into a square frame")
    if min(w, h) < 768:
        out["notes"].append(f"the start picture is small ({w}x{h}); 768 or more on the short side is best")
    if luma < 190:
        out["notes"].append(f"the backdrop is not white (border brightness {luma:.0f}/255): use backdrop='keep' so the orbit keeps "
                            "the picture's own surroundings (environments orbit with real parallax)")
    return out


# ------------------------------------------------------------------ ComfyUI calls (local only)
def _http(url, data=None, raw=None, ctype=None, timeout=60):
    u = urllib.parse.urlparse(url)
    if u.hostname not in ("127.0.0.1", "localhost"):
        raise PermissionError(f"only local servers: {u.hostname}")
    if (u.port or 80) in FORBIDDEN_PORTS:
        raise PermissionError(f"port {u.port} is off limits")
    body = raw if raw is not None else (None if data is None else json.dumps(data).encode())
    hdr = {"Content-Type": ctype} if ctype else ({"Content-Type": "application/json"} if data is not None else {})
    try:
        return urllib.request.urlopen(urllib.request.Request(url, data=body, headers=hdr), timeout=timeout).read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} from {u.path}: {e.read().decode('utf-8', 'replace')[:900]}") from None


def _upload(base, path):
    name = f"h3rturn_{uuid.uuid4().hex[:8]}_{os.path.basename(path)}"
    b = uuid.uuid4().hex
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\nContent-Type: image/png\r\n\r\n").encode()
    body += open(path, "rb").read() + f"\r\n--{b}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\nfalse\r\n--{b}--\r\n".encode()
    r = json.loads(_http(base + "/upload/image", raw=body, ctype=f"multipart/form-data; boundary={b}", timeout=300))
    return (r.get("subfolder") + "/" if r.get("subfolder") else "") + r["name"]


def _save_video_inputs(oi, prefix, crf):
    """SaveVideo differs between ComfyUI versions (0.37+: format.codec.* sub-inputs). Fill what this server's /object_info asks for."""
    spec = oi.get("SaveVideo", {}).get("input", {})
    req = {**spec.get("required", {}), **spec.get("optional", {})}
    inp = {"filename_prefix": prefix, "format": "mp4", "codec": "auto"}
    if "codec" in req and isinstance(req["codec"][0], list) and "h264" in req["codec"][0]:
        inp["codec"] = "h264"
    if any(k.startswith("format.") for k in req) or "format.codec" in json.dumps(req.get("format", ""))[:20000]:
        inp.update({"format.codec": "h264", "format.codec.encoding": "re-encode", "format.codec.encoding.crf": crf, "codec": "auto"})
    return inp


def build_api(rec, image_name, prompt, seed, turbo, prefix, oi=None):
    """The flat API prompt: the pack graph's render path with the TURBO switch resolved (TURBO on: realism -> orbit -> turbo LoRA;
    off: realism -> orbit, as the pack's NORMAL branch)."""
    p = rec["turbo"] if turbo else rec["normal"]
    w, h = SIZE["1:1"]
    (realism, rw, _), (orbit, ow, _), (tl, tw, _) = rec["loras"]
    api = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": rec["unet"][0], "weight_dtype": rec["unet"][1]}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": rec["clip"][0], "type": rec["clip"][1], "device": rec["clip"][2]}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": rec["vae"]}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": rec["audio_vae"]}},
        "5": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": realism, "strength_model": rw, "model": ["1", 0]}},
        "6": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": orbit, "strength_model": ow, "model": ["5", 0]}},
        "8": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"shift_video": p["shift"][0], "shift_audio": p["shift"][1],
                                                                "model": ["7", 0] if turbo else ["6", 0]}},
        "9": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "10": {"class_type": "MiniMaxH3ReferenceToVideo", "inputs": {"prompt": prompt, "width": w, "height": h, "length": rec["length"],
                                                                    "ref_image_size": rec["ref_image_size"], "clip": ["2", 0],
                                                                    "vae": ["3", 0], "audio_vae": ["4", 0]}},
        "11": {"class_type": "MiniMaxH3AddGuide", "inputs": {"frame_idx": 0, "positive": ["10", 0], "latent": ["10", 1], "vae": ["3", 0], "image": ["9", 0]}},
        "12": {"class_type": "MiniMaxH3AddGuide", "inputs": {"frame_idx": -1, "positive": ["11", 0], "latent": ["10", 1],
                                                            "vae": ["3", 0], "image": ["9", 0]}},
        "13": {"class_type": "BasicGuider", "inputs": {"model": ["8", 0], "conditioning": ["12", 0]}},
        "14": {"class_type": "BasicScheduler", "inputs": {"scheduler": p["scheduler"], "steps": p["steps"], "denoise": 1, "model": ["8", 0]}},
        "15": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": p["sampler"]}},
        "16": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed)}},
        "17": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["16", 0], "guider": ["13", 0], "sampler": ["15", 0],
                                                                "sigmas": ["14", 0], "latent_image": ["10", 1]}},
        "18": {"class_type": "VAEDecode", "inputs": {"samples": ["17", 0], "vae": ["3", 0]}},
        "19": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["17", 0], "vae": ["4", 0]}},
        "20": {"class_type": "CreateVideo", "inputs": {"fps": rec["fps"], "images": ["18", 0], "audio": ["19", 0]}},
        "21": {"class_type": "SaveVideo", "inputs": {"video": ["20", 0], **_save_video_inputs(oi or {}, prefix, rec["crf"])}},
    }
    if turbo:
        api["7"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": tl, "strength_model": tw, "model": ["6", 0]}}
    if oi:   # newer CreateVideo has bit_depth / color_space / codec (pack: auto / sRGB / none)
        cv = {**oi.get("CreateVideo", {}).get("input", {}).get("required", {}), **oi.get("CreateVideo", {}).get("input", {}).get("optional", {})}
        for k, v in (("bit_depth", "auto"), ("color_space", "sRGB"), ("codec", "none")):
            if k in cv:
                api["20"]["inputs"][k] = v
    return api


def check_server(base, api, oi):
    """Missing node classes or model / LoRA files on this server (read only)."""
    miss = sorted({v["class_type"] for v in api.values() if v["class_type"] not in oi})
    files = []
    for v in api.values():
        spec = {**oi.get(v["class_type"], {}).get("input", {}).get("required", {}), **oi.get(v["class_type"], {}).get("input", {}).get("optional", {})}
        for k in ("unet_name", "clip_name", "vae_name", "lora_name"):
            if k in v["inputs"] and k in spec and isinstance(spec[k][0], list) and v["inputs"][k] not in spec[k][0]:
                files.append(v["inputs"][k])
    return miss, sorted(set(files))


def _queue_and_wait(base, api, timeout_s=1800):
    """Queue and wait with the stall watchdog (a stall stops only this job, tries once more, then asks for a
    ComfyUI restart; h3r_watchdog)."""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import h3r_watchdog as hw
    return hw.queue_and_wait(base, api, f"h3r-studio-turnaround-{os.getpid()}", _http, timeout_s, 3, ("images", "videos", "gifs"), None)


def _download(base, f, dst):
    q = urllib.parse.urlencode({"filename": f["filename"], "subfolder": f["subfolder"], "type": f["type"]})
    open(dst, "wb").write(_http(f"{base}/view?{q}", timeout=600))
    return dst


def _free_name(p):
    base, ext = os.path.splitext(p)
    n = 2
    while os.path.exists(p):
        p = f"{base}_v{n}{ext}"
        n += 1
    return p


# ------------------------------------------------------------------ outputs: contact sheet, labelled mp4, face check
def _read_frames(path):
    import cv2
    cap = cv2.VideoCapture(path)
    fr = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        fr.append(f)
    return fr


def _label_bar(width, lines, h=None):
    import cv2
    import numpy as np
    scale = max(0.45, width / 1800)
    lh = int(30 * scale) + 8
    bar = np.full((h or lh * len(lines) + 10, width, 3), 24, np.uint8)
    for i, t in enumerate(lines):
        cv2.putText(bar, t, (10, lh * (i + 1) - 4), cv2.FONT_HERSHEY_SIMPLEX, scale * (1.0 if i == 0 else 0.8),
                    (255, 255, 255) if i == 0 else (190, 190, 190), 2 if i == 0 else 1, cv2.LINE_AA)
    return bar


def contact_sheet(frames, dst, label_lines, cell=384):
    import cv2
    import numpy as np
    idx = [i for i in VIEWS if i < len(frames)]
    cells = []
    for i in idx:
        c = cv2.resize(frames[i], (cell, cell), interpolation=cv2.INTER_AREA)
        cv2.putText(c, f"{round(360 * i / max(1, len(frames) - 1))} deg  f{i + 1}", (8, cell - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    (60, 60, 60), 1, cv2.LINE_AA)
        cells.append(c)
    row = np.concatenate(cells, 1)
    img = np.concatenate([_label_bar(row.shape[1], label_lines), row], 0)
    cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tofile(dst)
    return dst


def labeled_video(src, frames, dst, label_lines, fps):
    """The orbit with a plain label bar on top (the clip's own sound kept)."""
    import numpy as np
    h, w = frames[0].shape[:2]
    bar = _label_bar(w, label_lines)
    bar = bar[:, :w]
    hh = h + bar.shape[0]
    hh += hh % 2
    cmd = [FFMPEG, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{hh}", "-r", str(fps), "-i", "-",
           "-i", src, "-map", "0:v", "-map", "1:a?", *hf.h264_args(FFMPEG, 16), "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", dst]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for f in frames:
        img = np.concatenate([bar, f], 0)
        if img.shape[0] < hh:
            img = np.concatenate([img, np.zeros((hh - img.shape[0], w, 3), np.uint8)], 0)
        p.stdin.write(img.tobytes())
    p.stdin.close()
    if p.wait():
        raise RuntimeError("ffmpeg failed on the labelled video")
    return dst


def face_check(frames, start_image, portraits=None):
    """AuraFace (check_clip's FACE_BACKEND) on every 2nd frame: identity of the frontal frames (yaw < 0.25) to the start picture's face
    and, if given, to the portrait pair's front face; loop closure (frame 1 vs last, mean abs pixel difference). ADVISORY: at full-body
    framing the face is ~60 px, so these numbers rank takes coarsely (tests read 0.17-0.31 vs the portrait for good orbits)."""
    import numpy as np
    sys.path.insert(0, CHECK_DIR)
    import check_clip as cc
    lf = cc.face_module()
    out = {"backend": cc.FACE_BACKEND}
    st = lf.imread(start_image)
    f0 = lf.largest(st)
    refs = {}
    if f0 is not None:
        refs["start_image"] = lf.embed(st, f0)
    if portraits and os.path.isfile(portraits):
        try:
            refs["portrait"] = lf.refs(portraits)[0]
        except Exception:  # noqa: BLE001
            pf = lf.imread(portraits)
            ff = lf.largest(pf)
            if ff is not None:
                refs["portrait"] = lf.embed(pf, ff)
    sims = {k: [] for k in refs}
    front, faces, px = 0, 0, []
    phases = []
    for i in range(0, len(frames), 2):
        f = lf.largest(frames[i])
        if f is None:
            phases.append("B")
            continue
        faces += 1
        k = f["kps"]
        eye = abs(float(k[1, 0] - k[0, 0]))
        yaw = abs(float((k[2, 0] - (k[0, 0] + k[1, 0]) / 2) / max(eye, 1e-6)))
        px.append(float(f["box"][2] - f["box"][0]))
        if yaw < 0.25:
            front += 1
            phases.append("F")
            e = lf.embed(frames[i], f)
            for kk, r in refs.items():
                sims[kk].append(float(e @ r))
        else:
            phases.append("S")
    a, b = frames[0].astype("float32"), frames[-1].astype("float32")
    out.update({"sampled": len(range(0, len(frames), 2)), "faces": faces, "frontal": front,
                "face_px_median": round(float(np.median(px)), 1) if px else None,
                "phases": "".join(phases),
                "back_view_seen": "B" in "".join(phases)[2:-2],
                "loop_mad": round(float(np.abs(a - b).mean()), 2)})
    for kk, v in sims.items():
        out[f"id_vs_{kk}"] = {"mean": round(float(np.mean(v)), 3) if v else None, "min": round(float(np.min(v)), 3) if v else None}
    return out


# ------------------------------------------------------------------ the tool
def make_turnaround(character_or_image, out_dir, server_url="http://127.0.0.1:8188", seed=101, name=None, subject=None,
                    backdrop="white", turbo=None, movie_dir=None, portraits=None, run_face_check=True, booking=None,
                    timeout_s=1800, dry=False):
    """One 360-degree turnaround (3 s, 768 x 768, loops) of a character from one full-body photo.

    character_or_image: a picture path, or a character / cast name (looked up in movie_dir's character folder, then the pack cast).
    subject: optional, visible attributes only (hair, clothes, shoes, what the back looks like), e.g. "long wavy light-brown hair, a
             cream knitted sweater, light-blue jeans, white canvas sneakers". No face words: face words pull the camera into a
             close-up and the orbit never happens. None = the ORBIT caption alone (the tested recipe).
    backdrop: "white" = the pack's BACKDROP line (for a full-body photo on white); "keep" = no backdrop line, the orbit keeps the
              picture's own surroundings.
    booking: optional callable(kind, text) with kind "START" / "END" (the studio passes its GPU-coordination writer).
    dry: build and check everything, render nothing.
    Returns {ok, video_path, video_labeled, contact_sheet, seconds, recipe, notes, face_check, api_path} or {ok: False, needs/error}."""
    rec = pack_recipe()
    turbo = rec["turbo_default"] if turbo is None else bool(turbo)
    notes = []
    if not rec["lora_chain_ok"]:
        notes.append("the pack's LoRA order is no longer REALISM -> ORBIT -> TURBO; this module still renders in that order")
    if not rec["sheet_ref_bypassed"]:
        notes.append("the pack now has the sheet REF IMAGE 2 switched on; this module renders without it")
    who = name or (os.path.splitext(os.path.basename(character_or_image))[0] if _is_image(character_or_image) else str(character_or_image))
    who = re.sub(r"_?full[-_ ]?body.*$", "", who, flags=re.I) or who
    start, how = find_start_image(character_or_image, movie_dir)
    if not start:
        return {"ok": False, "needs": NEEDS_TEXT.format(who=who), "looked_in": how,
                "tell_user": f"For a turnaround I need one full-body photo of {who} on a plain white backdrop. I can make it with "
                             "H3R-IMAGE (studio preset, 1:1, the whole figure from head to shoes, arms down, facing the camera), "
                             "or you give me one. Then I make the turnaround from it."}
    info = inspect_start(start)
    notes += info.get("notes", [])
    if subject:
        bad = re.findall(r"\b(face|eyes?|freckles?|mole|lips|nose|cheeks?|eyebrows?|close-?up|portrait)\b", subject.lower())
        if bad:
            return {"ok": False, "error": f"subject names face details ({', '.join(sorted(set(bad)))}): these pull the camera into a "
                                          "close-up and the orbit stops. Describe hair, clothes, shoes and the back only."}
    order = rec["prompt_order"]
    if not subject:
        order = order.replace("The subject: {PROMPT}", "").replace("{PROMPT}", "")
    world = rec["backdrop_text"] if backdrop == "white" else ""
    prompt = " ".join(order.replace("{STYLE}", rec["orbit_text"]).replace("{PROMPT}", (subject or "").strip())
                      .replace("{WORLD}", world).split())
    label = recipe_name(rec, turbo)
    tag = f"{_slug(who) or 'turn'}_turn_s{seed}"
    os.makedirs(out_dir, exist_ok=True)
    base = server_url.rstrip("/")
    try:
        oi = json.loads(_http(base + "/object_info", timeout=120))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"the render server {base} does not answer ({type(e).__name__}: {e}). A person starts it.",
                "tell_user": "The render server is not running. Please start it, then ask me again."}
    api = build_api(rec, "START_IMAGE_PLACEHOLDER", prompt, seed, turbo, f"H3R_Turnaround/{tag}/{tag}", oi)
    miss, files = check_server(base, api, oi)
    if miss or files:
        return {"ok": False, "error": "the render server lacks " + "; ".join(x for x in (
                    f"node types {miss}" if miss else "", f"model / LoRA files {files}" if files else "") if x),
                "tell_user": "The render server is missing files the turnaround needs: " + ", ".join(miss + files) + ". "
                             "Nothing was downloaded; the setup agent or a person adds them."}
    api_path = _free_name(os.path.join(out_dir, f"{tag}_job_api.json"))
    meta = {"recipe": label, "prompt": prompt, "start_image": start, "start_from": how, "seed": seed, "turbo": turbo,
            "size": SIZE["1:1"], "frames": rec["length"], "fps": rec["fps"], "loras": rec["loras"], "server": base}
    if dry:
        json.dump({"meta": meta, "prompt": api}, open(api_path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        return {"ok": True, "dry_run": True, "api_path": api_path, "recipe": label, "prompt": prompt, "start_image": start, "notes": notes}
    t0 = time.time()
    if booking:
        booking("START", f"turnaround {who} seed {seed} ({label}, ~{SECONDS_PER_ORBIT[turbo]} s + model load)")
    try:
        api["9"]["inputs"]["image"] = _upload(base, start)
        json.dump({"meta": meta, "prompt": api}, open(api_path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        got, render_s = _queue_and_wait(base, api, timeout_s)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "api_path": api_path, "notes": notes,
                "tell_user": "The turnaround render failed; I can try again."}
    finally:
        if booking:
            booking("END", f"turnaround {who} seed {seed}")
    vids = [f for f in got if f["filename"].lower().endswith(".mp4")]
    if not vids:
        return {"ok": False, "error": f"no video came back (outputs: {[f['filename'] for f in got]})", "api_path": api_path}
    video = _download(base, vids[0], _free_name(os.path.join(out_dir, f"{tag}.mp4")))
    frames = _read_frames(video)
    lines = [label, f"{who} | seed {seed} | {rec['length']} frames {SIZE['1:1'][0]}x{SIZE['1:1'][1]} {rec['fps']} fps | "
                    f"start: {os.path.basename(start)}"]
    sheet = contact_sheet(frames, _free_name(os.path.join(out_dir, f"{tag}_contact.jpg")), lines)
    labeled = labeled_video(video, frames, _free_name(os.path.join(out_dir, f"{tag}_labeled.mp4")), lines, rec["fps"])
    out = {"ok": True, "video_path": video, "video_labeled": labeled, "contact_sheet": sheet, "start_image": start, "start_from": how,
           "recipe": label, "prompt": prompt, "seed": seed, "frames": len(frames), "render_seconds": render_s,
           "seconds": round(time.time() - t0, 1), "api_path": api_path, "notes": notes,
           "tell_user": f"Here is {who}'s 360-degree turnaround (3 s, loops). The contact sheet shows a view every 45 degrees."}
    if run_face_check:
        if portraits is None:
            p = os.path.join(CAST, f"{who[:1].upper() + who[1:]}_portraits_2x.png")
            portraits = p if os.path.isfile(p) else None
        try:
            out["face_check"] = face_check(frames, start, portraits)
        except Exception as e:  # noqa: BLE001
            out["face_check"] = {"error": f"{type(e).__name__}: {e}"}
    json.dump(out, open(_free_name(os.path.join(out_dir, f"{tag}_result.json")), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    return out


def _coord_booker(path, machine, owner):
    def book(kind, text):
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"- {dt.datetime.now():%Y-%m-%d %H:%M} CET {machine}: {owner} {kind} {' '.join(str(text).split())[:220]}\n")
    return book


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("character_or_image")
    ap.add_argument("--out", required=True)
    ap.add_argument("--server", default="http://127.0.0.1:8188")
    ap.add_argument("--seed", type=int, default=101)
    ap.add_argument("--name")
    ap.add_argument("--subject")
    ap.add_argument("--backdrop", default="white", choices=["white", "keep"])
    ap.add_argument("--no-turbo", action="store_true")
    ap.add_argument("--movie-dir")
    ap.add_argument("--portraits")
    ap.add_argument("--no-face-check", action="store_true")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--book", help="GPU_COORDINATION.md path: append START / END lines")
    ap.add_argument("--book-machine", default="PC")
    ap.add_argument("--book-owner", default="Mumpitz Studio (agent)")
    a = ap.parse_args()
    r = make_turnaround(a.character_or_image, a.out, a.server, a.seed, a.name, a.subject, a.backdrop, False if a.no_turbo else None,
                        a.movie_dir, a.portraits, not a.no_face_check, _coord_booker(a.book, a.book_machine, a.book_owner) if a.book else None,
                        dry=a.dry)
    print(json.dumps(r, indent=1, ensure_ascii=False))
