# Eka Fold widget contract

This step updates rendering and lifecycle handling. Preserve the LV2 URI, symbols,
DSP, presets, eight tabs, knob-page links and existing touch controls.

- `update()` respects widget/screen visibility (`shown` / `zyngui_control.shown`)
  and throttles Jalv `get_monitors()` IPC to ~10 Hz (100 ms) normally and ~4 Hz
  (250 ms) while encoders are actively turned, redrawing parameter changes
  immediately without blocking on monitor IPC. No extra polling loop.
- Retain parameter-dependent drawing layers and live items until resize/tab change.
  Reuse each layer's ordered items; hide unused mode variants and restore them when
  needed. Keep variants with different shapes/options separate, and preserve draw
  order. Repeated mode cycles must keep the item count bounded.
- Send only changed coordinates/options. Static frames make no Canvas calls;
  unchanged source descriptions and curves skip calculation. Preserve the 150 ms
  curve throttle and finish a deferred redraw on later host ticks.
- Keep note text, output/vactrol/delay bars, Mod/FG marks and voice slots through
  note-on/off and silence. Hide finished marks even during a parameter redraw.
- Preserve source, pitch/fine, routes, Gate/FG/Delay/Play buttons, sliders, matrix
  depth and double-tap resets. Cancel drags/double-tap history on hide or processor
  change; ignore hidden touch callbacks.

Validation: `tools/check-fold-widget.py` tests all tabs, four sizes, live/silent
transitions, bounded mode variants, gestures and host visibility without Tk.
`tools/check-fold-widget-preview.py` preserves the existing optional real-Tk/formula
checks (needs a display; `--show` opens its demo). Both run via `make test`.
CI runs the headless check on ARM64 and x86_64. Other Eka widgets remain separate work.
