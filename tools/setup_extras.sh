#!/usr/bin/env bash
# One-time setup of the free "extras" for Jarvis inside WSL Ubuntu on the PC (safe to run again):
#   - Chatterbox (Resemble AI, MIT): Spanish voices for the two hosts
#   - faster-whisper (MIT): word-timed captions + the audio check
#   - yt-dlp (Unlicense) + Deno: the weekly trend study
# Everything goes into its own venv (~/jarvis-extras), so the main pipeline's .venv stays small.
# The RTX 5080 (Blackwell) needs PyTorch built for CUDA 12.8, newer than the version Chatterbox pins,
# so torch is installed first from PyTorch's cu128 index and Chatterbox's pin is overridden.
#
# Usage (inside Ubuntu):  bash tools/setup_extras.sh
set -euo pipefail
VENV="${EXTRAS_VENV:-$HOME/jarvis-extras}"
MODELS="${CHATTERBOX_MODELS:-/mnt/g/Jarvis Wan2.2/models/chatterbox}"

echo "== 1/6 uv (fast Python installer)"
if ! command -v uv >/dev/null && [ ! -x "$HOME/.local/bin/uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"

echo "== 2/6 Python 3.11 venv at $VENV"
[ -x "$VENV/bin/python" ] || uv venv --python 3.11 "$VENV"
PY="$VENV/bin/python"

echo "== 3/6 PyTorch for CUDA 12.8 (RTX 50-series)"
uv pip install --python "$PY" --index-url https://download.pytorch.org/whl/cu128 torch torchaudio

echo "== 4/6 Chatterbox, faster-whisper, yt-dlp"
OVR=$(mktemp)
printf 'torch>=2.7\ntorchaudio>=2.7\n' > "$OVR"
uv pip install --python "$PY" --override "$OVR" --extra-index-url https://download.pytorch.org/whl/cu128 \
  chatterbox-tts faster-whisper "yt-dlp[default]" safetensors "huggingface_hub[cli]"
rm -f "$OVR"

echo "== 5/6 Deno (yt-dlp needs a JavaScript runtime for YouTube)"
if ! command -v deno >/dev/null && [ ! -x "$HOME/.deno/bin/deno" ]; then
  curl -fsSL https://deno.land/install.sh | sh -s -- -y >/dev/null
fi
mkdir -p "$HOME/.local/bin"
[ -x "$HOME/.deno/bin/deno" ] && ln -sf "$HOME/.deno/bin/deno" "$HOME/.local/bin/deno"
# the runner's PATH may not include ~/.local/bin: put deno next to yt-dlp too
[ -x "$HOME/.deno/bin/deno" ] && ln -sf "$HOME/.deno/bin/deno" "$VENV/bin/deno"

echo "== 6/6 Latin-American Spanish voice finetune + model warm-up"
mkdir -p "$MODELS"
if [ ! -f "$MODELS/t3_es_mx_latam.safetensors" ]; then
  "$VENV/bin/hf" download ResembleAI/Chatterbox-Multilingual-es-mx-latam t3_es_mx_latam.safetensors \
    --local-dir "$MODELS" || echo "WARNING: finetune download failed - the base Chatterbox model will be used"
fi
"$PY" - <<'EOF'
import torch
print("CUDA:", torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else "")
from chatterbox.mtl_tts import ChatterboxMultilingualTTS   # downloads the base weights once
try:
    ChatterboxMultilingualTTS.from_pretrained(device="cpu", t3_model="v3")
except TypeError:
    ChatterboxMultilingualTTS.from_pretrained(device="cpu")
print("Chatterbox: OK")
from faster_whisper import WhisperModel
WhisperModel("large-v3-turbo", device="cpu", compute_type="int8")   # downloads the weights once
print("faster-whisper: OK")
EOF
"$VENV/bin/yt-dlp" --version
echo "Done. Jarvis finds the extras at $VENV automatically (EXTRAS_PY to override)."
