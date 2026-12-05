#!/bin/sh
# Optional cross-check with the Oxford stepcount model (OxWearables/stepcount).
# It pins numpy 1.24 / scipy 1.10 / pandas 1.5, which have no wheels for Python
# 3.13, so this runs it inside a throwaway venv on a 3.11 interpreter if you have
# one. Not exercised on this machine (only 3.13 is installed) — treat as guidance.
set -eu

CSV=${1:?usage: tools/stepcount.sh data/accel.csv}
PY=${PYTHON311:-python3.11}

command -v "$PY" >/dev/null 2>&1 || {
    echo "no $PY; set PYTHON311=/path/to/python3.11" >&2
    exit 1
}

VENV=${TMPDIR:-/tmp}/stepcount-venv
[ -x "$VENV/bin/stepcount" ] || {
    "$PY" -m venv "$VENV"
    "$VENV/bin/pip" -q install --upgrade pip
    "$VENV/bin/pip" -q install 'stepcount==2.1.2.post0'
}

mkdir -p outputs
"$VENV/bin/stepcount" "$CSV" --outdir outputs --model-type rf
echo "summary: outputs/$(basename "$CSV" .csv)/*.csv"
