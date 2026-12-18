# Changelog

## 0.1.0 (2026-12-18)

- Initial release of **Eka Denoise** (`http://dmtry3.github.io/zynthian-eka/denoise`):
  - Stereo STFT (`N=512`, 75% overlap, COLA Hann window) spectral noise reducer with `Learn` stationary noise capture and `Adaptive` floor tracking.
  - Decision-directed Wiener filter with stereo linking, `Reduction`, `Sensitivity`, and temporal/frequency `Smooth`.
  - Full noise gate (`Thresh`, `Range`, `Attack`, `Release`, `Hold`, `Hysteresis`, 2-pole `SC HPF`).
  - Latency-aligned `Monitor = Noise` residue audition, dry/wet `Mix`, `Out Gain`, and click-free native `lv2_enabled` bypass.
  - LV2 State persistence for the 257-bin learned noise profile, 6 factory presets, and full DSP/LV2/widget test suite.
  - Interactive Zynthian touch widget (`zynthian_widget_eka_denoise.py`) in unified Eka Q-4/Press/Echo style with 16-band spectrum, profile curve, draggable gate threshold, info strip, and 4 touch buttons.
