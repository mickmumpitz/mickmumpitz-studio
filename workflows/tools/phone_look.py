#!/usr/bin/env python
"""phone_look.py: turn a clean rendered clip into an iPhone-style candid phone video (T-PHONE, 2026-10-30).

    python phone_look.py INPUT.mp4 [--preset daylight|indoor|night|cinematic-mode] [--strength 0..1] [options]

Runs with the ComfyUI embedded Python (numpy, opencv, PyAV, mediapipe) and the ffmpeg that ships with
imageio-ffmpeg (libx265 / libx264). CPU only. Writes a NEW file next to the input:
`<stem>_phone_<preset>[_s<strength>].mp4` plus a `.json` sidecar with every parameter and the timings.
Never overwrites: an existing name gets `_v2`, `_v3`, ...

Chain (every step has a --no-<step> switch, --only a,b runs just those; reframe and encode always run):
  reframe   crop to 16:9 / 9:16 / 4:3 and scale to 1080p / 4K / native
  shake     handheld micro-shake: smooth drift + tremor + roll + breathing, pre-zoomed like EIS so no border shows
  jello     rolling-shutter / EIS warp: per-row shear proportional to the shake velocity
  exposure  auto-exposure drift (smooth random walk in EV, stepped like a phone AE)
  focus     short focus hunts (blur pulses)
  dof       Cinematic-mode depth of field: face-landmark matte, disc bokeh, matte boil and hair errors
  ca        lateral chromatic aberration (R out, B in)
  vignette  residual lens vignette
  flare     veiling bloom on highlights + the green ghost dot mirrored through the frame centre
  tone      Smart-HDR style curve: shadow lift, highlight knee, local tone mapping, face-priority exposure
  color     phone colour science: warm WB, orange-leaning skin, punchy greens/blues, vibrance, split tone (night)
  nr        ISP noise reduction: chroma blur + bilateral "watercolour" on luma
  noise     sensor/ISO noise after NR: shadow-weighted, spatially correlated luma + blotchy chroma, ISO presets
  sharpen   computational sharpening with halos (unsharp mask)
  encode    HEVC (or H.264) at phone bitrates, 1 s GOP, bt709 tags, hvc1, faststart; optional 24->30/60 fps

Provenance: the file is tagged as made by this script (`comment` metadata). No device make/model tags are
written on purpose: the look is the deliverable, not a forged origin.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field, asdict
from typing import Optional

import cv2
import numpy as np

cv2.setNumThreads(max(1, (os.cpu_count() or 4) - 1))

FFMPEG_CANDIDATES = [
    os.path.join(os.path.dirname(sys.executable), "Lib", "site-packages", "imageio_ffmpeg", "binaries",
                 "ffmpeg-win-x86_64-v7.1.exe"),
    "ffmpeg",
]
MEDIAPIPE_FACE = os.environ.get("H3R_FACE_LANDMARKER") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "face_landmarker.task")
# optional MediaPipe face_landmarker.task; without it the face-aware steps use the frame centre
FACE_OVAL = [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377, 152,
             148, 176, 149, 150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109]

STEPS = ["shake", "jello", "exposure", "focus", "dof", "ca", "vignette", "flare", "tone", "color", "nr", "noise",
         "sharpen"]


def find_ffmpeg() -> str:
    for c in FFMPEG_CANDIDATES:
        if os.path.sep in c and os.path.exists(c):
            return c
    try:
        import imageio_ffmpeg  # type: ignore
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


# --------------------------------------------------------------------------------------------- parameters
@dataclass
class Params:
    """Every number of the chain at strength 1.0 (amplitudes are scaled by --strength; see scaled())."""
    # tone
    shadow_lift: float = 0.30        # toe lift 0..0.6
    highlight_knee: float = 0.35     # shoulder compression 0..0.6
    ltm: float = 0.25                # local tone mapping strength 0..0.5 (the HDR flattening + halo)
    ltm_sigma_frac: float = 0.06     # LTM blur radius as a fraction of width
    face_priority: float = 0.6       # 0..1: pull the face towards face_target luma
    face_target: float = 0.56
    contrast: float = 0.02           # mild S around 0.5
    tone_rgb_mix: float = 0.25       # share of the curve applied per RGB channel (1 = old per-channel behaviour)
    # colour
    wb_warm: float = 0.5             # +R -B 0..1 (1 = about +300 K)
    skin_warm: float = 0.6           # hue shift of skin tones towards orange + saturation
    green_sat: float = 0.25
    blue_sat: float = 0.30
    vibrance: float = 0.20
    saturation: float = 0.92         # global multiplier, not scaled by strength (--sat)
    shadow_desat: float = 0.35       # saturation loss in the lifted shadows (below ~40 % luma)
    split_cool_shadows: float = 0.0  # night: blue in the shadows
    highlight_desat: float = 0.5     # HLG-to-SDR look: highlights lose saturation (flat grey-cyan skies, soft-clipped rims)
    # nr
    chroma_blur: float = 1.5         # px at 1080p
    bilateral: float = 0.0           # 0..1 watercolour on luma
    tnr: float = 0.3                 # temporal NR: blend with the previous frame where nothing moves (noise swims, moving edges trail)
    tnr_threshold: float = 0.06      # luma difference above which a pixel counts as moving
    # noise (8-bit levels at 1080p, before shadow weighting)
    iso: str = "medium"
    noise_luma: float = 3.0
    noise_chroma: float = 2.0
    noise_corr: float = 0.7          # spatial correlation (blur sigma in px) of the luma noise
    noise_shadow_bias: float = 0.6   # 0 = uniform, 1 = shadows only
    noise_temporal: float = 0.25     # 0..0.8: how much of the previous noise field carries over
    # sharpen
    sharpen_amount: float = 1.0
    sharpen_radius: float = 1.2      # px at 1080p
    sharpen_threshold: float = 0.015
    # shake (px at 1080p)
    shake_drift: float = 2.5
    shake_drift_hz: float = 0.45
    shake_tremor: float = 0.5
    shake_roll_deg: float = 0.10
    shake_zoom: float = 0.003
    shake_margin: float = 0.04       # EIS crop
    # jello
    jello: float = 0.35              # fraction of the frame interval the readout "takes" (EIS warp included)
    rs_readout: float = 0.25         # rolling shutter from the plate's own pan: row shear = pan speed x this fraction of a frame
    # exposure / focus drift
    exposure_ev: float = 0.12
    exposure_hz: float = 0.25
    exposure_step: float = 1 / 16
    ae_events: int = 1               # tone re-weight events per clip: the exposure target shifts by ae_step over ~1 s and stays
    ae_step: float = 0.2             # EV
    ae_ramp_s: float = 1.0
    face_lock_s: float = 0.6         # the face-priority gain ramps in over this time once a face is found
    focus_events: int = 1
    focus_sigma: float = 1.8         # px at 1080p
    focus_len_s: float = 0.6
    # dof (cinematic)
    dof: bool = False
    dof_radius_frac: float = 0.012   # disc radius as a fraction of width (f/2.8 look)
    dof_feather: float = 14.0        # px at 1080p
    dof_hair_bite: float = 6.0       # px the matte bites into the hair side (the tell-tale error)
    dof_boil: float = 1.5            # px of per-frame matte wobble
    dof_bokeh_boost: float = 2.0     # highlight boost before the disc blur
    # lens
    ca: float = 0.0007               # relative radial scale difference R vs B
    vignette: float = 0.15           # 0..0.6, corner darkening
    flare_bloom: float = 0.30
    flare_ghost: float = 0.18
    flare_threshold: float = 0.92
    flare_smudge: float = 0.25       # lens-smudge veiling glow: very wide, streaked, from a lower threshold
    flare_smudge_radius: float = 0.14  # fraction of width
    flare_smudge_threshold: float = 0.72
    flare_smudge_streak: float = 0.05  # streak length as a fraction of width (0 = round glow)
    # cadence / encode (NOT scaled by strength)
    fps: str = "30"                  # keep | 24 | 30 | 60
    fps_mode: str = "mci"            # mci | blend | dup
    codec: str = "hevc"              # hevc | h264
    bitrate_mbps: float = 0.0        # 0 = from the table
    crf: float = 0.0                 # > 0 = CRF instead of bitrate
    out: str = "1080p"               # 1080p | 4k | native
    reframe: str = "16:9"            # 16:9 | 9:16 | 4:3 | none
    reframe_x: float = 0.5           # horizontal anchor of the crop (0 left .. 1 right)
    reframe_y: float = 0.5

    def scaled(self, s: float) -> "Params":
        p = Params(**asdict(self))
        for k in ["shadow_lift", "highlight_knee", "ltm", "face_priority", "contrast", "wb_warm", "skin_warm",
                  "green_sat", "blue_sat", "vibrance", "split_cool_shadows", "shadow_desat", "chroma_blur", "bilateral",
                  "noise_luma", "noise_chroma", "sharpen_amount", "shake_drift", "shake_tremor", "shake_roll_deg",
                  "shake_zoom", "jello", "rs_readout", "exposure_ev", "ae_step", "tnr", "highlight_desat", "focus_sigma", "ca", "vignette", "flare_bloom",
                  "flare_ghost", "flare_smudge", "dof_hair_bite", "dof_boil"]:
            setattr(p, k, getattr(self, k) * s)
        p.dof_radius_frac = self.dof_radius_frac * (0.4 + 0.6 * s)
        p.focus_events = int(round(self.focus_events * s)) if s < 0.5 else self.focus_events
        return p


PRESETS = {
    "daylight": dict(shadow_lift=0.16, highlight_knee=0.30, ltm=0.18, face_priority=0.5, wb_warm=0.4,
                     skin_warm=0.4, green_sat=0.06, blue_sat=0.04, vibrance=0.04, chroma_blur=1.2, bilateral=0.0, tnr=0.15, highlight_desat=0.6,
                     iso="low", ae_step=0.15, sharpen_amount=0.9, sharpen_radius=1.1, focus_events=0, exposure_ev=0.10,
                     vignette=0.12, flare_bloom=0.25, flare_ghost=0.12, flare_threshold=0.93, flare_smudge=0.18, ca=0.0006,
                     fps="30"),
    "indoor": dict(shadow_lift=0.22, highlight_knee=0.35, ltm=0.22, face_priority=0.7, wb_warm=0.4, skin_warm=0.4,
                   green_sat=0.03, blue_sat=0.0, vibrance=0.0, chroma_blur=2.0, bilateral=0.35, tnr=0.3, highlight_desat=0.5, iso="medium",
                   sharpen_amount=1.1, sharpen_radius=1.2, focus_events=1, exposure_ev=0.15, vignette=0.18,
                   flare_bloom=0.35, flare_ghost=0.18, flare_threshold=0.90, flare_smudge=0.28, ca=0.0008, fps="30"),
    "night": dict(shadow_lift=0.30, highlight_knee=0.45, ltm=0.28, face_priority=0.8, wb_warm=0.35, skin_warm=0.4,
                  green_sat=0.0, blue_sat=0.0, vibrance=0.0, split_cool_shadows=0.1, shadow_desat=0.4, chroma_blur=3.0,
                  bilateral=0.6, tnr=0.5, highlight_desat=0.4, iso="high", rs_readout=0.3, sharpen_amount=1.3, sharpen_radius=1.3, shake_drift=3.0,
                  shake_tremor=0.6, focus_events=2, exposure_ev=0.20, vignette=0.22, flare_bloom=0.5,
                  flare_ghost=0.25, flare_threshold=0.85, flare_smudge=0.4, ca=0.0010, fps="30"),
    "cinematic-mode": dict(shadow_lift=0.20, highlight_knee=0.40, ltm=0.18, face_priority=0.7, wb_warm=0.45,
                           skin_warm=0.4, green_sat=0.03, blue_sat=0.03, vibrance=0.0, chroma_blur=2.0,
                           bilateral=0.3, tnr=0.3, highlight_desat=0.5, iso="medium", sharpen_amount=0.9, sharpen_radius=1.2, shake_drift=2.0,
                           shake_tremor=0.3, shake_roll_deg=0.06, focus_events=1, exposure_ev=0.12, dof=True,
                           vignette=0.20, flare_bloom=0.35, flare_ghost=0.15, flare_threshold=0.90, flare_smudge=0.28, ca=0.0008,
                           fps="24"),
}
ISO = {  # luma sigma, chroma sigma (8-bit levels at 1080p), correlation px
    "low": (1.6, 1.0, 0.5),
    "medium": (3.0, 2.0, 0.7),
    "high": (5.0, 3.5, 1.1),
}
# Mbit/s by (codec, height, fps): Apple Settings "MB per minute" figures (High Efficiency = HEVC; Most Compatible =
# H.264) as quoted in Apple's published specs, rounded up a little because Dolby Vision files measure above them.
BITRATE = {
    ("hevc", 1080, 24): 10, ("hevc", 1080, 30): 10, ("hevc", 1080, 60): 14,
    ("hevc", 2160, 24): 20, ("hevc", 2160, 30): 25, ("hevc", 2160, 60): 55,
    ("h264", 1080, 24): 17, ("h264", 1080, 30): 17, ("h264", 1080, 60): 26,
    ("h264", 2160, 24): 40, ("h264", 2160, 30): 45, ("h264", 2160, 60): 90,
}


# --------------------------------------------------------------------------------------------- helpers
def big_blur(img: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur with a large sigma via a pyramid (fast)."""
    if sigma < 0.3:
        return img
    f = int(max(1, sigma // 4))
    if f > 1:
        h, w = img.shape[:2]
        small = cv2.resize(img, (max(2, w // f), max(2, h // f)), interpolation=cv2.INTER_AREA)
        small = cv2.GaussianBlur(small, (0, 0), sigma / f)
        return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
    return cv2.GaussianBlur(img, (0, 0), sigma)


def luma(img: np.ndarray) -> np.ndarray:
    return img[..., 0] * 0.2126 + img[..., 1] * 0.7152 + img[..., 2] * 0.0722


def smooth_noise(n: int, rng: np.random.Generator, hz: float, fps: float) -> np.ndarray:
    """Zero-mean unit-RMS random signal with most of its energy below `hz`."""
    x = rng.standard_normal(n + 200)
    sigma = max(1.0, fps / (2 * math.pi * hz))
    k = cv2.getGaussianKernel(int(sigma * 6) | 1, sigma).ravel()
    y = np.convolve(x, k, mode="same")[100:100 + n]
    y -= y.mean()
    return y / (y.std() + 1e-9)


def disc_kernel(r: int) -> np.ndarray:
    r = max(1, int(r))
    y, x = np.mgrid[-r:r + 1, -r:r + 1]
    k = ((x * x + y * y) <= r * r).astype(np.float32)
    return k / k.sum()


# --------------------------------------------------------------------------------------------- face finder
class FaceFinder:
    def __init__(self):
        self.lm = None
        self.last = None  # (oval Nx2 normalised, box)
        try:
            import mediapipe as mp  # noqa
            from mediapipe.tasks import python as mpp
            from mediapipe.tasks.python import vision
            self._mp = mp
            opts = vision.FaceLandmarkerOptions(base_options=mpp.BaseOptions(model_asset_path=MEDIAPIPE_FACE),
                                                running_mode=vision.RunningMode.IMAGE, num_faces=1)
            self.lm = vision.FaceLandmarker.create_from_options(opts)
        except Exception as e:  # pragma: no cover
            print(f"[phone_look] mediapipe face landmarker unavailable ({e}); face steps use the frame centre")

    def find(self, rgb_u8: np.ndarray):
        """Returns (oval points normalised 0..1 (36x2), (x0,y0,x1,y1) normalised) or the last known / None."""
        if self.lm is None:
            return self.last
        h, w = rgb_u8.shape[:2]
        s = 640 / w
        small = cv2.resize(rgb_u8, (640, int(h * s)), interpolation=cv2.INTER_AREA)
        res = self.lm.detect(self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=np.ascontiguousarray(small)))
        if res.face_landmarks:
            pts = res.face_landmarks[0]
            oval = np.array([[pts[i].x, pts[i].y] for i in FACE_OVAL], np.float32)
            allp = np.array([[p.x, p.y] for p in pts], np.float32)
            box = (float(allp[:, 0].min()), float(allp[:, 1].min()), float(allp[:, 0].max()), float(allp[:, 1].max()))
            self.last = (oval, box)
        return self.last


# --------------------------------------------------------------------------------------------- the chain
class PhoneLook:
    def __init__(self, p: Params, W: int, H: int, fps: float, nframes: int, enabled: dict, seed: int):
        self.p, self.W, self.H, self.fps, self.N = p, W, H, fps, nframes
        self.on = enabled
        self.rng = np.random.default_rng(seed)
        self.k = W / 1920.0 if W >= H else H / 1920.0   # pixel scale vs 1080p
        self.faces = FaceFinder() if (enabled.get("dof") or enabled.get("tone")) else None
        self.prev_noise = None
        self.prev_nr = None
        self.prev_small = None
        self.pan_v = (0.0, 0.0)
        self.timings = {s: 0.0 for s in STEPS}
        self.smudge_angle = float(self.rng.uniform(-35, 35))  # the streak direction of the smudge, per clip
        self._build_tracks()
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        self.xx, self.yy = xx, yy
        cx, cy = (W - 1) / 2, (H - 1) / 2
        r = np.sqrt(((xx - cx) / cx) ** 2 + ((yy - cy) / cy) ** 2) / math.sqrt(2)
        self.rnorm = np.clip(r, 0, 1)

    # tracks over time ---------------------------------------------------------------------------
    def _build_tracks(self):
        p, N, fps, rng, k = self.p, self.N, self.fps, self.rng, self.k
        t = np.arange(N) / fps
        drift = np.zeros((N, 2), np.float32)
        for ax in range(2):
            for i, (amp, mul) in enumerate([(1.0, 1.0), (0.5, 1.9), (0.25, 3.1)]):
                f = p.shake_drift_hz * mul * rng.uniform(0.8, 1.25)
                drift[:, ax] += amp * np.sin(2 * math.pi * f * t + rng.uniform(0, 2 * math.pi))
            drift[:, ax] *= p.shake_drift * k / 1.3
        tremor = np.stack([smooth_noise(N, rng, 7.0, fps) - smooth_noise(N, rng, 7.0, fps) * 0.0 for _ in range(2)], 1)
        low = np.stack([np.convolve(np.pad(tremor[:, i], 4, mode="edge"), np.ones(9) / 9, mode="same")[4:-4]
                        for i in range(2)], 1)
        tremor = tremor - low
        tremor *= p.shake_tremor * k / (tremor.std() + 1e-9)
        self.shake_xy = drift + tremor
        if self.W < self.H:
            self.shake_xy *= 1.3  # vertical phone sways more
        self.roll = smooth_noise(N, rng, 0.3, fps) * p.shake_roll_deg
        self.zoom = 1.0 + smooth_noise(N, rng, 0.2, fps) * p.shake_zoom
        # exposure: smooth walk, then quantised to AE steps with a 3-frame ramp
        ev = smooth_noise(N, rng, p.exposure_hz, fps) * p.exposure_ev
        if p.exposure_step > 0:
            ev = np.round(ev / p.exposure_step) * p.exposure_step
            ev = np.convolve(np.pad(ev, 2, mode="edge"), np.ones(3) / 3, mode="same")[2:-2]
        for _ in range(max(0, p.ae_events)):   # a tone re-weight: the target shifts and stays
            t0 = rng.uniform(0.2, 0.7) * N / fps
            sgn = 1.0 if rng.uniform() < 0.5 else -1.0
            x = np.clip((t - t0) / max(0.1, p.ae_ramp_s), 0, 1)
            ev = ev + sgn * p.ae_step * (x * x * (3 - 2 * x))
        self.ev = ev.astype(np.float32)
        self.first_face = None
        # focus hunts
        self.focus = np.zeros(N, np.float32)
        L = max(3, int(p.focus_len_s * fps))
        for _ in range(max(0, p.focus_events)):
            s0 = int(rng.integers(int(0.1 * N), max(int(0.1 * N) + 1, N - L - 1)))
            prof = np.sin(np.linspace(0, math.pi, L)) ** 1.5
            self.focus[s0:s0 + L] = np.maximum(self.focus[s0:s0 + L], prof[:N - s0])
        self.focus *= p.focus_sigma * k
        self.dof_boil = np.stack([smooth_noise(N, rng, 3.0, fps), smooth_noise(N, rng, 3.0, fps)], 1) * p.dof_boil * k

    # steps ----------------------------------------------------------------------------------------
    def step_shake(self, img: np.ndarray, i: int) -> np.ndarray:
        """Shake and jello in one remap. img is the pre-zoomed frame (W*(1+m), H*(1+m)); output W x H."""
        p, W, H = self.p, self.W, self.H
        sh, sw = img.shape[:2]
        dx, dy = (self.shake_xy[i] if self.on.get("shake") else (0.0, 0.0))
        roll = math.radians(self.roll[i]) if self.on.get("shake") else 0.0
        zoom = self.zoom[i] if self.on.get("shake") else 1.0
        cosr, sinr = math.cos(roll) / zoom, math.sin(roll) / zoom
        cx, cy = (W - 1) / 2, (H - 1) / 2
        scx, scy = (sw - 1) / 2, (sh - 1) / 2
        x = self.xx - cx
        y = self.yy - cy
        if self.on.get("jello") and i > 0 and (p.jello > 0 or p.rs_readout > 0):
            vx, vy = self.shake_xy[i] - self.shake_xy[i - 1]
            px, py = self.pan_v  # the plate's own camera / subject motion, px per frame at output scale
            rowfrac = (self.yy / (H - 1) - 0.5)
            x = x + (vx * p.jello + px * p.rs_readout) * rowfrac
            y = y + (vy * p.jello + py * p.rs_readout) * rowfrac
        mapx = (cosr * x - sinr * y + scx + dx).astype(np.float32)
        mapy = (sinr * x + cosr * y + scy + dy).astype(np.float32)
        return cv2.remap(img, mapx, mapy, cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT)

    def step_exposure(self, img, i):
        g = 2.0 ** (self.ev[i] * 0.9)
        return img * g

    def step_focus(self, img, i):
        s = float(self.focus[i])
        if s < 0.25:
            return img
        return cv2.GaussianBlur(img, (0, 0), s)

    def step_dof(self, img, i, face):
        p, W, H, k = self.p, self.W, self.H, self.k
        if face is None:
            cx, cy, fw = 0.5, 0.45, 0.25
            ang = np.linspace(0, 2 * math.pi, 36, endpoint=False)
            oval = np.stack([cx + 0.5 * fw * np.cos(ang), cy + 0.7 * fw * np.sin(ang)], 1).astype(np.float32)
            box = (cx - fw / 2, cy - fw * 0.7, cx + fw / 2, cy + fw * 0.7)
        else:
            oval, box = face
        pts = oval * np.array([W, H], np.float32)
        fw = (box[2] - box[0]) * W
        bx, by = self.dof_boil[i]
        # subject matte: face oval grown a little, plus a torso trapezoid below the chin
        mask = np.zeros((H, W), np.float32)
        c = pts.mean(0)
        grown = c + (pts - c) * 1.10 + np.array([bx, by], np.float32)
        # the hair bite: shrink the top half of the oval (the matte misses the hair line, like a phone)
        top = grown[:, 1] < c[1]
        grown[top, 1] += p.dof_hair_bite * k
        cv2.fillPoly(mask, [grown.astype(np.int32)], 1.0)
        chin_y = pts[:, 1].max()
        neck_w = fw * 0.45
        torso = np.array([[c[0] - neck_w, chin_y - fw * 0.05], [c[0] + neck_w, chin_y - fw * 0.05],
                          [c[0] + fw * 1.6 + bx, min(H, chin_y + fw * 1.2)], [c[0] + fw * 1.9, H],
                          [c[0] - fw * 1.9, H], [c[0] - fw * 1.6 + bx, min(H, chin_y + fw * 1.2)]], np.float32)
        cv2.fillPoly(mask, [torso.astype(np.int32)], 1.0)
        mask = cv2.GaussianBlur(mask, (0, 0), p.dof_feather * k)
        # depth proxy outside the subject: farther towards the top of frame
        far = np.clip(1.0 - mask, 0, 1) * (0.7 + 0.3 * (1 - self.yy / H))
        # bokeh at half resolution with highlight boost (bokeh balls)
        r = max(2, int(p.dof_radius_frac * W * 0.5))
        small = cv2.resize(img, (W // 2, H // 2), interpolation=cv2.INTER_AREA)
        Y = luma(small)
        boost = 1.0 + p.dof_bokeh_boost * np.clip((Y - 0.75) / 0.25, 0, 1)[..., None]
        bl = cv2.filter2D(small * boost, -1, disc_kernel(r), borderType=cv2.BORDER_REFLECT)
        norm = cv2.filter2D(boost, -1, disc_kernel(r), borderType=cv2.BORDER_REFLECT)
        bl = bl / np.maximum(norm, 1e-4)[..., None]
        bl = cv2.resize(bl, (W, H), interpolation=cv2.INTER_LINEAR)
        a = far[..., None]
        return img * (1 - a) + bl * a

    def step_ca(self, img, i):
        ca, W, H = self.p.ca, self.W, self.H
        if ca <= 0:
            return img
        out = img.copy()
        cx, cy = (W - 1) / 2, (H - 1) / 2
        for ch, s in ((0, 1 + ca), (2, 1 - ca)):
            M = np.array([[s, 0, cx * (1 - s)], [0, s, cy * (1 - s)]], np.float32)
            out[..., ch] = cv2.warpAffine(img[..., ch], M, (W, H), flags=cv2.INTER_LINEAR,
                                          borderMode=cv2.BORDER_REFLECT)
        return out

    def step_vignette(self, img, i):
        v = self.p.vignette
        if v <= 0:
            return img
        if not hasattr(self, "_vig"):
            self._vig = (1.0 - v * self.rnorm ** 2.2)[..., None].astype(np.float32)
        return img * self._vig

    def step_flare(self, img, i):
        p, W = self.p, self.W
        Y = luma(img)
        out = img
        if p.flare_smudge > 0:
            # a smudged front element: everything bright glows wide, with a streak along one fixed direction
            lo = np.clip((Y - p.flare_smudge_threshold) / max(1e-3, 1 - p.flare_smudge_threshold), 0, 1) ** 1.5
            if lo.max() > 0:
                f = 8
                small = cv2.resize(img * lo[..., None], (max(2, W // f), max(2, self.H // f)),
                                   interpolation=cv2.INTER_AREA)
                glow = cv2.GaussianBlur(small, (0, 0), p.flare_smudge_radius * W / f)
                if p.flare_smudge_streak > 0:
                    L = max(3, int(p.flare_smudge_streak * W / f) | 1)
                    k = np.zeros((L, L), np.float32)
                    cv2.line(k, (0, L // 2), (L - 1, L // 2), 1.0, 1)
                    M = cv2.getRotationMatrix2D((L / 2 - 0.5, L / 2 - 0.5), self.smudge_angle, 1.0)
                    k = cv2.warpAffine(k, M, (L, L))
                    k /= max(k.sum(), 1e-6)
                    streak = cv2.filter2D(cv2.GaussianBlur(small, (0, 0), 1.5), -1, k, borderType=cv2.BORDER_REFLECT)
                    glow = glow * 0.65 + streak * 0.35
                glow = cv2.resize(glow, (W, self.H), interpolation=cv2.INTER_LINEAR)
                out = out + glow * p.flare_smudge * np.array([1.0, 0.92, 0.82], np.float32)
        hi = np.clip((Y - p.flare_threshold) / max(1e-3, 1 - p.flare_threshold), 0, 1)
        if hi.max() <= 0:
            return out
        src = img * hi[..., None]
        if p.flare_bloom > 0:
            bloom = big_blur(src, 0.012 * W) * 0.6 + big_blur(src, 0.05 * W) * 0.4
            out = out + bloom * p.flare_bloom * np.array([1.0, 0.95, 0.9], np.float32)
        if p.flare_ghost > 0:
            # only compact sources ghost (lamps, the sun), not a bright sky seen through railings: close the
            # highlight mask so sky patches merge, then keep components smaller than 0.4 % of the frame
            m = (hi > 0.2).astype(np.uint8)
            ksz = int(0.03 * W) | 1
            k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksz, ksz))
            closed = cv2.morphologyEx(m, cv2.MORPH_CLOSE, k)
            n, labels, st, _ = cv2.connectedComponentsWithStats(closed, connectivity=8)
            keep = np.zeros(n, bool)
            keep[1:] = st[1:, cv2.CC_STAT_AREA] < 0.004 * W * self.H
            compact = hi * (keep[labels] & (m > 0))
            if compact.max() > 0.05:
                ghost = cv2.flip(img * compact[..., None], -1)  # point-mirrored through the frame centre
                ghost = cv2.GaussianBlur(ghost, (0, 0), 2.0 * self.k)
                out = out + ghost * p.flare_ghost * np.array([0.45, 1.0, 0.55], np.float32)
        return out

    def _tone_lut(self):
        p = self.p
        x = np.linspace(0, 1, 1024, dtype=np.float32)
        y = x + p.shadow_lift * (np.sqrt(x) - x) * (1 - x) ** 2 * 1.6           # toe lift
        y = y - p.highlight_knee * np.clip(y - 0.6, 0, 1) ** 2 * 0.9            # shoulder
        y = y + p.contrast * np.sin(2 * math.pi * (y - 0.5)) * 0.5              # mild S
        return np.clip(y, 0, 1)

    def step_tone(self, img, i, face):
        p = self.p
        if not hasattr(self, "_lut"):
            self._lut = self._tone_lut()
        # face-priority exposure
        if p.face_priority > 0 and face is not None:
            if self.first_face is None:
                self.first_face = i
            lock = float(np.clip((i - self.first_face + 1) / max(1.0, p.face_lock_s * self.fps), 0, 1))
            _, box = face
            x0, y0, x1, y1 = (int(box[0] * self.W), int(box[1] * self.H), int(box[2] * self.W), int(box[3] * self.H))
            crop = img[max(0, y0):max(1, y1), max(0, x0):max(1, x1)]
            if crop.size:
                fl = float(np.mean(luma(crop)))
                gain = (p.face_target / max(0.05, fl)) ** p.face_priority
                gain = float(np.clip(gain, 0.88, 1.20))
                img = img * (1.0 + lock * 0.5 * (gain - 1.0))  # half way only, ramping in as the AE finds the face
        # local tone mapping: compress the base layer towards mid grey
        if p.ltm > 0:
            Y = np.clip(luma(img), 1e-4, None)
            base = big_blur(Y, p.ltm_sigma_frac * self.W)
            base_c = 0.45 + (base - 0.45) * (1 - p.ltm)
            ratio = np.clip((base_c + (Y - base)) / Y, 0.5, 2.0)
            img = img * ratio[..., None]
        # apply the curve on luma and scale RGB by the ratio (keeps saturation); a per-channel part (tone_rgb_mix)
        # gives the slight colour shift of a real per-channel ISP curve without pumping saturation
        Y = np.clip(luma(img), 0, 1)
        y2 = self._lut[np.clip(Y * 1023, 0, 1023).astype(np.int32)]
        ratio = np.clip(y2 / np.maximum(Y, 1e-3), 0, 4)[..., None]
        out_l = np.clip(img * ratio, 0, 1)
        out_c = self._lut[np.clip(img * 1023, 0, 1023).astype(np.int32)]
        # shadows: per-channel (an additive lift washes the colour out like a real black-level lift + NR);
        # mids and highlights: luma ratio with only tone_rgb_mix per channel (no saturation pumping)
        w = np.clip(1.0 - Y / 0.35, 0, 1)[..., None] * (1 - p.tone_rgb_mix) + p.tone_rgb_mix
        return out_l * (1 - w) + out_c * w

    def step_color(self, img, i):
        p = self.p
        out = img * np.array([1 + 0.045 * p.wb_warm, 1 + 0.005 * p.wb_warm, 1 - 0.035 * p.wb_warm], np.float32)
        hsv = cv2.cvtColor(np.clip(out, 0, 1), cv2.COLOR_RGB2HSV)  # H 0..360, S 0..1, V 0..1
        h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
        skin = np.exp(-((h - 22) / 14) ** 2) * np.clip(s * 4, 0, 1)
        green = np.exp(-((h - 110) / 35) ** 2)
        blue = np.exp(-((h - 215) / 30) ** 2)
        h = h + skin * 3.0 * p.skin_warm
        s = s * (1 + 0.10 * p.skin_warm * skin + p.green_sat * green + p.blue_sat * blue)
        s = s + p.vibrance * (1 - s) * s * 1.2
        s = s * p.saturation
        s = s * (1 - p.shadow_desat * np.clip(1 - v / 0.4, 0, 1) * 0.8)
        s = s * (1 - p.highlight_desat * np.clip((v - 0.70) / 0.30, 0, 1) ** 1.5)
        hsv = np.stack([np.mod(h, 360), np.clip(s, 0, 1), v], -1)
        out = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
        if p.split_cool_shadows > 0:
            Y = luma(out)
            w = np.clip(1 - Y / 0.35, 0, 1)[..., None] * p.split_cool_shadows * 0.08
            out = out * (1 - w) + (out + np.array([-0.5, -0.1, 1.0], np.float32) * 0.1) * w
        return out

    def step_nr(self, img, i):
        p, k = self.p, self.k
        out = img
        if p.bilateral > 0:
            d = int(5 + 4 * k)
            out = cv2.bilateralFilter(np.ascontiguousarray(out, np.float32), d, 0.035 * p.bilateral + 0.01,
                                      3.0 * k)
        if p.chroma_blur > 0:
            ycc = cv2.cvtColor(np.clip(out, 0, 1), cv2.COLOR_RGB2YCrCb)
            sig = p.chroma_blur * k
            ycc[..., 1] = cv2.GaussianBlur(ycc[..., 1], (0, 0), sig)
            ycc[..., 2] = cv2.GaussianBlur(ycc[..., 2], (0, 0), sig)
            out = cv2.cvtColor(ycc, cv2.COLOR_YCrCb2RGB)
        if p.tnr > 0:
            # motion-adaptive temporal filter: still pixels blend with the last frame (the noise swims slowly),
            # moving edges blend less and leave the faint trails of a phone's temporal NR
            if self.prev_nr is not None and self.prev_nr.shape == out.shape:
                d = np.abs(luma(out) - luma(self.prev_nr))
                d = cv2.GaussianBlur(d, (0, 0), 2.0 * k)
                still = np.clip(1.0 - d / max(1e-3, p.tnr_threshold), 0, 1)[..., None]
                w = p.tnr * (0.25 + 0.75 * still)       # moving: 25 % of the blend stays -> trails
                out = out * (1 - w) + self.prev_nr * w
            self.prev_nr = out
        return out

    def step_noise(self, img, i):
        p, H, W, k = self.p, self.H, self.W, self.k
        if p.noise_luma <= 0 and p.noise_chroma <= 0:
            return img
        Y = luma(img)
        w = (1 - p.noise_shadow_bias * np.sqrt(np.clip(Y, 0, 1)))[..., None]
        nl = self.rng.standard_normal((H, W, 1), dtype=np.float32)
        cs = p.noise_corr * k
        if cs > 0.3:
            nl = cv2.GaussianBlur(nl, (0, 0), cs)[..., None]
            nl /= (nl.std() + 1e-9)
        nc = cv2.resize(self.rng.standard_normal((H // 4, W // 4, 2), dtype=np.float32), (W, H),
                        interpolation=cv2.INTER_LINEAR)
        nc = cv2.GaussianBlur(nc, (0, 0), 1.5 * k)
        nc /= (nc.std() + 1e-9)
        field = np.concatenate([nl * (p.noise_luma / 255), nc * (p.noise_chroma / 255)], -1)
        if p.noise_temporal > 0 and self.prev_noise is not None:
            field = p.noise_temporal * self.prev_noise + (1 - p.noise_temporal) * field
        self.prev_noise = field
        ycc = cv2.cvtColor(np.clip(img, 0, 1), cv2.COLOR_RGB2YCrCb)
        ycc = ycc + field * w
        return cv2.cvtColor(ycc, cv2.COLOR_YCrCb2RGB)

    def step_sharpen(self, img, i):
        p, k = self.p, self.k
        if p.sharpen_amount <= 0:
            return img
        bl = cv2.GaussianBlur(img, (0, 0), p.sharpen_radius * k)
        m = img - bl
        if p.sharpen_threshold > 0:
            gate = np.clip(np.abs(luma(m)) / p.sharpen_threshold, 0, 1)[..., None]
            m = m * (0.35 + 0.65 * gate)
        return img + p.sharpen_amount * m

    # one frame ---------------------------------------------------------------------------------------
    def process(self, pre: np.ndarray, i: int) -> np.ndarray:
        """pre: float32 RGB frame already cropped and scaled to (H*(1+m), W*(1+m)) (or W x H when no shake)."""
        T = self.timings
        t0 = time.perf_counter()
        if self.on.get("jello") and self.p.rs_readout > 0:
            # global motion of the plate between this frame and the last (phase correlation at 1/8 scale)
            small = cv2.resize(luma(pre), (pre.shape[1] // 8, pre.shape[0] // 8), interpolation=cv2.INTER_AREA)
            if self.prev_small is not None and self.prev_small.shape == small.shape:
                (dx, dy), resp = cv2.phaseCorrelate(self.prev_small, small)
                v = (-dx * 8.0, -dy * 8.0) if resp > 0.05 else (0.0, 0.0)
                self.pan_v = (0.5 * self.pan_v[0] + 0.5 * v[0], 0.5 * self.pan_v[1] + 0.5 * v[1])
            self.prev_small = small
        if self.on.get("shake") or self.on.get("jello"):
            img = self.step_shake(pre, i)
        else:
            img = pre if pre.shape[0] == self.H else cv2.resize(pre, (self.W, self.H), interpolation=cv2.INTER_AREA)
        T["shake"] += time.perf_counter() - t0
        face = None
        if self.faces is not None and (self.on.get("dof") or (self.on.get("tone") and self.p.face_priority > 0)):
            face = self.faces.find(np.clip(img * 255, 0, 255).astype(np.uint8))
        for name in ["exposure", "focus", "dof", "ca", "vignette", "flare", "tone", "color", "nr", "noise",
                     "sharpen"]:
            if not self.on.get(name):
                continue
            t0 = time.perf_counter()
            fn = getattr(self, "step_" + name)
            img = fn(img, i, face) if name in ("dof", "tone") else fn(img, i)
            T[name] += time.perf_counter() - t0
        return np.clip(img, 0, 1)


# --------------------------------------------------------------------------------------------- geometry
def output_size(src_w: int, src_h: int, reframe: str, out: str):
    """Returns (crop_w, crop_h, out_w, out_h) in source pixels / output pixels."""
    ar = {"16:9": 16 / 9, "9:16": 9 / 16, "4:3": 4 / 3, "none": src_w / src_h}[reframe]
    if src_w / src_h > ar:
        ch, cw = src_h, int(round(src_h * ar))
    else:
        cw, ch = src_w, int(round(src_w / ar))
    cw -= cw % 2
    ch -= ch % 2
    if out == "native":
        ow, oh = cw, ch
    else:
        long_side = 1920 if out == "1080p" else 3840
        if reframe == "9:16":
            oh, ow = long_side, int(round(long_side * 9 / 16))
        elif reframe == "4:3":
            ow, oh = (1440, 1080) if out == "1080p" else (2880, 2160)
        elif reframe == "16:9":
            ow, oh = (1920, 1080) if out == "1080p" else (3840, 2160)
        else:
            if cw >= ch:
                ow, oh = long_side, int(round(long_side * ch / cw))
            else:
                oh, ow = long_side, int(round(long_side * cw / ch))
    ow -= ow % 2
    oh -= oh % 2
    return cw, ch, ow, oh


def prepare_frame(rgb_u8: np.ndarray, crop_w: int, crop_h: int, out_w: int, out_h: int, margin: float,
                  ax: float = 0.5, ay: float = 0.5) -> np.ndarray:
    """Crop (anchored at ax, ay) and scale to the pre-zoomed working size. float32 0..1."""
    H, W = rgb_u8.shape[:2]
    x0 = int(round((W - crop_w) * ax))
    y0 = int(round((H - crop_h) * ay))
    crop = rgb_u8[y0:y0 + crop_h, x0:x0 + crop_w]
    tw, th = int(round(out_w * (1 + margin))), int(round(out_h * (1 + margin)))
    interp = cv2.INTER_AREA if tw < crop_w else cv2.INTER_LANCZOS4
    img = cv2.resize(crop, (tw, th), interpolation=interp)
    return img.astype(np.float32) / 255.0


# --------------------------------------------------------------------------------------------- encode
def encoder_args(p: Params, out_w: int, out_h: int, out_fps: int, in_fps: float, ffmpeg_filters: list[str]):
    height = 2160 if max(out_w, out_h) >= 3000 else 1080
    br = p.bitrate_mbps or BITRATE.get((p.codec, height, out_fps), BITRATE[(p.codec, height, 30)])
    gop = out_fps
    if p.codec == "hevc":
        args = ["-c:v", "libx265", "-preset", "medium", "-tag:v", "hvc1",
                "-x265-params", f"keyint={gop}:min-keyint={gop}:bframes=2:ref=2:rc-lookahead=12:aq-mode=1:"
                                f"no-sao=1:log-level=error"]
    else:
        args = ["-c:v", "libx264", "-preset", "medium", "-profile:v", "high", "-g", str(gop),
                "-keyint_min", str(gop), "-bf", "2", "-refs", "2"]
    if p.crf > 0:
        args += ["-crf", str(p.crf)]
    else:
        args += ["-b:v", f"{br}M", "-maxrate", f"{br * 1.4:.1f}M", "-bufsize", f"{br * 2:.1f}M"]
    args += ["-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
             "-color_range", "tv", "-movflags", "+faststart"]
    return args, br


def unique_path(path: str) -> str:
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{stem}_v{n}{ext}"):
        n += 1
    return f"{stem}_v{n}{ext}"


# --------------------------------------------------------------------------------------------- main
def build_params(args) -> tuple[Params, dict]:
    p = Params()
    for k, v in PRESETS[args.preset].items():
        setattr(p, k, v)
    for k in ["fps", "fps_mode", "codec", "out", "reframe", "iso"]:
        v = getattr(args, k)
        if v is not None:
            setattr(p, k, v)
    if args.bitrate:
        p.bitrate_mbps = args.bitrate
    if args.crf:
        p.crf = args.crf
    if args.sat:
        p.saturation = args.sat
    p.reframe_x, p.reframe_y = args.reframe_x, args.reframe_y
    if p.iso in ISO:
        p.noise_luma, p.noise_chroma, p.noise_corr = ISO[p.iso]
    for kv in args.set or []:
        k, v = kv.split("=", 1)
        if not hasattr(p, k):
            sys.exit(f"unknown parameter {k}")
        cur = getattr(p, k)
        setattr(p, k, type(cur)(v) if not isinstance(cur, bool) else v.lower() in ("1", "true", "yes"))
    enabled = {s: True for s in STEPS}
    enabled["dof"] = p.dof
    if args.only:
        only = set(args.only.split(","))
        bad = only - set(STEPS)
        if bad:
            sys.exit(f"unknown steps in --only: {sorted(bad)}")
        enabled = {s: (s in only) for s in STEPS}
    for s in STEPS:
        if getattr(args, "no_" + s):
            enabled[s] = False
    return p.scaled(args.strength), enabled


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input")
    ap.add_argument("--preset", default="daylight", choices=sorted(PRESETS))
    ap.add_argument("--strength", type=float, default=1.0)
    ap.add_argument("--reframe", choices=["16:9", "9:16", "4:3", "none"])
    ap.add_argument("--reframe-x", type=float, default=0.5, help="crop anchor 0..1 (9:16 / 4:3)")
    ap.add_argument("--reframe-y", type=float, default=0.5)
    ap.add_argument("--out", choices=["1080p", "4k", "native"])
    ap.add_argument("--fps", choices=["keep", "24", "30", "60"])
    ap.add_argument("--fps-mode", choices=["mci", "blend", "dup"])
    ap.add_argument("--iso", choices=["low", "medium", "high"])
    ap.add_argument("--codec", choices=["hevc", "h264"])
    ap.add_argument("--bitrate", type=float, help="Mbit/s (default from the preset table)")
    ap.add_argument("--crf", type=float, help="use CRF instead of a bitrate")
    ap.add_argument("--sat", type=float, help="global saturation multiplier (default 1.0; 0.9 = a little flatter)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--frames", type=int, default=0, help="process only the first N frames (tests)")
    ap.add_argument("--out-dir", help="write here instead of next to the input")
    ap.add_argument("--suffix", help="override the output suffix (default _phone_<preset>[_s<strength>])")
    ap.add_argument("--only", help="comma list of steps to run (reframe + encode always run)")
    for s in STEPS:
        ap.add_argument(f"--no-{s}", action="store_true")
    ap.add_argument("--set", action="append", metavar="key=value", help="override any Params field")
    ap.add_argument("--dump-params", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    import av  # PyAV ships with the embedded Python
    p, enabled = build_params(args)
    if args.dump_params:
        print(json.dumps({"params": asdict(p), "enabled": enabled}, indent=2))
        return 0

    src = os.path.abspath(args.input)
    cont = av.open(src)
    vs = cont.streams.video[0]
    vs.thread_type = "AUTO"
    sw, sh = vs.width, vs.height
    in_fps = float(vs.average_rate) if vs.average_rate else 24.0
    nframes = vs.frames or int((vs.duration or 0) * vs.time_base * in_fps) or 0
    if args.frames:
        nframes = min(nframes, args.frames) if nframes else args.frames
    cw, ch, ow, oh = output_size(sw, sh, p.reframe, p.out)
    margin = p.shake_margin if (enabled["shake"] or enabled["jello"]) else 0.0
    out_fps = int(round(in_fps)) if p.fps == "keep" else int(p.fps)

    stem = os.path.splitext(os.path.basename(src))[0]
    suffix = args.suffix or (f"_phone_{args.preset}" + (f"_s{args.strength:g}" if args.strength != 1.0 else ""))
    out_dir = args.out_dir or os.path.dirname(src)
    os.makedirs(out_dir, exist_ok=True)
    out_path = unique_path(os.path.join(out_dir, f"{stem}{suffix}.mp4"))

    ffmpeg = find_ffmpeg()
    filters = []
    if out_fps != int(round(in_fps)):
        if p.fps_mode == "mci":
            filters.append(f"minterpolate=fps={out_fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1")
        elif p.fps_mode == "blend":
            filters.append(f"framerate=fps={out_fps}")
        else:
            filters.append(f"fps={out_fps}")
    filters.append("format=yuv420p")
    enc, br = encoder_args(p, ow, oh, out_fps, in_fps, filters)
    comment = (f"phone_look.py preset={args.preset} strength={args.strength:g} seed={args.seed} "
               f"from={os.path.basename(src)} (synthetic phone look, not camera footage)")
    cmd = [ffmpeg, "-v", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{ow}x{oh}", "-framerate", f"{in_fps:g}", "-i", "pipe:0",
           "-i", src,
           "-map", "0:v:0", "-map", "1:a?", "-vf", ",".join(filters)] + enc + \
          ["-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-shortest", "-metadata", f"comment={comment}", out_path]

    if not args.quiet:
        print(f"[phone_look] {os.path.basename(src)} {sw}x{sh}@{in_fps:g} -> {ow}x{oh}@{out_fps} "
              f"{p.codec} {br} Mbit/s preset={args.preset} strength={args.strength:g} steps="
              f"{[s for s in STEPS if enabled[s]]}")
        print(f"[phone_look] -> {out_path}")

    look = PhoneLook(p, ow, oh, in_fps, max(nframes, 1), enabled, args.seed)
    t_start = time.perf_counter()
    t_prep = t_dec = 0.0
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    n = 0
    try:
        t0 = time.perf_counter()
        for frame in cont.decode(vs):
            rgb = frame.to_ndarray(format="rgb24")
            t_dec += time.perf_counter() - t0
            t0 = time.perf_counter()
            pre = prepare_frame(rgb, cw, ch, ow, oh, margin, p.reframe_x, p.reframe_y)
            t_prep += time.perf_counter() - t0
            out = look.process(pre, n)
            proc.stdin.write((out * 255 + 0.5).astype(np.uint8).tobytes())
            n += 1
            if not args.quiet and n % 24 == 0:
                print(f"  frame {n}/{nframes or '?'}  {time.perf_counter() - t_start:.1f} s", flush=True)
            if args.frames and n >= args.frames:
                break
            t0 = time.perf_counter()
    except BaseException:
        proc.stdin.close()
        proc.wait()
        if os.path.exists(out_path):
            os.remove(out_path)  # our own partial file of this run
        raise
    finally:
        proc.stdin.close()
        t_enc0 = time.perf_counter()
        err = proc.stderr.read().decode("utf-8", "replace")
        rc = proc.wait()
        t_enc_tail = time.perf_counter() - t_enc0
    total = time.perf_counter() - t_start
    if rc != 0 or n == 0:
        print(err)
        if os.path.exists(out_path):
            os.remove(out_path)  # our own partial file of this run
        sys.exit(f"ffmpeg failed ({rc})")
    size = os.path.getsize(out_path)
    dur = n / in_fps
    side = {
        "input": src, "output": out_path, "preset": args.preset, "strength": args.strength, "seed": args.seed,
        "source": {"w": sw, "h": sh, "fps": in_fps, "frames": n},
        "output_size": {"w": ow, "h": oh, "fps": out_fps, "crop_w": cw, "crop_h": ch, "eis_margin": margin},
        "codec": p.codec, "bitrate_target_mbps": br, "bitrate_measured_mbps": round(size * 8 / dur / 1e6, 2),
        "file_bytes": size, "params": asdict(p), "enabled": enabled,
        "timings_s": {"total": round(total, 2), "decode": round(t_dec, 2), "prepare": round(t_prep, 2),
                      "encode_tail": round(t_enc_tail, 2), "per_frame": round(total / max(n, 1), 3),
                      **{k: round(v, 2) for k, v in look.timings.items()}},
        "ffmpeg": " ".join(cmd),
    }
    with open(os.path.splitext(out_path)[0] + ".json", "w", encoding="utf-8") as f:
        json.dump(side, f, indent=2)
    if not args.quiet:
        print(f"[phone_look] done: {n} frames in {total:.1f} s ({total / max(n, 1):.2f} s/frame), "
              f"{size / 1e6:.1f} MB = {side['bitrate_measured_mbps']} Mbit/s")
        if err.strip():
            print(err.strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
