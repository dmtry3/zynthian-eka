# Eka Press widget contract

This step changes the update lifecycle, idle rendering and canceled gestures.
The LV2 URI, symbols, ports, DSP and factory presets remain compatible.

- `update()` respects widget/screen visibility (`shown` / `zyngui_control.shown`)
  and throttles Jalv `get_monitors()` IPC to ~10 Hz (100 ms) normally and ~4 Hz
  (250 ms) while encoders are actively turned, redrawing parameter changes
  immediately without blocking on monitor IPC.
- Sample the 40-point input/output/GR history and peak decay about every 100 ms.
  Event and layout redraws use the current monitors without appending history.
- Keep the retained layout and per-element caches. An unchanged frame skips
  drawing even for a constant non-zero signal and GR; silence also stays idle.
- Reset frame caches when rebuilding the layout so unchanged data still fills
  the new scene. Preserve the final pending threshold/ratio drag on release.
- Clear GR history and hold immediately on bypass, including a bypass received
  on a history sampling tick. Input/output history continues normally.
- Keep the single 500 ms mode-hold gesture timer, cancel it on hide/destruction
  and reject a queued callback when the widget or its host screen is hidden.
  Preserve short mode taps, movement cancellation, delayed-release fallback,
  long-press bypass and all four footer toggles.

Validation: `python3 tools/check-press-widget.py` from the repository root checks
gestures, constant/silent history, all modes and toggles, retained live updates,
immediate control edits, monitor cadence, bypass GR reset, hidden updates,
layout invalidation/resize and canceled/queued hold callbacks.
CI runs the same check for both architectures. Other Eka widgets remain separate work.
