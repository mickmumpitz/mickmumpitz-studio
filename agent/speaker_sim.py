"""Speaker embeddings (microsoft/wavlm-base-plus-sv, on disk) of audio files / the sound of MP4 clips; prints the cosine matrix.
Audio is read with ffmpeg (16 kHz mono). Writes embeddings for reuse into spk_cache.npz (additions: one key per path).
    python -X utf8 -I speaker_sim.py <file> <file> ...        (the first file is the reference column in the CSV mode: --csv out.csv)"""
import os
import shutil
import subprocess
import sys

import numpy as np
import torch
from transformers import AutoFeatureExtractor, WavLMForXVector

FF = os.environ.get("H3R_FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"
MD = os.environ.get("H3R_WAVLM_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "wavlm-base-plus-sv"))   # microsoft/wavlm-base-plus-sv
fe = AutoFeatureExtractor.from_pretrained(MD, local_files_only=True)
model = WavLMForXVector.from_pretrained(MD, local_files_only=True).eval()


def load(p):
    raw = subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-i", p, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def embed(p):
    w = load(p)
    if len(w) < 16000:
        return None
    inp = fe(w, sampling_rate=16000, return_tensors="pt", padding=True)
    with torch.no_grad():
        e = model(**inp).embeddings[0]
    return torch.nn.functional.normalize(e, dim=-1).numpy()


if __name__ == "__main__":
    files = [a for a in sys.argv[1:] if not a.startswith("--")]
    embs = [embed(f) for f in files]
    names = [os.path.basename(f)[:-4] for f in files]
    print("          " + " ".join(f"{n[:10]:>10}" for n in names))
    for i, a in enumerate(embs):
        print(f"{names[i][:10]:>10}" + " ".join("       n/a " if (a is None or b is None) else f"{float(a @ b):10.3f}" for b in embs))
