#!/bin/bash
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
B="$ROOT/build/eka-denoise.lv2"
if [ -z "$LV2_CFLAGS" ]; then
    if ! pkg-config --exists lv2; then
        echo "Missing headers: sudo apt install lv2-dev" >&2
        exit 1
    fi
    LV2_CFLAGS="$(pkg-config --cflags lv2)"
fi
mkdir -p "$B"
python3 "$ROOT/scripts/gen_ttl.py" > /dev/null
cp "$ROOT/lv2/manifest.ttl" "$ROOT/lv2/eka_denoise.ttl" "$ROOT/lv2/presets.ttl" "$B/"
CPU=""
[ "$(uname -m)" = "aarch64" ] && CPU="${EKA_AARCH64_CPU--mcpu=cortex-a76}"  # CI: cortex-a72, runs on Pi 4 and Pi 5
gcc -std=c11 -O3 $CPU -fPIC -shared -Wall -Wextra -Werror $LV2_CFLAGS \
    -o "$B/eka_denoise.so" "$ROOT/src/eka_denoise.c" "$ROOT/src/denoise_core.c" -lm
python3 "$ROOT/../../tools/bundle.py" denoise
echo "Built: $B"
