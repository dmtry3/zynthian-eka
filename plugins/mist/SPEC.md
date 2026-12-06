# Eka Mist widget rendering contract

This step changes display performance and touch cleanup. Preserve the LV2 URI,
symbols, existing ports, DSP, presets, sample loading and existing six tabs/gestures.

- `update()` respects widget/screen visibility (`shown` / `zyngui_control.shown`)
  and throttles Jalv `get_monitors()` IPC to ~10 Hz (100 ms) normally and ~4 Hz
  (250 ms) while encoders are actively turned, redrawing parameter changes
  immediately without blocking on monitor IPC. While waveform pages are actively
  loading/paging, monitor polling stays fast (~32 ms host ticks). Retain
  static/dynamic drawing layers until resize/tab change; hide unused mode
  variants. Update changed coordinates/options only. Do not query Canvas colors
  or force idle Tk processing in the refresh loop.
- Retain the waveform canvas image through gain/file changes; rebuild its pixels
  only when required. Preserve gain-drag throttling, trim controls and normalization.
- Keep grain/playhead lines, pitch notes and live filter markers through silence;
  a filter rebuild must hide a marker that became inactive. Preserve drawing order
  when a layer changes its shape or number of items.
- Preserve page links, Grain/Voice buttons, Pitch/Filter controls and both modulation
  grids. Hiding or changing processor cancels drags/double-tap history. Hidden touch
  callbacks and host updates do nothing.

## Worker-to-widget waveform protocol

- Sample loading prepares 1024 stereo min/max bins in the existing LV2 Worker
  (`gs_sample_load`; State restore loads them outside `run` too). The widget opens
  no files and starts no threads. Rendering, trim, gain and Normalize keep their
  existing controls and cached image.
- Append optional output ports 59..91: `wave_a`, `wave_scale`, `wave1..30`, `wave_b`.
  Existing port indices/symbols and all musical parameter URIs remain unchanged.
  Total output control ports: 64.
- Transient hidden `#wave_page` requests 0..34 through a Zynthian controller. It is
  excluded from plugin State. Thirty packed min/max pairs per page encode two signed
  12-bit values (bias/scale 2047) in an exactly represented 24-bit float integer.
  A separate sample scale preserves float-file amplitudes above 0 dBFS.
- Matching start/end tokens contain `(generation18 << 6) | page`. Sample swaps and
  restores change the generation; the requested page stays fixed until the next
  controller request. The widget copies the asynchronous monitor dictionary before
  checking tokens, validates whole pages and discards stale/malformed responses.
- Host refreshes assemble 35 pages; a completed waveform stops making requests.
  Eight visible stale replies cause a controller resend. Hide pauses acquisition;
  there is no separate polling loop. A file/generation change starts a fresh transfer;
  processor changes discard the previous monitor dictionary and waveform.
- Publication in `run` copies at most 30 prepared values and guards; no allocation,
  file access or waveform calculation. Old hosts may leave all new outputs unconnected.
- Acquisition usually takes about one second at the host's ~32 ms refresh interval.
  Existing presets/snapshots restore normally; reload the processor for new binary/ports.

Validation: `tools/check-mist-widget.py` covers retained views/gestures plus paged
replies, retries, reloads, missing/corrupt fields and generation wrap. Native
`tools/check-mist-waveform.py` checks the real worker and LV2 wrapper (6144 extrema,
silence/mono/stereo/short/float files, stale loads, empty/error, optional ports and
RT heap=0). Both run via `make test` and ARM64/x86_64 CI; `SAN=1` enables ASan/UBSan.

Publication marks both guard ports busy (-1) before changing payload, uses release
fences on ARM and commits matching tokens afterward. Widgets reject busy tokens.
