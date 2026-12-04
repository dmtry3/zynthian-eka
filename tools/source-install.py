#!/usr/bin/env python3
"""Install or remove one complete source-built LV2 bundle; leave user data alone."""
from pathlib import Path
import argparse
import os
import shutil

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("action", choices=("install", "uninstall"))
parser.add_argument("plugin")
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
if args.plugin not in {p.name for p in (root / "plugins").iterdir() if p.is_dir()}:
    parser.error("Unknown plugin")
source = root / "plugins" / args.plugin / "build" / f"eka-{args.plugin}.lv2"
default_base = Path("/zynthian/zynthian-plugins/lv2")
if not default_base.is_dir():
    default_base = Path("/usr/local/lib/lv2")
base = Path(os.environ.get("LV2_DIR") or default_base)
base = Path(os.environ.get("DESTDIR", "") + str(base))
target = base / source.name
if args.action == "install":
    if not (source / "manifest.ttl").is_file():
        raise SystemExit(f"Build the plugin first: {source}")
    base.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        target.unlink()
    shutil.copytree(source, target, dirs_exist_ok=True)
    print(f"Installed {target}")
else:
    if target.is_symlink():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)
    print(f"Removed {target}; user samples and presets are preserved")

# The host uses this stamp to notice metadata changes inside existing bundles.
# Staged/package tests must never touch the running machine's configuration.
config = Path(os.environ.get("ZYNTHIAN_CONFIG_DIR", "/zynthian/config"))
if not os.environ.get("DESTDIR") and config.is_dir():
    (config / "lv2.stamp").touch()
