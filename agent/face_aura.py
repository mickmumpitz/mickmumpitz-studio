"""Commercial-safe face tools (the author: "AuraFace it is"): OpenCV YuNet detector (MIT) + fal AuraFace-v1 recognition
(glintr100.onnx, Apache 2.0). Same API as loraid_face (largest / embed / refs / imread), so check_clip can swap backends.
Models in FACE_COMMERCIAL_DIR (yunet/ and auraface_v1/, licences next to them). cv2 >= 4.8 (FaceDetectorYN) + onnxruntime.
AURA_NORM: "arc" = (x - 127.5) / 127.5 (insightface default, used unless the validation says otherwise), "raw" = 0..255."""
import os

import cv2
import numpy as np
import onnxruntime as ort

ROOT = os.environ.get("FACE_COMMERCIAL_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "face_commercial"))
YUNET = os.path.join(ROOT, "yunet", "face_detection_yunet_2023mar.onnx")
REC = ort.InferenceSession(os.path.join(ROOT, "auraface_v1", "glintr100.onnx"), providers=["CPUExecutionProvider"])
NORM = os.environ.get("AURA_NORM", "arc")
REFINE = int(os.environ.get("AURA_REFINE", "320"))  # portrait sanity: 320 best (Lena 0.73 / Grace 0.90 / Taro 0.89 vs antelopev2 0.71 / 0.92 / 0.88)
ARC = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)
_det = {}


def imread(p):
    return cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR)


def detect(img, thr=0.6):
    """YuNet -> list of {"score", "box" [x1,y1,x2,y2], "kps" [5,2]} in image pixels (kps: image-left eye, image-right eye, nose,
    image-left mouth corner, image-right mouth corner, the same order as SCRFD / the ArcFace template)"""
    h, w = img.shape[:2]
    s = min(1.0, 1280 / max(h, w))
    small = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else img
    key = small.shape[1::-1]
    if key not in _det:
        _det[key] = cv2.FaceDetectorYN.create(YUNET, "", key, thr, 0.3, 5000)
    d = _det[key]
    d.setScoreThreshold(thr)
    _, faces = d.detect(small)
    out = []
    for f in faces if faces is not None else []:
        x, y, bw, bh = f[:4] / s
        out.append({"score": float(f[14]), "box": np.array([x, y, x + bw, y + bh]), "kps": (f[4:14].reshape(5, 2) / s).astype(np.float32)})
    return out


def _refine(img, f, thr):
    """YuNet's landmarks drift on big faces: re-detect on a square crop (2x the face box) scaled to REFINE px, keep the face
    nearest the crop centre"""
    x1, y1, x2, y2 = f["box"]
    cx, cy, half = (x1 + x2) / 2, (y1 + y2) / 2, max(x2 - x1, y2 - y1)
    h, w = img.shape[:2]
    X1, Y1, X2, Y2 = int(max(0, cx - half)), int(max(0, cy - half)), int(min(w, cx + half)), int(min(h, cy + half))
    crop = img[Y1:Y2, X1:X2]
    s = REFINE / max(crop.shape[:2])
    if s >= 1:
        return f
    d = detect(cv2.resize(crop, (int(crop.shape[1] * s), int(crop.shape[0] * s)), interpolation=cv2.INTER_AREA), thr)
    if not d:
        return f
    c = np.array([crop.shape[1] * s / 2, crop.shape[0] * s / 2])
    g = min(d, key=lambda q: np.linalg.norm((q["box"][:2] + q["box"][2:]) / 2 - c))
    return {"score": g["score"], "box": g["box"] / s + [X1, Y1, X1, Y1], "kps": (g["kps"] / s + [X1, Y1]).astype(np.float32)}


def largest(img, thr=0.6):
    d = sorted(detect(img, thr), key=lambda f: -(f["box"][2] - f["box"][0]) * (f["box"][3] - f["box"][1]))
    return _refine(img, d[0], thr) if d else None


def embed(img, f):
    M, _ = cv2.estimateAffinePartial2D(f["kps"].astype(np.float32), ARC, method=cv2.LMEDS)
    crop = cv2.warpAffine(img, M, (112, 112), borderValue=0)
    if NORM == "raw":
        blob = cv2.dnn.blobFromImage(crop, 1.0, (112, 112), (0, 0, 0), swapRB=True)
    else:
        blob = cv2.dnn.blobFromImage(crop, 1 / 127.5, (112, 112), (127.5, 127.5, 127.5), swapRB=True)
    e = REC.run(None, {REC.get_inputs()[0].name: blob})[0][0]
    return e / np.linalg.norm(e)


def refs(portraits_path):
    """the two CAST-FINAL embeddings: left half = front, right half = three-quarter"""
    img = imread(portraits_path)
    w = img.shape[1]
    out = []
    for half in (img[:, :w // 2], img[:, w // 2:]):
        f = largest(half)
        assert f is not None, "no face in a portrait half"
        out.append(embed(half, f))
    return out
