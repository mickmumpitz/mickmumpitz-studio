"""Hard cuts inside one rendered shot (cuts the model put inside a single shot).

find_cuts(clip, ffmpeg) decodes the clip small (96x54 grey + a coarse colour histogram per frame) and reports frames where the picture
jumps: a large frame-to-frame change that stands far above the clip's own motion, or a short dark dip (a fade through black) with a
different picture after it. Camera moves and fast action change frames gradually; a cut changes almost everything in one frame.
CPU only, about a second per 5 s clip. Returns {"cuts": [{"t": seconds, "frame": n, "kind": "cut"|"dip", "score": ...}], "fps", "frames"}.
"""
import re
import subprocess

import numpy as np

W, H = 96, 54
STRUCT_W_S, STRUCT_CROSS, STRUCT_GAP, STRUCT_SHARE, STRUCT_RATIO, STRUCT_HIST, STRUCT_UNRELATED, STRUCT_STEADY = 0.25, 0.35, 0.45, 0.7, 4.0, 0.3, 0.05, 0.75


def _fps(ffmpeg, clip):
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", clip], capture_output=True, text=True, errors="replace").stderr
    m = re.search(r"(\d+(?:\.\d+)?) fps", r)
    return float(m.group(1)) if m else 24.0


def _frames(ffmpeg, clip):
    raw = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", clip, "-vf", f"scale={W}:{H}:flags=area",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    n = len(raw) // (W * H * 3)
    return np.frombuffer(raw[:n * W * H * 3], np.uint8).reshape(n, H, W, 3).astype(np.float32)


def _hist(f):
    q = (f // 64).astype(np.int32)                     # 4 levels per channel -> 64 bins
    idx = q[..., 0] * 16 + q[..., 1] * 4 + q[..., 2]
    h = np.bincount(idx.ravel(), minlength=64).astype(np.float32)
    return h / h.sum()


def _ncc(a, b):
    """Structure likeness of two grey frames (normalised cross-correlation, -1..1): colour and brightness do not count."""
    a = a - a.mean(); b = b - b.mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


def _changed_share(a, b, rows=3, cols=4):
    """Share of the frame's regions whose structure changed (a cut changes the whole frame; a head turn or a hand in a close-up
    changes only some regions, the background and edges stay)."""
    hh, ww = a.shape[0] // rows, a.shape[1] // cols
    ch = tot = 0
    for r in range(rows):
        for c in range(cols):
            pa, pb = a[r * hh:(r + 1) * hh, c * ww:(c + 1) * ww], b[r * hh:(r + 1) * hh, c * ww:(c + 1) * ww]
            if pa.std() < 3 and pb.std() < 3:
                if abs(pa.mean() - pb.mean()) > 25:          # flat but a different tone: changed
                    ch += 1; tot += 1
                continue                                     # flat and the same (sky, wall, black): says nothing
            tot += 1
            ch += _ncc(pa, pb) < 0.5 or abs(pa.mean() - pb.mean()) > 40
    return ch / tot if tot else 0.0


def find_cuts(clip, ffmpeg, min_gap_s=0.5):
    fr = _frames(ffmpeg, clip)
    fps = _fps(ffmpeg, clip)
    n = len(fr)
    if n < 6:
        return {"cuts": [], "fps": fps, "frames": n}
    grey = fr.mean(3)
    luma = grey.mean((1, 2))
    hists = [_hist(f) for f in fr]
    d = np.array([np.abs(grey[i] - grey[i - 1]).mean() for i in range(1, n)])            # pixel change, 0..255
    hd = np.array([0.5 * np.abs(hists[i] - hists[i - 1]).sum() for i in range(1, n)])    # colour histogram change, 0..1
    base = float(np.median(d)) + 1e-3
    cuts = []
    for i in range(len(d)):
        if d[i] > max(18.0, 6.0 * base) and hd[i] > 0.25:
            cuts.append({"frame": i + 1, "t": round((i + 1) / fps, 2), "kind": "cut", "score": round(float(d[i] / base), 1)})
    # In a test, a face close-up cut to a car tracking shot passed. Both shots had the same night palette (colour gate) and
    # the model blends some cuts over a few frames (no single-frame jump). Structure test, any palette, any blend up to ~0.3 s: the
    # frames w apart ACROSS a point are unlike each other, while the frames the same distance apart before it and after it are alike
    # (a camera move or fast action changes the picture evenly, so both sides drop too and nothing is flagged).
    w = max(3, int(round(fps * STRUCT_W_S)))
    for i in range(3 * w, n - 3 * w):
        cross = _ncc(grey[i - w], grey[i + w])
        side = min(_ncc(grey[i - 3 * w], grey[i - w]), _ncc(grey[i + w], grey[i + 3 * w]))
        best = max(_ncc(grey[i - 3 * w], grey[i - w]), _ncc(grey[i + w], grey[i + 3 * w]))
        share = _changed_share(grey[i - w], grey[i + w])
        # In a test: a steady portrait close-up, then a cut to a fast tracking shot. The moving side is never steady,
        # so: one steady side + a picture after it with nothing in common, changed everywhere = a cut.
        if best >= STRUCT_STEADY and cross < STRUCT_UNRELATED and share >= 0.9:
            j = i - w + int(np.argmax(d[i - w:i + w]))
            cuts.append({"frame": j + 1, "t": round((j + 1) / fps, 2), "kind": "structure", "score": round(best - cross, 2)})
            continue
        if cross >= STRUCT_CROSS or side <= cross + STRUCT_GAP or share < STRUCT_SHARE:
            continue
        # a head turn / a hand in a close-up also drops the structure, but the clip moves on both sides and the colours stay; a cut
        # is a jump between two steadier pictures (across >= 4x the change inside each side) or a jump to other colours
        steady = (1 - cross) >= STRUCT_RATIO * (1 - side)
        recolour = 0.5 * np.abs(hists[i - w] - hists[i + w]).sum() >= STRUCT_HIST
        unrelated = cross < STRUCT_UNRELATED                       # nothing of the picture before is left in the picture after
        if steady or recolour or unrelated:
            j = i - w + int(np.argmax(d[i - w:i + w]))               # the biggest single-frame change inside the window
            cuts.append({"frame": j + 1, "t": round((j + 1) / fps, 2), "kind": "structure", "score": round(side - cross, 2)})
    # dark dip: luma drops well below both sides for a few frames, and the picture after differs from the picture before
    k = max(2, int(round(fps * 0.25)))
    for i in range(k, n - k):
        lo = luma[i]
        before, after = luma[max(0, i - 3 * k):i - k + 1].mean(), luma[i + k:i + 3 * k].mean()
        if lo < 0.45 * min(before, after) and min(before, after) > 25:
            a, b = fr[max(0, i - 2 * k)], fr[min(n - 1, i + 2 * k)]
            change = 0.5 * np.abs(_hist(a) - _hist(b)).sum()
            if change > 0.3:
                cuts.append({"frame": i, "t": round(i / fps, 2), "kind": "dip", "score": round(float(change), 2)})
    cuts.sort(key=lambda c: c["frame"])
    merged = []
    for c in cuts:
        if merged and c["t"] - merged[-1]["t"] < min_gap_s:
            continue
        merged.append(c)
    return {"cuts": merged, "fps": fps, "frames": n}


if __name__ == "__main__":
    import json
    import sys
    ff = sys.argv[1]
    for c in sys.argv[2:]:
        print(json.dumps({"clip": c, **find_cuts(c, ff)}))
