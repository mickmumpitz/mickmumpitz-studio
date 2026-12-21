"""Pose from a picture for the Mumpitz Studio. DWPose (yzd-v/DWPose, Apache-2.0): YOLOX-L finds the people, the whole-body model
reads 133 keypoints (body, feet, face, hands) of the largest person; draw() makes an OpenPose-style stick figure on black that the
picture model follows. OpenCV DNN only (no new package). The models come from the setup agent after the user's yes (folder
h3r_pose); this module never downloads anything."""
import cv2
import numpy as np

DET_SIZE = (640, 640)
POSE_SIZE = (288, 384)          # w, h of dw-ll_ucoco_384
_nets = {}


def _net(path):
    if path not in _nets:
        _nets[path] = cv2.dnn.readNetFromONNX(path)
    return _nets[path]


def _detect(img, det_path, thr=0.3):
    h, w = img.shape[:2]
    r = min(DET_SIZE[0] / h, DET_SIZE[1] / w)
    pad = np.full((DET_SIZE[0], DET_SIZE[1], 3), 114, np.uint8)
    pad[:int(h * r), :int(w * r)] = cv2.resize(img, (int(w * r), int(h * r)), interpolation=cv2.INTER_LINEAR)
    n = _net(det_path)
    n.setInput(pad.transpose(2, 0, 1)[None].astype(np.float32))
    out = n.forward()[0]
    grids, strides = [], []
    for s in (8, 16, 32):
        gh, gw = DET_SIZE[0] // s, DET_SIZE[1] // s
        xv, yv = np.meshgrid(np.arange(gw), np.arange(gh))
        grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
        strides.append(np.full((gh * gw, 1), s))
    g, st = np.concatenate(grids), np.concatenate(strides)
    xy = (out[:, :2] + g) * st
    wh = np.exp(out[:, 2:4]) * st
    score = out[:, 4] * out[:, 5]                      # objectness x person class
    keep = score > thr
    if not keep.any():
        return []
    xy, wh, score = xy[keep], wh[keep], score[keep]
    boxes = np.concatenate([xy - wh / 2, xy + wh / 2], 1) / r
    idx = cv2.dnn.NMSBoxes([[float(b[0]), float(b[1]), float(b[2] - b[0]), float(b[3] - b[1])] for b in boxes],
                           [float(s) for s in score], thr, 0.45)
    return [boxes[i] for i in np.array(idx).flatten()]


def _pose(img, box, pose_path):
    x0, y0, x1, y1 = box
    cx, cy, bw, bh = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) * 1.25, (y1 - y0) * 1.25
    aspect = POSE_SIZE[0] / POSE_SIZE[1]
    if bw > bh * aspect:
        bh = bw / aspect
    else:
        bw = bh * aspect
    src = np.float32([[cx - bw / 2, cy - bh / 2], [cx + bw / 2, cy - bh / 2], [cx - bw / 2, cy + bh / 2]])
    dst = np.float32([[0, 0], [POSE_SIZE[0], 0], [0, POSE_SIZE[1]]])
    M = cv2.getAffineTransform(src, dst)
    crop = cv2.warpAffine(img, M, POSE_SIZE, flags=cv2.INTER_LINEAR)
    x = (cv2.cvtColor(crop, cv2.COLOR_BGR2RGB).astype(np.float32) - [123.675, 116.28, 103.53]) / [58.395, 57.12, 57.375]
    n = _net(pose_path)
    n.setInput(x.transpose(2, 0, 1)[None].astype(np.float32))
    sx, sy = n.forward(n.getUnconnectedOutLayersNames())
    sx, sy = sx[0], sy[0]
    px, py = sx.argmax(1) / 2.0, sy.argmax(1) / 2.0
    conf = np.minimum(sx.max(1), sy.max(1))
    Mi = cv2.invertAffineTransform(M)
    pts = np.stack([px, py, np.ones_like(px)], 1) @ Mi.T
    return np.concatenate([pts, conf[:, None]], 1)       # 133 x (x, y, score) in picture pixels


def extract(picture, det_path, pose_path):
    """{'ok', 'size': (w, h), 'people': n, 'kps': 133x3 list of the largest person} or {'ok': False, 'error'}."""
    img = cv2.imread(picture)
    if img is None:
        return {"ok": False, "error": f"can't read the picture {picture}"}
    boxes = _detect(img, det_path)
    if not boxes:
        return {"ok": False, "error": "no person found in the picture: use a photo where the whole person (or at least head to hips) is visible"}
    big = max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
    return {"ok": True, "size": (img.shape[1], img.shape[0]), "people": len(boxes), "kps": _pose(img, big, pose_path).tolist()}


# OpenPose 18-point body from COCO-wholebody: nose, neck (shoulder mean), r/l arm, r/l leg, eyes, ears
_OP = [0, None, 6, 8, 10, 5, 7, 9, 12, 14, 16, 11, 13, 15, 2, 1, 4, 3]
_LIMBS = [(1, 2), (1, 5), (2, 3), (3, 4), (5, 6), (6, 7), (1, 8), (8, 9), (9, 10), (1, 11), (11, 12), (12, 13), (1, 0), (0, 14), (14, 16),
          (0, 15), (15, 17)]
_COLORS = [(255, 0, 0), (255, 85, 0), (255, 170, 0), (255, 255, 0), (170, 255, 0), (85, 255, 0), (0, 255, 0), (0, 255, 85), (0, 255, 170),
           (0, 255, 255), (0, 170, 255), (0, 85, 255), (0, 0, 255), (85, 0, 255), (170, 0, 255), (255, 0, 255), (255, 0, 170), (255, 0, 85)]
_HAND = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (0, 9), (9, 10), (10, 11), (11, 12), (0, 13), (13, 14), (14, 15),
         (15, 16), (0, 17), (17, 18), (18, 19), (19, 20)]


def draw(kps, size, out, thr=0.3, out_size=None):
    """OpenPose-style stick figure (body colours, hands, face dots) on black, at the picture's aspect; out_size = (w, h) to fit into."""
    W, H = out_size or size
    cv2.imwrite(out, paint([kps], size, thr, (W, H)))
    return out


def people(img, det_path, pose_path, max_people=1):
    """(Pose video, A/B switch): the keypoints of up to max_people people in one frame (BGR array), largest first."""
    boxes = sorted(_detect(img, det_path), key=lambda b: -(b[2] - b[0]) * (b[3] - b[1]))[:max_people]
    return [_pose(img, b, pose_path).tolist() for b in boxes]


def paint(kps_list, size, thr=0.3, out_size=None):
    """The stick figures of several people on one black canvas (the frame's aspect, fitted into out_size); returns the BGR array."""
    w, h = size
    W, H = out_size or (w, h)
    canvas = np.zeros((H, W, 3), np.uint8)
    for kps in kps_list:
        canvas = _paint_one(canvas, kps, size, thr)
    return canvas


def _paint_one(canvas, kps, size, thr=0.3):
    k = np.asarray(kps, np.float32)
    w, h = size
    H, W = canvas.shape[:2]
    s = min(W / w, H / h)
    ox, oy = (W - w * s) / 2, (H - h * s) / 2
    P = lambda p: (int(p[0] * s + ox), int(p[1] * s + oy))   # noqa: E731
    body = [k[i] if i is not None else (k[5] + k[6]) / 2 for i in _OP]
    sw = max(2, int(round(4 * max(W, H) / 1024)))
    for j, (a, b) in enumerate(_LIMBS):
        if body[a][2] > thr and body[b][2] > thr:
            ov = canvas.copy()
            pa, pb = P(body[a]), P(body[b])
            ln, ang = float(np.hypot(pa[0] - pb[0], pa[1] - pb[1])), float(np.degrees(np.arctan2(pa[1] - pb[1], pa[0] - pb[0])))
            poly = cv2.ellipse2Poly(((pa[0] + pb[0]) // 2, (pa[1] + pb[1]) // 2), (int(ln / 2), sw), int(ang), 0, 360, 1)
            cv2.fillConvexPoly(ov, poly, _COLORS[j][::-1])
            canvas = cv2.addWeighted(canvas, 0.4, ov, 0.6, 0)
    for j, p in enumerate(body):
        if p[2] > thr:
            cv2.circle(canvas, P(p), sw + 1, _COLORS[j][::-1], -1)
    for base in (91, 112):                                   # left hand, right hand
        hk = k[base:base + 21]
        for e, (a, b) in enumerate(_HAND):
            if hk[a][2] > thr and hk[b][2] > thr:
                hsv = np.uint8([[[int(180 * e / len(_HAND)), 255, 255]]])
                col = tuple(int(c) for c in cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)[0, 0])
                cv2.line(canvas, P(hk[a]), P(hk[b]), col, max(1, sw // 2))
        for p in hk:
            if p[2] > thr:
                cv2.circle(canvas, P(p), max(1, sw // 2), (0, 0, 255), -1)
    for p in k[23:91]:                                       # face
        if p[2] > thr:
            cv2.circle(canvas, P(p), max(1, sw // 2), (255, 255, 255), -1)
    return canvas


def visible(kps, thr=0.3):
    """Plain words for what the picture shows of the person (for the reply)."""
    k = np.asarray(kps)
    parts = {"head": [0, 1, 2], "arms": [7, 8, 9, 10], "hips": [11, 12], "legs": [13, 14, 15, 16], "hands": list(range(91, 133))}
    return [n for n, ix in parts.items() if (k[ix, 2] > thr).mean() > 0.5]
