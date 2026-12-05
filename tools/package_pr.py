#!/usr/bin/env python3
"""Create or update a pull request in zynthian/zynthian-packages for the Eka plugins.

Reads the store entries in package/Plugins/*, verifies that the matching GitHub release
contains all x86_64 and arm64 archives, forks zynthian/zynthian-packages if needed,
copies package/Plugins/* into Plugins/ on branch eka-<version>, and opens a PR via gh.
Never touches packages.json (the catalog's CI regenerates it after merge).

Usage:
    tools/package_pr.py --dry-run
    tools/package_pr.py --tested-on "Zynthian V5 (Tomita)"
    tools/package_pr.py --yes
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG_DIR = os.path.join(ROOT, "package", "Plugins")
UPSTREAM = "zynthian/zynthian-packages"
ARCHES = ("x86_64", "arm64")


def die(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def run(cmd, cwd=None, capture=False, check=True):
    res = subprocess.run(
        cmd,
        cwd=cwd,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    if check and res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()
        die(f"command failed ({' '.join(cmd)}): {detail or res.returncode}")
    return res


def load_packages():
    if not os.path.isdir(PKG_DIR):
        die(f"missing {PKG_DIR}; run tools/package_version.py <version> first")

    packages = []
    versions = set()
    repos = set()

    for name in sorted(os.listdir(PKG_DIR)):
        pdir = os.path.join(PKG_DIR, name)
        if not os.path.isdir(pdir):
            continue
        info_path = os.path.join(pdir, "info.yml")
        script_path = os.path.join(pdir, f"{name}.sh")
        if not os.path.isfile(info_path) or not os.path.isfile(script_path):
            die(f"incomplete package directory: {pdir}")

        with open(info_path, encoding="utf-8") as f:
            info = f.read()
        with open(script_path, encoding="utf-8") as f:
            script = f.read()

        m_info_ver = re.search(r'^version:\s*"([^"]+)"', info, re.M)
        m_sh_ver = re.search(r'^VERSION="([^"]+)"', script, re.M)
        m_repo = re.search(r'^GITHUB="([^"]+)"', script, re.M)
        m_symbol = re.search(r'^SYMBOL="([^"]+)"', script, re.M)

        if not (m_info_ver and m_sh_ver and m_repo and m_symbol):
            die(f"missing metadata in {name} (version/GITHUB/SYMBOL)")
        if m_info_ver.group(1) != m_sh_ver.group(1):
            die(f"version mismatch in {name}: info.yml={m_info_ver.group(1)} vs {name}.sh={m_sh_ver.group(1)}")

        versions.add(m_sh_ver.group(1))
        repos.add(m_repo.group(1))
        packages.append((name, m_symbol.group(1)))

    if not packages:
        die(f"no packages found in {PKG_DIR}")
    if len(versions) != 1:
        die(f"inconsistent versions in package/Plugins: {sorted(versions)}")
    if len(repos) != 1:
        die(f"inconsistent GITHUB repos in package/Plugins: {sorted(repos)}")

    return next(iter(versions)), next(iter(repos)), packages


def check_gh():
    if not shutil.which("gh"):
        die("GitHub CLI 'gh' is not installed (https://cli.github.com/)")
    res = run(["gh", "auth", "status"], capture=True, check=False)
    if res.returncode != 0:
        die("GitHub CLI is not logged in. Run: gh auth login")
    user = run(["gh", "api", "user", "--jq", ".login"], capture=True).stdout.strip()
    if not user:
        die("could not determine GitHub login via gh api user")
    return user


def check_release(repo, version, packages):
    res = run(
        ["gh", "release", "view", version, "--repo", repo, "--json", "assets,isDraft,url"],
        capture=True,
        check=False,
    )
    if res.returncode != 0:
        die(f"GitHub release '{version}' not found in {repo}. Push tag '{version}' and wait for CI first.")
    data = json.loads(res.stdout)
    if data.get("isDraft"):
        die(f"GitHub release '{version}' in {repo} is still a draft")

    assets = {a["name"] for a in data.get("assets", [])}
    missing = []
    for _, symbol in packages:
        for arch in ARCHES:
            expected = f"{symbol}-lv2-{arch}.tar.gz"
            if expected not in assets:
                missing.append(expected)
    if missing:
        die(f"release '{version}' is missing {len(missing)} archive(s): {', '.join(missing[:6])}")
    return data.get("url", f"https://github.com/{repo}/releases/tag/{version}")


def copy_packages(dest_plugins_dir, packages):
    os.makedirs(dest_plugins_dir, exist_ok=True)
    for name, _ in packages:
        src = os.path.join(PKG_DIR, name)
        dst = os.path.join(dest_plugins_dir, name)
        if os.path.exists(dst):
            shutil.rmtree(dst)
        shutil.copytree(src, dst)


def build_pr_body(repo, version, release_url, packages, tested_on):
    names = ", ".join(name for name, _ in packages)
    lines = [
        f"Update/add the Eka LV2 plugin packages for release `{version}` ({len(packages)} plugins).",
        "",
        f"- **Release:** {release_url}",
        f"- **Source:** https://github.com/{repo}",
        f"- **Plugins:** {names}",
    ]
    if tested_on:
        lines.append(f"- **Tested on:** {tested_on}")
    lines += [
        "",
        "Each package installs a self-contained LV2 bundle (`zyngui:widget`, help page, factory presets/samples) via `zynpackage_lib.sh` (`lv2_plugin`). `packages.json` is left untouched for the catalog CI.",
    ]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="check release and show catalog diff without pushing or opening a PR")
    ap.add_argument("--yes", "-y", action="store_true", help="skip interactive confirmation before pushing and opening the PR")
    ap.add_argument("--upstream", default=UPSTREAM, help=f"target catalog repo (default: {UPSTREAM})")
    ap.add_argument("--branch", help="branch name in your fork (default: eka-<version>)")
    ap.add_argument("--tested-on", default="", help="device/image info to include in the PR description")
    ap.add_argument("--skip-release-check", action="store_true", help="skip checking GitHub release assets")
    args = ap.parse_args()

    version, repo, packages = load_packages()
    branch = args.branch or f"eka-{version}"
    print(f"Eka packages: {len(packages)} plugins, version {version} ({repo})")

    user = check_gh()
    print(f"GitHub user: {user}")

    if args.skip_release_check:
        release_url = f"https://github.com/{repo}/releases/tag/{version}"
        print("Release check: skipped")
    else:
        release_url = check_release(repo, version, packages)
        print(f"Release check: OK ({len(packages) * len(ARCHES)} archives in {release_url})")

    with tempfile.TemporaryDirectory(prefix="eka-package-pr-") as tmp:
        catalog_dir = os.path.join(tmp, "zynthian-packages")
        print(f"Cloning {args.upstream} (shallow)...")
        run(["gh", "repo", "clone", args.upstream, catalog_dir, "--", "--depth", "1"])
        run(["git", "checkout", "-b", branch], cwd=catalog_dir)

        copy_packages(os.path.join(catalog_dir, "Plugins"), packages)
        run(["git", "add", "Plugins"], cwd=catalog_dir)

        status = run(["git", "status", "--short"], cwd=catalog_dir, capture=True).stdout.strip()
        if not status:
            print(f"{args.upstream} is already up to date with package/Plugins ({version}). Nothing to do.")
            return

        diff_stat = run(["git", "diff", "--cached", "--stat"], cwd=catalog_dir, capture=True).stdout.strip()
        print("\nChanges to catalog:")
        print(diff_stat)

        if args.dry_run:
            print(f"\n[dry-run] Would fork {args.upstream}, push branch '{branch}' to {user}/zynthian-packages, and open a PR to {args.upstream}:main.")
            return

        if not args.yes:
            reply = input(f"\nPush branch '{branch}' to {user}/zynthian-packages and open PR to {args.upstream}? [y/N] ").strip().lower()
            if reply not in ("y", "yes"):
                print("Aborted.")
                return

        fork_repo = f"{user}/{args.upstream.split('/', 1)[1]}"
        print(f"Ensuring fork {fork_repo} exists...")
        run(["gh", "repo", "fork", args.upstream, "--clone=false"], capture=True)

        proto = run(["gh", "config", "get", "git_protocol"], capture=True, check=False).stdout.strip()
        fork_url = f"git@github.com:{fork_repo}.git" if proto == "ssh" else f"https://github.com/{fork_repo}.git"
        run(["git", "remote", "add", "fork", fork_url], cwd=catalog_dir)
        run(["git", "fetch", "fork", branch], cwd=catalog_dir, capture=True, check=False)
        run(["git", "commit", "-m", f"Eka plugins {version}"], cwd=catalog_dir)
        print(f"Pushing branch '{branch}' to {fork_repo}...")
        run(["git", "push", "-u", "--force-with-lease", "fork", branch], cwd=catalog_dir)

        existing = run(
            ["gh", "pr", "list", "--repo", args.upstream, "--head", f"{user}:{branch}", "--state", "open", "--json", "url"],
            capture=True,
        ).stdout.strip()
        existing_prs = json.loads(existing) if existing else []
        if existing_prs:
            print(f"Updated existing PR: {existing_prs[0]['url']}")
            return

        title = f"Eka plugins {version}"
        body = build_pr_body(repo, version, release_url, packages, args.tested_on)
        pr_url = run(
            [
                "gh", "pr", "create",
                "--repo", args.upstream,
                "--head", f"{user}:{branch}",
                "--base", "main",
                "--title", title,
                "--body", body,
            ],
            capture=True,
        ).stdout.strip()
        print(f"PR created: {pr_url}")


if __name__ == "__main__":
    main()
