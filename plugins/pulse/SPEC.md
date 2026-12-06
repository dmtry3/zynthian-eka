# Eka Pulse widget contract

This step changes display performance and momentary touch cleanup. Existing LV2
URI, port symbols, DSP, presets and layout stay compatible.

- `update()` respects widget/screen visibility (`shown` / `zyngui_control.shown`)
  and throttles Jalv `get_monitors()` IPC to ~10 Hz (100 ms) normally and ~4 Hz
  (250 ms) while encoders are actively turned, redrawing parameter changes
  immediately without blocking on monitor IPC. Touch scene/slot actions request a
  prompt monitor refresh. No additional polling loop or timer; live values come
  from the existing output monitors.
- Reuse slot cards, tabs and scene/action buttons through parameter and scene
  changes. Rebuild the canvas only on resize/view changes; Help text may rebuild
  on a selected-slot change. Write only changed coordinates and options.
- Static history skips geometry calculations. Peak sampling occurs on host ticks,
  at most once per 64 ms, with one current sample after a long gap. Event/layout
  redraws do not sample history or move its clock.
- Preserve throttled curve calculation, local step-edit grace, face synchronization,
  scene store/recall/clear, Chop actions, pads, XY and Flow gestures.
- Release momentary pads/XY on hide, destroy or processor replacement. Restore
  the bypass pad's saved Mix only while Mix is still zero; clear a held Live Pad
  only while it still matches the touch. Preserve external edits. Ignore hidden
  touch callbacks; the host skips hidden monitor requests and rendering.

Validation: `python3 tools/check-pulse-widget.py`, also run by the plugin test
script and CI on ARM64/x86_64. Other Eka widgets and their shared-memory transports
remain separate work.
