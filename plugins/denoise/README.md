# Eka Denoise

Stereo spectral noise reducer and noise gate LV2 plugin for Zynthian.

- **URI**: `http://dmtry3.github.io/zynthian-eka/denoise`
- **Bundle**: `eka-denoise.lv2`
- **Category**: `lv2:GatePlugin` (Dynamics)

## Features
- **Noise Profile Learn**: capture stationary background noise over ~0.6 s (`Learn = On`), then freeze and subtract it with a stereo-linked decision-directed Wiener filter (`Reduction`, `Sensitivity`, `Smooth`).
- **Adaptive Mode**: optional automatic noise floor tracking (`Profile = Adaptive`) for changing room noise.
- **Noise Gate**: full-featured gate (`Thresh`, `Range`, `Attack`, `Release`, `Hold`, `Hysteresis`, `SC HPF`).
- **Noise Monitor**: listen to the removed noise residue (`Monitor = Noise`) with exact STFT latency alignment.
- **LV2 State**: saves and restores the learned noise profile inside Zynthian snapshots.
- **Zynthian Widget**: live 16-band spectrum + noise profile curve, gate detector with draggable threshold, and touch toggles (`LEARN`, `MANUAL/ADAPT`, `OUT/NOISE`, `ON/BYP`).

## Build & Test
```bash
make denoise
make -C plugins/denoise test
SAN=1 ./plugins/denoise/scripts/test.sh
```
