# Eka Prism widget contract

This step changes display performance and animation scheduling. The LV2 URI,
symbols, ports, DSP, factory presets and existing gestures remain compatible.

- `update()` respects widget/screen visibility (`shown` / `zyngui_control.shown`)
  and throttles Jalv `get_monitors()` IPC to ~10 Hz (100 ms) normally and ~4 Hz
  (250 ms) while encoders are actively turned, redrawing parameter changes and
  active FX springs immediately without blocking on monitor IPC.
- Sample existing monitors and peak decay about every 100 ms. Event redraws may
  raise a held peak but do not add extra decay steps.
- Keep the latest displayed effective cutoffs/morphs between samples. Use the
  existing local preview for parameter edits, then reconcile with fresh host data;
  do not alternate host positions and estimates on otherwise unchanged ticks.
- Skip unchanged frames. Cache response points by filter/combination parameters
  and graph geometry; meter changes must not recalculate unchanged responses.
  Meter writes update only changed geometry/colour. Preserve retained scene items.
- Advance the existing elastic spring from `refresh_gui()` using elapsed time.
  Preserve external-edit ownership and do not reset FX Smooth or base filter values.
- On hide/destruction, complete active returns to zero and clear pending drags;
  preserve HOLD values. A SNAP 0 drag canceled by hiding returns to zero.
- Preserve A/B selection, model/routing/link/phase controls, node and morph edits,
  double-tap resets, XY/Scream/Smooth, HOLD/SNAP 0 and per-slider/global/MIDI resets.

Validation: `python3 tools/check-prism-widget.py` from the repository root checks
gestures, idle/response caches, stable previews, all A/B model/route/link combinations,
retained live updates, resize, host visibility and FX returns/ownership/completion.
CI runs the same check for both architectures. Other Eka widgets remain separate work.
