# Eka Q-4 widget contract

This step changes display performance only. The LV2 URI, symbols, ports, DSP,
factory presets and touch gestures stay compatible with the existing plugin.

- `update()` respects widget/screen visibility (`shown` / `zyngui_control.shown`)
  and throttles Jalv `get_monitors()` IPC to ~10 Hz (100 ms) normally and ~4 Hz
  (250 ms) while encoders are actively turned, redrawing parameter changes
  immediately without blocking on monitor IPC. `refresh_gui()` reads the input
  controllers and the existing 24 spectrum / two peak output monitors.
- The first draw creates 75 named canvas items, including hidden selected-curve,
  solo-ring and badge items. Later frames and resizes reuse the same items.
- Send coordinates and appearance to Tk only when they change. When the display
  state is unchanged, send no canvas commands.
- Cache the response curves until controls, selected band or graph geometry change.
  Spectrum and meter updates do not recalculate the EQ response.
- Keep the existing spectrum / peak decay cadence (about 80 ms). Falling spectrum
  bins stop at their target, without overshoot and repeated redraws.
- Preserve graph and Q dragging, page selection, type cycling, solo, band on/off,
  double-tap resets and the short/long AUTO gestures.

Validation: `python3 tools/check-q4-widget.py` from the repository root checks
gestures, fixed item counts, idle frames, telemetry, decay, filter modes, resize
and the host's visible/hidden update lifecycle. CI runs it for both architectures.

Other Eka widgets and their shared-memory transports remain separate work.
