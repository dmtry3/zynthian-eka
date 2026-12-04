# Changelog

## 1.1.0 — 2026-12-04

- Major ÜberMod-class DSP and feature upgrade (100% backward-compatible LV2 URI and port indices `0..36`):
  - **Stage 1 DSP core:** upgraded `Uber` to decorrelated forward-spaced multi-tap clouds (eliminating `0.5 ms` tap floor-clamping), replaced feedback cross-blend with energy-preserving orthogonal stereo rotation, rebuilt the 4-stage stereo all-pass diffuser with Hermite interpolation, independent quadrature modulation and flat-magnitude `g` control, upgraded tone filters to 12 dB/oct Cytomic SVF, added tape pre/de-emphasis saturation with exact 0 dB small-signal unity gain, removed dry sub-bass leak at 100% wet, smoothed TZF polarity transitions, and expanded `Barber` to 6 all-pass stages per voice with ARM-fast Padé `tan`.
  - **Stage 2 capabilities (additive pages `Space` & `Mod 2`, ports `37..44`):** added `Tap Slope` (`-100%` Reverse/Swell .. `0%` Flat .. `+100%` Decay), `Diff Size`, `FB Mode` (`Stereo / PingPong / Matrix / Invert`), `Delay Sync` (`Free / x4 / x16 / BPM Sync` with 2.6 s buffer), independent `Fast Rate` / `Fast Depth` LFO, `Tap Mode` (`2 / 8 / 16 / 32-Tap` with ARM-fast phasor tables), `Character` (`Clean / Tape / BBD / Lo-Fi`), and 6 new factory presets (`15..20`).
  - **Stage 3 widget & docs:** updated `Uber` live visualizer for 16 retained tap dots reflecting `Tap Slope`, `Tap Mode`, and `Diff Size`, plus synced/extended delay, `FB Mode`, and `Character` indicators.

## 1.0.1 — 2026-11-26

- Fixed UI lag on Zynthian:
  - Replaced full `canvas.delete("all")` redraws in `ui/zynthian_widget_eka_modls.py` with retained-mode canvas items updated in-place via fine-grained dirty-checking.
  - Removed heavy Tkinter `smooth=True` Bezier spline tessellation on LFO trail and Phaser/Barber curves and optimized Phaser/Barber Gaussian evaluation.
  - Added knob/drag-active Jalv monitor IPC backoff so encoder turns redraw immediately without stalling on monitor polling.
  - Throttled `<B1-Motion>` touch drags, guarded redundant `zctrl.set_value()` / `zyngui_control.select()` calls, and decoupled touch redraws from telemetry trail stepping.

## 1.0.0 — 2026-11-26

- Initial release of **Eka Modls** (`http://dmtry3.github.io/zynthian-eka/modls`), a 6-engine musical-to-extreme "Uber Mod" modulation LV2 effect for Zynthian.
- Six distinct DSP algorithms: `Chorus` (dual-tap BBD), `Tri-Mod` (3-phase ensemble), `Flanger` (true through-zero tape flanger), `Phaser` (4..12-stage bilinear all-pass cascade), `Barber` (infinite Shepard barberpole phaser), and `Uber` (8-tap diffused cloud matrix).
- Tempo-synced modulation engine with 6 shapes (`Sine`, `Tri`, `Exp`, `S&H`, `Chaos`, `Env`), bipolar `Env Mod`, `OverMod` (musical → audio-rate FM/chaos), `Diffuse`, `Drive`, `Low Cut` / `High Cut`, `LFO Freeze`, and click-free `Bypass`.
- Interactive 800×480 Tkinter touch widget (`Main` live topology/LFO visualizer + `Tone & OverMod` strip + dedicated `Live FX` X-Y pad with `HOLD / SNAP 0` and `ZERO 0`).
- 14 factory presets (7 musical classics + 7 extreme/Über sound design).
- Full C DSP test suite, LV2 host smoke test, headless widget check, and ASan/UBSan verification.
