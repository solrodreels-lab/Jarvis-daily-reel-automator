"""Say a batch of lines with Chatterbox (Resemble AI, MIT license) - runs in the extras venv.

Called by chatterbox_voice.py as:  <extras python> tools/extras/cb_say.py job.json
job.json:
  {"lang": "es", "outdir": "...", "refs": {"A": "pr.wav", "B": "dr.wav"},
   "exaggeration": 0.55, "cfg_weight": 0.5, "t3_ckpt": "",           # optional single-language finetune
   "lines": [{"i": 0, "speaker": "A", "text": "...", "seed": 7}, ...]}
Writes outdir/line_<i>_raw.wav for every line it could say and prints one JSON summary line:
  {"ok": [0, 1, ...], "failed": [...], "model": "chatterbox-v3 (+es-mx-latam)"}
The model is loaded once for the whole batch and the process exits afterwards, so the GPU is
completely free again for ComfyUI/Wan.
"""
import json
import sys
from pathlib import Path


def load(lang, t3_ckpt):
    import torch
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    device = "cuda" if torch.cuda.is_available() else "cpu"
    try:
        model = ChatterboxMultilingualTTS.from_pretrained(device=device, t3_model="v3")
        name = "chatterbox-multilingual-v3"
    except TypeError:  # older package without the t3_model switch
        model = ChatterboxMultilingualTTS.from_pretrained(device=device)
        name = "chatterbox-multilingual"
    if t3_ckpt and Path(t3_ckpt).exists():
        # Single-language finetune (for Spanish: ResembleAI/Chatterbox-Multilingual-es-mx-latam,
        # file t3_es_mx_latam.safetensors). It only replaces the text-to-token (T3) weights.
        try:
            from safetensors.torch import load_file

            state = load_file(t3_ckpt, device=device)
            missing, unexpected = model.t3.load_state_dict(state, strict=False)
            if len(missing) > len(state) // 2:
                raise RuntimeError(f"{len(missing)} weights missing")
            name += f" + {Path(t3_ckpt).stem}"
        except Exception as e:  # noqa: BLE001 - the base model still speaks Spanish well
            print(f"finetune not loaded ({e}) - using the base model", file=sys.stderr)
    return model, name, device


def main():
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out = Path(job["outdir"])
    out.mkdir(parents=True, exist_ok=True)
    import torch
    import torchaudio as ta

    model, name, device = load(job.get("lang", "es"), job.get("t3_ckpt", ""))
    ok, failed = [], []
    for ln in job["lines"]:
        dest = out / f"line_{int(ln['i']):02d}_raw.wav"
        try:
            torch.manual_seed(int(ln.get("seed", 7)))
            if device == "cuda":
                torch.cuda.manual_seed_all(int(ln.get("seed", 7)))
            wav = model.generate(
                ln["text"],
                language_id=job.get("lang", "es"),
                audio_prompt_path=job["refs"][ln["speaker"]],
                exaggeration=float(job.get("exaggeration", 0.55)),
                cfg_weight=float(job.get("cfg_weight", 0.5)),
            )
            ta.save(str(dest), wav, model.sr)
            ok.append(ln["i"]) if dest.stat().st_size > 2000 else failed.append(ln["i"])
        except Exception as e:  # noqa: BLE001
            print(f"line {ln['i']} failed: {e}", file=sys.stderr)
            failed.append(ln["i"])
    print(json.dumps({"ok": ok, "failed": failed, "model": name}))


if __name__ == "__main__":
    main()
