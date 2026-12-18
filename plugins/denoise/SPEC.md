# Eka Denoise — Specification

## 1. Identity
- **Name (`doap:name`)**: `Eka Denoise`
- **Slug / folder**: `denoise` (`plugins/denoise/`)
- **LV2 URI**: `http://dmtry3.github.io/zynthian-eka/denoise`
- **Bundle / binary**: `eka-denoise.lv2` / `eka_denoise.so`
- **Zynthian widget**: `zynthian_widget_eka_denoise.py`
- **LV2 Category**: `lv2:GatePlugin` (Dynamics in Zynthian)
- **License**: `GPL-3.0-or-later`

## 2. I/O
- **Type**: Audio effect
- **Audio**: Stereo in (`in_l`, `in_r`) → Stereo out (`out_l`, `out_r`)
- **MIDI**: None
- **External sidechain**: None

## 3. Controls (LV2 input ports, 4 pages × 4)
1. **Denoise** (`g_denoise`)
   - `learn` (Learn): toggle `0=Off, 1=Learn`, default `0`
   - `amount` (Reduction): `0..100 %`, default `60`
   - `sensitivity` (Sensitivity): `-12..+18 dB`, default `0`
   - `smooth` (Smooth): `0..100 %`, default `40`
2. **Gate** (`g_gate`)
   - `gate_thresh` (Thresh): `-80..0 dB`, default `-45`
   - `gate_range` (Range): `0..80 dB`, default `30`
   - `gate_attack` (Attack): `0.1..100 ms` (log), default `2`
   - `gate_release` (Release): `10..1000 ms` (log), default `120`
3. **Gate Shape** (`g_shape`)
   - `gate_hold` (Hold): `0..500 ms`, default `40`
   - `gate_hyst` (Hysteresis): `0..18 dB`, default `4`
   - `sc_hpf` (SC HPF): `20..500 Hz` (log), default `80`
   - `mode` (Profile): enum `0=Manual, 1=Adaptive`, default `0`
4. **Output** (`g_output`)
   - `listen` (Monitor): enum `0=Out, 1=Noise`, default `0`
   - `mix` (Mix): `0..100 %`, default `100`
   - `out_gain` (Out Gain): `-12..+12 dB`, default `0`
   - `lv2_enabled` (Enabled, `lv2:designation lv2:enabled`): toggle `0=Bypass, 1=On`, default `1`

## 4. Outputs for Visualization (37 monitor ports)
- `denoise_gr_db` (`0..48 dB`): average spectral noise reduction
- `gate_gr_db` (`0..80 dB`): current gate gain reduction
- `gate_state` (`0..2`): `0=Closed, 1=Hold, 2=Open`
- `det_db` (`-80..0 dB`): gate detector level (post SC HPF)
- `profile_ready` (`0..1`): `0=empty`, `0..1=learning progress`, `1=ready`
- `spec_0 .. spec_15` (`-90..0 dB`): 16 log-spaced live spectrum bands (~40 Hz – 16 kHz)
- `prof_0 .. prof_15` (`-90..0 dB`): 16 log-spaced learned noise profile bands

## 5. DSP Algorithm
- **Signal chain**: `Input → STFT Spectral Denoiser → Gate → Monitor (Out/Noise) → Mix (delay-aligned) → Out Gain → Smooth Bypass (~10 ms)`
- **STFT**: `N = 512`, 75% overlap (`hop = 128`), Hann window (COLA), built-in radix-2 FFT, zero allocations in `run()`. Dry signal is delay-aligned by STFT latency (`N - hop = 384` samples) for phase-accurate `Mix` and `Monitor: Noise` (`dry - wet`).
- **Learn**: rising edge `learn 0 → 1` resets and accumulates noise power spectrum (257 bins, mean + peak margin) over ~0.5–1 s (`profile_ready` ramps `0 → 1`). Falling edge freezes profile.
- **Spectral gain**: stereo-linked decision-directed Wiener filter; `sensitivity` offsets noise floor, `amount` sets floor attenuation (up to −36 dB), `smooth` controls temporal `α` and 3-bin frequency smoothing (suppresses musical noise).
- **Adaptive mode (`mode = 1`)**: slowly tracks noise floor during quiet frames/bins without eroding sustained notes.
- **Gate**: 2-pole `sc_hpf` on stereo max → level `det_db` → state machine `Closed / Hold / Open` with `gate_thresh`, `gate_hyst`, `gate_hold`, exponential `gate_attack` / `gate_release`, attenuation up to `gate_range` dB, stereo-linked.

## 6. State & Factory Presets
- **LV2 State**: saves/restores the 257-bin learned noise profile + `profile_ready` flag (serialized as compact `atom:String`) in Zynthian snapshots and user presets.
- **Factory presets (`Factory` bank)**:
  1. `01 Init`
  2. `02 Vocal & Mic Clean`
  3. `03 Guitar Amp Gate`
  4. `04 Room Hum Adaptive`
  5. `05 Pure Gate`
  6. `06 Pure Spectral Denoise`

## 7. Zynthian Widget (no native X11 GUI)
- Full-height Zynthian widget (`zynthian_widget_eka_denoise.py`), matching Eka visual style.
- **Left/main area**: 16-band live spectrum bars + learned noise profile curve (offset by `Sensitivity`), profile status badge (`EMPTY` / `LEARNING` / `LEARNED` / `ADAPTIVE`) and average spectral reduction (`DN -X.X dB`).
- **Right column**: Gate detector meter (`det_db`) with draggable `Thresh` line + hysteresis band, gate `GR` meter and state badge (`OPEN` / `HOLD` / `CLOSED`).
- **Footer buttons (touch)**: `LEARN`, `MODE` (`MANUAL`/`ADAPT`), `MON` (`OUT`/`NOISE`), `BYPASS` (`ON`/`BYP`).
- **Performance**: retained Tk canvas items, zero idle redraws, throttled monitor polling (~10 Hz normal, ~4 Hz while turning encoders), silent when hidden.

## 8. Integration & Verification
- Standard `zynthian-eka` layout: `Makefile`, `scripts/{build,install,uninstall,test,gen_ttl}.sh/.py`, `src/` (C++ DSP + LV2 wrapper), `lv2/`, `ui/`, `test/`, `docs/`, `README.md`, `README.ru.md`, `LICENSE`.
- Bundle finalized with `tools/bundle.py`, validated with `tools/check-bundles.py`, DSP unit tests + headless widget test `tools/check-denoise-widget.py`.
