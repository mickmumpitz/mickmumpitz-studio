"""Word timestamps for a clip or audio file (Whisper medium, English, CPU).
Run it with the studio Python (or the ComfyUI embedded Python):  python -I asr_words.py <file> [<file> ...]
Prints one JSON line per file: {"file", "words": [[start, end, word, prob], ...], "text", "engine"}.  Used by mumpitz_studio_mcp
(voice-line trim, spoken-twice / unscripted-speech checks).

Engines (H3R_ASR_ENGINE = auto | faster-whisper | transformers):
- faster-whisper (default where it installs): CTranslate2, int8, fast.
- transformers: the same Whisper medium weights (openai/whisper-medium) through transformers + torch on the CPU. Used when
  faster-whisper is missing, e.g. on Windows on Arm, where its engine CTranslate2 has no build. Slower, no
  per-word confidence (prob = 1.0); the audio is decoded with H3R_FFMPEG (the studio passes its ffmpeg), else ffmpeg on the PATH.
Model files: the setup agent downloads the right one for the machine (after the user's yes) to <ComfyUI models>/h3r_asr/
(faster-whisper-medium, or whisper-medium on Windows on Arm; both are in setup/models_manifest.json); this script finds it
through the setup profile, or H3R_ASR_DIR, else the local Hugging Face cache.
This script never downloads (the setup agent downloads the model after the user's yes): Hugging Face is always offline
here, nothing loads at import (only main() loads the model), and a missing model gives every file the error MODEL_MISSING,
which the studio reports as 'couldn't check the words'."""
import json
import os
import sys

os.environ["HF_HUB_OFFLINE"] = "1"            # never a download from here: the setup agent downloads after the user's yes
os.environ["TRANSFORMERS_OFFLINE"] = "1"
SIZE = os.environ.get("H3R_ASR_MODEL", "medium")
ENGINE = os.environ.get("H3R_ASR_ENGINE", "auto")
def _missing(set_name):
    """The model-missing message with this machine's download size from setup/models_manifest.json (faster-whisper-medium
    is 1.5 GB, the Windows on Arm set openai/whisper-medium 3.1 GB)."""
    gb = None
    try:
        man = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "setup", "models_manifest.json"),
                             encoding="utf-8"))
        n = sum(int(f.get("bytes") or 0) for f in man.get("files") or [] if f.get("folder") == "h3r_asr" and f.get("set") == set_name)
        gb = n / 1e9 if n else None
    except (OSError, ValueError, TypeError):
        pass
    size = f"about {gb:.1f} GB" if gb else "over 1 GB"
    return (f"speech check needs the Whisper model, which is not on this computer yet; the setup agent can download it ({size}) "
            "after your yes")


MODEL_MISSING = _missing(f"faster-whisper-{SIZE}")


class ModelMissing(RuntimeError):
    pass


def _local(name):
    """The model folder the setup agent downloaded (<ComfyUI models>/h3r_asr/<name>, from the setup profile), or H3R_ASR_DIR/<name>.
    None = try the local Hugging Face cache (offline)."""
    roots = [os.environ.get("H3R_ASR_DIR", "")]
    home = os.environ.get("H3R_STUDIO_HOME", "")
    try:
        pf = os.path.join(home, "_studio", "setup_profile.json")          # current layout; older homes: the top level
        pf = pf if os.path.isfile(pf) else os.path.join(home, "setup_profile.json")
        prof = json.load(open(pf, encoding="utf-8")) if home else {}
        roots += [os.path.join(d, "h3r_asr") for d in prof.get("models_dirs") or []]
    except (OSError, ValueError):
        pass
    for r in roots:
        d = os.path.join(r, name) if r else ""
        if d and os.path.isfile(os.path.join(d, "config.json")):
            return d
    return None


def _faster():
    from faster_whisper import WhisperModel
    try:
        model = WhisperModel(_local(f"faster-whisper-{SIZE}") or SIZE, device="cpu", compute_type="int8", local_files_only=True)
    except ImportError:
        raise
    except Exception as e:  # noqa: BLE001  (not in the cache: huggingface_hub raises LocalEntryNotFoundError / OSError)
        raise ModelMissing(f"{MODEL_MISSING} ({type(e).__name__})") from e

    def run(f):
        # the samples, not the path: a path is decoded by faster-whisper with PyAV, whose newer versions refuse its
        # metadata_errors argument (every speech check came back 'no data')
        segs, _ = model.transcribe(_audio(f)["raw"], language="en", word_timestamps=True, vad_filter=False,
                                   condition_on_previous_text=False)
        return [[round(w.start, 2), round(w.end, 2), w.word.strip(), round(w.probability, 2)] for s in segs for w in (s.words or [])]
    return "faster-whisper", run


def _audio(f):
    """16 kHz mono float samples, decoded with the studio's ffmpeg (H3R_FFMPEG; the studio passes its own). A test: the
    transformers pipeline started its own 'ffmpeg' from the PATH - missing on a fresh machine ('ffmpeg was not found'), and
    from the studio 'PermissionError: [WinError 5] Access is denied'."""
    import shutil
    import subprocess
    import numpy as np
    ff = os.environ.get("H3R_FFMPEG") or shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError("no ffmpeg to read the audio (set H3R_FFMPEG)")
    r = subprocess.run([ff, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", f, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le",
                        "-"], capture_output=True)
    if r.returncode:
        raise RuntimeError(f"ffmpeg could not read the audio ({ff}): " + r.stderr.decode("utf-8", "replace")[-200:])
    return {"raw": np.frombuffer(r.stdout, dtype=np.float32).copy(), "sampling_rate": 16000}


def _transformers():
    from transformers import pipeline
    src = _local(f"whisper-{SIZE}") or f"openai/whisper-{SIZE}"
    try:
        # Seen in a test (every take "ValueError: The following `model_kwargs` are not used by the model:
        # ['local_files_only']" -- that transformers passed the pipeline's local_files_only on to generate()). local_files_only
        # belongs to from_pretrained only, in every version: load model + processor there, hand the objects to the pipeline.
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor
        model = AutoModelForSpeechSeq2Seq.from_pretrained(src, local_files_only=True)
        proc = AutoProcessor.from_pretrained(src, local_files_only=True)
        asr = pipeline("automatic-speech-recognition", model=model, tokenizer=proc.tokenizer,
                       feature_extractor=proc.feature_extractor, device="cpu")
    except ImportError:
        raise
    except Exception as e:  # noqa: BLE001  (offline and not in the cache: OSError)
        raise ModelMissing(f"{_missing(f'whisper-{SIZE}')} ({type(e).__name__})") from e

    def run(f):
        out = asr(_audio(f), return_timestamps="word", generate_kwargs={"language": "en", "task": "transcribe"}, chunk_length_s=30)
        words = []
        for c in out.get("chunks") or []:
            t0, t1 = c.get("timestamp") or (None, None)
            w = str(c.get("text", "")).strip()
            if w and t0 is not None:
                words.append([round(float(t0), 2), round(float(t1 if t1 is not None else t0), 2), w, 1.0])
        return words
    return "transformers", run


def _engine():
    if ENGINE == "transformers":
        return _transformers()
    try:
        return _faster()
    except ImportError:
        if ENGINE == "faster-whisper":
            raise
        return _transformers()


def main(files):
    try:
        name, run = _engine()
    except Exception as e:  # noqa: BLE001  (model missing, engine missing): every file gets the same plain error
        msg = str(e) if isinstance(e, ModelMissing) else f"speech check engine not available: {type(e).__name__}: {e}"
        for f in files:
            print(json.dumps({"file": f, "error": msg, "engine": None, "model_missing": isinstance(e, ModelMissing)}), flush=True)
        return
    for f in files:
        try:
            words = run(f)
            print(json.dumps({"file": f, "words": words, "text": " ".join(w[2] for w in words), "engine": name}), flush=True)
        except Exception as e:  # noqa: BLE001
            import traceback
            tb = traceback.extract_tb(e.__traceback__)
            where = f" (at {os.path.basename(tb[-1].filename)}:{tb[-1].lineno})" if tb else ""
            print(json.dumps({"file": f, "error": f"{type(e).__name__}: {e}{where}", "engine": name}), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
