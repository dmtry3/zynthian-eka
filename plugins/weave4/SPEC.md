# Eka Weave-4 widget contract

This step updates rendering and deferred page binding. Preserve the LV2 URI,
symbols, DSP, presets, scene banks, display name and legacy widget class alias.

- `update()` respects widget/screen visibility (`shown` / `zyngui_control.shown`)
  and throttles Jalv `get_monitors()` IPC to ~10 Hz (100 ms) normally and ~4 Hz
  (250 ms) while encoders are actively turned, redrawing parameter changes
  immediately without blocking on monitor IPC. No extra polling loop.
- Retain existing canvas items. Cache coordinates/options and the raised voice;
  static frames make no Canvas calls. Rebuild only when size, map view or the time
  horizon changes. Cache Tone response calculation separately from telemetry.
- Preserve stereo/time/tone maps, tails, tracking and MIDI/Scale labels, selected
  voice controls, On/Solo, tone flags, scene snapshot/store/recall and page binding.
- Deferred `after_idle` work binds controller pages only; it is not a polling loop.
  Cancel it on hide/destroy/processor change. Ignore callbacks received while hidden
  and resume a pending page bind on show. Ignore hidden touch callbacks.
- Processor changes discard touch/Store ownership before rebinding controllers.

Validation: `tools/check-weave4-widget.py` exercises all seven pages at four sizes,
static/changed telemetry, gestures, scene snapshots and the page/visibility lifecycle.
The plugin's `make test` and ARM64/x86_64 CI run the same headless check.
