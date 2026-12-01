#!/bin/bash
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
"$ROOT/scripts/build.sh"
python3 "$ROOT/../../tools/source-install.py" install grainflow
