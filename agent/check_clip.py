"""Per-clip check for the re-roll loop. Read only, CPU only.
The break rules:
  bar   = (replaces "mean < 12 and std < 12") an edge band of columns / rows with mean grey < 6 and std < 3, >= 2 % of the
          frame, ending at a straight edge (>= 50 % of lines turn brighter than 8 within 3 px), in any of frames 0, 24 .. 120.
          The old loose band is still reported as dark_edges_pct (info only).
  lines = a row / column more than 50 % of whose pixels are >= 20 grey levels darker than the pixels 4 px either side, frames 0, 12 .. 120
Identity (optional, --char): every 4th frame, cosine to the front panel of the character's CAST-FINAL portrait pair, binned by yaw
like score_angles_reddit.py; frontal mean < ID_FLAG = flag (not a re-roll). Backend (env FACE_BACKEND):
  aura    (default, the author "AuraFace it is"): YuNet (MIT) + fal AuraFace-v1 (Apache 2.0), face_aura.py, flag < 0.52
          (validate_identity_aura.csv: 122 / 129 clips agree with insight at 0.60, pearson 0.89 frontal / 0.96 all)
  insight (before, non-commercial models): antelopev2 SCRFD + glintr100 (loraid_face), flag < 0.60
Verdict: "reroll" (bar or lines), "flag" (identity low, check by eye), "ok", "error".
    <vbench python> -X utf8 -I check_clip.py <clip.mp4> [--char Lena|Grace|Taro] [--json out.json]
Prints one JSON object. Python API: check(path, char=None) -> dict."""
import argparse
import json
import os
import sys

import cv2
import numpy as np

sys.dont_write_bytecode = True
H3 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))       # the pack folder
INP = os.environ.get("H3R_CAST_DIR") or os.path.join(H3, "examples", "_inputs")
FACE_SETUP = os.environ.get("H3R_INSIGHT_SETUP", "")   # only for FACE_BACKEND=insight (non-commercial models, not shipped)
FACE_DIR = os.environ.get("H3R_INSIGHT_FACE_DIR", "")
BAR_PCT = 2.0
FACE_BACKEND = os.environ.get("FACE_BACKEND", "aura")
ID_FLAG = {"aura": 0.52, "insight": 0.60}[FACE_BACKEND]
# Face gate (our tests: 166 clips / 3040 frontal frames): the cosine falls with face size (face box
# < 10 % of the frame height: mean 0.24-0.29; >= 30 %: 0.64) and with a steep up/down view (nose-below-eyes / eye distance
# > 0.85: 0.27-0.32), so those frames are not scored. Fewer than ID_MIN_FRAMES scorable frames -> "couldn't check the face
# well", never a flag. On 131 checked clips: no ok -> flag, 4 flag -> ok / no data; the 0.52 line is unchanged.
# The author: "just remove the test, it's doing more harm than good" (a test shot: an excellent take flagged at
# 0.251 while she walks away from the camera): the face match is data only and never sets the verdict; bars and lines decide.
# H3R_FACE_FLAG=1 brings the old "flag" back for tests.
ID_VERDICT = os.environ.get("H3R_FACE_FLAG") == "1"
ID_MIN_FACE_H = 0.10
ID_TILT = (0.40, 0.85)
ID_MIN_FRAMES = 3
# Only near-front faces are scored (yaw < 0.25): the 0.52 line is calibrated on them. A test: a three-quarter MCU (face a third of the
# frame) said "small or steep angle"; the message now names the head turn too.
FACE_UNCHECKED = ("couldn't check the face well in this shot (the face is turned to the side, small, or seen from a steep angle); "
                  "look at it yourself")
_lf, _ref = None, {}


def _bar(mean, std):
    return int(next((k for k in range(len(mean)) if not (mean[k] < 12 and std[k] < 12)), len(mean)))


# bar rule.
# A side is a bar only if (1) its edge band is near pure black and flat: lines with mean < 6 and std < 3, >= BAR_PCT, and
# (2) the band ends at a straight edge: >= BAR_STRAIGHT of the crossing lines get their first pixel > 8 within 3 px of the band
# end. Tested on a test run's 42 takes: the 10 real pillar / side bars score 0.67-1.0, every dark-scene false alarm <= 0.08.
BAR_STRAIGHT = 0.5


def _bar_strict(a):
    """a: grey frame turned so the edge is column 0. returns (band width px, straightness 0..1)"""
    m, s = a.mean(0), a.std(0)
    k = int(next((j for j in range(len(m)) if not (m[j] < 6 and s[j] < 3)), len(m)))
    if k == 0:
        return 0, 0.0
    bright = a > 8
    first = np.where(bright.any(1), np.argmax(bright, axis=1), a.shape[1])
    return k, float((np.abs(first - k) <= 3).mean())


def breaks(path):
    cap = cv2.VideoCapture(path)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if n <= 0:
        raise RuntimeError(f"cannot read {path}")
    L, R, T, B, hits = [], [], [], [], []
    strict = {"left": [], "right": [], "top": [], "bottom": []}
    for i in range(0, min(n, 124), 12):
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, fr = cap.read()
        if not ok:
            continue
        gg = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        g = gg.astype(np.float32)
        h, w = g.shape
        if i % 24 == 0:
            cm, cs, rm, rs = g.mean(0), g.std(0), g.mean(1), g.std(1)
            L.append(_bar(cm, cs) / w * 100); R.append(_bar(cm[::-1], cs[::-1]) / w * 100)
            T.append(_bar(rm, rs) / h * 100); B.append(_bar(rm[::-1], rs[::-1]) / h * 100)
            for side, a in (("left", g), ("right", g[:, ::-1]), ("top", g.T), ("bottom", g[::-1].T)):
                k, st = _bar_strict(a)
                strict[side].append((k / a.shape[1] * 100, st))
        gi = gg.astype(np.int16)
        ys = [y for y in range(4, h - 4) if (gi[y] < np.minimum(gi[y - 4], gi[y + 4]) - 20).mean() > 0.5]
        xs = [x for x in range(4, w - 4) if (gi[:, x] < np.minimum(gi[:, x - 4], gi[:, x + 4]) - 20).mean() > 0.5]
        if ys or xs:
            hits.append({"frame": i, "rows_pct": [round(100 * y / h) for y in ys[:3]], "cols_pct": [round(100 * x / w) for x in xs[:4]]})
    dark_edges = {"left": round(max(L), 1), "right": round(max(R), 1), "top": round(max(T), 1), "bottom": round(max(B), 1)}
    # a side's bar width = its widest strict band in a frame where that band also has a straight edge
    bars = {sd: round(max([p for p, st in v if p >= BAR_PCT and st >= BAR_STRAIGHT] or [0.0]), 1) for sd, v in strict.items()}
    # our tests: a line counts only when it sits at the same position (row or column, in % of the frame, +/- 1) in
    # >= 2 sampled frames; single-frame hits are real scene edges more often than not (door frame on P Grace base s104, boat mast).
    pos = {}
    for h_ in hits:
        for kind, vals in (("row", h_["rows_pct"]), ("col", h_["cols_pct"])):
            for v in set(vals):
                pos.setdefault((kind, v), set()).add(h_["frame"])
    repeat = sorted({(k, v) for (k, v), fr_ in pos.items()
                     if len(fr_ | pos.get((k, v - 1), set()) | pos.get((k, v + 1), set())) >= 2})
    return {"frames": n, "bars_pct": bars, "bar": max(bars.values()) >= BAR_PCT, "dark_edges_pct": dark_edges, "line_frames": len(hits),
            "lines": bool(repeat), "lines_any": bool(hits), "line_positions": [f"{k} {v}%" for k, v in repeat][:6],
            "first_line": hits[0] if hits else None}


def face_module():
    """the face backend module (largest / embed / refs), loaded once"""
    global _lf
    if _lf is None:
        if FACE_BACKEND == "aura":
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import face_aura as lf  # noqa: E402
        else:
            os.environ.setdefault("FACE_DIR", FACE_DIR)
            sys.path.insert(0, FACE_SETUP)
            import loraid_face as lf  # noqa: E402
        _lf = lf
    return _lf


def identity(path, char):
    face_module()
    if char not in _ref:
        _ref[char] = _lf.refs(os.path.join(INP, f"{char}_portraits_2x.png"))[0]
    cap = cv2.VideoCapture(path)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    front, allv = [], []
    for i in range(0, n, 4):
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, fr = cap.read()
        if not ok:
            continue
        f = _lf.largest(fr)
        if f is None:
            continue
        k = f["kps"]
        ed = max(abs(k[1, 0] - k[0, 0]), 1e-6)
        yaw = abs(float((k[2, 0] - (k[0, 0] + k[1, 0]) / 2) / ed))
        tilt = float((k[2, 1] - (k[0, 1] + k[1, 1]) / 2) / ed)
        fh = float((f["box"][3] - f["box"][1]) / fr.shape[0])
        s = float(_lf.embed(fr, f) @ _ref[char])
        allv.append(s)
        if yaw < 0.25 and fh >= ID_MIN_FACE_H and ID_TILT[0] <= tilt <= ID_TILT[1]:
            front.append(s)
    r = lambda v: round(float(np.mean(v)), 3) if v else None
    if len(front) < ID_MIN_FRAMES:
        front = []
    return {"backend": FACE_BACKEND, "faces": len(allv), "sampled": len(range(0, n, 4)), "frontal_n": len(front), "frontal_mean": r(front),
            "all_mean": r(allv), **({"unchecked": True} if allv and not front else {})}


def check(path, char=None):
    out = {"clip": os.path.abspath(path)}
    try:
        out.update(breaks(path))
        if char:
            out["identity"] = identity(path, char)
        fm = (out.get("identity") or {}).get("frontal_mean")
        if out["bar"] or out["lines"]:
            out["verdict"] = "reroll"
            out["why"] = ", ".join(x for x, y in (("black bar", out["bar"]), ("grid lines", out["lines"])) if y)
        elif out.get("lines_any"):
            out["verdict"] = "suspect"
            out["why"] = "a straight dark line in one frame only (often a real scene edge): keep, check by eye"
        elif ID_VERDICT and fm is not None and fm < ID_FLAG:
            out["verdict"] = "flag"
            out["why"] = f"frontal identity {fm} < {ID_FLAG}"
        else:
            out["verdict"] = "ok"
            out["why"] = FACE_UNCHECKED if ID_VERDICT and (out.get("identity") or {}).get("unchecked") else ""
    except Exception as e:  # the agent gets an error verdict, never a traceback it has to parse
        out.update(verdict="error", why=f"{type(e).__name__}: {e}")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("clip")
    ap.add_argument("--char", choices=["Lena", "Grace", "Taro"])
    ap.add_argument("--json")
    a = ap.parse_args()
    res = check(a.clip, a.char)
    s = json.dumps(res, indent=1)
    print(s)
    if a.json:
        assert not os.path.exists(a.json), a.json + " exists (additions only)"
        open(a.json, "w", encoding="utf-8").write(s)
