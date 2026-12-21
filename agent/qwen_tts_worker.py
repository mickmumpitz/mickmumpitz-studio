"""Qwen3-TTS worker for the Mumpitz Studio MCP ("Good enough, use B"). Runs in the voice environment (h3r_voice_env, made
by install_studio.py), loads one model once,
speaks every item of a job file and prints one JSON line per item.
    <python of the voice environment> -X utf8 -I qwen_tts_worker.py <job.json>
job = {"model": "design" | "base", "device": "cuda:0" | "cpu",
       "items": [{"text", "out", "seed", "instruct" (design), "ref_audio" + "ref_text" (base clone), "gen": {sampling overrides}}]}
design = Qwen3-TTS-12Hz-1.7B-VoiceDesign, generate_voice_design (voice from the instruct text);
base   = Qwen3-TTS-12Hz-1.7B-Base, generate_voice_clone (voice from a reference recording + its words).
Device "cuda:0" falls back to CPU float32 by itself when CUDA fails (busy / out of memory); ~20 s per line on the CPU."""
import json
import os
import sys
import time

import soundfile as sf
import torch


def _stand_ins():
    """Windows on Arm: torchaudio, sox and soxr have no builds there. qwen_tts imports the first two only for its 25 Hz
    tokenizer, which the 12 Hz models used here never run; librosa uses soxr only to resample. A missing one gets a stand-in:
    soxr.resample through scipy (polyphase), the others raise if anything ever calls them. Installed modules are used as they are."""
    import importlib.machinery
    import importlib.util
    import types

    def _mod(n):
        # a stand-in without __spec__ made transformers' find_spec("torchaudio") raise ValueError
        mm = types.ModuleType(n)
        mm.__spec__ = importlib.machinery.ModuleSpec(n, None)
        return mm
    for name in ("sox", "torchaudio"):
        if importlib.util.find_spec(name) is None:
            def _no(*_a, _n=name, **_k):
                raise RuntimeError(f"{_n} is not installed (not needed by the 12 Hz voice models)")
            def _get(attr, _no=_no):
                if attr.startswith("__"):
                    raise AttributeError(attr)
                return _no
            mod = _mod(name)
            mod.__getattr__ = _get
            sys.modules[name] = mod
            if name == "torchaudio":
                comp = _mod("torchaudio.compliance")
                kaldi = _mod("torchaudio.compliance.kaldi")
                kaldi.__getattr__ = _get
                comp.kaldi = kaldi
                mod.compliance = comp
                sys.modules["torchaudio.compliance"] = comp
                sys.modules["torchaudio.compliance.kaldi"] = kaldi
    if importlib.util.find_spec("soxr") is None:
        import math
        import numpy as np
        soxr = _mod("soxr")

        def resample(x, in_rate, out_rate, quality="HQ"):
            x = np.asarray(x, dtype=np.float32)
            if int(in_rate) == int(out_rate):
                return x
            try:           # an env without scipy -> numpy's FFT resample instead of failing
                from scipy.signal import resample_poly
                g = math.gcd(int(in_rate), int(out_rate))
                return resample_poly(x, int(out_rate) // g, int(in_rate) // g, axis=0).astype(np.float32)
            except ImportError:
                n_out = max(1, int(round(x.shape[0] * float(out_rate) / float(in_rate))))
                spec = np.fft.rfft(x, axis=0)
                keep = n_out // 2 + 1
                if keep <= spec.shape[0]:
                    spec = spec[:keep]
                else:
                    pad = [(0, keep - spec.shape[0])] + [(0, 0)] * (x.ndim - 1)
                    spec = np.pad(spec, pad)
                return (np.fft.irfft(spec, n=n_out, axis=0) * (n_out / x.shape[0])).astype(np.float32)

        def _stream(*_a, **_k):
            raise RuntimeError("soxr is not installed: streamed resampling is not available")
        soxr.resample, soxr.ResampleStream, soxr.__version__ = resample, _stream, "0-standin"
        sys.modules["soxr"] = soxr


_stand_ins()
from qwen_tts import Qwen3TTSModel  # noqa: E402

MOD = os.environ.get("H3R_QTTS_MODELS", os.path.join(os.path.dirname(os.path.abspath(__file__)), "qwen3_tts_models"))   # holds the two model folders
NAMES = {"design": "Qwen3-TTS-12Hz-1.7B-VoiceDesign", "base": "Qwen3-TTS-12Hz-1.7B-Base"}


def load(kind, dev):
    return Qwen3TTSModel.from_pretrained(os.path.join(MOD, NAMES[kind]), device_map=dev,
                                         dtype=torch.bfloat16 if dev.startswith("cuda") else torch.float32)


def main():
    if sys.argv[1:] == ["--check"]:          # install_studio.py: the voice environment imports (models are checked by the studio)
        # an env without scipy passed this check (librosa / scipy load only when a line is spoken), so the installer
        # called it "already works" and never repaired it. Import everything speaking needs; a gap fails the check -> pip runs again.
        miss = []
        for mod in ("numpy", "scipy", "scipy.signal", "librosa", "soundfile", "transformers", "accelerate", "einops", "onnxruntime"):
            try:
                __import__(mod)
            except Exception as e:  # noqa: BLE001
                miss.append(f"{mod} ({type(e).__name__}: {str(e)[:80]})")
        if miss:
            print(json.dumps({"ok": False, "missing": miss}), flush=True)
            print("missing in the voice environment: " + "; ".join(miss), file=sys.stderr, flush=True)
            sys.exit(3)
        print(json.dumps({"ok": True, "torch": torch.__version__, "cuda": torch.cuda.is_available()}), flush=True)
        return
    job = json.load(open(sys.argv[1], encoding="utf-8"))
    kind, dev = job.get("model", "design"), job.get("device", "cpu")
    t0 = time.time()
    try:
        model = load(kind, dev)
    except Exception as e:  # noqa: BLE001
        if not dev.startswith("cuda"):
            raise
        print(json.dumps({"note": f"CUDA load failed ({type(e).__name__}: {str(e)[:120]}); using the CPU"}), flush=True)
        dev = "cpu"
        model = load(kind, dev)
    print(json.dumps({"loaded": NAMES[kind], "device": dev, "seconds": round(time.time() - t0, 1)}), flush=True)
    for it in job["items"]:
        t1 = time.time()
        try:
            torch.manual_seed(int(it.get("seed", 301)))
            gen = dict(it.get("gen") or {})
            # Cap the take (12 codes per second): ~4 s + 0.2 s per character. A take that loses the text can no longer
            # run to the model's limit (one did: 655 s of audio, 23 min on the GPU, for a 2.6 s line).
            gen.setdefault("max_new_tokens", int(12 * (4 + 0.2 * len(it["text"]))))
            if kind == "design":
                w, sr = model.generate_voice_design(text=it["text"], language="English", instruct=it["instruct"], **gen)
            else:
                w, sr = model.generate_voice_clone(text=it["text"], language="English", ref_audio=it["ref_audio"],
                                                   ref_text=(it.get("ref_text") or "").strip() or None,
                                                   x_vector_only_mode=not (it.get("ref_text") or "").strip(), **gen)
            os.makedirs(os.path.dirname(it["out"]), exist_ok=True)
            sf.write(it["out"], w[0], sr)
            print(json.dumps({"out": it["out"], "ok": True, "seconds": round(time.time() - t1, 1), "device": dev,
                              "audio_seconds": round(len(w[0]) / sr, 2)}), flush=True)
        except Exception as e:  # noqa: BLE001
            print(json.dumps({"out": it.get("out"), "ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"}), flush=True)


if __name__ == "__main__":
    main()
