"""Word timestamps with Whisper (faster-whisper, MIT) - runs in the extras venv.

    <extras python> tools/extras/whisper_words.py job.json
job.json: {"lang": "es", "model": "large-v3-turbo", "files": ["a.wav", ...], "first_seconds": 0}
Prints one JSON line: {"a.wav": [{"w": "hola", "s": 0.12, "e": 0.40}, ...], ...}
first_seconds > 0 only transcribes the start of each file (used for trend hooks).
The model is loaded once; the process exits afterwards so the GPU is free again.
"""
import json
import sys
from pathlib import Path


def main():
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    from faster_whisper import WhisperModel

    try:
        import torch
        cuda = torch.cuda.is_available()
    except Exception:  # noqa: BLE001
        cuda = False
    name = job.get("model", "large-v3-turbo")
    try:
        model = WhisperModel(name, device="cuda" if cuda else "cpu", compute_type="float16" if cuda else "int8")
    except Exception as e:  # noqa: BLE001 - CUDA libraries missing: slower, but still works
        print(f"GPU Whisper failed ({e}) - using the CPU", file=sys.stderr)
        model = WhisperModel(name, device="cpu", compute_type="int8")
    first = float(job.get("first_seconds", 0) or 0)
    out = {}
    for f in job["files"]:
        words = []
        try:
            kw = {"clip_timestamps": [0, first]} if first else {}
            segs, _ = model.transcribe(f, language=job.get("lang") or None, word_timestamps=True,
                                       vad_filter=False, beam_size=5, condition_on_previous_text=False, **kw)
            for s in segs:
                for w in s.words or []:
                    words.append({"w": w.word.strip(), "s": round(w.start, 3), "e": round(w.end, 3)})
        except Exception as e:  # noqa: BLE001
            print(f"{f}: {e}", file=sys.stderr)
        out[f] = words
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
