# Eka Echo widget contract

This step changes display performance and animation scheduling. The LV2 URI,
symbols, ports, DSP, factory presets and existing gestures remain compatible.

- The host owns `update()` and monitor requests. Use the existing LV2 output
  monitors; no extra polling, threads or animation timers.
- Allocate 388 canvas items for Main and FX once, including all 48 stereo history
  columns, 16 taps per stereo channel and 18 ping-pong taps. Reuse them across
  routing changes, view switches, live telemetry and resizes; hide unused items.
- Send coordinates / appearance to Tk only when changed. Skip drawing entirely
  when the display state is unchanged.
- Sample peak holds and wet-envelope history about every 80 ms. Touch redraws
  and FX spring animation must not add extra history samples.
- Advance the existing elastic spring in `refresh_gui()` using elapsed time.
  An encoder / MIDI edit retains ownership of its parameter. Completing a return
  must not change base delay times or Time Smooth.
- On hide or destruction, complete active returns to zero and discard animation
  state. Preserve held FX values; a SNAP 0 drag released by hiding returns to zero.
- Preserve time / feedback dragging, linked delays, free / synced divisions,
  loop filter dragging, XY / Wash / Smooth controls, per-slider and global resets,
  mode / routing selection, Freeze, Trails and the long-press Bypass gesture.

Validation: `python3 tools/check-echo-widget.py` from the repository root checks
gestures, fixed item counts, idle frames, history, all modes, resize, visible /
hidden host updates, elastic overshoot, external edits and return completion.
CI runs the same check for both architectures. Other Eka widgets remain separate work.
