# Eka Echo for Zynthian

**English** · [Русский](README.ru.md)

A **stereo & polyrhythmic live delay** for [Zynthian](https://zynthian.org), implemented as an **LV2 audio effect plugin** (stereo in, stereo out, LV2 `time:Position` BPM sync) plus an **interactive touch widget** (draggable L/R stereo tap map, loop HPF–LPF filter bar, IN/DUCK/OUT meters, and live Freeze/Trails/Bypass buttons) for the Zynthian touchscreen.

Made for four encoders: six clean knob pages covering time, mode/routing, loop tone, modulation/ducking, performance controls, and a dedicated live Effects page.

> Tested on: Zynthian **Vangelis** (stable 2610), Raspberry Pi 5, V5 kit, 800×480 touchscreen.
> Other versions/hardware are untested.

## Features

- **Independent L/R Delay (`5..2500 ms`) with BPM Sync:** smooth Hermite-interpolated tape-style repitch; in `Sync` mode locks to Zynthian's transport BPM (`1/64 .. 1 bar`, including triplets and dotted divisions).
- **4 Delay Characters (`Mode`):**
  1. `Clean` — transparent digital stereo delay.
  2. `Tape` — warm asymmetric saturation, DC blocker, organic wow/flutter drift, and critically-damped tape motor inertia for musical pitch glides when sweeping delay time.
  3. `BBD` — darker analog bucket-brigade repeats with smooth roll-off and compression.
  4. `Diff` — 4-stage decorrelated all-pass diffuser in the feedback loop for ambient clouds.
- **3 Stereo Routings:** `Stereo`, `PingPong`, and `Cross` feedback + continuous `Width` (`0..100%`).
- **Feedback Loop Shaping & Motion:** Butterworth `HPF` (`20..1000 Hz`) & `LPF` (`500..20000 Hz`), `Drive`, `Diffuse`, quadrature LFO `Mod Rate`/`Mod Depth`, and input-triggered `Duck` (`0..100%` up to `-24 dB` with adjustable `Duck Rel`).
- **Live Performance Controls:** lossless `Freeze`, dub-throw `Trails` (`Mute In`), `Output` trim, and click-free `Bypass`.
- **10 Factory Presets** (*Factory* bank): `Init Quarter`, `Dotted Eighth Edge`, `Warm Space Tape`, `Analog BBD Slap & Tail`, `Golden Ratio Ping-Pong`, `Ducking Lead Echo`, `Cloudy Diffused Wash`, `Dub Siren Throw`, `Polyrhythm 3 vs 4`, and `Infinite Freeze Pad`.
- **Real-time safe:** zero allocations in `run()`, denormal/NaN-safe, click-free parameter smoothing.

## Screenshots

| | |
|---|---|
| ![Main](docs/1-main.png) | ![FX](docs/2-perf.png) |
| **Main:** draggable L/R tap map with BPM-synced repeats, loop HPF–LPF bar, IN/DK/OUT meters and mode/freeze/trails buttons | **FX:** live `Time FX` / `Filter FX` X-Y pad, `Wash FX` slider with `0` reset, `LINK`, `HOLD / SNAP 0` and `ZERO 0` |

## Installation

Requires Zynthian with `zyngui:widget` support (Tomita).
From an existing checkout of the monorepository:

```bash
cd /root/zynthian-eka
git pull
sudo make install-echo
systemctl restart zynthian
```

Installation builds only this plugin and copies the complete bundle to
`/zynthian/zynthian-plugins/lv2/eka-echo.lv2/`. Its widget, factory presets and samples live
inside the bundle. Zynthian files and user data are left alone.
The host manages user presets and file selection.
Remove it with `sudo make uninstall-echo` from the monorepository root.
On first installation, refresh the LV2 plugin list and enable the plugin in webconf.

## Controls

Six pages of 4 encoders:

| Page | Knob 1 | Knob 2 | Knob 3 | Knob 4 |
|---|---|---|---|---|
| **1. Time** | `Time L` (`5..2500 ms`) | `Time R` (`5..2500 ms`) | `Feedback` (`0..110%`) | `Mix` (`0..100%`) |
| **2. Effects** | `Time FX` (`-100..+100%`, 0 = original) | `Time Link` (`Off / On`) | `Filter FX` (`-100..+100%`) | `Wash FX` (`0..100%`) + `FX Zero` (MIDI reset), `Time Smooth` (`0..100%`) |
| **3. Mode & Sync** | `Mode` (`Clean/Tape/BBD/Diff`) | `Routing` (`Stereo/PingPong/Cross`) | `Sync` (`Free / Sync`) | `Width` (`0..100%`) |
| **4. Tone** | `HPF` (`20..1000 Hz`) | `LPF` (`500..20000 Hz`) | `Drive` (`0..100%`) | `Diffuse` (`0..100%`) |
| **5. Motion** | `Mod Rate` (`0.05..8 Hz`) | `Mod Depth` (`0..100%`) | `Duck` (`0..100%`) | `Duck Rel` (`50..1000 ms`) |
| **6. Perform** | `Freeze` (`Off / On`) | `Trails` (`Send On / Mute In`) | `Output` (`-18..+12 dB`) | `Bypass` (`Off / On`) |

## Widget & Gestures

The host drives monitor reads and FX spring returns. Both views keep their canvas
items; unchanged data sends no drawing commands to Tk. Hiding the widget completes
active returns to zero while keeping HOLD values and Time Smooth unchanged.

- **Tap Map (top):** drag `L` (upper half) or `R` (lower half) left/right to set delay time (moves both channels proportionally when `LINK` is on; snaps to note divisions when `Sync` is on) and up/down to set `Feedback`; switches encoders to `Time`.
- **Loop Filter bar (middle):** drag left/right edges to adjust `HPF` / `LPF`; switches encoders to `Tone`.
- **Dedicated `FX` screen:** tap `FX` on the bottom bar to open the live **Effects** touch screen (and switch encoders to `Effects`) with a large **X-Y pad** (`X = TIME FX`, `-100..0..+100%`; `Y = FILTER FX`, resonant DJ-style down LPF / up HPF), bottom `WASH FX` slider with `0` reset and `SMOOTH` slider (`Time Smooth`, adjustable 2-pole `Time FX` modulation glide), `HOLD / SNAP 0` toggle (soft elastic spring-return to zero on release), `LINK / L ONLY`, and `ZERO 0` (soft reset to zero without losing original `Time L`/`Time R`; tap again while returning for instant zero).
- **Bottom 6 buttons:** tap `FX`, `ROUTE`, `SYNC`, `MODE`, `TRAILS` (Mute In), `FREEZE`; **long press `TRAILS`** toggles full `Bypass` and grays out the UI.

## Building & Testing on Linux / WSL

```bash
make -C plugins/echo                 # build LV2 bundle
make -C plugins/echo test            # DSP core, LV2 host and widget tests
SAN=1 make -C plugins/echo test      # with AddressSanitizer + UBSan
```

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). Changes: [CHANGELOG.md](CHANGELOG.md).
