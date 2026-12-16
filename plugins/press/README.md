# Eka Press for Zynthian

**English** · [Русский](README.ru.md)

A **single-band live compressor** for [Zynthian](https://zynthian.org), implemented as an **LV2 audio effect plugin** (stereo in, stereo out) plus a **touch widget** (interactive transfer curve, scrolling level & gain-reduction timeline, IN/GR/OUT peak meters, and one-tap mode/toggle buttons) for the Zynthian touchscreen.

Made for four encoders: four clean knob pages covering dynamics, envelope, sidechain and color.

> Tested on: Zynthian **Vangelis** (stable 2610), Raspberry Pi 5, V5 kit, 800×480 touchscreen.
> Other versions/hardware are untested.

## Features

- **Four compressor characters (`Mode`):**
  1. `Clean` — transparent VCA (hybrid RMS+Peak detector, predictable gain reduction).
  2. `Opto` — optical style (smooth attack, two-stage program-dependent release, soft knee).
  3. `Punch` — fast FET peak detector with snappy bite and subtle harmonic density proportional to gain reduction.
  4. `Glue` — cohesive bus VCA for gluing loops after *Eka Tape* or a full mix.
- **Core dynamics:** `Threshold` (`-60..0 dB`), `Ratio` (`1:1..20:1`, `20:1` acts as `∞:1` limiter), `Attack` (`0.1..100 ms`), `Release` (`10..1500 ms`) with `Auto Release`, and quadratic soft `Knee` (`0..18 dB`).
- **Internal & External sidechain:** optional stereo external sidechain inputs (`Sidechain Left / Right`, `lv2:isSideChain`) with clickless `SC Src` (`Int / Ext`) switch, 2nd-order Butterworth band-pass pre-filter (`SC HPF` `20..500 Hz` + `SC LPF` `100..20000 Hz`), `SC Gain` (`-12..+24 dB`), `Stereo Link` (`0..100%`, from Dual Mono to full stereo linking), and `SC Listen` audition.
- **Color & output:** analog `Drive` (`0..100%`, asymmetric saturation with DC blocker and gain compensation), `Makeup` (`-12..+24 dB`) + `Auto Makeup`, parallel `Mix` (`0..100%`), smooth `-0.3 dBFS` `Soft Clip` ceiling, and `Output` trim (`-24..+12 dB`).
- **11 Factory Presets** (*Factory* bank): `Init`, `Guitar & Mic Leveler`, `Acoustic Sparkle`, `Opto Vocal & Flute`, `Synth Punch`, `Bass Lock`, `Tape Bus Glue`, `NY Parallel Crush`, `Warm Analog Squeeze`, `Brickwall Limiter`, and `Sidechain Duck`.
- **Real-time safe:** zero allocations in `run()`, denormal/NaN-safe, click-free parameter smoothing.

## Screenshot

![Eka Press](docs/1-main.png)

*Left: interactive Transfer Curve (`Threshold` / `Ratio`) with live operating point and mode header. Center: scrolling Input/Output/Gain-Reduction timeline. Right: IN / GR / OUT vertical meters with peak hold. Bottom: compact parameter strip and 5-button touch bar.*

## Installation

Requires Zynthian with `zyngui:widget` support (Tomita).
From an existing checkout of the monorepository:

```bash
cd /root/zynthian-eka
git pull
sudo make install-press
systemctl restart zynthian
```

Installation builds only this plugin and copies the complete bundle to
`/zynthian/zynthian-plugins/lv2/eka-press.lv2/`. Its widget, factory presets and samples live
inside the bundle. Zynthian files and user data are left alone.
The host manages user presets and file selection.
Remove it with `sudo make uninstall-press` from the monorepository root.
On first installation, refresh the LV2 plugin list and enable the plugin in webconf.

## Controls

Four pages of 4 encoders:

| Page | Knob 1 | Knob 2 | Knob 3 | Knob 4 |
|---|---|---|---|---|
| **1. Main** | `Thresh` (`-60..0 dB`) | `Ratio` (`1:1..20:1`) | `Makeup` (`-12..+24 dB`) | `Mix` (`0..100%`) |
| **2. Envelope** | `Attack` (`0.1..100 ms`) | `Release` (`10..1500 ms`) | `Knee` (`0..18 dB`) | `Mode` (`Clean/Opto/Punch/Glue`) |
| **3a. Sidechain Filter** | `SC Src` (`Int / Ext`) | `SC HPF` (`20..500 Hz`) | `SC LPF` (`100..20k Hz`) | `SC Gain` (`-12..+24 dB`) |
| **3b. Sidechain Det.** | `Link` (`0..100%`) | `Auto Rel` (`Off / On`) | `SC Lstn` (`Off / On`) | — |
| **4. Color** | `Drive` (`0..100%`) | `AutoGain` (`Off / On`) | `SoftClip` (`Off / On`) | `Output` (`-24..+12 dB`) |

## Widget & Gestures

The host owns monitor requests and visible/hidden updates, including during knob
turns. History samples about every 100 ms; touch redraws do not add samples.
Constant signals and silence stop redrawing once history settles. Bypass clears
the gain-reduction history immediately. Hiding the widget cancels a pending mode hold.

- **Transfer Curve (left):** drag horizontally to set `Threshold`, vertically to set `Ratio`.
- **Sidechain tab (`SC ▸` / `◂ MAIN`):** tap `SC ▸` on the status bar to open the dedicated pre-filter page with an interactive frequency-response graph (drag horizontally for `SC HPF` / `SC LPF`, vertically for `SC Gain`), `SC Peak` meter with `Threshold` marker, `GR` meter, and one-tap filter presets (`FULL`, `KICK`, `NO SUB`).
- **Bottom 6 buttons:** tap `AUTO REL`, `AUTO GAIN`, `EXT SC`, `SC LSTN`, `SOFT CLIP` to toggle; tap the 6th colored mode button to cycle `CLEAN → OPTO → PUNCH → GLUE`, or **long-press** it (0.5 s) to toggle clickless **Bypass** (the whole widget turns grey).

## Building & Testing on Linux / WSL

```bash
make -C plugins/press                 # build LV2 bundle
make -C plugins/press test            # DSP core, LV2 host and widget tests
SAN=1 make -C plugins/press test      # with AddressSanitizer + UBSan
```

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). Changes: [CHANGELOG.md](CHANGELOG.md).
