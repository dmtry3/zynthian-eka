# Changelog — Eka Pulse

## 1.1.0 — 2026-12-10

- **10 new slot modes (30 total):**
  - `1: TIME`: `Pitch` (dual-tap Hann-windowed ±12 st rhythmic pitch shifter), `Reverse` (beat-synced reverse grain repeater), `Comb` (tuned Karplus/comb resonator).
  - `2: DRIVE & CRUSH`: `Rectify` (octave-up rectifier fuzz), `RingMod` (stereo detuned ring modulator).
  - `3: FILTER`: `Formant` (2-band `A→E→I→O→U` vowel filter), `HP 24` (24 dB/oct resonant HP with inter-stage saturation).
  - `4: GATE & SPACE`: `Haas` (rhythmic stereo micro-delay widener), `Tremolo` (smooth stereo tremolo with `0..180°` L/R phase offset), `Duck` (log-taper sidechain ducker).
- **Click-free DSP & sound quality:** fixed Live Pad release fade-out, added de-click crossfade to `Rpt 1/16` / `Rpt 1/8` pads and 1.5 ms envelope smoothing to `GateChop`, added anti-zipper smoothing to `Cutoff`, `Res`, `Drive`, `Tone`, `Low Split` (including Off↔On crossfade), `XY Pad` and `Gate+Pan`, added inter-stage saturation to `LP 24` / `HP 24`, and added seamless de-click crossfade on Scene `A–D` switches.
- **CPU optimization for Raspberry Pi 5:** hoisted block-invariant `powf`/`expf` math out of the sample loop, shared stereo filter trig between L/R, and skipped shape curve evaluation on bypassed slots.
- **Perform & Steps widget upgrades:** 4 XY Pad modes (`LP`, `HP`, `Crsh`, `Comb`) + `Hold` latch toggle, safe pad release on `<Unmap>`, fast-swipe step interpolation, single-level `Undo` button, and fixed `Rnd` (now includes `3x` triplets and valid `TIME: Chop` actions).
- **6 new factory presets (30 total)** showcasing the new modes.

## 1.0.1 — 2026-11-23

- Made step-shape buttons taller on the `Steps` tab for easier touch control.

## 1.0.0 — 2026-11-20

- **M0:** Plugin scaffold (`eka-pulse.lv2`, `eka_pulse.so`, `zynthian_widget_eka_pulse.py`), polyrhythmic 1..16-step shaper with 6 step shapes and 24 built-in patterns, `4: GATE & SPACE` slot, stereo-linked brickwall limiter, deterministic transport sync (halts when stopped, starts on beat 1).
- **M1:** `2: DRIVE & CRUSH` (Tube, ADAA Fold, Hard, Crush, Combo), `3: FILTER` (TPT SVF LP24/LP12/BP/HP/Morph/Notch + 4-stage stereo Phaser), Linkwitz-Riley 24 dB/oct `Low Split` crossover with `Low Duck`, `Flow` widget tab, dynamic per-slot encoder labels, and `Help` tab.
- **M2:** `1: TIME` slot on stereo ring buffer with 4-point Hermite interpolation and de-click crossfade (`Curve`, `Chop`, `Stutter`, `TapeStop` with tunable brake time), `Audio` / `MIDI` triggers, `Env → Depth` modulation, colored `TIME: Chop` action badges.
- **M3:** `Perform` tab with 3×3 momentary live pads, interactive XY Pad (`Cutoff` / `Depth`), 4 scenes (`A–D`) with `Store`, pedal scene switching (`Prev Scene` / `Next Scene`), and full LV2 State persistence.
- **M4:** 24 factory presets (`lv2/presets.ttl`), full preset load & audio verification in `test_plugin`, `README.md` / `README.ru.md`, monorepo `deploy-zynthian.sh` integration.
