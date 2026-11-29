#!/usr/bin/env bash
# Train the models on this computer, then bundle them. Same steps as scripts/train_windows.ps1.
#
#   bash scripts/train.sh                 # Greek and Latin, train_plus variants
#   MAIN=1 bash scripts/train.sh          # also retrain the main models
#   LANGUAGES=greek BATCH_SIZE=32 bash scripts/train.sh
set -euo pipefail
cd "$(dirname "$0")/.."
py=.venv/bin/python
[ -x "$py" ] || { echo "Run scripts/setup.sh first."; exit 1; }
"$py" -m library check
for lang in ${LANGUAGES:-greek latin}; do
    "$py" -m library train --lang "$lang" --baseline-only --train-data train_plus
    "$py" -m library train --lang "$lang" --variant plus --train-data train_plus --batch-size "${BATCH_SIZE:-16}"
    if [ -n "${MAIN:-}" ]; then "$py" -m library train --lang "$lang" --batch-size "${BATCH_SIZE:-16}"; fi
done
"$py" -m library bundle models
echo "Done. Take the newest bundles/models-*.zip back and run: python -m library unbundle <that file>"
