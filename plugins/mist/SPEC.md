# Eka Mist widget rendering contract

This step changes display performance and touch cleanup. Preserve the LV2 URI,
symbols, ports, DSP, presets, sample loading and existing six tabs/gestures.

- Inherit the host update loop and monitor requests. Retain static/dynamic drawing
  layers until resize/tab change; hide unused mode variants. Update changed
  coordinates/options only. Do not query Canvas colors or force idle Tk processing
  in the refresh loop.
- Retain the waveform canvas image through gain/file changes; rebuild its pixels
  only when required. Preserve gain-drag throttling, trim controls and normalization.
- Keep grain/playhead lines, pitch notes and live filter markers through silence;
  a filter rebuild must hide a marker that became inactive. Preserve drawing order
  when a layer changes its shape or number of items.
- Preserve page links, Grain/Voice buttons, Pitch/Filter controls and both modulation
  grids. Hiding or changing processor cancels drags/double-tap history. Hidden touch
  callbacks and host updates do nothing.

Remaining conformance work: waveform peaks still come from the existing background
file-reader thread. Moving their production into the plugin's LV2 Worker and exposing
suitable bounded monitor data is a separate protocol/DSP step. This change does not
complete the skill's no-widget-thread/file-I/O requirement.

Validation: `python3 tools/check-mist-widget.py`, also run by `make test` and CI on
ARM64/x86_64. Covers all tabs, four sizes, idle/moving/silent data, retained images,
buttons, stale filter marks and host/touch lifecycle without Tk or file reads.
