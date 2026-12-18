# Packages for the zynthian package store

Each Eka plugin can be installed from the zynthian package store (webconf → Software → Packages), without building
anything on the device. The store is the [zynthian-packages](https://github.com/zynthian/zynthian-packages) catalog:
it holds only the metadata and an install script per package. The plugins themselves are downloaded from the
GitHub releases of this repository.

## What is in this repository

| Path | What it does |
| --- | --- |
| `.github/workflows/build.yml` | GitHub CI: on every push and pull request, builds all the plugins for x86_64 and arm64 inside Debian trixie (the zynthian OS base), checks each bundle with lilv and keeps the archives as workflow artifacts. A push to `main` publishes them in the rolling `latest` prerelease; a pushed version tag (`0.1`, `v0.2`…) publishes them in a release with that name. |
| `tools/package.sh` | Builds plugins and packages each one as a self-contained bundle: `dist/lv2/eka-<plugin>.lv2` (with its zynthian widget declared as a `zyngui:widget` UI, its licenses and, for Mist and Pads, its factory samples) and `dist/eka-<plugin>-lv2-<arch>.tar.gz`. The CI runs it; it works the same on any Linux with the build dependencies. |
| `tools/package_version.py` | Writes the store entries for a release into `package/Plugins/<Package>/` (`info.yml`, `<Package>.sh`, `Art/`), with descriptions taken from the plugins' sections of `README.md`. |
| `tools/package_pr.py` | Checks the GitHub release archives, forks `zynthian/zynthian-packages` if needed, copies `package/Plugins/*` into `Plugins/` on branch `eka-<version>`, and opens (or updates) the catalog PR via `gh`. |
| `package/Plugins/` | The store entries, ready to copy into zynthian-packages: one package per plugin (`Eka Bloom`, `Eka Tape`…). |

arm64 binaries are built with `-mcpu=cortex-a72` (variable `EKA_AARCH64_CPU` of the build scripts), so they run on
the Raspberry Pi 4 and Pi 5. A build on the device with `make install` still uses `-mcpu=cortex-a76`.

### What a package installs

The package script uses the catalog's library (`zynpackage_lib.sh`, type `lv2_plugin`):

- downloads `eka-<plugin>-lv2-<arch>.tar.gz` from the release `VERSION` and unpacks it into
  `/zynthian/zynthian-plugins/lv2`, then enables the plugin in the engine list;
- uses the widget declared in the bundle (`zyngui:widget`, requires Tomita), with its HTML help page
  declared by `zyngui:help`, factory presets and samples contained in that same bundle.
  No widget links, sample links, user folders or preset-cache overrides
  are created by our package scripts; engine enabling and cache invalidation use the catalog library.

Uninstall removes only the bundle; user samples and presets are kept. Source installation also copies a complete
bundle, so it remains usable without the source checkout. `tools/bundle.py` completes each independent plugin
build; `tools/package.sh` archives that same output. `tools/source-install.py` installs/removes that output.

Mist factory presets use relative `samples/...` URIs. Pads maps saved sample paths through the host's LV2
`state:mapPath` / `state:freePath` features. User audio belongs in Zynthian's normal sample folders and user presets
are managed by the host. Existing user folders, legacy sample links and presets are left alone during upgrades:
older snapshots may still refer to them. New installs do not create them.

On Zynthian, `make install` also installs into `/zynthian/zynthian-plugins/lv2` (and falls back to
`/usr/local/lib/lv2` on other Linux systems unless `LV2_DIR` is set), so building from source replaces the store
bundle in place without creating duplicates. If an older build is still present in `/usr/local/lib/lv2`, remove it
with `sudo LV2_DIR=/usr/local/lib/lv2 make uninstall-<plugin>`.

## Publishing a release in the store

1. **Set the version** of the store entries and commit them (the CI refuses a tag that doesn't match `package/`):

   ```bash
   tools/package.sh                  # optional: build here so that info.yml gets the measured sizes
   tools/package_version.py 0.2      # VERSION="0.2" in the scripts, version: "0.2" in info.yml
   git add package && git commit -m "Packages: 0.2"
   git push
   ```

   webconf offers an update when the `version` in the catalog is greater than the installed one (compared as
   text), so keep versions that sort the same way as text and as numbers: `0.2` … `0.9`, then `1.0`.

2. **Tag the release** and push the tag:

   ```bash
   git tag 0.2
   git push origin 0.2
   ```

   The CI builds both architectures and creates the GitHub release `0.2` with the 30 archives
   (`eka-<plugin>-lv2-x86_64.tar.gz` and `eka-<plugin>-lv2-arm64.tar.gz`). Wait for it to finish
   (Actions tab) and check that the release has all of them before going on: the packages download from it.

3. **Send the pull request to zynthian-packages.** With the GitHub CLI (`gh auth login` once), run:

   ```bash
   tools/package_pr.py --dry-run                             # check the release and preview the catalog diff
   tools/package_pr.py --tested-on "Zynthian V5 (Tomita)"    # fork, push eka-<version>, and open the PR
   ```

   Or manually: fork
   [zynthian/zynthian-packages](https://github.com/zynthian/zynthian-packages) on GitHub (once), then:

   ```bash
   git clone https://github.com/<you>/zynthian-packages.git
   cd zynthian-packages
   git remote add upstream https://github.com/zynthian/zynthian-packages.git
   git fetch upstream && git checkout -b eka-0.2 upstream/main
   cp -r ../zynthian-eka/package/Plugins/* Plugins/
   git add Plugins && git commit -m "Eka plugins 0.2"
   git push -u origin eka-0.2
   ```

   Open the pull request from the `eka-0.2` branch of your fork to `zynthian/zynthian-packages:main` (GitHub shows a
   "Compare & pull request" button; with the GitHub CLI: `gh pr create --repo zynthian/zynthian-packages`). Say in
   the description which release it installs and on which zynthian you tested it. Don't edit `packages.json`: the
   catalog's CI regenerates it after the merge.

   To test before the pull request is merged, on a zynthian (as root):

   ```bash
   cd /tmp && git clone --depth 1 https://github.com/zynthian/zynthian-packages.git catalog
   cp -r /path/to/zynthian-eka/package/Plugins/* catalog/Plugins/
   source /zynthian/config/zynthian_envars.sh
   bash "catalog/Plugins/Eka Bloom/Eka Bloom.sh" install    # also: installed, uninstall
   systemctl restart zynthian
   ```

   (The script sources `$ZYNTHIAN_DIR/zynthian-packages/zynpackage_lib.sh`, which is on every zynthian whose
   catalog is up to date.)

A new plugin gets its store entry the next time `tools/package_version.py` runs, as long as it has its
`### [Eka Name](plugins/<plugin>): …` section in `README.md` and, for the icon, a `docs/1-*.png` screenshot.

## Validation

### Native bypass compatibility

Tape, Grain Flow and Pulse expose `lv2_enabled` as a designated `lv2:enabled` patch parameter,
using their existing control/notify Atom ports and LV2 State. This keeps all published port indices intact.
Weave-4 adds a designated, optional input control at the end of its port list; a disconnected port means enabled.
All four crossfade to unprocessed input in about 10 ms while keeping their engines running. Old states default
to enabled, and scene selection does not change bypass.

Echo, Modls, Press, Prism, Q-4 and Space retain their existing click-free `bypass` control and its polarity
(`0` = processing). Tomita recognizes it as native bypass through its compatibility handling for that symbol.

### Automated bundle checks

After `tools/package.sh`, run `python3 tools/check-bundles.py` (also run in CI).
It relocates all bundles to a directory with spaces, checks their widgets with lilv and their bundled
HTML help fragments, requires an existing screenshot in every catalog entry, and verifies
source install/upgrade/uninstall without creating user folders, and loads all 18 Mist factory
states through lilv to check sample paths. Pads LV2 State mapping is covered by the same check.
It also runs the four native bypass implementations from the packaged binaries, checking the fade,
unprocessed output, state round-trips, legacy states and audio buffers shared between input and output.

`python3 tools/check-q4-widget.py` checks Q-4 touch gestures and display performance without
a running host or Tk display. Its canvas items persist through mode changes and resizes;
idle frames send no canvas commands, and telemetry changes do not recalculate the EQ response.
Q-4 uses the host's monitor/update lifecycle. This does not yet resolve the separate shared-memory
transports and redraw issues in other Eka widgets.

`python3 tools/check-echo-widget.py` covers Echo gestures, both retained canvas views,
the 48-column stereo history, mode changes, resize and host-driven FX springs. Its
display uses the same fixed items throughout; settled data sends no drawing commands.
Active returns complete when the widget is hidden; held values stay unchanged.

`python3 tools/check-space-widget.py` covers Space gestures, both retained views,
the 28-position motion trail, all mode / shape / audition combinations and resize.
The host owns monitor updates; touch redraws do not sample the trail. Its 95 canvas
items are reused throughout and settled data sends no drawing commands.

`python3 tools/check-modls-widget.py` covers Modls gestures and all six engines /
both views. It verifies retained live updates, an idle frame that skips rendering
layers, immediate control edits without extra trail samples, and the host's monitor
cadence and visibility guard. Existing scene builders handle layout/view changes
and engine topology changes.

`python3 tools/check-press-widget.py` covers Press gestures, all modes/toggles,
constant and silent histories, and the host's monitor/visibility lifecycle.
Constant non-zero traces stop redrawing after settling; touch redraws do not add
samples. Bypass clears GR immediately, and canceled/hidden mode holds cannot
toggle the processor later. Layout invalidation still rebuilds a populated frame.

`python3 tools/check-prism-widget.py` covers Prism gestures, all A/B model/route/link
combinations, response/idle caches and stable host/preview positions between samples.
Meter changes reuse cached curves. FX springs run through host refreshes; active
returns finish on hide while HOLD and FX Smooth values stay unchanged.

`python3 tools/check-grainflow-widget.py` covers Grain Flow stream synchronization,
presets/gestures, retained headers and moving markers, idle/frozen profiles, timing
after long gaps, looping capture, both Mod panels and the host visibility lifecycle.
Touch redraws do not sample the profile; deleted Mod markers release their caches.

`python3 tools/check-pulse-widget.py` covers Pulse slot/scene synchronization,
step/Chop editing, all four views, retained cards/buttons, idle rendering,
host-only peak sampling, deferred curves and momentary pad/XY cleanup on hide,
destroy and processor changes. External mix/live-pad edits survive cleanup.

`python3 tools/check-fold-widget.py` covers all eight Fold tabs, four sizes,
retained curve layers and live marks through silence/note changes, mode variants,
gestures and hidden updates. The optional `tools/check-fold-widget-preview.py`
keeps its existing real-Tk/formula checks; it needs a working display.

`python3 tools/check-weave4-widget.py` covers all seven Weave-4 pages, four sizes,
idle/changed rendering, voice/tone gestures, scene snapshots and deferred page
binding across hide/show/destroy. Both widgets inherit the host update loop.

Mist and Bloom now use only LV2 monitors/controllers for widget data. Each has 64
output control ports; new ports are appended and optional, and display requests are
transient hidden patch parameters excluded from plugin State.

`python3 tools/check-mist-widget.py` covers retained views/gestures and the guarded
35-page waveform transfer. `python3 tools/check-mist-waveform.py` compiles a native
worker/LV2 host check: extrema, sample/error/reload handling and RT heap=0. Waveforms
are prepared in the sample worker, with no widget file reader or thread.

`python3 tools/check-bloom-widget.py` covers retained views/gestures and history
paging. `python3 tools/check-bloom-transport.py` checks the native JACK transport,
UI-independent Latch release, private per-instance history and snapshot/ID wrapping,
then connects the real C publisher to the Python decoder through test-only pipes.
Bloom creates no `/dev/shm` files or widget timers. It follows common JACK/LV2
transport; stopping only sequencer scenes while JACK rolls keeps it playing, as
agreed. Initial waveform/history acquisition is paged (~1 / ~2 seconds).

These checks run in plugin tests and CI; native checks also support `SAN=1`.
Tape also uses standard LV2 monitors/controllers: a private per-instance worker peak
buffer replaces its mapped file. All 512 signed min/max columns, recording/overdub
and eight layer colours are transferred exactly using guarded seven-page waveforms.
Six source revisions avoid requests for unchanged data; layer acquisition is progressive.
The host owns refresh; hide/change/destroy cancel gesture callbacks and owned pulses.
`python3 tools/check-tape-peaks.py` checks the real C++ publisher (67584 extrema,
worker-busy and frozen/live revisions, optional ports, instance isolation, RT heap=0)
and drives the Python widget with native `%f` replies. `tools/check-tape-widget.py`
checks six retained views at four sizes, all grids, idle rendering and lifecycle.
Roll replaces its mapped notes/commands with private instance data and 64 total LV2
monitors. Frozen event pages retain every note/CC (including the maximum 48384 events);
large histories load progressively, and sequencer export waits for a complete snapshot.
JACK transport, native Shift and Worker MIDI export work without a widget. As agreed,
other processors' MIDI Learn controls follow recorded CC only while Roll is shown;
CC always remain on its MIDI output. `tools/check-roll-engine.py` tests the real
transport/Undo/edit/slot/State paths, Worker SMF output, codec and RT heap, then drives
`tools/check-roll-widget.py` from the native publisher. Both widget and native checks
run in plugin tests and CI.
Pads replaces its mapped snapshot and widget WAV reader thread with private per-instance
storage, LV2 Worker waveform peak preparation (256 signed min/max extrema per pad) and
43 appended optional LV2 monitors (64 total output control ports, 96 bytes per guarded
page via hidden transient `#view_page`, plus always-live performance/hit/tempo monitors).
The widget inherits the host refresh loop (no background `after()` polling), retains
canvas items with zero idle cost, and cleans up hold timers, momentary FX and pending
exports on hide/change/destroy. `tools/check-pads-transport.py` tests the native LV2
publisher, worker peaks, optional ports, instance isolation, State exclusion, RT heap=0
and the live C->Python `%f` pipe; `tools/check-pads-widget.py` tests retained views,
idle rendering and lifecycle.

`python3 tools/check-denoise-widget.py` covers Denoise touch toggles (`LEARN`, `MODE`, `LISTEN`,
`BYPASS`), draggable gate threshold, retained spectrum/profile items, zero idle redraws, resize,
and visibility guards. All 16 Eka plugins now use standard LV2 monitors/controllers
with no `/dev/shm` mappings or widget background threads.

### Host limitation: first user bank

The current Tomita `zynthian_engine_jalv.create_user_bank()` opens the user's manifest before
ensuring its directory exists. A brand-new user bank can therefore fail before the first user
preset has been saved. This is a host issue; the package no longer creates user folders to hide it.
Existing user banks are preserved. Save a user preset first, then create additional banks.
