# Eka Space widget contract

This step changes display performance only. The LV2 URI, symbols, ports, DSP,
factory presets and touch gestures remain compatible with the existing plugin.

- The host owns `update()` and monitor requests. Read existing LV2 output monitors
  in `refresh_gui()`; no additional polling, threads or timers.
- Allocate 95 named canvas items for Stage and FX once, including optional cloud,
  trail, satellite, correlation fill, air shading and XY decorations.
- Reuse all items through view switches, mode changes, live telemetry and resizes;
  hide unused items. Send only changed geometry and appearance to Tk.
- Skip drawing entirely when the display state is unchanged. Constant telemetry
  and a settled trail must produce no canvas commands.
- Sample peak holds and the 28-position motion trail about every 80 ms. Touch
  redraws must not add extra trail points.
- Keep stage position / width dragging, double-tap reset, Bass Mono / Side HPF /
  Air edits, mode / shape / sync / audition buttons, Safe / Bypass, XY / Spin,
  HOLD / SNAP 0 and per-slider / global / MIDI resets.

Validation: `python3 tools/check-space-widget.py` from the repository root checks
gestures, fixed item counts, idle frames, trail sampling, all modes and shapes,
audition / sync / bypass combinations, resize and the host's visible / hidden
update lifecycle. CI runs the same check for both architectures.
Other Eka widgets and their shared-memory transports remain separate work.
