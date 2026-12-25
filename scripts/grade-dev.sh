#!/usr/bin/env bash
# In docker-d or Linux with the existing A7_runtime installed.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$PWD"
run="${1:?Usage: bash scripts/grade-dev.sh RUN_DIRECTORY_NAME}"
[[ "$run" =~ ^[0-9]{8}-[0-9]{6}-[0-9]{6}-(full|basic|loop|search|mini|swe)$ ]] || exit 2
py="${HARNESS_PY:-$root/../A7_runtime/.venv/bin/python}"
export PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1
export TMPDIR="$root/tmp" XDG_CACHE_HOME="$root/tmp/cache"
cd "runs/$run"
split="$("$py" -c 'import json; print(json.load(open("settings.json")).get("dataset_split", "dev"))')"
[[ "$split" == dev || "$split" == test ]] || exit 2
if [[ "$split" == test ]]; then
  data="${TEST_DATA:-$root/../bench/data/swe-bench-lite-test.jsonl}"
else
  data="${DEV_DATA:-$root/../bench/data/swe-bench-lite-dev.jsonl}"
fi
[[ -s predictions.jsonl && -s summary.json && -f "$data" ]]
mkdir -p reports
"$py" -m swebench.harness.run_evaluation --dataset_name "$data" --split "$split" \
  --predictions_path "$PWD/predictions.jsonl" --max_workers 2 --timeout 180 \
  --run_id "$run" --report_dir "$PWD/reports"
