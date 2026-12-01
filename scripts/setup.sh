#!/usr/bin/env bash
# One-time setup: Python 3.11 environment, the Voxi Lite model, and all packages.
# Works on macOS (local development) and Linux (the Oracle server).
set -euo pipefail
cd "$(dirname "$0")/.."

command -v uv >/dev/null || { curl -LsSf https://astral.sh/uv/install.sh | sh; source "$HOME/.local/bin/env"; }

uv venv --python 3.11 .venv
source .venv/bin/activate

[ -d models/voxi-lite ] || uvx --from huggingface_hub hf download IOTEverythin/voxi-lite --local-dir models/voxi-lite

EXTRA=()
if [ "$(uname)" = "Linux" ]; then   # CPU-only PyTorch on Linux; macOS builds are CPU already
  EXTRA=(--extra-index-url https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match)
fi
uv pip install "${EXTRA[@]}" -r models/voxi-lite/requirements.txt
uv pip install -r requirements.txt -r requirements-dev.txt

echo "Done. Next: source .venv/bin/activate && pytest"
