#!/bin/bash
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
B="$ROOT/build/eka-mist.lv2"
if ! pkg-config --exists lv2 sndfile; then
    echo "Missing headers: sudo apt install lv2-dev libsndfile1-dev" >&2
    exit 1
fi
mkdir -p "$B"
cp "$ROOT/lv2/manifest.ttl" "$ROOT/lv2/eka_mist.ttl" "$ROOT/lv2/presets.ttl" "$B/"
# Pi 5 (Cortex-A76): tuned build; elsewhere (WSL) a generic one, only to check that it compiles.
CPU=""
[ "$(uname -m)" = "aarch64" ] && CPU="${EKA_AARCH64_CPU--mcpu=cortex-a76}"  # CI: cortex-a72, runs on Pi 4 and Pi 5
gcc -O3 $CPU -fPIC -shared -Wall -Wextra $(pkg-config --cflags lv2 sndfile) \
    -o "$B/eka_mist.so" "$ROOT/src/eka_mist.c" "$ROOT/src/grain_core.c" "$ROOT/src/sample.c" \
    $(pkg-config --libs sndfile) -lm
python3 "$ROOT/../../tools/bundle.py" mist
echo "Built: $B"
