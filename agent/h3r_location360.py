"""h3r_location360.py: 360-degree locations for the Mumpitz Studio agent (Hermes), as a self-contained module (SCRIPT wires it).

One location = one 360 panorama of the place. Every shot of a scene takes its background picture out of the same panorama, so all
shots share one room / street. The pipeline (= the pack's H3R-360 workflow, same values):
  1. a perspective still of the place: given, or made with MiniMax H3-Image from a description (6 steps, euler_ancestral / simple)
  2. the still is projected onto a 2:1 equirect canvas, the rest pure #00ff00 (CPU; same math as the ErpCanvasFromPhoto node)
  3. H3-Image + the ERP-outpaint LoRA (step-800 checkpoint, on steps 1-3 of 6, base model after) with the canvas as "Picture 1" fills the
     green -> a full 360 panorama (1408 x 704). Prompt = the LoRA's fill sentence + a scene line (visible attributes of the place)
  4. leftover-green check (a top band can stay green): retry with a new seed, then with an added scene line
  5. optional 4x GAN upscale (wrap-padded; only with H3R_LOC360_UPSCALE = a model file, off by default). Boundary harmonize (the ErpHarmonizeBoundary math) is OFF by default: the LoRA redraws the
     photo area (keep MAE ~18/255), so the correction field carries content and leaves dark blotches
  6. pano.jpg with 360 metadata (GPano XMP: viewers open it as a sphere), preview, coverage contact sheet, location.json
Views: location_view() renders a true rectilinear camera view (never an ERP crop) for a shot type or yaw / focal length:
normal lenses only (28 mm floor unless allow_wide), level camera (pitch 0), vertical reframing by lens shift.
Shot text: never a camera direction or yaw in the prompt. The agent looks at the shot's view and writes
ONE sentence about what is visible behind the subject; background_line() checks it ('Behind <Subject N>, ...'). Optional: the whole
pano as the reference picture (shot_location_ref(picture="pano")): closest to the place, and the background sentence turns it.

    make_location_360(out_dir, description="a small cafe interior ...", server_url="http://127.0.0.1:8188")
    make_location_360(out_dir, start_image=r"...\\cafe.png", server_url=...)
    location_view(out_dir, shot="ots_a")                       # -> {"image": ..., "lens_line": "...", "warnings": [...]}
    location_view(out_dir, yaw=120, focal_mm=50)
Ports: only local servers. Public (default): the user's ComfyUI, H3R_RENDER_PORT / H3R_CREATOR_PORT, default :8188. In-house
(H3R_PUBLIC=0 or the marker): :8188, :8193, :8199 are refused, default :8196. Same rule as the studio. Nothing is downloaded or installed.
CLI: python -X utf8 -I h3r_location360.py make --out <dir> (--image <png> | --description <text>) --server http://127.0.0.1:PORT
     python -X utf8 -I h3r_location360.py views <location dir or pano png> [--shots wide,ots_a,...] [--out <dir>]
Needs numpy + opencv + Pillow (the studio's venv). Core math: erp360_core.py next to this file (the same file as in ComfyUI-Mickmumpitz-Nodes, nodes/panorama_tools)."""
import argparse
import datetime as dt
import importlib.util
import io
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
# Works in both layouts without edits: project (workflows/agent + workflows/comfy_nodes) and pack (<pack>/agent +
# <pack>/workflows/custom_nodes). H3R_WORKFLOWS_DIR overrides. Same rule as mumpitz_studio_mcp.
WF_DIR = os.environ.get("H3R_WORKFLOWS_DIR") or (os.path.join(os.path.dirname(HERE), "workflows")
          if os.path.isdir(os.path.join(os.path.dirname(HERE), "workflows")) else os.path.dirname(HERE))
PROJ = os.path.dirname(WF_DIR)
CORE_PATH = next((c for c in [os.path.join(HERE, "erp360_core.py")] + [os.path.join(WF_DIR, d, "ComfyUI-H3R-Location360", "erp360_core.py")
                              for d in ("custom_nodes", "comfy_nodes")] if os.path.isfile(c)),
                 os.path.join(HERE, "erp360_core.py"))
PACK_WF = os.path.join(WF_DIR, "261029_MICKMUMPITZ_H3R-360_1-0.json")
_spec = importlib.util.spec_from_file_location("erp360_core", CORE_PATH)
ec = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ec)

# Modes, the same rule as mumpitz_studio_mcp: public is the default. In-house = H3R_PUBLIC=0 or the marker file (never shipped).
INHOUSE_MARKER = os.environ.get("H3R_INHOUSE_MARKER") or os.path.join(PROJ, "H3R_INHOUSE.txt")
_pub_env = os.environ.get("H3R_PUBLIC", "").strip()
PUBLIC = (_pub_env != "0") if _pub_env else not os.path.isfile(INHOUSE_MARKER)
FORBIDDEN_PORTS = () if PUBLIC else (8188, 8193, 8199)
RENDER_PORT = int(os.environ.get("H3R_RENDER_PORT", "8188" if PUBLIC else "8196"))
DEFAULT_SERVER = f"http://127.0.0.1:{int(os.environ.get('H3R_CREATOR_PORT', str(RENDER_PORT)))}"   # H3-Image runs on the creator server
# ---- the recipe (H3R-360). The LoRA is ONE setting: env H3R_LOC360_LORA overrides. Default = the step-800 checkpoint
# (sha256 08265f30...985c5ebe, 155,109,896 B), on steps 1-3 of 6 = the split used by the step-500 / 700 / 800 evals. Was step 300 on all
# 6 steps (step 300: all-steps does not blur with the control; seam 2.01 vs 2.35 for steps 1-3); all later evals used steps 1-3.
H3I_DIT = "minimax_h3_image_pruned_int8_convrot.safetensors"
# The picture jobs use the video workflows' nvfp4 text encoder (15.7 GB instead of 27 GB): a picture <->
# video switch then keeps the text encoder, and in an A/B it was as fast with a face match of 0.59 vs 0.51 (int8, same refs).
# H3R_IMAGE_TE=qwen3vl_32b_minimax_h3_int8_convrot.safetensors brings back the int8 one.
H3I_TE = os.environ.get("H3R_IMAGE_TE", "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors")
# Reference pictures (character sheets, portraits, place pictures) go up at a 1024 short edge: the text encoder sees them at 1024
# anyway, and ComfyUI's reference latents (up to a 2048 short edge) were the slow part. Measured: a still 33 s -> 17 s warm,
# 109 s -> 25 s after a start (5376x3072 sheets), the face match no lower. H3R_REF_SHORT=0 sends them as they are.
REF_SHORT = int(os.environ.get("H3R_REF_SHORT", "1024") or 0)
H3I_VAE = "minimax_h3_image_vae_fp16.safetensors"
ERP_LORA_NAMES = ("minimax_h3_image_360_erp_outpaint_lora_v1.safetensors", "mickmumpitz-h3-image-360-panorama-v1.safetensors",          # the 360 panorama LoRA, published name
                  "T360c_H3I_ERP_r16_h012_000000800.safetensors")                # the same file under its earlier name
ERP_LORA = os.environ.get("H3R_LOC360_LORA", ERP_LORA_NAMES[0])
ERP_LORA_STRENGTH = float(os.environ.get("H3R_LOC360_LORA_STRENGTH", "1.0"))
ERP_LORA_STEPS = int(os.environ.get("H3R_LOC360_LORA_STEPS", "3"))   # LoRA on steps 1..K, base model after; 0 = LoRA on all 6 steps
STEPS = 6                                   # H3-Image is 6-step PDD-distilled: euler_ancestral (eta 1), simple, cfg 1
PANO_SIZE = (1408, 704)                     # the LoRA's training size
STILL_SIZE = (1824, 1024)                   # 16:9 H3-Image still
PHOTO_HFOV = 75.0                           # horizontal FOV the still is placed with (a test eval: hFOV 75)
FILL = ("Fill the green spaces according to the image. Outpaint as a seamless 360 equirectangular panorama (2:1). Keep the horizon "
        "level. Match left and right edges.")
RETRY_LINE = "the full ceiling or sky above and the full floor or ground below, evenly lit"   # caption-style addition on retry 2
STILL_TAIL = ", a photo taken with a level camera at eye height, a 35 mm lens, natural perspective"
UPSCALE_MODEL = os.environ.get("H3R_LOC360_UPSCALE", "")   # no upscale model in the pack; set a file name to upscale
# a real 360 closes (left / right edges meet) and keeps the photo where the canvas put it. Measured on the 1408 panos
# of the earlier GPU runs: good ones seam 1.1-2.2 x a usual column step, photo kept 0.80-0.91; a plain wide picture: seam 6.0,
# photo kept 0.51; a pano with a cut behind the camera: seam 7.3.
SEAM_MAX = float(os.environ.get("H3R_LOC360_SEAM_MAX", "3.0"))
PHOTO_KEPT_MIN = float(os.environ.get("H3R_LOC360_PHOTO_KEPT_MIN", "0.7"))
MIN_KNOWN_PCT = 5.0                         # a test: a photo covering < ~5 % of the canvas is a weak case
SECONDS = {"still": 40, "pano": 60, "upscale": 30}   # rough, 5090-class card, models loaded (ASSUMED until the GPU test)

# ---- camera / coverage. Focal lengths are full-frame equivalent on the long side of the frame (16:9: 35 mm = 54.4 deg).
SIZES = {"16:9": (1344, 768), "9:16": (768, 1344), "1:1": (768, 768)}   # the old views (focal_mm given, view_hfov=None)
# "the crops from the 360 are way too small, like the model cant really see anything. so make them larger and try to do
# lens correction to help with the wide angle lens feel" -> he picked "90 deg corrected" from cmp_views_lens.jpg:
# every view is 90 deg wide, general Pannini (d 0.7: straight verticals, no stretched edges), at a larger size. The shot's own lens
# still goes into the shot text (lens_line); the view is what the model sees of the place.
VIEW_HFOV = float(os.environ.get("H3R_VIEW_HFOV", "90"))
VIEW_PROJECTION = os.environ.get("H3R_VIEW_PROJECTION", "pannini")
VIEW_PANNINI_D = float(os.environ.get("H3R_VIEW_PANNINI_D", "0.7"))
VIEW_SIZES = {"16:9": (2048, 1152), "9:16": (1152, 2048), "1:1": (1536, 1536), "4:3": (1824, 1368), "3:4": (1368, 1824)}
MIN_FOCAL = ec.MIN_FOCAL_MM                # 28 mm: wider needs allow_wide=True (no wide-angle look)
MIN_DENSITY = 0.35                         # pano px per view px below which a view is called soft (warn). 1408 pano: 0.12-0.17;
                                           # 4x upscaled (5632): 0.48 at 50 mm, 0.69 at 35 mm, 0.37 at 65 mm
                                           # no upscale in the pack, so the hint says the soft view is fine as a background
# dyaw relative to the location's front (the direction of the original still). Two people A (screen left) and B (screen right) face
# each other across the front view; the camera arc stays on the near side of their line (180-degree rule). The pano is one point in
# space, so these are background plates for the shot directions, not true camera positions.
# Shot / reverse shot get OPPOSITE backgrounds. A's single and B's single (and the two over-the-shoulder
# shots) look about 180 degrees apart: A stands on the left, so the place behind A is to the left (-90), behind B to the right
# (+90). Was -30 / +30 and +40 / -40: the two backgrounds shared about half the picture. H3R_LOC360_COVERAGE_YAW sets the angle.
COVERAGE_YAW = float(os.environ.get("H3R_LOC360_COVERAGE_YAW", "90"))
SHOTS = {
    "establishing": {"dyaw": 0, "f": 35, "about": "the whole place, front direction"},
    "wide":         {"dyaw": 0, "f": 35, "about": "wide shot, front direction"},
    "two_shot":     {"dyaw": 0, "f": 40, "about": "both people, front direction"},
    "medium":       {"dyaw": 0, "f": 50, "about": "medium shot, front direction"},
    "ots_a":        {"dyaw": COVERAGE_YAW, "f": 50, "about": "over A's shoulder (A screen left) toward B: the background behind B"},
    "ots_b":        {"dyaw": -COVERAGE_YAW, "f": 50, "about": "over B's shoulder (B screen right) toward A: the background behind A"},
    "single_a":     {"dyaw": -COVERAGE_YAW, "f": 65, "about": "close single on A: the background behind A"},
    "single_b":     {"dyaw": COVERAGE_YAW, "f": 65, "about": "close single on B: the background behind B"},
    "reverse":      {"dyaw": 180, "f": 40, "about": "reverse angle: what the people see, the opposite side of the place"},
    "reverse_wide": {"dyaw": 180, "f": 35, "about": "wide reverse angle"},
    "left":         {"dyaw": -90, "f": 35, "about": "the left side of the place"},
    "right":        {"dyaw": 90, "f": 35, "about": "the right side of the place"},
}
# the text-only set map (h3r_setmap) keeps the earlier angles for these shots: a landmark on the right of the wide shot
# stays behind the right person in his single. "single,ots" in degrees; the 360 views use SHOTS above.
_SM = [float(x) for x in os.environ.get("H3R_SETMAP_COVERAGE_YAW", "30,40").split(",")[:2]]
SETMAP_DYAW = {"single_a": -_SM[0], "single_b": _SM[0], "ots_a": _SM[1], "ots_b": -_SM[1]}
SHEET_SHOTS = ("establishing", "two_shot", "ots_a", "ots_b", "single_a", "single_b", "reverse", "right")


# ------------------------------------------------------------------ small helpers
def _imread(p):
    from PIL import Image
    import numpy as np
    return np.asarray(Image.open(p).convert("RGB"))


def _imread_ref(p, short=None):
    """A reference picture for upload: downscaled (Lanczos) to a REF_SHORT short edge when it is larger; never upscaled."""
    from PIL import Image
    import numpy as np
    short = REF_SHORT if short is None else short
    im = Image.open(p).convert("RGB")
    if short and min(im.size) > short:
        s = short / min(im.size)
        im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))), Image.LANCZOS)
    return np.asarray(im)


def _imsave(p, a, q=92):
    from PIL import Image
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    im = Image.fromarray(a)
    if p.lower().endswith((".jpg", ".jpeg")):
        im.save(p, quality=q)
    else:
        im.save(p)
    return p


def _free_name(p):
    base, ext = os.path.splitext(p)
    n = 2
    while os.path.exists(p):
        p = f"{base}_v{n}{ext}"
        n += 1
    return p


def _font(size):
    from PIL import ImageFont
    for f in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            pass
    return ImageFont.load_default()


def save_pano_jpg(path, pano, q=93):
    """The pano as a JPEG with Google Photo Sphere XMP (GPano), so 360 viewers (Google Photos, Facebook, most desktop viewers)
    open it as a sphere."""
    from PIL import Image
    H, W = pano.shape[:2]
    xmp = ('<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
           'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" xmlns:GPano="http://ns.google.com/photos/1.0/panorama/" '
           f'GPano:ProjectionType="equirectangular" GPano:UsePanoramaViewer="True" GPano:CroppedAreaImageWidthPixels="{W}" '
           f'GPano:CroppedAreaImageHeightPixels="{H}" GPano:FullPanoWidthPixels="{W}" GPano:FullPanoHeightPixels="{H}" '
           'GPano:CroppedAreaLeftPixels="0" GPano:CroppedAreaTopPixels="0"/></rdf:RDF></x:xmpmeta><?xpacket end="w"?>')
    buf = io.BytesIO()
    Image.fromarray(pano).save(buf, "JPEG", quality=q)
    b = buf.getvalue()
    payload = b"http://ns.adobe.com/xap/1.0/\x00" + xmp.encode("utf-8")
    seg = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    open(path, "wb").write(b[:2] + seg + b[2:])
    return path


def lens_line(f_mm):
    """Positive, visible wording for the shot text (state the lens)."""
    look = "natural perspective" if f_mm >= 35 else "a slightly wide natural perspective"
    if f_mm >= 65:
        look = "natural perspective, a softly blurred background"
    return f"Shot on a {round(f_mm):d} mm lens at eye height, {look}, a level camera with straight vertical lines."


def reference_sentence(picture_n, f_mm, what="the place"):
    """THIS SHOT line for a view used as an extra reference picture (positive, visible attributes only)."""
    return (f"<Picture {picture_n}> shows {what} behind them, seen through this shot's camera: the same room, walls, objects and light "
            f"stay as in <Picture {picture_n}>, every frame a normal {round(f_mm):d} mm camera view.")


def pano_reference_sentence(picture_n, f_mm):
    """THIS SHOT line when the WHOLE pano is the reference picture (optional mode "pano"; wording of a GPU test /
    gpu_run6 H). It always shows the pano's centre side unless a background sentence says what is visible behind the subject."""
    return (f"<Picture {picture_n}> is a 360-degree equirectangular panorama of the place (the whole surroundings unrolled into one 2:1 "
            f"image, left and right edges meet). The shot happens inside this place: the same walls, objects and light as in "
            f"<Picture {picture_n}>, every frame a normal {round(f_mm):d} mm camera view.")


# The model has no sense of camera direction. "The camera faces the side opposite the cafe
# terrace", yaw words or "the left edge of Picture 3" never moved the background; a sentence about what is VISIBLE behind the subject
# did. So generated location text and the background sentence carry no direction words. strict = the background sentence ("opposite"
# alone counts); not strict = other shot text, where "sits opposite her friend" is normal blocking.
_DIR_COMMON = (r"\byaw\b|\breverse (?:angle|side|direction|view|shot of the place)\b|\b(?:left|right|top|bottom|far|outer) edges? of\b|"
               r"\bedges? of (?:the )?<?picture\b|\b(?:centre|center|middle|side|half) of (?:the )?<?picture\b|"
               r"\bcamera (?:faces|is facing|facing|points|is pointing|pointing|looks|is looking|turns|is turned|turned|aims|is aimed|swings|pans) "
               r"(?:to|toward|towards|at|away|round|around|back|the (?:other|opposite|left|right|front|back|centre|center|side))\b|"
               r"\b(?:faces|facing|turned|turns|looking) (?:toward|towards) the (?:other|opposite) (?:side|end|way)\b|"
               r"\bthe other side of the (?:place|room|street|square|panorama|picture)\b|\bbehind the camera\b|\bclockwise\b|"
               r"\bpanorama'?s? (?:centre|center|edges?|left|right)\b|\b(?:facing|faces|toward|towards) (?:the )?(?:north|south|east|west)\b")
_DIR_STRICT = re.compile(_DIR_COMMON + r"|\bopposite\b", re.I)
_DIR_LOOSE = re.compile(_DIR_COMMON + r"|\bopposite (?:side|direction|way|end)\b|\bside opposite\b", re.I)
_DIR_DEG = re.compile(r"(?<![\w.])(\d{1,3})\s*-?\s*(?:deg(?:ree)?s?\b|°)", re.I)


def direction_words(text, strict=True):
    """Camera-direction wording in text (list of the hits; [] = clean). "360-degree" (the pano's format) is not a direction."""
    t = text or ""
    hits = [m.group(0) for m in (_DIR_STRICT if strict else _DIR_LOOSE).finditer(t)]
    return hits + [m.group(0) for m in _DIR_DEG.finditer(t) if m.group(1) != "360"]


BACKGROUND_HOW = ("Look at this picture and write ONE short sentence about what is visible behind the subject: surfaces, colours, objects, "
                  "light and sky, near to far (e.g. 'Behind Lena, a narrow cobbled lane runs away between tall old houses: on the left a "
                  "pale peach house with grey shutters, on the right an ochre-yellow house, a pale overcast sky above the lane.'). "
                  "Only visible things, positive words; no camera direction, no degrees, no 'opposite', no talk about picture edges.")
BACKGROUND_MAX_WORDS = 60


def background_line(sentence, subject="<Subject 1>"):
    """The agent's background sentence -> the text for the [Shot 1] line: 'Behind <subject>, ...', one sentence, no direction words.
    Returns (line or None, [errors]). subject = the placeholder or the character's name (the studio swaps names for <Subject N>)."""
    s = re.sub(r"\s+", " ", (sentence or "")).strip()
    if not s:
        return None, []
    errs = []
    hits = direction_words(s, strict=True)
    if hits:
        errs.append(f"the background sentence names a camera direction ({', '.join(sorted(set(h.lower() for h in hits)))}); the model "
                    "has no sense of direction. Say only what is visible behind the person: surfaces, colours, objects, light, sky.")
    if len(re.findall(r"[.!?](?=\s+[A-Z<])", s)) > 0:
        errs.append("the background sentence must be one sentence (join the parts with a colon or commas)")
    if len(s.split()) > BACKGROUND_MAX_WORDS:
        errs.append(f"the background sentence has {len(s.split())} words; keep it under {BACKGROUND_MAX_WORDS} (the main things behind "
                    "the person, near to far)")
    if errs:
        return None, errs
    if not re.match(r"(?i)behind\b", s):
        first = s.split(" ", 1)
        if first[0] in ("A", "An", "The"):
            s = first[0].lower() + (" " + first[1] if len(first) > 1 else "")
        s = f"Behind {subject}, {s}"
    else:
        s = "B" + s[1:]
    s = s.rstrip(" ,;:")
    return (s if s[-1] in ".!" else s + "."), []


# ------------------------------------------------------------------ the location record
def _loc_read(j):
    """Location.json as stored -> paths of this computer: './x' is the place's folder; an absolute path from another
    computer or folder (a copied film) is found again below the place's folder. Its own folder is the place's folder."""
    rec = json.load(open(j, encoding="utf-8"))
    d = os.path.dirname(os.path.abspath(j))
    try:
        import h3r_projects as _hp
        rec = _hp.resolve(rec, d)
    except ImportError:
        pass
    rec["dir"] = d
    return rec


def _loc_write(rec, j):
    """Location.json with the paths inside the place's folder written relative ('./pano.png'): the film can be copied."""
    d = os.path.dirname(os.path.abspath(j))
    try:
        import h3r_projects as _hp
        out = _hp.relativize(rec, d)
        if isinstance(out.get("dir"), str) and _hp.looks_like_path(out["dir"]) and _hp._nc(out["dir"]) == _hp._nc(d):
            out["dir"] = "."
    except ImportError:
        out = rec
    json.dump(out, open(j, "w", encoding="utf-8"), indent=1, ensure_ascii=False)


def _loc_dir_and_record(location):
    """location: a location folder (with location.json), a location.json path, or a pano image path."""
    if isinstance(location, dict):
        return location.get("dir"), location
    p = str(location)
    if os.path.isdir(p):
        j = os.path.join(p, "location.json")
        if os.path.isfile(j):
            return p, _loc_read(j)
        cands = [f for f in os.listdir(p) if re.match(r"pano.*\.(png|jpg)$", f, re.I) and not f.lower().endswith("_preview.jpg")]
        if cands:
            return p, {"pano": os.path.join(p, sorted(cands)[0]), "front_yaw": 0.0}
        raise FileNotFoundError(f"no location.json or pano in {p}")
    if p.lower().endswith(".json"):
        return os.path.dirname(p), _loc_read(p)
    return os.path.dirname(p), {"pano": p, "front_yaw": 0.0}


def shot_params(shot=None, yaw=None, focal_mm=None, front_yaw=0.0):
    """(yaw, focal) for a shot type and/or explicit values. yaw is absolute (pano yaw); dyaw of the shot type is added to front_yaw."""
    if shot:
        s = SHOTS.get(str(shot).lower().replace("-", "_").replace(" ", "_"))
        if not s:
            raise ValueError(f"unknown shot type {shot!r}; known: {', '.join(SHOTS)}")
        y = front_yaw + s["dyaw"] if yaw is None else yaw
        f = s["f"] if focal_mm is None else focal_mm
    else:
        y = front_yaw if yaw is None else yaw
        f = 50.0 if focal_mm is None else focal_mm
    y = (float(y) + 180.0) % 360.0 - 180.0
    return y, float(f)


def location_view(location, shot=None, yaw=None, pitch=0.0, focal_mm=None, shift_y=0.0, aspect="16:9", out=None, allow_wide=False,
                  size=None, view_hfov=VIEW_HFOV):
    """One rectilinear camera view of the location for a shot: background reference / start-frame plate.
    shot: a SHOTS key (establishing, wide, two_shot, medium, ots_a, ots_b, single_a, single_b, reverse, reverse_wide, left, right)
    or None (then yaw / focal_mm). pitch stays 0 (level camera); use shift_y (+ = frame moves up, fraction of the height) to
    reframe vertically. Returns {ok, image, yaw, focal_mm, hfov_deg, lens_line, density, warnings}."""
    d, rec = _loc_dir_and_record(location)
    pano_p = rec.get("pano_upscaled") if rec.get("pano_upscaled") and os.path.isfile(rec.get("pano_upscaled")) else rec["pano"]
    pano = _imread(pano_p)
    y, f = shot_params(shot, yaw, focal_mm, float(rec.get("front_yaw", 0.0)))
    wide = view_hfov is not None                         # default: 90 deg corrected view (VIEW_*); None = the old focal view
    w, h = size or (VIEW_SIZES if wide else SIZES).get(aspect, (VIEW_SIZES if wide else SIZES)["16:9"])
    warnings = []
    if not wide and f < MIN_FOCAL and not allow_wide:
        return {"ok": False, "error": f"{f:g} mm is wider than {MIN_FOCAL:g} mm (wide-angle look). Use 35 mm for wide shots."}
    if abs(pitch) > 0:
        warnings.append(f"pitch {pitch:g} deg tilts the camera: verticals converge. shift_y keeps them straight.")
    if wide:
        img, info = ec.erp_view(pano, y, 0.0, f, w, h, shift_y=shift_y, hfov_deg=view_hfov, projection=VIEW_PROJECTION,
                                pannini_d=VIEW_PANNINI_D)
    else:
        img, info = ec.erp_view(pano, y, pitch, f, w, h, shift_y=shift_y, allow_wide=allow_wide)
    if info["src_px_per_out_px_centre"] < MIN_DENSITY:
        need = ec.needed_erp_width(w, f, MIN_DENSITY, h)
        warnings.append(f"soft: fine as a background, the video redraws the detail ({info['src_px_per_out_px_centre']:.2f} pano px "
                        f"per view px; a {need} px wide pano would be sharp)")
    lens_tag = f"{round(view_hfov)}deg" if wide else f"{round(f)}mm"
    name = f"view_{shot or 'yaw'}_y{round(y):+04d}_{lens_tag}_{w}x{h}.png".replace("+", "p").replace("-", "m")
    outp = out or os.path.join(d or ".", "views", name)
    _imsave(outp, img)
    return {"ok": True, "image": outp, "shot": shot, "yaw": round(y, 1), "pitch": pitch, "focal_mm": f, "hfov_deg": info["hfov_deg"],
            "shift_y": shift_y, "size": [w, h], "pano": pano_p, "density": info["src_px_per_out_px_centre"],
            "projection": info.get("projection"), "view_hfov": view_hfov if wide else None,
            "lens_line": lens_line(f), "warnings": warnings}


def shot_type_for(coverage=None, size=None, facing_side=None):
    """Studio shot fields -> a SHOTS key (+ focal override). coverage: wide | two_shot | over_shoulder | single | selfie (studio COVERAGE);
    size: EWS | WS | MS | MCU | CU | ECU | INSERT (studio SIZES); facing_side: screen side (left / right / centre, set_blocking) of the
    person who faces the camera (over_shoulder: the speaker; single: the one in frame). Returns (shot key, focal_mm or None)."""
    cov = (coverage or "").lower()
    sz = (size or "").upper()
    side = (facing_side or "").lower()
    close = sz in ("MCU", "CU", "ECU", "INSERT")
    if cov == "wide" or sz in ("EWS", "WS"):
        return "wide", None
    if cov == "over_shoulder":
        return ("ots_a" if side == "right" else "ots_b" if side == "left" else "medium"), (65.0 if close else None)
    if cov == "single":
        return ("single_b" if side == "right" else "single_a" if side == "left" else "medium"), (None if close else 50.0)
    if cov == "selfie":
        return "medium", 35.0          # a phone camera: the background is the front view at a phone-like normal-wide lens
    return ("two_shot" if cov in ("", "two_shot") else "medium"), (50.0 if sz == "MS" else None)


PICTURE_MODES = ("view", "pano")


def shot_location_ref(location, shot=None, n_char_refs=2, yaw=None, focal_mm=None, shift_y=0.0, aspect="16:9", out=None,
                      picture="view", background_sentence=None, subject="<Subject 1>"):
    """Everything a shot needs to use the location: the reference picture, its <Picture N> number (after the character references:
    1 character = 2 refs -> Picture 3; 2 characters = 4 refs -> Picture 5; no START FRAME), the sentence for THIS SHOT and the lens line.
    The studio uploads `image` and wires it with graft_location_ref().
    picture: "view" (default) = the rectilinear camera view is the reference; "pano" = the whole pano is the reference (closest match
    to the place, our GPU tests). With "pano" only a background sentence turns the place: without one the clip shows the
    pano's centre side.
    The background slot. `view_image` is always the rectilinear view of this shot; the agent looks at it and writes ONE sentence
    about what is visible behind the subject (`background_how`). Given as background_sentence, it comes back checked as
    `background_line` ('Behind <subject>, ...') and is part of shot_text_addition; with errors, `background_errors` says why."""
    if picture not in PICTURE_MODES:
        return {"ok": False, "error": f"picture: one of {', '.join(PICTURE_MODES)}"}
    v = location_view(location, shot=shot, yaw=yaw, focal_mm=focal_mm, shift_y=shift_y, aspect=aspect, out=out)
    if not v.get("ok"):
        return v
    n = int(n_char_refs) + 1
    v["view_image"] = v["image"]
    if picture == "pano":
        _d, rec = _loc_dir_and_record(location)
        v["image"] = rec["pano"]
        ref = pano_reference_sentence(n, v["focal_mm"])
    else:
        ref = reference_sentence(n, v["focal_mm"])
    bg, bg_errs = background_line(background_sentence, subject)
    v.update({"picture": picture, "picture_n": n, "ref_slot": f"ref_images.ref_image_{n}", "reference_sentence": ref,
              "background_sentence": background_sentence or None, "background_line": bg, "background_from": v["view_image"],
              "background_how": BACKGROUND_HOW,
              "shot_text_addition": ref + " " + v["lens_line"] + (" " + bg if bg else "")})
    if bg_errs:
        v["background_errors"] = bg_errs
    if picture == "pano" and not bg:
        v["warnings"] = list(v.get("warnings", [])) + ["full pano without a background sentence: the clip shows the pano's centre side "
                                                       "(the place's front), whatever the shot type"]
    return v


def graft_location_ref(api, image_name, ref_index, r2v_node="225:102", node_id="h3r_loc_ref"):
    """Add the location view as an extra reference to an H3R-VIDEO API prompt (studio templates: MiniMaxH3ReferenceToVideo = node
    225:102, refs ref_images.ref_image_1..). ref_index = the next free slot (3 for one character, 5 for two). Returns api."""
    if r2v_node not in api or api[r2v_node]["class_type"] != "MiniMaxH3ReferenceToVideo":
        raise RuntimeError(f"template: node {r2v_node} is not MiniMaxH3ReferenceToVideo")
    key = f"ref_images.ref_image_{int(ref_index)}"
    if key in api[r2v_node]["inputs"]:
        raise RuntimeError(f"template: {key} is already used")
    api[node_id] = {"class_type": "LoadImage", "inputs": {"image": image_name}, "_meta": {"title": "LOCATION VIEW (h3r_location360)"}}
    api[r2v_node]["inputs"][key] = [node_id, 0]
    return api


def coverage_sheet(location, dst, shots=SHEET_SHOTS, cell_w=448, title=None):
    """Contact sheet of the named views (4 per row), each labelled with shot, yaw, lens and density."""
    from PIL import Image, ImageDraw
    import numpy as np
    d, rec = _loc_dir_and_record(location)
    pano_p = rec.get("pano_upscaled") if rec.get("pano_upscaled") and os.path.isfile(rec.get("pano_upscaled")) else rec["pano"]
    pano = _imread(pano_p)
    cw, ch = cell_w, int(cell_w * 768 / 1344)
    cols = 4
    rows = math.ceil(len(shots) / cols)
    pano_h = int(cols * cw / 2)
    top = 70
    sheet = Image.new("RGB", (cols * cw, top + pano_h + rows * (ch + 46)), (24, 24, 24))
    dr = ImageDraw.Draw(sheet)
    dr.text((10, 8), title or os.path.basename(pano_p), fill=(255, 255, 255), font=_font(24))
    dr.text((10, 40), f"views: {VIEW_HFOV:.0f} deg, lens corrected ({VIEW_PROJECTION} {VIEW_PANNINI_D:g}), level camera; the shot's own lens "
                      f"goes into its text; density = pano px per view px ({VIEW_SIZES['16:9'][0]}x{VIEW_SIZES['16:9'][1]})",
            fill=(190, 190, 190), font=_font(16))
    pv = Image.fromarray(pano).resize((cols * cw, pano_h), Image.LANCZOS)
    sheet.paste(pv, (0, top))
    pdr = ImageDraw.Draw(sheet)
    out = []
    for i, s in enumerate(shots):
        y, f = shot_params(s, None, None, float(rec.get("front_yaw", 0.0)))
        img, info = ec.erp_view(pano, y, 0.0, f, *VIEW_SIZES["16:9"], hfov_deg=VIEW_HFOV, projection=VIEW_PROJECTION,
                                pannini_d=VIEW_PANNINI_D)
        r, c = divmod(i, cols)
        x0, y0 = c * cw, top + pano_h + r * (ch + 46)
        sheet.paste(Image.fromarray(img).resize((cw, ch), Image.LANCZOS), (x0, y0 + 42))
        dr.text((x0 + 6, y0 + 4), f"{s}", fill=(255, 255, 255), font=_font(18))
        dr.text((x0 + 6, y0 + 24), f"yaw {y:+.0f}  shot lens {f:g} mm | view {info['hfov_deg']:.0f} deg  density {info['src_px_per_out_px_centre']:.2f}",
                fill=(190, 190, 190), font=_font(14))
        # mark the view centre on the pano strip
        px = (y + 180.0) / 360.0 * cols * cw
        pdr.line([(px, top), (px, top + pano_h)], fill=(255, 210, 0), width=2)
        pdr.text((px + 3, top + 3 + 16 * (i % 4)), s, fill=(255, 210, 0), font=_font(14))
        # "are the individual crops from the 360 image saved out?" -> each sheet view also as a full-size file
        vw, vh = VIEW_SIZES["16:9"]
        vname = f"sheet_{s}_y{round(y):+04d}_{round(info['hfov_deg'])}deg_{vw}x{vh}.png".replace("+", "p").replace("-", "m")
        vpath = os.path.join(d, "views", vname)
        _imsave(vpath, img)
        out.append({"shot": s, "yaw": y, "focal_mm": f, "density": info["src_px_per_out_px_centre"], "image": vpath})
    sheet.save(dst, quality=90)
    return dst, out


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


def _upload_png(base, arr, stem):
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, "PNG")
    name = f"h3rloc_{uuid.uuid4().hex[:8]}_{stem}.png"
    b = uuid.uuid4().hex
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\nContent-Type: image/png\r\n\r\n").encode()
    body += buf.getvalue() + f"\r\n--{b}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\nfalse\r\n--{b}--\r\n".encode()
    r = json.loads(_http(base + "/upload/image", raw=body, ctype=f"multipart/form-data; boundary={b}", timeout=300))
    return (r.get("subfolder") + "/" if r.get("subfolder") else "") + r["name"]


# Windows error 1450 ("insufficient system resources") while ComfyUI reads model weights, or an out-of-memory error: the
# computer was short on memory for a moment (seen with a second program holding RAM). One retry after freeing the models.
MEMORY_ERRORS = ("hostbuf_file_reader_read", "error=1450", "insufficient system resources", "out of memory", "outofmemory",
                 "not enough memory", "unable to allocate")
NOTES = []        # plain notes for the user from the last job (read and cleared by the studio)
SHORT_ON_MEMORY = "The computer was short on memory for a moment; I freed it and tried again."
# one retry after 5 s failed twice in 16 stills on a 62 GB machine (15 GB free) -> free, wait, up to 3 more tries, then say so.
MEMORY_RETRIES = int(os.environ.get("H3R_MEMORY_RETRIES", "3"))
MEMORY_WAIT_S = float(os.environ.get("H3R_MEMORY_WAIT_S", "20"))
# worded so it does not match MEMORY_ERRORS (an outer wrapper must not retry it again)
MEMORY_GIVE_UP = ("The computer did not have enough free memory to load the models, even after freeing them and trying {n} more "
                  "times. Close other programs (web browser, games, other AI apps) and try again.")


def memory_retry(run, free):
    """run() -> result; on a memory error: free(), wait MEMORY_WAIT_S, run again, up to MEMORY_RETRIES times; then MEMORY_GIVE_UP."""
    try:
        return run()
    except RuntimeError as e:
        if not is_memory_error(e):
            raise
    for k in range(MEMORY_RETRIES):
        try:
            free()
        except Exception:
            pass
        time.sleep(MEMORY_WAIT_S)
        try:
            out = run()
            NOTES.append(SHORT_ON_MEMORY)
            return out
        except RuntimeError as e:
            if not is_memory_error(e):
                raise
    raise RuntimeError(MEMORY_GIVE_UP.format(n=MEMORY_RETRIES))


def is_memory_error(e):
    return any(x in str(e).lower() for x in MEMORY_ERRORS)


def _queue_and_wait(base, api, timeout_s=1800):
    return memory_retry(lambda: _queue_and_wait_once(base, api, timeout_s),
                        lambda: _http(base + "/free", {"unload_models": True, "free_memory": True}))


H3I_TE_INT8 = "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
_TE_LIST = {}


def fit_text_encoder(base, api):
    """The picture jobs ask for the nvfp4 text encoder (the one the video workflows already use, so every studio install
    has it). When this ComfyUI does not list it but has the int8 one, the job uses the int8 one instead, with a note once."""
    want = {k for k, v in api.items() if v.get("class_type") == "CLIPLoader" and v.get("inputs", {}).get("clip_name") == H3I_TE}
    if not want or H3I_TE == H3I_TE_INT8:
        return api
    if base not in _TE_LIST:
        try:
            info = json.loads(_http(base + "/object_info/CLIPLoader"))
            _TE_LIST[base] = set(info["CLIPLoader"]["input"]["required"]["clip_name"][0])
        except Exception:
            return api                          # cannot tell: leave it, ComfyUI names the missing file itself
    have = _TE_LIST[base]
    if H3I_TE not in have and H3I_TE_INT8 in have:
        for k in want:
            api[k]["inputs"]["clip_name"] = H3I_TE_INT8
        note = f"The faster picture text encoder ({H3I_TE}) is not on this computer; pictures use the int8 one."
        if note not in NOTES:
            NOTES.append(note)
    return api


_FAST_CACHE = {}
_UNET_LIST = {}


def fast_dits():
    """Low-precision models on Blackwell: {standard DiT file: faster file} for the switches that are
    on. The manifest's fast_alternatives name the switch (env, e.g. H3R_VIDEO_DIT=w6a8) and the file each value loads instead."""
    if "list" not in _FAST_CACHE:
        try:
            _FAST_CACHE["list"] = json.load(open(os.path.join(HERE, "setup", "models_manifest.json"), encoding="utf-8")).get("fast_alternatives", [])
        except Exception:  # noqa: BLE001
            _FAST_CACHE["list"] = []
    return {a["replaces_file"]: a["file"] for a in _FAST_CACHE["list"] if a.get("replaces_file")
            and os.environ.get(a.get("switch", ""), "").strip().lower() == str(a.get("value", "")).lower()}


def _fast_min(fast_file):
    """The oldest ComfyUI that loads this fast file (manifest min_comfyui), as a tuple; (0,) when none is named."""
    a = next((x for x in _FAST_CACHE.get("list", []) if x.get("file") == fast_file), {})
    return tuple(int(x) for x in re.findall(r"\d+", str(a.get("min_comfyui", "0")))[:3]) or (0,)


_COMFY_VER = {}


def _comfy_version(base):
    """(0, 45, 2) from the server's /system_stats; None when it cannot be read."""
    if base not in _COMFY_VER:
        try:
            v = json.loads(_http(base + "/system_stats")).get("system", {}).get("comfyui_version", "")
            _COMFY_VER[base] = tuple(int(x) for x in re.findall(r"\d+", str(v))[:3]) or None
        except Exception:  # noqa: BLE001
            _COMFY_VER[base] = None
    return _COMFY_VER[base]


def fit_dit(base, api, have=None):
    """A graph's DiT is swapped for the faster file the switch asks for (fast_dits) when this ComfyUI lists it; when it
    does not, the standard file stays, with a note once. have = the server's UNETLoader list when the caller has it."""
    fast = fast_dits()
    want = [k for k, v in api.items() if v.get("class_type") == "UNETLoader" and v.get("inputs", {}).get("unet_name") in fast]
    if not want:
        return api
    if have is None:
        if base not in _UNET_LIST:
            try:
                info = json.loads(_http(base + "/object_info/UNETLoader"))
                _UNET_LIST[base] = set(info["UNETLoader"]["input"]["required"]["unet_name"][0])
            except Exception:
                return api                      # cannot tell: keep the standard file, which every install has
        have = _UNET_LIST[base]
    norm = lambda s: s.replace("\\", "/").lower()
    have = {norm(x) for x in have}
    for k in want:
        std = api[k]["inputs"]["unet_name"]
        ver, need = _comfy_version(base), _fast_min(fast[std])
        if ver is not None and ver < need:
            # ComfyUI 0.37 lists the w6a8 file but cannot load it ('w6a8_int8'); 0.45.2 can
            note = (f"This ComfyUI ({'.'.join(map(str, ver))}) is too old for the faster model {fast[std]} (it needs "
                    f"{'.'.join(map(str, need))} or newer); this job uses {std}. Updating ComfyUI makes the faster model work.")
            if note not in NOTES:
                NOTES.append(note)
        elif norm(fast[std]) in have:
            api[k]["inputs"]["unet_name"] = fast[std]
        else:
            note = f"The faster model {fast[std]} is not on this computer; this job uses {std}."
            if note not in NOTES:
                NOTES.append(note)
    return api


BEFORE_JOB = AFTER_JOB = None    # the studio's memory rule (one model set in memory, free only when the LLM needs it)


def _queue_and_wait_once(base, api, timeout_s=1800):
    """Queue and wait with the stall watchdog (a stall stops only this job, tries once more, then asks for a
    ComfyUI restart; h3r_watchdog)."""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    fit_text_encoder(base, api)
    fit_dit(base, api)
    if BEFORE_JOB:
        BEFORE_JOB(base, api)
    import h3r_watchdog as hw
    res = hw.queue_and_wait(base, api, f"h3r-studio-loc360-{os.getpid()}", _http, timeout_s, 2, ("images",), NOTES)
    if AFTER_JOB:
        AFTER_JOB(base, api)
    return res


def _fetch_img(base, f):
    from PIL import Image
    import numpy as np
    q = urllib.parse.urlencode({"filename": f["filename"], "subfolder": f["subfolder"], "type": f["type"]})
    return np.asarray(Image.open(io.BytesIO(_http(f"{base}/view?{q}", timeout=600))).convert("RGB"))


def _h3i_api(prompt, W, H, seed, prefix, image_name=None, lora=None, lora_strength=1.0, lora_steps=None):
    """H3-Image graph (stock nodes): MiniMaxH3ImageConditioning (image_1 = the canvas if given) -> CFGGuider cfg 1 (negative = zero) ->
    euler_ancestral / simple / 6 steps. lora_steps None = LoRA on all 6 steps (a test step 300: all-steps does not blur with the
    control; seam 2.01 vs 2.35 for steps 1-3), or K = LoRA on steps 1..K, base model after (the eval's split)."""
    g = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": H3I_DIT, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": H3I_TE, "type": "minimax", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": H3I_VAE}},
        "5": {"class_type": "MiniMaxH3ImageConditioning", "inputs": {"clip": ["2", 0], "vae": ["3", 0], "prompt": prompt, "width": W, "height": H}},
        "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
        "8": {"class_type": "SamplerEulerAncestral", "inputs": {"eta": 1.0, "s_noise": 1.0}},
        "9": {"class_type": "BasicScheduler", "inputs": {"model": ["1", 0], "scheduler": "simple", "steps": STEPS, "denoise": 1.0}},
        "10": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed)}},
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["20", 0], "vae": ["3", 0]}},
        "13": {"class_type": "SaveImage", "inputs": {"images": ["12", 0], "filename_prefix": prefix}},
    }
    if image_name:
        g["30"] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
        g["5"]["inputs"]["images.image_1"] = ["30", 0]
    model = ["1", 0]
    if lora:
        g["4"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["1", 0], "lora_name": lora, "strength_model": float(lora_strength)}}
        model = ["4", 0]
    g["7"] = {"class_type": "CFGGuider", "inputs": {"model": model, "positive": ["5", 0], "negative": ["6", 0], "cfg": 1.0}}
    if lora and lora_steps:
        g["14"] = {"class_type": "SplitSigmas", "inputs": {"sigmas": ["9", 0], "step": int(lora_steps)}}
        g["15"] = {"class_type": "DisableNoise", "inputs": {}}
        g["7b"] = {"class_type": "CFGGuider", "inputs": {"model": ["1", 0], "positive": ["5", 0], "negative": ["6", 0], "cfg": 1.0}}
        g["20"] = {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["10", 0], "guider": ["7", 0], "sampler": ["8", 0],
                                                                    "sigmas": ["14", 0], "latent_image": ["5", 1]}}
        g["21"] = {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["15", 0], "guider": ["7b", 0], "sampler": ["8", 0],
                                                                    "sigmas": ["14", 1], "latent_image": ["20", 0]}}
        g["12"]["inputs"]["samples"] = ["21", 0]
    else:
        g["20"] = {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["10", 0], "guider": ["7", 0], "sampler": ["8", 0],
                                                                    "sigmas": ["9", 0], "latent_image": ["5", 1]}}
    return g


def pano_check(pano, canvas=None, known=None):
    """Is this a real 360 panorama? seam_ratio = the jump between the last and the first column against the usual step
    between neighbouring columns (a closed 360 continues across the join); photo_kept = how well the pano still holds the photo
    where the canvas placed it (correlation of a small grey copy inside the photo area; a model that ignored the canvas and drew a
    wide picture moves and rescales it). Returns {ok, seam_ratio, photo_kept, why}."""
    import numpy as np
    f = pano.astype(np.float32)
    h, w = f.shape[:2]
    seam = float(np.abs(f[:, -1] - f[:, 0]).mean()) / max(float(np.abs(np.diff(f[:, w // 4: 3 * w // 4], axis=1)).mean()), 1e-3)
    out = {"seam_ratio": round(seam, 2), "photo_kept": None, "why": []}
    if seam > SEAM_MAX:
        out["why"].append(f"the left and right edges do not meet (seam {seam:.1f}, a closed 360 is below {SEAM_MAX:g})")
    if canvas is not None and known is not None and known.any():
        import cv2
        k = cv2.erode(known.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
        if k.any():
            ys, xs = np.where(k)
            y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
            a = cv2.resize(cv2.cvtColor(canvas[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY).astype(np.float32), (64, 32))
            b = cv2.resize(cv2.cvtColor(pano[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY).astype(np.float32), (64, 32))
            mm = cv2.resize(k[y0:y1, x0:x1].astype(np.uint8), (64, 32)) > 0
            if mm.sum() > 20 and a[mm].std() > 1e-3 and b[mm].std() > 1e-3:
                out["photo_kept"] = round(float(np.corrcoef(a[mm], b[mm])[0, 1]), 2)
                if out["photo_kept"] < PHOTO_KEPT_MIN:
                    out["why"].append(f"the photo is not where the canvas put it (kept {out['photo_kept']:.2f}, a 360 keeps "
                                      f"{PHOTO_KEPT_MIN:g} or more): the model drew a wide picture instead of the panorama")
    out["ok"] = not out["why"]
    return out


def seam_picture(pano, path):
    """The right edge of the pano next to its left edge (yellow line = the join), to look at."""
    import cv2
    import numpy as np
    h, w = pano.shape[:2]
    k = max(64, min(w // 6, 512))
    j = np.ascontiguousarray(np.hstack([pano[:, w - k:], pano[:, :k]]))
    cv2.line(j, (k, 0), (k, h - 1), (0, 255, 255), 1)
    return _imsave(path, j)


def _upscale_api(image_name, model, prefix):
    return {"1": {"class_type": "LoadImage", "inputs": {"image": image_name}},
            "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": model}},
            "3": {"class_type": "ImageUpscaleWithModel", "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]}},
            "4": {"class_type": "SaveImage", "inputs": {"images": ["3", 0], "filename_prefix": prefix}}}


def check_server(base, apis):
    """Missing node classes or model / LoRA files on the server (read only, /object_info)."""
    oi = json.loads(_http(base + "/object_info", timeout=120))
    miss, files = set(), set()
    for api in apis:
        for v in api.values():
            if v["class_type"] not in oi:
                miss.add(v["class_type"])
                continue
            spec = {**oi[v["class_type"]].get("input", {}).get("required", {}), **oi[v["class_type"]].get("input", {}).get("optional", {})}
            for k in ("unet_name", "clip_name", "vae_name", "lora_name", "model_name"):
                if k in v["inputs"] and k in spec and isinstance(spec[k][0], list) and v["inputs"][k] not in spec[k][0]:
                    files.add(v["inputs"][k])
    return sorted(miss), sorted(files)


def recipe_label(lora=ERP_LORA, lora_steps=ERP_LORA_STEPS, upscaled=False):
    st = "all 6 steps" if not lora_steps else f"steps 1-{lora_steps}"
    lab = (f"H3R-360 - H3-Image + ERP LoRA {os.path.splitext(os.path.basename(lora))[0]} ({ERP_LORA_STRENGTH:g}, {st}) - "
           f"euler_ancestral / simple - {STEPS} steps - {PANO_SIZE[0]}x{PANO_SIZE[1]}")
    return lab + (f" - 4x {UPSCALE_MODEL}" if upscaled else "")


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")[:40]


# ------------------------------------------------------------------ the tool
def make_location_360(out_dir, start_image=None, description=None, scene_text=None, server_url="http://127.0.0.1:8188", seed=101,
                      photo_hfov=PHOTO_HFOV, lora=None, lora_steps=None, retries=2, upscale=False, harmonize=False, name=None, booking=None,
                      sheet=True, dry=False, timeout_s=1800):
    """A 360 panorama of one place, for all shots of a scene.

    start_image: a perspective photo / still of the place (level camera, eye height, landscape). If None, description is
                 rendered first as an H3-Image still (16:9, the place without people).
    description: visible attributes of the place, positive wording ("a small cafe interior with wooden tables, warm pendant lamps,
                 large windows with daylight"). Also the scene line of the outpaint prompt when scene_text is None.
    scene_text: short caption-style line for the outpaint ("a cafe, warm pendant lamps, wooden tables, large windows"); optional.
    photo_hfov: horizontal field of view the still is placed with (75 = a 16:9 still from H3-Image, as in our eval).
    lora / lora_steps: override the ERP LoRA file; lora_steps K = LoRA only on steps 1..K, 0 = all 6 steps (default ERP_LORA_STEPS = 3).
    retries: extra tries when green is left (1st: new seed; 2nd: new seed + a line asking for the full ceiling / sky and floor).
    upscale: 4x GAN upscale of the finished pano (wrap-padded), only when H3R_LOC360_UPSCALE names a model file (none ships with
             the pack). A 1408 pano gives views at 0.12-0.17 pano px per view px; 4x would give 0.48-0.69.
    harmonize: boundary colour match to the canvas photo (off: blotches when the model redraws the photo area).
    booking: optional callable(kind, text) for GPU_COORDINATION START / END lines. dry: build and check, render nothing.
    Returns {ok, dir, pano, pano_jpg, preview, sheet, location_json, green_check, tries, recipe, notes, tell_user}."""
    import numpy as np
    pick = not lora and not os.environ.get("H3R_LOC360_LORA")     # whichever name of the 360 LoRA the server has
    lora = lora or ERP_LORA
    lora_steps = ERP_LORA_STEPS if lora_steps is None else int(lora_steps)
    notes = []
    if not start_image and not description:
        return {"ok": False, "error": "give start_image (a photo of the place) or description (what the place looks like)"}
    name = name or (os.path.splitext(os.path.basename(start_image))[0] if start_image else _slug(description)[:24]) or "location"
    os.makedirs(out_dir, exist_ok=True)
    base = server_url.rstrip("/")
    scene = (scene_text or (description or "")).strip().rstrip(".")
    if not scene:
        notes.append("no scene line: the outpaint got only the fill sentence. Give scene_text (what the whole place looks like, "
                     "visible attributes) for a panorama that matches the photo")
    t0 = time.time()
    # dry API for the server check (placeholders)
    apis = [_h3i_api(FILL, *PANO_SIZE, seed, "x", "x.png", lora, ERP_LORA_STRENGTH, lora_steps)]
    if not start_image:
        apis.append(_h3i_api("x", *STILL_SIZE, seed, "x"))
    try:
        if upscale and not UPSCALE_MODEL:
            upscale = False
        if upscale:
            um, uf = check_server(base, [_upscale_api("x.png", UPSCALE_MODEL, "x")])
            if um or uf:
                upscale = False
                notes.append(f"no 4x upscale: the server lacks {um + uf}; views of this pano are soft (about 0.12-0.17 pano px per view px)")
        miss, files = check_server(base, apis)
        if pick and lora in files:
            for alt in ERP_LORA_NAMES:
                if alt != lora and alt not in check_server(base, [_h3i_api(FILL, *PANO_SIZE, seed, "x", "x.png", alt,
                                                                             ERP_LORA_STRENGTH, lora_steps)])[1]:
                    files, lora = [f for f in files if f != lora], alt
                    break
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"the render server {base} does not answer ({type(e).__name__}: {e})",
                "tell_user": "The render server is not running. Please start it, then ask me again."}
    if miss or files:
        return {"ok": False, "error": "the render server lacks " + "; ".join(x for x in (
            f"node types {miss}" if miss else "", f"model / LoRA files {files}" if files else "") if x),
                "tell_user": "The render server is missing what the 360 location needs: " + ", ".join(miss + files) +
                             ". Nothing was downloaded; the setup agent or a person adds them."}
    if dry:
        return {"ok": True, "dry_run": True, "recipe": recipe_label(lora, lora_steps, upscale), "notes": notes}
    if booking:
        est = SECONDS["pano"] * (1 + retries) + (0 if start_image else SECONDS["still"]) + (SECONDS["upscale"] if upscale else 0)
        booking("START", f"360 location {name} seed {seed} (H3-Image still + ERP pano, ~{est // 60 + 1} min max)")
    tries = []
    try:
        # 1 the still
        if start_image:
            photo = _imread(start_image)
            still_p = start_image
        else:
            files_, secs = _queue_and_wait(base, _h3i_api(description.strip().rstrip(".") + STILL_TAIL, *STILL_SIZE, seed,
                                                          f"H3R_360/{_slug(name)}/{_slug(name)}_still"), timeout_s)
            photo = _fetch_img(base, files_[0])
            still_p = _imsave(_free_name(os.path.join(out_dir, "still.png")), photo)
            tries.append({"step": "still", "seconds": secs})
        # 2 the canvas
        canvas, known, cinfo = ec.canvas_from_photo(photo, PANO_SIZE[0], PANO_SIZE[1], photo_hfov)
        if cinfo["known_pct"] < MIN_KNOWN_PCT:
            notes.append(f"the still covers only {cinfo['known_pct']:.1f} % of the canvas (below ~5 % is a weak case)")
        canvas_p = _imsave(_free_name(os.path.join(out_dir, "canvas.png")), canvas)
        cname = _upload_png(base, canvas, "canvas")
        # 3 + 4 outpaint, green check, retries
        pano, chk, best_score = None, None, None
        for k in range(1 + max(0, int(retries))):
            sd = int(seed) + k
            sc = scene if k < 2 else (scene + ", " + RETRY_LINE if scene else RETRY_LINE)
            prompt = (FILL + " " + sc).strip()
            files_, secs = _queue_and_wait(base, _h3i_api(prompt, *PANO_SIZE, sd, f"H3R_360/{_slug(name)}/{_slug(name)}_pano_s{sd}",
                                                          cname, lora, ERP_LORA_STRENGTH, lora_steps), timeout_s)
            raw = _fetch_img(base, files_[0])
            chk = ec.green_check(raw)
            pc = pano_check(raw, canvas, known)
            raw_p = _imsave(_free_name(os.path.join(out_dir, f"pano_raw_s{sd}.png")), raw)
            tries.append({"step": "pano", "seed": sd, "prompt": prompt, "seconds": secs, "green": chk, "raw": raw_p, "pano_check": pc})
            score = (not pc["ok"], chk["green_pct"], pc["seam_ratio"])
            if pano is None or score < best_score:
                pano, best_green, best_seed, best_pc, best_score, best_raw = raw, chk["green_pct"], sd, pc, score, raw_p
            if chk["ok"] and pc["ok"]:
                break
        n_pano = sum(1 for t_ in tries if t_.get("step") == "pano")
        if not best_pc["ok"]:          # not a real 360 after every try -> nothing stored, said plainly
            sp = seam_picture(pano, _free_name(os.path.join(out_dir, "seam_check.jpg")))
            return {"ok": False, "not_360": True, "tries": tries, "notes": notes, "pano_check": best_pc, "best_try": best_raw,
                    "seam_picture": sp,
                    "error": f"no real 360 panorama after {n_pano} tries: " + "; ".join(best_pc["why"]),
                    "tell_user": (f"The 360 of this place did not come out right after {n_pano} tries: "
                                  + "; ".join(best_pc["why"]) + ". I kept nothing as the location, so the shots keep what "
                                  "they had. I can try again with a new seed, or start from another picture of the place.")}
        if not chk["ok"] and best_green > 0:
            notes.append(f"green left after {n_pano} tries (best seed {best_seed}, {best_green:.2f} %); kept the best one")
        # 5 harmonize (+ upscale)
        if pano.shape[:2] != canvas.shape[:2]:
            notes.append(f"the model returned {pano.shape[1]}x{pano.shape[0]}, the canvas is {canvas.shape[1]}x{canvas.shape[0]}")
        harm, maxc = ec.harmonize_boundary(pano, canvas, known) if harmonize else (pano, 0.0)
        pano_p = _imsave(os.path.join(out_dir, "pano.png"), harm) if not os.path.exists(os.path.join(out_dir, "pano.png")) else \
            _imsave(_free_name(os.path.join(out_dir, "pano.png")), harm)
        up_p = None
        if upscale:
            pad = 64
            padded = np.concatenate([harm[:, -pad:], harm, harm[:, :pad]], 1)
            files_, secs = _queue_and_wait(base, _upscale_api(_upload_png(base, padded, "pano_pad"), UPSCALE_MODEL,
                                                              f"H3R_360/{_slug(name)}/{_slug(name)}_pano_up"), timeout_s)
            big = _fetch_img(base, files_[0])
            s = big.shape[1] // padded.shape[1]
            big = big[:, pad * s: pad * s + harm.shape[1] * s]
            up_p = _imsave(_free_name(os.path.join(out_dir, f"pano_x{s}.png")), big)
            tries.append({"step": "upscale", "seconds": secs, "size": [big.shape[1], big.shape[0]]})
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "tries": tries, "notes": notes,
                "tell_user": "The 360 location render failed; I can try again."}
    finally:
        if booking:
            booking("END", f"360 location {name}")
    rec = {"name": name, "dir": out_dir, "pano": pano_p, "pano_upscaled": up_p, "still": still_p, "canvas": canvas_p,
           "front_yaw": 0.0, "photo_hfov": photo_hfov, "known_pct": cinfo["known_pct"], "description": description,
           "scene_text": scene, "seed": best_seed, "green_check": ec.green_check(harm), "harmonize_max_correction": maxc,
           "pano_check": best_pc,
           "recipe": recipe_label(lora, lora_steps, bool(up_p)), "lora": lora, "lora_steps": lora_steps, "made": dt.datetime.now().isoformat(timespec="seconds"),
           "conventions": "yaw 0 = the still's direction (pano centre), + = to the right; pitch + = up; lens = full-frame equivalent on the long side"}
    rec["pano_jpg"] = save_pano_jpg(_free_name(os.path.join(out_dir, "pano_360.jpg")), _imread(up_p) if up_p else harm)
    prev = harm.copy()
    from PIL import Image, ImageDraw
    pim = Image.fromarray(prev)
    ImageDraw.Draw(pim).rectangle([0, 0, pim.width, 26], fill=(24, 24, 24))
    ImageDraw.Draw(pim).text((6, 4), rec["recipe"] + f" | seed {best_seed}", fill=(255, 255, 255), font=_font(15))
    rec["preview"] = os.path.join(out_dir, "preview.jpg")
    pim.save(_free_name(rec["preview"]), quality=90)
    if sheet:
        rec["sheet"], _ = coverage_sheet(rec, _free_name(os.path.join(out_dir, "coverage_sheet.jpg")), title=f"{name} | {rec['recipe']}")
    rec["tries"] = tries
    rec["notes"] = notes
    jp = os.path.join(out_dir, "location.json")
    if os.path.exists(jp):
        jp = _free_name(jp)
    _loc_write(rec, jp)
    rec.update({"ok": True, "location_json": jp, "seconds": round(time.time() - t0, 1),
                "tell_user": "Here is the 360 view of the place (open pano_360.jpg in a 360 viewer) and a sheet of camera views for the shots."})
    return rec


def _coord_booker(path, machine, owner):
    def book(kind, text):
        pre = f"{machine}: "
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"- {dt.datetime.now():%Y-%m-%d %H:%M} CET {pre}{owner} {kind} {' '.join(str(text).split())[:220]}\n")
    return book


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("make")
    a1.add_argument("--out", required=True)
    a1.add_argument("--image")
    a1.add_argument("--description")
    a1.add_argument("--scene")
    a1.add_argument("--server", default=DEFAULT_SERVER)
    a1.add_argument("--seed", type=int, default=101)
    a1.add_argument("--hfov", type=float, default=PHOTO_HFOV)
    a1.add_argument("--lora")
    a1.add_argument("--lora-steps", type=int, help=f"LoRA on steps 1..K, base model after; 0 = all 6 steps (default {ERP_LORA_STEPS})")
    a1.add_argument("--retries", type=int, default=2)
    a1.add_argument("--no-upscale", action="store_true")
    a1.add_argument("--upscale", action="store_true", help="4x upscale with H3R_LOC360_UPSCALE (a model file the server has)")
    a1.add_argument("--harmonize", action="store_true")
    a1.add_argument("--name")
    a1.add_argument("--dry", action="store_true")
    a1.add_argument("--book", help="GPU_COORDINATION.md path: append START / END lines")
    a1.add_argument("--book-machine", default="PC")
    a1.add_argument("--book-owner", default="Mumpitz Studio (agent)")
    a2 = sub.add_parser("views")
    a2.add_argument("location")
    a2.add_argument("--shots", default=",".join(SHEET_SHOTS))
    a2.add_argument("--out")
    a = ap.parse_args()
    if a.cmd == "make":
        r = make_location_360(a.out, a.image, a.description, a.scene, a.server, a.seed, a.hfov, a.lora, a.lora_steps, a.retries, a.upscale and not a.no_upscale, a.harmonize,
                              a.name, _coord_booker(a.book, a.book_machine, a.book_owner) if a.book else None, dry=a.dry)
    else:
        outs = [location_view(a.location, shot=s, out=os.path.join(a.out, f"{s}.png") if a.out else None) for s in a.shots.split(",")]
        r = {"views": outs}
    print(json.dumps(r, indent=1, ensure_ascii=False, default=str))
