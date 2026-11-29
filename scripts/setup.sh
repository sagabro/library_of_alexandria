#!/usr/bin/env bash
# Prepare this project on a Mac (Apple GPU) or a Linux computer (NVIDIA GPU if present).
#
#   bash scripts/setup.sh            # CUDA=cu128 bash scripts/setup.sh for older NVIDIA drivers
set -euo pipefail
cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3}"
"$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Python 3.11 or newer is needed."; exit 1; }
[ -d .venv ] || "$PYTHON" -m venv .venv
.venv/bin/python -m pip install --upgrade pip
if [ "$(uname)" = "Linux" ] && command -v nvidia-smi >/dev/null; then
    nvidia-smi --query-gpu=name,driver_version --format=csv,noheader
    # PyTorch first, from NVIDIA's build, so requirements.txt does not pull in another one.
    .venv/bin/python -m pip install torch --index-url "https://download.pytorch.org/whl/${CUDA:-cu130}"
fi
.venv/bin/python -m pip install -r requirements.txt
if [ ! -d data/datasets ]; then
    # The data is in a private repository; the GitHub CLI (gh, logged in) can fetch it.
    if ! ls bundles/datasets-*.zip >/dev/null 2>&1 && command -v gh >/dev/null; then
        gh release download --repo sagabro/library_of_alexandria-data --pattern "datasets-*.zip" --dir bundles
    fi
    bundle=$(ls -t bundles/datasets-*.zip 2>/dev/null | head -n 1 || true)
    [ -n "$bundle" ] && .venv/bin/python -m library unbundle "$bundle"
fi
.venv/bin/python -m library check
echo "Set up. Next: bash scripts/train.sh"
