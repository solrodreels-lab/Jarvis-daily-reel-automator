#!/usr/bin/env bash
# One-time setup of the Jarvis GPU runner inside WSL Ubuntu on the user's PC.
# Usage (inside Ubuntu):  bash setup_wan_runner.sh <RUNNER_TOKEN>
# The token comes from GitHub: repo Settings > Actions > Runners > New self-hosted runner (Linux).
set -euo pipefail

TOKEN="${1:?Pass the runner registration token from GitHub as the first argument}"
REPO_URL="https://github.com/solrodreels-lab/Jarvis-daily-reel-automator"
RUNNER_DIR="$HOME/actions-runner"

echo "== 1/5 System packages (asks for your Ubuntu password once)"
sudo apt-get update -qq
sudo apt-get install -y -qq ffmpeg espeak-ng python3 python3-venv python3-pip curl jq fonts-dejavu

echo "== 2/5 Piper text-to-speech"
mkdir -p "$HOME/.local/share"
if [ ! -x "$HOME/.local/share/piper/piper" ]; then
  curl -sL https://github.com/rhasspy/piper/releases/download/v1.2.0/piper_amd64.tar.gz | tar xz -C "$HOME/.local/share"
fi
sudo ln -sf "$HOME/.local/share/piper/piper" /usr/local/bin/piper
echo "$HOME/.local/share/piper" | sudo tee /etc/ld.so.conf.d/piper.conf > /dev/null
sudo ldconfig 2>/dev/null || true
piper --version

echo "== 3/5 Check ComfyUI is reachable from Ubuntu"
if curl -sf http://127.0.0.1:8188/system_stats > /dev/null; then
  echo "ComfyUI OK"
else
  echo "WARNING: ComfyUI not reachable at 127.0.0.1:8188."
  echo "Make sure ComfyUI is running and WSL mirrored networking is on (see instructions), then rerun."
fi

echo "== 4/5 GitHub Actions runner"
mkdir -p "$RUNNER_DIR" && cd "$RUNNER_DIR"
if [ ! -f ./config.sh ]; then
  VER=$(curl -s https://api.github.com/repos/actions/runner/releases/latest | jq -r .tag_name | sed 's/^v//')
  curl -sL -o runner.tgz "https://github.com/actions/runner/releases/download/v${VER}/actions-runner-linux-x64-${VER}.tar.gz"
  tar xzf runner.tgz && rm runner.tgz
fi
# Fresh Ubuntu lacks libicu and friends that the runner (.NET) needs.
sudo ./bin/installdependencies.sh
./config.sh --unattended --replace --url "$REPO_URL" --token "$TOKEN" \
  --name "zangetsu-wan" --labels "wan,gpu" --work "_work"

echo "== 5/5 Run the runner as a background service"
sudo ./svc.sh install "$USER"
sudo ./svc.sh start
sudo ./svc.sh status | head -5
echo "Done. The runner 'zangetsu-wan' should now show as Idle on GitHub."
