"""H3R 3D layout: a simple gray-box set from the user's words, a camera per shot from its framing and
move, a top-down plan the user can read, and a gray layout clip that drives the final shot through H3R-VIDEO's 'Exact layout'
(Fun ControlNet: the mode that follows a Blender layout).

The agent writes the set as a small spec (metres; x = right, y = away from the front, z = up; the front of the set faces -y):
  objects: [{"name": "steps", "kind": "stairs", "at": [0, 0], "size": [6, 7, 4], "steps": 24, "rotate": 0}, ...]
     kinds: box, wall, platform, stairs, cylinder, cone, sphere, gate, tree, car, table, chair, bed, door, window
     at = the middle of the object's foot (stairs: the middle of the lowest step's front edge; they rise along +y), optional z = height
     of its base; size = [width (x), depth (y), height (z)]; rotate = degrees around the vertical (counter-clockwise seen from above).
  figures: [{"name": "Lena", "at": [0.4, 7.0], "pose": "sitting", "facing": 0}, ...]   one stand-in per character
     pose: standing | sitting | walking | lying; facing = degrees, 0 = toward the front (-y), 90 = toward +x (right), 180 = away,
     270 = toward -x; or facing_toward = another figure or object name. A figure stands or sits on whatever is under it.
Blender runs headless as its own process (--background --factory-startup): it never touches an open Blender or its add-ons.
Blender is GPL and a separate app the user installs (blender.org, Windows x64 or Windows on Arm); nothing of it ships in the pack."""
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BLENDER_SCRIPT = os.path.join(HERE, "h3r_layout_blender.py")
KINDS = ("box", "wall", "platform", "stairs", "cylinder", "cone", "sphere", "gate", "tree", "car", "table", "chair", "bed", "door",
         "window", "lantern", "roof", "pagoda", "house", "railing", "counter", "boat", "bench", "lamppost", "rock", "bush", "arch")
# Parts library: shapes the agent names often (in a test: a temple set of stairs, a torii, stone lanterns and temple roofs).
PARTS = {"lantern": (0.6, 0.6, 1.5), "roof": (6, 5, 2), "pagoda": (8, 8, 12), "house": (6, 5, 5), "railing": (4, 0.1, 1.0),
         "counter": (2.4, 0.65, 0.92), "boat": (2.0, 5.0, 1.0), "bench": (1.6, 0.45, 0.45), "lamppost": (0.3, 0.3, 4.0),
         "rock": (1.2, 1.0, 0.8), "bush": (1.2, 1.2, 1.0), "arch": (5.0, 1.0, 5.0)}
SURFACE_TOP = {"box": 1.0, "platform": 1.0, "table": 1.0, "bed": 1.0, "counter": 1.0, "house": 1.0, "pagoda": 1.0, "boat": 0.55,
               "bench": 1.0, "chair": 0.45, "rock": 1.0, "car": 0.75}     # share of the height a person can stand or sit on
PASSAGES = ("arch", "gate", "door")     # 'on' / 'in' one of these = in its passage, on the ground under it
RELATIONS = ("on", "next_to", "left_of", "right_of", "behind", "in_front_of")
POSES = ("standing", "sitting", "walking", "lying")
DEFAULT_SIZE = {"box": (1, 1, 1), "wall": (4, 0.25, 3), "platform": (4, 4, 0.5), "stairs": (3, 3, 1.5), "cylinder": (0.5, 0.5, 3),
                "cone": (2, 2, 3), "sphere": (1, 1, 1), "gate": (4, 0.4, 4), "tree": (3, 3, 8), "car": (1.8, 4.3, 1.45),
                "table": (1.6, 0.9, 0.75), "chair": (0.5, 0.5, 0.9), "bed": (1.6, 2.1, 0.55), "door": (1.0, 0.1, 2.1),
                "window": (1.2, 0.1, 1.2)}
DEFAULT_SIZE.update(PARTS)
# visible subject height per shot size (m) at 16:9: what fills the frame height
FRAME_H = {"EWS": 30.0, "WS": 5.0, "FS": 2.4, "MWS": 1.8, "MS": 1.15, "MCU": 0.72, "CU": 0.45, "ECU": 0.22, "INSERT": 0.35}
LENS = {"EWS": 24, "WS": 24, "FS": 32, "MWS": 35, "MS": 40, "MCU": 50, "CU": 65, "ECU": 85, "INSERT": 65}
SENSOR_W = 36.0
# "give persons a unique color so it can be prompted 'turn the red placeholder figure into...'"
FIG_COLORS = [("red", (0.80, 0.08, 0.06)), ("blue", (0.06, 0.25, 0.85)), ("green", (0.08, 0.60, 0.15)), ("yellow", (0.95, 0.80, 0.05)),
              ("purple", (0.50, 0.12, 0.70)), ("orange", (0.95, 0.42, 0.04)), ("cyan", (0.05, 0.70, 0.80)), ("pink", (0.95, 0.40, 0.65))]
COLOR_NAMES = [c[0] for c in FIG_COLORS]


# ------------------------------------------------------------------ Blender
def find_blender():
    """H3R_BLENDER, then the standard install folders (newest first), then PATH. None when Blender is not installed."""
    env = os.environ.get("H3R_BLENDER")
    if env and os.path.isfile(env):
        return env
    cands = []
    for root in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramW6432", ""),
                 os.environ.get("LOCALAPPDATA", "")):
        if root:
            cands += glob.glob(os.path.join(root, "Blender Foundation", "Blender*", "blender.exe"))
            cands += glob.glob(os.path.join(root, "Programs", "Blender Foundation", "Blender*", "blender.exe"))
    cands += glob.glob("/Applications/Blender.app/Contents/MacOS/Blender")

    def ver(p):
        mm = re.search(r"Blender\s*(\d+)\.(\d+)", p)
        return (int(mm.group(1)), int(mm.group(2))) if mm else (0, 0)
    cands = sorted(set(cands), key=ver, reverse=True)
    if cands:
        return cands[0]
    return shutil.which("blender")


INSTALL_HINT = ("The 3D layout needs Blender (free, from blender.org; there are builds for Windows x64 and Windows on Arm). Install it "
                "with its normal installer, then ask again. If it is in an unusual folder, set H3R_BLENDER to its blender.exe.")


def run_blender(job, timeout=900):
    exe = find_blender()
    if not exe:
        raise RuntimeError(INSTALL_HINT)
    jf = job["out"] + ".job.json"
    os.makedirs(os.path.dirname(jf), exist_ok=True)
    json.dump(job, open(jf, "w", encoding="utf-8"), indent=1)
    p = subprocess.run([exe, "--background", "--factory-startup", "--python", BLENDER_SCRIPT, "--", jf], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if "H3R LAYOUT DONE" not in (p.stdout or ""):
        tail = "\n".join(((p.stdout or "") + (p.stderr or "")).strip().splitlines()[-12:])
        raise RuntimeError(f"Blender did not finish the layout render: {tail[-900:]}")
    out = job["out"]
    if not job.get("still") and not os.path.isfile(out):         # Blender adds the frame range: name0001-0121.mp4
        stem, ext = os.path.splitext(out)
        made = sorted(glob.glob(glob.escape(stem) + "*" + ext), key=os.path.getmtime)
        if not made:
            raise RuntimeError("Blender finished but wrote no layout clip")
        os.replace(made[-1], out)
    try:
        os.remove(jf)
    except OSError:
        pass
    return out


# ------------------------------------------------------------------ spec
def _num(v, d):
    try:
        return float(v)
    except (TypeError, ValueError):
        return float(d)


# In a test the agent wrote {"shape": "steps", "width": 4, "rise": 2.4, "run": 10} and {"shape": "torii", "h": 5, "span": 6};
# "kind" and "size" were missing, so every object became the same 1 m box on flat ground (no stairs, no gate, the figure on the
# floor) and nothing said so. The usual other names are read now, and keys still not understood are listed in NOTES.
NOTES = []
KIND_ALIAS = {"steps": "stairs", "staircase": "stairs", "pillar": "cylinder", "column": "cylinder", "post": "cylinder", "torii": "gate",
         "arch": "gate", "ball": "sphere", "mountain": "cone", "hill": "cone", "block": "box", "building": "box", "house": "box",
         "fence": "wall", "rock": "sphere", "pier": "platform", "dock": "platform", "floor": "platform", "counter": "table",
         "desk": "table", "bench": "chair", "sofa": "bed", "vehicle": "car", "boat": "car", "lantern": "cylinder",
         "stone lantern": "cylinder", "lamp": "cylinder", "pole": "cylinder", "temple": "box", "roof": "box", "pagoda": "box",
         "shrine": "box", "hut": "box", "stair": "stairs", "stairway": "stairs", "gateway": "gate", "boulder": "sphere",
         "stone": "sphere", "bush": "tree", "plant": "tree", "ground": "platform", "terrace": "platform", "deck": "platform"}
KIND_ALIAS.update({k: k for k in ("house", "counter", "bench", "boat", "lantern", "roof", "pagoda", "rock", "bush")})
KIND_ALIAS.update({"stone lantern": "lantern", "lamp": "lamppost", "street lamp": "lamppost", "streetlight": "lamppost",
                   "temple": "pagoda", "temples": "pagoda", "shrine": "house", "hut": "house", "cabin": "house", "shed": "house",
                   "kiosk": "house", "building": "house", "boulder": "rock", "stone": "rock", "plant": "bush", "hedge": "bush",
                   "fence": "railing", "rail": "railing", "handrail": "railing", "balustrade": "railing", "kitchen counter": "counter",
                   "worktop": "counter", "cabinet": "counter", "bar": "counter", "rowboat": "boat", "ship": "boat", "pew": "bench",
                   "seat": "chair", "roofs": "roof"})
# ("the ruin arch" became a torii gate) an arch = a wall with an opening (round top); "gate" stays the torii
KIND_ALIAS.update({"arch": "arch", "archway": "arch", "arches": "arch", "ruin arch": "arch", "stone arch": "arch", "gateway": "arch",
                   "arched gateway": "arch", "city gate": "arch", "wall opening": "arch", "opening": "arch", "portal": "arch"})
CONIFER_RE = r"\b(pine|pines|fir|firs|spruce|cypress|cedar|conifer\w*|christmas tree)\b"
KIND_KEYS = ("kind", "shape", "type", "object")
MATERIAL_WORDS = {"stone", "wooden", "wood", "metal", "steel", "iron", "concrete", "brick", "glass", "old", "new", "small", "big",
                  "large", "tall", "low", "long", "short", "red", "white", "black", "gray", "grey", "the", "a", "of", "with", "and"}
SIZE_KEYS = {0: ("width", "w", "span", "x_size", "wide"), 1: ("depth", "d", "run", "length", "long", "y_size", "deep"),
             2: ("height", "h", "rise", "tall", "z_size", "high")}
KNOWN_KEYS = set(KIND_KEYS) | {k for v in SIZE_KEYS.values() for k in v} | {"name", "at", "size", "rotate", "steps", "color",
                                                                                "facing", "note", "description", "label", "gap",
                                                                                "tiers", "opening", "round", "in_clip", "crown"} | set(RELATIONS)


def normalize(objects=None, figures=None):
    """Clean the agent's spec; returns (objects, figures, errors). Keys it did not understand go to NOTES."""
    errs, objs, figs = [], [], []
    NOTES.clear()
    pairs = []
    for o in objects or []:          # a test: "stone lanterns on both sides" made one lantern -> a left and a right one
        txt = " ".join(str(o.get(k) or "") for k in ("at", "where", "position") if isinstance(o, dict) and isinstance(o.get(k), str))
        if isinstance(o, dict) and re.search(r"both sides|either side|each side|on two sides", txt.lower()):
            base = str(o.get("name") or o.get("kind") or "thing")
            for sd in ("left", "right"):
                q = dict(o, name=f"{base}_{sd}")
                for k in ("at", "where", "position"):
                    if isinstance(q.get(k), str):
                        q[k] = re.sub(r"both sides|either side|each side|on two sides", f"{sd} side", q[k], flags=re.I)
                pairs.append(q)
        else:
            pairs.append(o)
    objects = pairs
    for i, o in enumerate(objects or []):
        if not isinstance(o, dict):
            errs.append(f"object {i + 1} is not an object"); continue
        k = str(next((o[x] for x in KIND_KEYS if o.get(x)), "box")).lower().strip()
        extra = sorted(x for x in o if x not in KNOWN_KEYS)
        if extra:
            NOTES.append(f"object '{o.get('name', i + 1)}': ignored {', '.join(extra)} (use kind, at, size=[width, depth, height], "
                         "rotate, steps)")
        k = KIND_ALIAS.get(k, k)
        if k not in KINDS:          # "temple roofs" -> pagoda, "stone steps" -> stairs: the first word (not a material) naming a kind
            ws = [w for w in re.findall(r"[a-z]+", k) if w not in MATERIAL_WORDS]
            k = next((KIND_ALIAS.get(x, x) for w in ws for x in (w, w.rstrip("s")) if KIND_ALIAS.get(x, x) in KINDS), k)
        if k not in KINDS:
            errs.append(f"object '{o.get('name', i + 1)}': kind {k!r} is not one of {', '.join(KINDS)}"); continue
        if not o.get("size") and any(o.get(x) is not None for v in SIZE_KEYS.values() for x in v):
            ds0 = DEFAULT_SIZE[k]
            o = dict(o, size=[next((o[x] for x in SIZE_KEYS[j] if o.get(x) is not None), ds0[j]) for j in range(3)])
        at = list(o.get("at") or [0, 0])
        if len(at) < 2:
            errs.append(f"object '{o.get('name', i + 1)}': at = [x, y] in metres"); continue
        ds = DEFAULT_SIZE[k]
        sz = list(o.get("size") or ds) + list(ds)[len(o.get("size") or ds):]
        sz = [max(0.02, _num(sz[j], ds[j])) for j in range(3)]
        objs.append({"name": str(o.get("name") or f"{k}{i + 1}"), "kind": k, "at": [_num(at[0], 0), _num(at[1], 0)],
                     "z": _num(at[2], 0) if len(at) > 2 else None, "size": sz, "rotate": _num(o.get("rotate", 0), 0) % 360,
                     "steps": max(2, min(int(_num(o.get("steps", max(3, round(sz[2] / 0.17))), 10)), 200))})
    names = {o["name"].lower(): o for o in objs}
    raw_by = {str(o.get("name") or "").lower(): o for o in (objects or []) if isinstance(o, dict)}
    for o in objs:
        o["tiers"] = max(1, min(int(_num((raw_by.get(o["name"].lower()) or {}).get("tiers", 3), 3)), 7))
        r0 = raw_by.get(o["name"].lower()) or {}
        o["in_clip"] = r0.get("in_clip", True) not in (False, "false", "no", 0)    # False = only in the plan / preview
        if o["kind"] == "tree":     # a round crown; a cone only for conifers
            txt = " ".join(str(r0.get(k) or "") for k in ("name", "kind", "crown", "note", "description"))
            o["crown"] = "cone" if (str(r0.get("crown", "")).lower() == "cone" or re.search(CONIFER_RE, txt, re.I)) else "round"
        if o["kind"] == "arch":     # opening [width, height] of the passage; round = an arched top
            w_, _, h_ = o["size"]
            op = r0.get("opening") or []
            op = list(op) if isinstance(op, (list, tuple)) else []
            ow = max(0.6, min(_num(op[0], w_ * 0.45) if op else w_ * 0.45, w_ - 0.4))
            oh = max(1.2, min(_num(op[1], h_ * 0.72) if len(op) > 1 else h_ * 0.72, h_ - 0.3))
            o["opening"] = [round(ow, 3), round(oh, 3)]
            o["round"] = r0.get("round", True) not in (False, "false", "no", 0)
    for _ in range(3):                        # chains (a cup on a tray on a table) settle in a few rounds
        for o in objs:
            r = raw_by.get(o["name"].lower()) or {}
            e = _relate(o, r, names)
            if e and e not in errs:
                errs.append(e)
    stairs = [x for x in objs if x["kind"] == "stairs"]
    for o in objs:                  # a platform on the stairs gets its height only now (from the steps alone, not from what
        r = raw_by.get(o["name"].lower()) or {}     # will stand on it); things on it follow in one more round
        if o["z"] is None and (names.get(str(r.get("on") or "").lower()) or {}).get("kind") == "stairs":
            o["z"] = surface_z(stairs, o["at"][0], o["at"][1], skip=o)
    for o in objs:
        r = raw_by.get(o["name"].lower()) or {}
        if r.get("on") and (names.get(str(r["on"]).lower()) or {}).get("kind") not in (None, "stairs"):
            _relate(o, r, names)
    for o in [x for x in objs if x.pop("_landing", None)]:     # the hill / landing at the top of the stairs under a building
        st = names.get(next((str((raw_by.get(o["name"].lower()) or {}).get(k) or "") for k in RELATIONS
                             if (raw_by.get(o["name"].lower()) or {}).get(k)), "").lower())
        st = st or next((x for x in objs if x["kind"] == "stairs"), None)
        ln = f"{o['name']}_ground"
        if st and ln.lower() not in names:
            pl = {"name": ln, "kind": "platform", "at": list(o["at"]), "z": st["z"] or 0.0,
                  "size": [max(o["size"][0] + 2, st["size"][0] + 2), o["size"][1] + 2, o["z"] - (st["z"] or 0.0)],
                  "rotate": st["rotate"], "steps": 3, "tiers": 1}
            objs.append(pl)
            names[ln.lower()] = pl
    for i, f in enumerate(figures or []):
        if isinstance(f, dict) and not f.get("name") and (f.get("character") or f.get("who")):
            f = dict(f, name=f.get("character") or f.get("who"))
        if not isinstance(f, dict) or not f.get("name"):
            errs.append(f"figure {i + 1}: needs a name (the character's name)"); continue
        at = list(f.get("at") or [0, 0])
        pose = str(f.get("pose", "standing")).lower().strip()
        pose = {"stand": "standing", "sit": "sitting", "seated": "sitting", "walk": "walking", "lie": "lying", "lying down": "lying",
                "running": "walking", "kneeling": "sitting"}.get(pose, pose)
        if pose not in POSES:      # "sitting on the top step" -> sitting (where she sits comes from "at" and the surface there)
            w = re.search(r"\b(sit|sits|sitting|seated|stand|stands|standing|walk|walks|walking|lie|lies|lying)\b", pose)
            if w:
                pose = {"sit": "sitting", "sits": "sitting", "seated": "sitting", "stand": "standing", "stands": "standing",
                        "walk": "walking", "walks": "walking", "lie": "lying", "lies": "lying"}.get(w.group(1), w.group(1))
        if pose not in POSES:
            errs.append(f"figure {f['name']}: pose {pose!r} is not one of {', '.join(POSES)}"); continue
        if any(f.get(r) for r in RELATIONS):     # "Lena sits on the bench": where she is comes from the bench
            tmp = {"name": str(f["name"]), "kind": "box", "at": [_num(at[0], 0), _num(at[1], 0)], "z": None, "size": [0.5, 0.4, 1.7],
                   "rotate": 0}
            e = _relate(tmp, f, names, is_fig=True)
            if e:
                errs.append(e.replace("object", "figure")); continue
            at = list(tmp["at"]) + ([tmp["z"]] if tmp["z"] is not None and f.get("on") else [])
        fc, ftw = _facing_words(f.get("facing", 0), names, f.get("facing_toward"))
        figs.append({"name": str(f["name"]), "at": [_num(at[0], 0), _num(at[1], 0)], "z": _num(at[2], 0) if len(at) > 2 else None,
                     "pose": pose, "facing": fc % 360, "facing_toward": ftw,
                     "height": max(0.4, min(_num(f.get("height", 1.72), 1.72), 2.6))})
    used = {f["color"] for f in figs if f.get("color")}
    for i, f in enumerate(figures or []):
        if i < len(figs) and isinstance(f, dict) and str(f.get("color", "")).lower() in COLOR_NAMES:
            figs[i]["color"] = str(f["color"]).lower()
            used.add(figs[i]["color"])
    for f in figs:                                  # the first free colour, in the figures' order (stable as long as the order is)
        if not f.get("color"):
            f["color"] = next((c for c in COLOR_NAMES if c not in used), COLOR_NAMES[len(used) % len(COLOR_NAMES)])
            used.add(f["color"])
    fnames = {f["name"].lower(): f for f in figs}
    for f in figs:
        t = str(f.get("facing_toward") or "").lower().strip()
        if t:
            tg = fnames.get(t) or names.get(t)
            if not tg:
                errs.append(f"figure {f['name']}: facing_toward {f['facing_toward']!r} names no figure or object")
            else:
                dx, dy = tg["at"][0] - f["at"][0], tg["at"][1] - f["at"][1]
                if abs(dx) + abs(dy) > 1e-6:
                    f["facing"] = math.degrees(math.atan2(dx, -dy)) % 360
    for o in objs:
        if o["z"] is None:
            o["z"] = surface_z(objs, o["at"][0], o["at"][1], skip=o)
    for f in figs:
        if f["z"] is None:
            f["z"] = surface_z(objs, f["at"][0], f["at"][1])
    return objs, figs, errs


def _on_top(tg, x, y):
    """Is (x, y) over the target's footprint (stairs: from the front edge back to the top step)?"""
    lx, ly = _local(tg, x, y)
    w, d = tg["size"][0], tg["size"][1]
    return abs(lx) <= w / 2 + 0.01 and ((0 <= ly <= d) if tg["kind"] == "stairs" else abs(ly) <= d / 2 + 0.01)


def _facing_words(v, names, toward=None):
    """A test: facing='up the stairs toward the temple' became 0 (toward the camera). Degrees as before; words: a named object
    or figure -> facing_toward it; away / up the stairs / back to camera -> 180; toward the camera / front -> 0; left 270, right 90."""
    if toward or not isinstance(v, str) or re.fullmatch(r"\s*-?\d+(\.\d+)?\s*", v):
        return _num(v, 0), toward
    s = v.lower().replace("-", "_")
    hit = max((n for n in names if n in s or n.replace("_", " ") in s.replace("_", " ")), key=len, default=None)
    if hit:
        return 0.0, hit
    if re.search(r"\baway\b|up the (stairs|steps|hill)|uphill|back to (the )?camera|\bbackwards?\b|toward the back", s):
        return 180.0, None
    if re.search(r"camera|\bfront\b|toward us|towards us|\bus\b|viewer", s):
        return 0.0, None
    if re.search(r"\bleft\b", s):
        return 270.0, None
    if re.search(r"\bright\b", s):
        return 90.0, None
    return 0.0, None


def _place_words(o, tg, words, gap, is_fig):
    """A test: on='stone_steps' + at='bottom' / 'top of the stairs' / 'halfway up' put everything in the middle of the stairs
    (the words were ignored), the temple stood over the steps and Lena sat on its roof. Words now place along and across the target
    (its own rotation): stairs bottom / halfway / top (an object 'at the top' stands behind the top step, at its height; a figure
    sits on the top step), left / right on the edge, beside / side of next to it; other surfaces left / right / front / back."""
    w, d, h = tg["size"]
    a = math.radians(tg["rotate"])

    def world(lx, ly):
        return [tg["at"][0] + lx * math.cos(a) - ly * math.sin(a), tg["at"][1] + lx * math.sin(a) + ly * math.cos(a)]

    ow, od = o["size"][0], o["size"][1]
    beside = bool(re.search(r"beside|\bsides?\b|next to|alongside", words))
    lx = 0.0
    if re.search(r"\bleft\b", words):
        lx = -(w / 2 + ow / 2 + gap) if beside else -(w / 2 - ow / 2 - 0.1)
    elif re.search(r"\bright\b", words):
        lx = (w / 2 + ow / 2 + gap) if beside else (w / 2 - ow / 2 - 0.1)
    elif beside:
        lx = w / 2 + ow / 2 + gap
    if tg["kind"] == "stairs":
        n = tg["steps"]
        o["z"] = None
        if re.search(r"\b(top|upper|head|summit|end)\b", words):
            if is_fig or beside:
                ly = d - d / n / 2
            else:                                   # a building / gate 'at the top': behind the top step, on its level
                ly = d + od / 2
                o["z"] = (tg["z"] or 0.0) + h
                o["_landing"] = tg["name"]          # normalize adds the ground it stands on (else it floats)
        elif re.search(r"half|middle|mid\b|midway|centre|center", words):
            ly = d / 2
        elif re.search(r"bottom|foot|lowest|base|first step|start", words):
            ly = max(d / n * 1.5, 0.3) if not beside else od / 2
        else:
            ly = d / 2
        o["at"] = world(lx, ly)
        return ""
    ly = 0.0
    if re.search(r"\b(back|rear|behind)\b", words):
        ly = d / 2 - od / 2 - 0.05
    elif re.search(r"\bfront\b", words):
        ly = -(d / 2 - od / 2 - 0.05)
    o["at"] = world(lx, ly)
    o["z"] = None if beside or tg["kind"] in PASSAGES else (tg["z"] or 0.0) + h * SURFACE_TOP.get(tg["kind"], 1.0)
    return ""


def _relate(o, r, names, is_fig=False):
    """Place o from its relation words: on = on top of (middle, or 'at' as an offset from the middle); next_to / left_of / right_of /
    behind / in_front_of = beside it with 'gap' metres between (front = -y). Returns an error text or ''."""
    rel = next((k for k in RELATIONS if r.get(k)), None)
    if not rel:
        return ""
    tg = names.get(str(r[rel]).lower())
    if not tg:                 # a test: on='top of stone_steps' -> the object named inside, the rest as 'at' words
        txt = str(r[rel]).lower().replace("-", "_")
        hit = max((n for n in names if n != o["name"].lower() and (n in txt or n.replace("_", " ") in txt.replace("_", " "))),
                  key=len, default=None)
        if hit:
            rest = txt.replace(hit, " ").replace(hit.replace("_", " "), " ")
            r = dict(r, **{rel: hit, "at": (rest + " " + (r["at"] if isinstance(r.get("at"), str) else "")).strip()})
            tg = names[hit]
    if not tg or tg is o:
        return f"object '{o['name']}': {rel} {r[rel]!r} names no object (have: {', '.join(sorted(names))})"
    gap = _num(r.get("gap", 0.3), 0.3)
    off = r.get("at") if isinstance(r.get("at"), (list, tuple)) else [0, 0]
    tw, td = tg["size"][0], tg["size"][1]
    ty = tg["at"][1] + (td / 2 if tg["kind"] == "stairs" else 0)
    words = " ".join(str(r.get(k) or "") for k in ("at", "where", "position") if isinstance(r.get(k), str)).lower()
    if rel == "on" and words:
        return _place_words(o, tg, words, gap, is_fig)
    if rel == "on":
        o["at"] = [tg["at"][0] + _num(off[0], 0), ty + _num(off[1], 0)]
        # a test: temple on='top_platform' with at=[0, 15] meant the platform's own place (absolute); read as an offset it
        # landed 15 m behind the platform. Off the target as an offset but on it as a place -> the place.
        if isinstance(r.get("at"), (list, tuple)) and len(off) >= 2 and not _on_top(tg, *o["at"]):
            ta = tg.get("_raw_at")
            if ta and abs(_num(off[0], 0) - ta[0]) < 0.01 and abs(_num(off[1], 0) - ta[1]) < 0.01:
                o["at"] = list(tg["at"])        # the same numbers as its base got = the same place (the agent's own frame)
            elif _on_top(tg, _num(off[0], 0), _num(off[1], 0)):
                o["at"] = [_num(off[0], 0), _num(off[1], 0)]
        if isinstance(r.get("at"), (list, tuple)) and len(off) >= 2:
            o["_raw_at"] = [_num(off[0], 0), _num(off[1], 0)]
        o["z"] = (tg["z"] or 0.0) + tg["size"][2] * SURFACE_TOP.get(tg["kind"], 1.0) if tg["kind"] != "stairs" else None
        if tg["kind"] in PASSAGES:
            o["z"] = None
        return ""
    side = {"next_to": (1, 0), "right_of": (1, 0), "left_of": (-1, 0), "behind": (0, 1), "in_front_of": (0, -1)}[rel]
    if rel == "next_to" and str(r.get("side", "")).lower() in ("left", "front", "behind", "back"):
        side = {"left": (-1, 0), "front": (0, -1), "behind": (0, 1), "back": (0, 1)}[str(r["side"]).lower()]
    hx = tw / 2 + o["size"][0] / 2 + gap
    hy = td / 2 + o["size"][1] / 2 + gap
    o["at"] = [tg["at"][0] + side[0] * hx, ty + side[1] * hy]
    return ""


def check_layout(objs, figs):
    """The critique pass: plain problems a person would see in the gray set (things inside each other, a person inside a thing or
    sitting on nothing, a thing floating). Returns a list of sentences (empty = nothing found)."""
    out = []
    solid = [o for o in objs if o["kind"] not in ("tree", "bush", "railing", "lamppost", "window", "door", "gate", "roof")]

    def box3(o):
        xs = [p[0] for p in footprint(o)]
        ys = [p[1] for p in footprint(o)]
        z = o["z"] or 0.0
        return min(xs), max(xs), min(ys), max(ys), z, z + o["size"][2]
    for i, a in enumerate(solid):
        for b in solid[i + 1:]:
            A, B = box3(a), box3(b)
            ox = min(A[1], B[1]) - max(A[0], B[0])
            oy = min(A[3], B[3]) - max(A[2], B[2])
            oz = min(A[5], B[5]) - max(A[4], B[4])
            if ox > 0.15 and oy > 0.15 and oz > 0.15 and "stairs" not in (a["kind"], b["kind"]):
                big = max((a, b), key=lambda o: o["size"][0] * o["size"][1])
                small = b if big is a else a
                out.append(f"'{small['name']}' stands inside '{big['name']}' (move one, or put it on top: on='{big['name']}')")
    for f in figs:
        p = [f["at"][0], f["at"][1], (f["z"] or 0.0) + 0.9]
        inside = [o["name"] for o in solid if _inside_obj(o, p)]
        if inside:
            out.append(f"{f['name']} stands inside '{inside[0]}' (move the figure or the object)")
        top = [o["name"] for o in objs if o["kind"] not in ("stairs", "platform", "bench", "chair", "bed", "boat", "car") and
               (f["z"] or 0.0) > 0.4 and abs(f["at"][0] - o["at"][0]) <= o["size"][0] / 2 and abs(f["at"][1] - o["at"][1]) <= o["size"][1] / 2]
        if top:
            out.append(f"{f['name']} is {f['z']:.1f} m up, on top of '{top[0]}' (their 'at' is on it): move the figure if that is not meant")
        if f["pose"] == "sitting" and (f["z"] or 0.0) < 0.2 and not any(
                o["kind"] in ("chair", "bench", "bed", "box", "rock", "stairs", "platform", "counter", "table") and
                abs(f["at"][0] - o["at"][0]) <= o["size"][0] / 2 + 0.4 and abs(f["at"][1] - (o["at"][1] + (o["size"][1] / 2 if o["kind"] == "stairs" else 0)))
                <= o["size"][1] / 2 + 0.4 for o in objs):
            out.append(f"{f['name']} sits on the bare ground: add a seat (bench, chair, step, rock) and on='<its name>' for the figure "
                       "(fine as it is if sitting on the ground is meant)")
    for o in objs:
        if o["z"] and o["z"] > 0.05:
            under = surface_z(objs, o["at"][0], o["at"][1], skip=o)
            if o["z"] - under > 0.25:
                out.append(f"'{o['name']}' floats {o['z'] - under:.1f} m above what is under it")
    return out


def _local(o, x, y):
    a = math.radians(o["rotate"])
    dx, dy = x - o["at"][0], y - o["at"][1]
    return dx * math.cos(a) + dy * math.sin(a), -dx * math.sin(a) + dy * math.cos(a)


def surface_z(objs, x, y, skip=None):
    """The top of whatever stands under (x, y): boxes, platforms, tables, beds and the step of a staircase."""
    best = 0.0
    for o in objs:
        if o is skip or o["kind"] in ("cone", "tree", "gate", "door", "window", "cylinder", "sphere", "lantern", "roof", "railing",
                                       "lamppost", "bush"):
            continue
        lx, ly = _local(o, x, y)
        w, d, h = o["size"]
        base = o["z"] or 0.0
        if o["kind"] == "stairs":
            if abs(lx) <= w / 2 and 0 <= ly <= d:
                n = o["steps"]
                best = max(best, base + h * min(n, int(ly / (d / n)) + 1) / n)
        elif abs(lx) <= w / 2 and abs(ly) <= d / 2 and o["kind"] not in ("wall", "arch"):
            best = max(best, base + h * SURFACE_TOP.get(o["kind"], 1.0))
    return best


def footprint(o):
    w, d = o["size"][0], o["size"][1]
    a = math.radians(o["rotate"])
    pts = [(-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2)] if o["kind"] != "stairs" else \
        [(-w / 2, 0), (w / 2, 0), (w / 2, d), (-w / 2, d)]
    return [(o["at"][0] + px * math.cos(a) - py * math.sin(a), o["at"][1] + px * math.sin(a) + py * math.cos(a)) for px, py in pts]


def fvec(deg):
    a = math.radians(deg)
    return math.sin(a), -math.cos(a)


def eye_z(f):
    k = f["height"] / 1.72
    return f["z"] + {"standing": 1.62, "walking": 1.6, "sitting": 0.78, "lying": 0.15}[f["pose"]] * k   # the mannequin's eyes


def chest_z(f):
    k = f["height"] / 1.72
    return f["z"] + {"standing": 1.3, "walking": 1.28, "sitting": 0.45, "lying": 0.15}[f["pose"]] * k


# ------------------------------------------------------------------ camera
# ("slowly cranes up" read as static once add_shot had appended "locked off", and "craning" / "dollies"
# were not words here at all): every move in every verb form.
_DOLLY = r"(?:dolly|dollies|dollied|dollying)"
_CRANE = r"(?:cran(?:e|es|ed|ing)|boom(?:s|ed|ing)?|jib(?:s|bed|bing)?)"
MOVE_RE = [("push in", r"\b(push(es|ed|ing)? in|" + _DOLLY + r" in|mov(e|es|ed|ing) (in|closer)|creep(s|ing)? in|slow push)\b"),
           ("pull out", r"\b(pull(s|ed|ing)? (out|back|away)|" + _DOLLY + r" (out|back)|mov(e|es|ed|ing) (back|away)|reveal(s|ing)?)\b"),
           ("rise", r"\b" + _CRANE + r"( up)?\b|\b(camera|it|lens|shot|slowly) (slowly )?(rises|rising|ascends|ascending)\b|"
                    r"\brising shot\b|\bpedestal(s|ed|ing)? up\b|\btilt(s|ed|ing)? up\b"),
           ("lower", r"\b(" + _CRANE + r" down|lowers?|lowered|lowering|descend(s|ed|ing)?|pedestal(s|ed|ing)? down)\b"),
           ("orbit", r"\b(orbit(s|ed|ing)?|arc(s|ed|ing)?|circl(e|es|ed|ing))\b"),
           ("track", r"\b(track(s|ed|ing)?|truck(s|ed|ing)?|" + _DOLLY + r" (left|right|along|beside)|follow(s|ed|ing)?)\b"),
           ("pan", r"\b(pan(s|ned|ning)?|whip(s|ped|ping)?)\b")]
# ("the camera starts low and wide behind her" showed her facing the camera): the camera stands behind
# the person. Only camera words count ("the castle behind her" describes the background, not the camera).
BEHIND_RE = (r"\bfrom behind\b|\bcamera\b[^.,;]{0,40}?\bbehind (?:her|him|them)\b|\b(?:her|his|their) backs? (?:is |are )?"
             r"(?:to|toward|towards) (?:the )?(?:camera|lens)\b|\b(?:back|rear) view\b|\bbehind (?:her|his|their) backs?\b")


def camera_behind(text):
    """True when the camera text puts the camera behind the person (from behind, the camera ... behind her, her back to the camera)."""
    return bool(re.search(BEHIND_RE, str(text or ""), re.I))


def camera_move(text):
    """A test: 'static 24 mm wide shot ... the stairs rising through the middle' read as a rising camera. 'static' / locked
    off wins; rise words count only for the camera (camera rises, crane up, tilts up), not for stairs or smoke rising."""
    t = str(text or "").lower()
    if re.search(r"\b(static|locked[- ]off|still camera|fixed camera|on (a )?tripod|no camera move(ment)?)\b", t):
        return "static"
    for k, rx in MOVE_RE:
        if re.search(rx, t):
            if k == "rise" and re.search(r"\b" + _CRANE + r" down\b", t):
                return "lower"
            return k
    return "static"


ANGLE_WORDS = [("top down", r"\btop[- ]?down\b|\boverhead\b|\bbird'?s?[- ]eye\b|\bstraight down\b"),
               ("high", r"\bhigh(er)?\b|\bfrom above\b|\blooking down\b"),
               ("low", r"\blow(er)?\b|\bfrom below\b|\bworm'?s?[- ]eye\b|\bground level\b|\bfloor level\b|\blooking up\b")]


def angle_kind(text):
    """'eye level' | 'low' | 'high' | 'top down' from free angle words, as whole words: a test's "slowly cranes up" read as
    low ('slowly' has 'low' in it) and 'the top step' could read as top down."""
    s = str(text or "").lower()
    if re.search(r"\beye[- ]?level\b", s) and not re.search(r"\b(from|starts?|begins?) (low|high)\b", s):
        return "eye level"
    for k, rx in ANGLE_WORDS:
        if re.search(rx, s):
            return k
    return "eye level"


OVER_ALIAS = {"lens": ("lens_mm", "focal", "focal_length", "focal_mm", "mm"), "height": ("height_m", "camera_height", "cam_height", "z"),
              "distance": ("distance_m", "dist", "camera_distance"), "side": ("side_deg", "angle_around", "azimuth"),
              "look_at": ("lookat", "target", "aim", "look")}


def _blocked(objs, a, b, skip=()):
    """The first object between camera a and target b (sampled along the line, the last 0.6 m left out: the subject's own seat)."""
    d = math.dist(a, b)
    n = max(8, int(d / 0.25))
    for o in objs:
        if o["name"] in skip or o["kind"] in ("tree",):
            continue
        for i in range(1, n):
            f = i / n
            if d * (1 - f) < 0.6:
                break
            q = [a[j] + (b[j] - a[j]) * f for j in range(3)]
            if _inside_obj(o, q):
                return o["name"]
    return None


def pitch_deg(c):
    dx, dy, dz = (c["look"][j] - c["pos"][j] for j in range(3))
    return round(math.degrees(math.atan2(dz, math.hypot(dx, dy) or 1e-6)), 1)


def solve_camera(objs, figs, chars, size="MS", angle="eye level", move="static", coverage=None, aspect="16:9", over=None):
    """Camera start/end (position, look-at point, lens) for one shot. chars = figure names in the shot (first = the one it is on).
    over = the user's corrections: {height, distance, side (degrees around the subject), lens, start [x,y,z], end [x,y,z],
    look_at [x,y,z] or a name, move}."""
    over = dict(over or {})
    for k, al in OVER_ALIAS.items():          # in a test lens_mm 35 was ignored (the answer said 40 mm)
        if over.get(k) is None:
            v = next((over[a] for a in al if over.get(a) is not None), None)
            if v is not None:
                over[k] = v
    byname = {f["name"].lower(): f for f in figs}
    ff = [byname[c.lower()] for c in chars if c.lower() in byname]
    size = (str(size or "MS").upper().replace("-", "").replace(" ", ""))
    size = {"WIDE": "WS", "LS": "WS", "ELS": "EWS", "FULL": "FS", "MEDIUM": "MS", "CLOSE": "CU", "MEDIUMCLOSE": "MCU",
            "MCS": "MCU", "BCU": "ECU", "TWO_SHOT": "MS"}.get(size, size)
    if size not in FRAME_H:
        size = "MS"
    if ff:
        cx = sum(f["at"][0] for f in ff) / len(ff)
        cy = sum(f["at"][1] for f in ff) / len(ff)
        tz = sum((eye_z(f) if size in ("CU", "ECU", "MCU") else chest_z(f)) for f in ff) / len(ff)
        fx = sum(fvec(f["facing"])[0] for f in ff)
        fy = sum(fvec(f["facing"])[1] for f in ff)
        if len(ff) == 2:          # two-shot: from the side both faces show, perpendicular to the line between them
            lx, ly = ff[1]["at"][0] - ff[0]["at"][0], ff[1]["at"][1] - ff[0]["at"][1]
            px, py = -ly, lx
            if px * fx + py * fy < 0 or (abs(fx) + abs(fy) < 1e-3 and py > 0):
                px, py = -px, -py
            fx, fy = px, py
        bh = byname.get(str(over.get("behind") or "").lower())
        if bh is not None and coverage != "over_shoulder":     # behind that person's back (two-shot included)
            vx, vy = fvec(bh["facing"])
            fx, fy = -vx, -vy
        if coverage == "over_shoulder" and len(ff) == 2:      # behind the listener (second), on the first one's face
            o, t = ff[1], ff[0]
            cx, cy, tz = t["at"][0], t["at"][1], eye_z(t)
            dx, dy = o["at"][0] - t["at"][0], o["at"][1] - t["at"][1]
            fx, fy = dx, dy
        n = math.hypot(fx, fy) or 1.0
        fx, fy = fx / n, fy / n
        ground = min(f["z"] for f in ff)
        eye = max(eye_z(f) for f in ff)
    else:                       # no figure: the middle of the set from the front
        xs = [p[0] for o in objs for p in footprint(o)] or [0]
        ys = [p[1] for o in objs for p in footprint(o)] or [0]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        tz, fx, fy, ground, eye = 1.5, 0.0, -1.0, 0.0, 1.6
    lens = _num(over.get("lens"), LENS[size])
    w, h = (float(x) for x in str(aspect).split(":"))
    vfov = 2 * math.atan((SENSOR_W * h / w) / 2 / lens) if w >= h else 2 * math.atan(SENSOR_W / 2 / lens)
    frame_h = FRAME_H[size] * (1.0 if len(ff) < 2 else 1.25)
    dist = _num(over.get("distance"), frame_h / 2 / math.tan(vfov / 2) + 0.3)
    side = _num(over.get("side"), 0 if coverage == "over_shoulder" else (12 if len(ff) == 1 else 0))
    a = math.radians(side)
    dx, dy = fx * math.cos(a) - fy * math.sin(a), fx * math.sin(a) + fy * math.cos(a)
    ang = angle_kind(angle)
    mv0 = str(over.get("move") or move or "static").lower()
    if mv0 == "rise" and ang == "low":        # "starts low and cranes up": low is the start; the end is at eye level
        ang = "eye level"
    if over.get("height") is not None:
        cz = ground + _num(over["height"], 1.6)
    elif "low" in ang:
        cz = ground + 0.45
    elif ang == "top down":
        cz = eye + dist * 1.2
    elif "high" in ang:
        cz = eye + max(1.5, dist * 0.45)
    else:
        cz = eye if size not in ("WS", "EWS") else ground + 1.6
    if coverage == "over_shoulder":
        cz = eye + 0.05
    look = [cx, cy, tz]
    if over.get("look_at") is not None:
        la = over["look_at"]
        if isinstance(la, str):
            tg = byname.get(la.lower()) or next((o for o in objs if o["name"].lower() == la.lower()), None)
            if tg:
                look = [tg["at"][0], tg["at"][1], eye_z(tg) if "pose" in tg else (tg["z"] + tg["size"][2] / 2)]
        elif isinstance(la, (list, tuple)) and len(la) >= 3:
            look = [_num(v, 0) for v in la[:3]]
    pos = [cx + dx * dist, cy + dy * dist, cz]
    mv = str(over.get("move") or move or "static").lower()
    start = dict(pos=list(pos), look=list(look), lens=lens)
    end = dict(pos=list(pos), look=list(look), lens=lens)
    if mv == "push in":
        start["pos"] = [cx + dx * dist * 1.7, cy + dy * dist * 1.7, cz]
    elif mv == "pull out":
        end["pos"] = [cx + dx * dist * 1.8, cy + dy * dist * 1.8, cz + 0.3]
    elif mv == "rise":            # "starts low and wide ... cranes up to a medium": the start is low at a wide shot's distance
        ws = FRAME_H["WS"] * (1.0 if len(ff) < 2 else 1.25) / 2 / math.tan(vfov / 2) * (lens / LENS["WS"]) * 0.6
        sd = max(dist * 1.35, min(ws, dist * 4))
        start["pos"] = [cx + dx * sd, cy + dy * sd, ground + 0.45]
        start["look"] = [look[0], look[1], look[2] + 0.4]
    elif mv == "lower":
        start["pos"] = [pos[0], pos[1], max(cz, eye) + 2.5]
    elif mv == "orbit":
        b = math.radians(35)
        ex, ey = dx * math.cos(b) - dy * math.sin(b), dx * math.sin(b) + dy * math.cos(b)
        end["pos"] = [cx + ex * dist, cy + ey * dist, cz]
    elif mv == "track":
        sx, sy = -dy, dx
        start["pos"] = [pos[0] - sx * dist * 0.35, pos[1] - sy * dist * 0.35, cz]
        end["pos"] = [pos[0] + sx * dist * 0.35, pos[1] + sy * dist * 0.35, cz]
    elif mv == "pan":
        sx, sy = -dy, dx
        start["look"] = [look[0] - sx * dist * 0.45, look[1] - sy * dist * 0.45, look[2]]
    for k in ("start", "end"):
        if over.get(k) is not None and isinstance(over[k], (list, tuple)) and len(over[k]) >= 3:
            (start if k == "start" else end)["pos"] = [_num(v, 0) for v in over[k][:3]]
    warns = []
    low_start = mv == "rise" or ang == "low"
    for name, c in (("start", start), ("end", end)):
        floor = surface_z(objs, c["pos"][0], c["pos"][1])
        if over.get(name) is not None:            # a position the agent gave is kept as given (in a test it was moved low)
            continue
        if (name == "start" and low_start) or (ang == "low" and name == "end" and mv != "lower"):
            if over.get("height") is None:
                c["pos"][2] = floor + 0.45            # 'low' = just above whatever is under the camera, not the person's floor
        c["pos"][2] = max(c["pos"][2], floor + 0.3)
        inside = [o["name"] for o in objs if o["kind"] in ("box", "wall", "cone", "tree", "car") and
                  _inside_obj(o, c["pos"])]
        if inside:
            warns.append(f"the camera {name} is inside '{inside[0]}': give camera side / distance / start / end to move it")
    # in a test the first frame was a grey block in front of the lens, the last cut through the figure. Unless the user placed
    # the camera, side-step around the subject (and then rise a little) until nothing stands between the camera and the subject.
    moved = []
    seat = {o["name"] for o in objs if any(abs(f["at"][0] - o["at"][0]) <= o["size"][0] / 2 + 0.3 and
                                            abs(f["at"][1] - o["at"][1]) <= o["size"][1] + 0.3 for f in ff)}
    for name, c in (("start", start), ("end", end)):
        if over.get(name) is not None or over.get("side") is not None:
            continue
        hit = _blocked(objs, c["pos"], c["look"], skip=seat)
        if not hit:
            continue
        sx, sy = c["look"][0], c["look"][1]
        rx, ry = c["pos"][0] - sx, c["pos"][1] - sy
        for extra_z in (0.0, 0.5, 1.0):
            done = False
            for deg in (15, -15, 30, -30, 45, -45, 60, -60):
                b = math.radians(deg)
                q = [sx + rx * math.cos(b) - ry * math.sin(b), sy + rx * math.sin(b) + ry * math.cos(b), c["pos"][2] + extra_z]
                q[2] = max(q[2], surface_z(objs, q[0], q[1]) + 0.3)
                if not any(_inside_obj(o, q) for o in objs) and not _blocked(objs, q, c["look"], skip=seat):
                    c["pos"] = q
                    moved.append(f"the camera {name} moved {abs(deg)} degrees to the {'left' if deg > 0 else 'right'}"
                                 + (f" and {extra_z:g} m up" if extra_z else "") + f": '{hit}' stood in front of the subject")
                    done = True
                    break
            if done:
                break
        else:
            warns.append(f"'{hit}' stands between the camera {name} and the subject: give camera side / distance / start / end")
    # a test: a low 24 mm camera at 0.4 m aimed at the seated figure's eyes put her mid-frame and left the top half empty
    # sky. Low wide shots (no look_at given): tilt up just enough that the subject's eyes sit on the lower third line.
    if ang == "low" and size in ("EWS", "WS", "FS") and over.get("look_at") is None:
        up = math.atan(math.tan(vfov / 2) / 3)
        for c in (start, end):
            dh = math.hypot(c["look"][0] - c["pos"][0], c["look"][1] - c["pos"][1]) or 1e-6
            th = math.atan2(c["look"][2] - c["pos"][2], dh) + up
            c["look"] = [c["look"][0], c["look"][1], c["pos"][2] + dh * math.tan(th)]
    for name, c in (("start", start), ("end", end)):
        pd = pitch_deg(c)
        if ang == "eye level" and over.get("height") is None and abs(pd) > 15 and not (name == "start" and mv in ("rise", "lower")):
            warns.append(f"the camera {name} looks {'down' if pd < 0 else 'up'} {abs(pd):g} degrees on an eye-level shot")
    return {"size": size, "move": mv, "start": start, "end": end, "lens": lens, "subject": [cx, cy, tz], "warnings": warns,
            "angle": ang, "moved": moved, "pitch": {"start": pitch_deg(start), "end": pitch_deg(end)},
            "height_over_floor": {k: round(c["pos"][2] - surface_z(objs, c["pos"][0], c["pos"][1]), 2) for k, c in
                                  (("start", start), ("end", end))}}


def _inside_obj(o, p):
    lx, ly = _local(o, p[0], p[1])
    w, d, h = o["size"]
    base = o["z"] or 0.0
    r = w / 2 if o["kind"] in ("cone", "tree") else None
    if r is not None:
        return math.hypot(lx, ly) < r * 0.8 and base <= p[2] <= base + h * 0.7
    if o["kind"] == "arch" and abs(lx) < o["opening"][0] / 2 and p[2] < base + o["opening"][1]:
        return False                  # the passage of an arch is open
    if o["kind"] == "stairs":         # stairs run from the front edge (ly 0) back to d, one step at a time
        if not (abs(lx) <= w / 2 and 0 <= ly <= d):
            return False
        n = o["steps"]
        return base <= p[2] < base + h * min(n, int(ly / (d / n)) + 1) / n - 0.05
    return abs(lx) <= w / 2 and abs(ly) <= d / 2 and base <= p[2] <= base + h


# ------------------------------------------------------------------ plan (top-down, readable)
def draw_plan(objs, figs, cams, out_png, title="", px=1100):
    from PIL import Image, ImageDraw, ImageFont
    pts = [p for o in objs for p in footprint(o)] + [tuple(f["at"]) for f in figs]
    for c in cams:
        pts += [tuple(c["start"]["pos"][:2]), tuple(c["end"]["pos"][:2])]
    big = [o for o in objs if max(o["size"][:2]) > 40]                # a huge mountain should not shrink the plan to dots
    pts = [p for p in pts if not any(p in footprint(b) for b in big)] or pts
    xs, ys = [p[0] for p in pts] or [0], [p[1] for p in pts] or [0]
    x0, x1, y0, y1 = min(xs) - 2, max(xs) + 2, min(ys) - 2, max(ys) + 2
    s = (px - 80) / max(x1 - x0, y1 - y0, 4)
    W, H = int((x1 - x0) * s) + 80, int((y1 - y0) * s) + 130
    im = Image.new("RGB", (W, H), (245, 245, 242))
    d = ImageDraw.Draw(im)
    try:
        f1, f2 = ImageFont.truetype("arial.ttf", 18), ImageFont.truetype("arial.ttf", 14)
    except OSError:
        f1 = f2 = ImageFont.load_default()

    def P(x, y):        # y away from the front = up on the page
        return 40 + (x - x0) * s, 90 + (y1 - y) * s
    step = 1 if (x1 - x0) < 25 else 5
    for gx in range(int(math.floor(x0)), int(math.ceil(x1)) + 1):
        if gx % step == 0:
            d.line([P(gx, y0), P(gx, y1)], fill=(225, 225, 222))
    for gy in range(int(math.floor(y0)), int(math.ceil(y1)) + 1):
        if gy % step == 0:
            d.line([P(x0, gy), P(x1, gy)], fill=(225, 225, 222))
    for o in sorted(objs, key=lambda o: -o["size"][0] * o["size"][1]):
        fp = [P(*p) for p in footprint(o)]
        shade = int(205 - min(60, (o["z"] + o["size"][2]) * 6))
        if o["kind"] in ("cylinder", "cone", "sphere", "tree"):
            cxp, cyp = P(*o["at"]); r = o["size"][0] / 2 * s
            d.ellipse([cxp - r, cyp - r, cxp + r, cyp + r], fill=(shade, shade + 8, shade), outline=(90, 90, 90))
        else:
            d.polygon(fp, fill=(shade, shade, shade), outline=(80, 80, 80))
            if o["kind"] == "stairs":
                for i in range(1, o["steps"], max(1, o["steps"] // 12)):
                    t = i / o["steps"]
                    a, b = fp[0], fp[1]; c2, d2 = fp[3], fp[2]
                    d.line([(a[0] + (c2[0] - a[0]) * t, a[1] + (c2[1] - a[1]) * t), (b[0] + (d2[0] - b[0]) * t, b[1] + (d2[1] - b[1]) * t)],
                           fill=(120, 120, 120))
        mid = sum(p[0] for p in footprint(o)) / 4, sum(p[1] for p in footprint(o)) / 4
        cxp, cyp = P(*mid)
        d.text((cxp, cyp), o["name"], fill=(40, 40, 40), font=f2, anchor="mm")
    rgb = {n: tuple(int(v * 255) for v in c) for n, c in FIG_COLORS}
    for i, f in enumerate(figs):
        cxp, cyp = P(*f["at"]); r = max(6, 0.3 * s)
        col = rgb.get(f.get("color"), (214, 69, 65))
        d.ellipse([cxp - r, cyp - r, cxp + r, cyp + r], fill=col, outline=(30, 30, 30))
        vx, vy = fvec(f["facing"])
        d.line([P(*f["at"]), P(f["at"][0] + vx * 1.0, f["at"][1] + vy * 1.0)], fill=col, width=3)
        d.text((cxp + r + 4, cyp - r - 4), f"{f['name']}: {f.get('color', '')} figure ({f['pose']})", fill=col, font=f1)
        if f.get("path"):                         # where the person walks in this shot (dots = the path, ring = the end)
            pp = [P(*q) for q in f["path"]]
            d.line(pp, fill=col, width=4)
            ex, ey = pp[-1]
            d.ellipse([ex - r, ey - r, ex + r, ey + r], outline=col, width=3)
    for c in cams:
        a, b = P(*c["start"]["pos"][:2]), P(*c["end"]["pos"][:2])
        d.line([a, b], fill=(20, 20, 20), width=2)
        for pnt, lab in ((a, ""), (b, "")):
            d.rectangle([pnt[0] - 6, pnt[1] - 5, pnt[0] + 6, pnt[1] + 5], fill=(20, 20, 20))
        lk = P(*c["end"]["look"][:2])
        ang = math.atan2(lk[1] - b[1], lk[0] - b[0])
        hf = math.atan(SENSOR_W / 2 / c["lens"])
        L = min(160, math.hypot(lk[0] - b[0], lk[1] - b[1]) + 30)
        d.polygon([b, (b[0] + L * math.cos(ang - hf), b[1] + L * math.sin(ang - hf)), (b[0] + L * math.cos(ang + hf), b[1] + L * math.sin(ang + hf))],
                  outline=(20, 20, 20))
        d.text((b[0] + 8, b[1] + 6), f"{c.get('shot', 'camera')}: {c['size']} {c['move']} {c['lens']:.0f} mm", fill=(20, 20, 20), font=f1)
    d.text((14, 12), title or "Layout seen from above", fill=(20, 20, 20), font=f1)
    d.text((14, 40), f"grid {step} m · front of the set = bottom of the page · arrows = where each person faces · black = camera "
                     "(square = start, wedge = end and what it sees)", fill=(90, 90, 90), font=f2)
    im.save(out_png)
    return out_png


# ------------------------------------------------------------------ figure moves
PACE = {"slow": 0.8, "walk": 1.2, "brisk": 1.6, "run": 3.0}
SOLID_KINDS = ("box", "wall", "house", "car", "pagoda", "arch", "counter", "bed", "boat", "rock", "cylinder", "lamppost",
               "lantern", "table")


def _move_point(objs, figs, spec, who):
    """One place of a move: [x, y], an object / figure name ("arch", "steps") or {"to"/"on": name, "at": words}. -> ((x, y), error)"""
    names = {o["name"].lower(): o for o in objs}
    fnames = {f["name"].lower(): f for f in figs}
    if isinstance(spec, (list, tuple)) and len(spec) >= 2:
        return (_num(spec[0], 0), _num(spec[1], 0)), None
    if isinstance(spec, str):
        spec = {"on": spec}
    if not isinstance(spec, dict):
        return None, f"move of {who}: a place is [x, y], a name or {{on: name, at: words}}"
    tgt = str(spec.get("on") or spec.get("to") or spec.get("name") or "").strip()
    rel = next((r for r in RELATIONS if r != "on" and spec.get(r)), None)
    if rel:
        tmp = {"name": who, "kind": "box", "at": [0, 0], "z": None, "size": [0.5, 0.4, 1.7], "rotate": 0}
        e = _relate(tmp, {rel: spec[rel], "gap": spec.get("gap", 0.6)}, names, is_fig=True)
        return (None, e) if e else (tuple(tmp["at"]), None)
    o = names.get(tgt.lower())
    if o is None and tgt.lower() in fnames:
        return tuple(fnames[tgt.lower()]["at"]), None
    if o is None:
        return None, f"move of {who}: {tgt!r} names no object or figure of the layout"
    if o["kind"] == "stairs" or spec.get("at"):
        tmp = {"name": who, "kind": "box", "at": [0, 0], "z": None, "size": [0.5, 0.4, 1.7], "rotate": 0}
        _place_words(tmp, o, str(spec.get("at") or "top").lower(), _num(spec.get("gap", 0.6), 0.6), True)
        return tuple(tmp["at"]), None
    if o["kind"] == "arch":                # in the arch = on its threshold
        return tuple(o["at"]), None
    return tuple(o["at"]), None


def plan_moves(objs, figs, moves, frames, fps=24):
    """Per-shot moves {name: {to, via, pace, from, start_s, facing}} -> (figs with a "path" + keyframes, notes, errors).
    The path follows the ground and the steps (surface_z), the figure faces where it goes, the walking pose steps."""
    notes, errs = [], []
    if isinstance(moves, list):
        moves = {str(x.get("name") or x.get("who") or ""): x for x in moves if isinstance(x, dict)}
    byname = {f["name"].lower(): f for f in figs}
    out = [dict(f) for f in figs]
    idx = {f["name"].lower(): i for i, f in enumerate(out)}
    for who, mv in (moves or {}).items():
        f = byname.get(str(who).lower())
        if f is None:
            errs.append(f"move: {who!r} is no figure of this shot ({', '.join(x['name'] for x in figs) or 'none'})"); continue
        if isinstance(mv, (str, list)):
            mv = {"to": mv}
        if not isinstance(mv, dict) or mv.get("to") is None:
            errs.append(f"move of {f['name']}: needs to = where the person goes"); continue
        start = tuple(f["at"])
        if mv.get("from") is not None:
            start, e = _move_point(objs, figs, mv["from"], f["name"])
            if e:
                errs.append(e); continue
        pts = [start]
        for v in (mv.get("via") or []):
            q, e = _move_point(objs, figs, v, f["name"])
            if e:
                errs.append(e); break
            pts.append(q)
        end, e = _move_point(objs, figs, {"on": mv["to"], "at": mv.get("at")} if isinstance(mv["to"], str) else mv["to"], f["name"])
        if e:
            errs.append(e); continue
        pts.append(end)
        seg = [math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
        total = sum(seg)
        if total < 0.2:
            notes.append(f"{f['name']} already stands there: no move"); continue
        secs = max(0.5, (frames - 1) / fps - _num(mv.get("start_s", 0), 0))
        speed = total / secs
        pace = str(mv.get("pace") or "walk").lower()
        if pace in PACE and (speed > PACE[pace] * 1.8 or speed < PACE[pace] * 0.35):
            notes.append(f"{f['name']} covers {total:.1f} m in {secs:.1f} s ({speed:.1f} m/s; a {pace} is about {PACE[pace]} m/s): "
                         "give a nearer to / via or a longer shot if that looks wrong")
        f0 = int(round(_num(mv.get("start_s", 0), 0) * fps)) + 1
        keys, hit = [], None
        for fr in sorted(set(list(range(f0, frames + 1, 4)) + [f0, frames])):
            u = min(1.0, max(0.0, (fr - f0) / max(1, frames - f0)))
            dd, i = u * total, 0
            while i < len(seg) - 1 and dd > seg[i]:
                dd -= seg[i]; i += 1
            a, b = pts[i], pts[i + 1]
            k = 0 if seg[i] < 1e-6 else min(1.0, dd / seg[i])
            x, y = a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k
            z = surface_z(objs, x, y)
            fc = math.degrees(math.atan2(b[0] - a[0], -(b[1] - a[1]))) % 360
            if mv.get("facing") is not None:
                fc = _num(mv["facing"], fc) % 360
            keys.append([fr, round(x, 3), round(y, 3), round(z, 3), round(fc, 1)])
            for o in objs:
                if not hit and o["kind"] in SOLID_KINDS and _inside_obj(o, (x, y, z + 0.9)):
                    hit = o["name"]
        if hit:
            errs.append(f"the path of {f['name']} runs through '{hit}': give via points around it"); continue
        g = out[idx[f["name"].lower()]]
        g["at"], g["z"], g["facing"] = [keys[0][1], keys[0][2]], keys[0][3], keys[0][4]
        g["pose"] = "walking" if g["pose"] in ("standing", "walking") else g["pose"]
        g["keys"], g["path"] = keys, [list(p) for p in pts]
        g["move"] = {"from": [round(v, 2) for v in pts[0]], "to": [round(v, 2) for v in pts[-1]], "metres": round(total, 1),
                     "seconds": round(secs, 1), "m_per_s": round(speed, 2)}
    return out, notes, errs


def figs_at_end(figs):
    """The shot's figures where they end (the camera's end frames the end of each path)."""
    out = []
    for f in figs:
        g = dict(f)
        if f.get("keys"):
            k = f["keys"][-1]
            g["at"], g["z"], g["facing"] = [k[1], k[2]], k[3], k[4]
        out.append(g)
    return out


def build_job(objs, figs, cam, out, frames, size=(1344, 768), still=False, colors=True):
    """colors=False: every figure gray as the set (the clip that drives the render: a coloured stand-in leaked into a live
    proof as a red ghost figure; a test that fed all-gray figures and had no leak)."""
    objs = objs if colors else [o for o in objs if o.get("in_clip", True)]     # left out of the control clip
    return {"objects": objs, "figures": figs, "camera": cam, "out": out, "frames": int(frames), "fps": 24,
            "width": int(size[0]), "height": int(size[1]), "still": bool(still), "colors": bool(colors)}


def default_view(objs, figs, aspect="16:9"):
    """A high three-quarter view of the whole set for the first preview."""
    pts = [p for o in objs for p in footprint(o) if max(o["size"][:2]) <= 40] + [tuple(f["at"]) for f in figs]
    xs, ys = [p[0] for p in pts] or [0], [p[1] for p in pts] or [0]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    r = max(max(xs) - min(xs), max(ys) - min(ys), 4)
    tops = [o["z"] + o["size"][2] for o in objs if max(o["size"][:2]) <= 40] or [2]
    pos = [cx + r * 0.55, cy - r * 1.05, max(tops) * 0.6 + r * 0.55]
    look = [cx, cy, max(tops) * 0.25]
    cam = {"start": {"pos": pos, "look": look, "lens": 24}, "end": {"pos": pos, "look": look, "lens": 24}, "size": "WS",
           "move": "static", "lens": 24, "shot": "overview"}
    return cam
