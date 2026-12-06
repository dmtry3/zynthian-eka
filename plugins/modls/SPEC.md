# Eka Modls widget contract

This step changes the update lifecycle and idle frame handling. The LV2 URI,
symbols, ports, DSP, factory presets and existing gestures remain compatible.

- `update()` respects widget/screen visibility (`shown` / `zyngui_control.shown`)
  and throttles Jalv `get_monitors()` IPC to ~10 Hz (100 ms) normally and ~4 Hz
  (250 ms) while encoders are actively turned or touch-dragged, redrawing
  parameter changes immediately without blocking on monitor IPC.
- Sample peak holds and the 40-point LFO trail about every 100 ms from existing
  LV2 output monitors. Touch redraws use cached telemetry and do not add samples.
- Redraw controller changes immediately using the latest telemetry. Skip all
  rendering layers when the display state, held levels and trail are unchanged.
- Preserve existing retained scene/layer rendering: telemetry and parameter
  updates reuse canvas items. Layout/view changes construct the relevant scene;
  engine changes construct its topology. Scene invalidation must bypass the frame
  cache even if controls and telemetry are unchanged.
- Keep scope rate/depth dragging, its final pending drag on release, tone/OverMod
  controls, engine/shape/sync selection, Freeze, Uber/Bypass, XY/Rate FX,
  HOLD/SNAP 0 and per-slider/global/MIDI resets.

Validation: `python3 tools/check-modls-widget.py` from the repository root checks
gestures, idle layers, immediate knob edits, monitor cadence, all six engines and
both views, retained live updates, trail sampling, resize/invalidation and hidden
control changes. CI runs the same check for both architectures.
Other Eka widgets and their shared-memory transports remain separate work.
