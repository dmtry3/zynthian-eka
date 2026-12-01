#!/bin/bash
# Build Eka plugins and package each one as a self-contained LV2 bundle for the zynthian package store
# (zynthian-packages, see PACKAGING.md):
#
#   dist/lv2/eka-<plugin>.lv2/                the bundle, with
#       zynthian_widget_eka_<name>.py         its zynthian widget, declared as a zyngui:widget UI in manifest.ttl
#       samples/                              its factory samples (mist, pads)
#   dist/eka-<plugin>-lv2-<arch>.tar.gz       the archive the store installs (arch: x86_64 or arm64)
#
# usage: tools/package.sh [plugin ...]        (default: all the plugins in plugins/)
#
# Used by the GitHub CI (.github/workflows/build.yml), and works the same on any Linux with the build
# dependencies. Both dist/lv2 and source installations contain complete copies of the built bundles.

set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIST="$ROOT/dist"

case "$(uname -m)" in
    aarch64) ARCH="arm64" ;;
    x86_64) ARCH="x86_64" ;;
    *) ARCH="$(uname -m)" ;;
esac

if [ $# -eq 0 ]; then
    set -- $(cd "$ROOT/plugins" && ls -d */ | tr -d /)
fi

mkdir -p "$DIST/lv2"
for p in "$@"; do
    P="$ROOT/plugins/$p"
    SYMBOL="eka-$p"
    [ -d "$P" ] || { echo "No plugin $p in plugins/" >&2; exit 1; }
    echo "=== $SYMBOL ($ARCH)"
    make -C "$P"

    # Plain copy of the built bundle
    B="$DIST/lv2/$SYMBOL.lv2"
    rm -rf "$B"
    cp -rL "$P/build/$SYMBOL.lv2" "$B"

    URI="$(sed -n 's/^<\(.*\)>/\1/p' "$P/lv2/manifest.ttl" | head -1)"
    # Sanity checks: the bundle has its binary and TTL files
    test -s "$B/manifest.ttl"
    ls "$B"/*.so > /dev/null
    grep -q "$URI" "$B/manifest.ttl"

    tar -C "$DIST/lv2" -czf "$DIST/$SYMBOL-lv2-$ARCH.tar.gz" "$SYMBOL.lv2"
    echo "Packaged: $DIST/$SYMBOL-lv2-$ARCH.tar.gz ($(du -sh "$B" | cut -f1) installed)"
done
