# Eka Grain Flow widget contract

This step changes display performance and profile timing. The LV2 URI, symbols,
ports, DSP, presets and existing gestures remain compatible.

- The host owns `update()`, monitor requests and visibility. Read the existing
  output monitors without an additional polling loop.
- Keep stream tabs and header items through selection, Freeze and active-grain
  count changes. Rebuild them only with the containing layout/view.
- Level columns, grains, offsets and LFO/Env markers send changed coordinates or
  appearance only. An unchanged level profile skips column calculations too.
  Drop cached marker IDs when rebuilding the Mod panel to keep caches bounded.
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
