# Eka Denoise for Zynthian

**English** · [Русский](README.ru.md)

A **stereo spectral noise reducer & noise gate** for [Zynthian](https://zynthian.org), implemented as an **LV2 audio effect plugin** (stereo in, stereo out) plus an **interactive touch widget** (16-band live spectrum analyzer, learned noise profile curve, gate detector & GR meters with draggable threshold, and quick touch toggles) for the Zynthian touchscreen.

Made for four encoders: four clean knob pages covering spectral denoising, gate thresholds/timing, gate shaping, and output/monitoring.

- **URI**: `http://dmtry3.github.io/zynthian-eka/denoise`
- **Bundle**: `eka-denoise.lv2`
- **Category**: `lv2:GatePlugin` (Dynamics)

## Features

- **Noise Profile Learn:** capture stationary background noise over ~0.6 s (`Learn = On`), then freeze and subtract it with a stereo-linked decision-directed Wiener filter (`Reduction`, `Sensitivity`, `Smooth` with 3-bin frequency smoothing to suppress musical noise).
- **Adaptive Mode:** optional automatic noise floor tracking (`Profile = Adaptive`) for changing room/stage noise without eroding sustained notes.
- **Full Noise Gate:** `Thresh` (`-80..0 dB`), `Range` (`0..80 dB`, `0` disables gate), `Attack` (`0.1..100 ms`), `Release` (`10..1000 ms`), `Hold` (`0..500 ms`), `Hysteresis` (`0..18 dB`), and 2-pole sidechain `SC HPF` (`20..500 Hz`).
- **Noise Monitor & Latency Alignment:** listen to the removed noise residue (`Monitor = Noise`) or blend parallel `Mix` with exact 384-sample STFT dry-path delay alignment.
- **LV2 State:** saves and restores the 257-bin learned noise profile inside Zynthian snapshots and user presets.
- **Native Click-Free Bypass:** designated `lv2_enabled` (`lv2:enabled`) with ~10 ms crossfade.
- **Retained Touch Widget:** live 16-band spectrum bars + noise profile curve, gate `DET`/`GR` meters with draggable threshold and hysteresis zone, parameter readout strip, and 4 touch toggles (`LEARN`, `MANUAL/ADAPT`, `OUT/NOISE`, `ON/BYPASS`). Zero idle redraws.
- **6 Factory Presets** (*Factory* bank): `01 Init`, `02 Vocal & Mic Clean`, `03 Guitar Amp Gate`, `04 Room Hum Adaptive`, `05 Pure Gate`, and `06 Pure Spectral Denoise`.

## Screenshot

![Eka Denoise](docs/1-main.png)

*16-band live spectrum with learned noise profile curve, gate DET/GR meters with draggable threshold line and hysteresis band, parameter/gate status strip, and 4 touch toggles.*

## Installation

Requires Zynthian with `zyngui:widget` support (Tomita).
From an existing checkout of the monorepository:

```bash
cd /root/zynthian-eka
git pull
sudo make install-denoise
systemctl restart zynthian
```

Remove it with `sudo make uninstall-denoise` from the monorepository root.

## Controls

Four pages of 4 encoders:

| Page | Knob 1 | Knob 2 | Knob 3 | Knob 4 |
|---|---|---|---|---|
| **1. Denoise** | `Learn` (`Off/Learn`) | `Reduction` (`0..100 %`) | `Sensitivity` (`-12..+18 dB`) | `Smooth` (`0..100 %`) |
| **2. Gate** | `Thresh` (`-80..0 dB`) | `Range` (`0..80 dB`) | `Attack` (`0.1..100 ms`) | `Release` (`10..1000 ms`) |
| **3. Gate Shape** | `Hold` (`0..500 ms`) | `Hysteresis` (`0..18 dB`) | `SC HPF` (`20..500 Hz`) | `Profile` (`Manual/Adaptive`) |
| **4. Output** | `Monitor` (`Out/Noise`) | `Mix` (`0..100 %`) | `Out Gain` (`-12..+12 dB`) | `Enabled` (`Bypass/On`) |

## Build & Test

```bash
make denoise
make -C plugins/denoise test
SAN=1 ./plugins/denoise/scripts/test.sh
```
