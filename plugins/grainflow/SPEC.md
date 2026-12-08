# Eka Grain Flow widget contract

This step changes display performance and profile timing. The LV2 URI, symbols,
ports, DSP, presets and existing gestures remain compatible.

- `update()` respects widget/screen visibility (`shown` / `zyngui_control.shown`)
  and throttles Jalv `get_monitors()` IPC to ~10 Hz (100 ms) normally and ~4 Hz
  (250 ms) while encoders or touch drags are active, redrawing parameter changes
  immediately without blocking on monitor IPC.
- LV2 telemetry outputs (`active`, LFO-modulated `min_offset`, `peak`,
  `record_peak`, `env`, `lfo1..2`, `freeze_phase`, `grain1..16`,
  `grain_pitch1..16`) are throttled to ~10 Hz (100 ms), quantized, and
  diff-gated in `eka_grainflow.c` so Jalv is never flooded at audio block rate.
- Keep stream tabs, header, bottom bar and Mod panel items retained across
  parameter and telemetry updates (zero canvas delete/recreate churn during
  dragging or LFO modulation). Draw the 96-column level profile as a single
  polygon rather than 96 individual lines.
- Touch drags throttle IPC and redraws to ~30 Hz (`DRAG_INTERVAL = 0.033` s)
  and flush any pending drag position on release.
- Host refreshes sample the 96-column profile at Buffer / 96 seconds per column.
  Event/layout redraws do not sample it. Initialize the clock on the first sample;
  after a long gap, discard elapsed columns beyond the visible buffer and catch
  up once rather than replaying process uptime over later frames.
- Preserve full Freeze, partial Freeze amount and looping capture/record peaks.
- Preserve selected-stream face synchronization, preset load handling, stream
  selection/enable, Grain/Flow/Out pages, buffer/shape/sync, Freeze gestures,
  modulation cells, LFO controls and the envelope panel.

Validation: `python3 tools/check-grainflow-widget.py` from the repository root checks
existing synchronization/gestures plus idle/static data, retained headers/markers,
profile timing/catch-up, freeze/loop capture, Mod views, cache lifetime, resize
and hidden host updates. CI runs the same check for both architectures.
Other Eka widgets and their shared-memory transports remain separate work.
