# Eka Tape LV2 widget contract

Preserve the URI, all existing port indices/symbols, musical parameters, audio,
sessions, gestures and the six-track/512-column waveform with eight layer colours.

- Replace the mapped peak file with private per-instance storage. Existing worker
  peak generation and bounded live updates remain unchanged.
- Append 64 optional output controls: guarded metadata, six source revisions and
  50 packed 24-bit values (150 bytes per page). Each requested waveform is captured
  consistently outside concurrent worker publication and transferred in seven pages.
  Sum, overdub, recording and individual layers retain all signed 8-bit extrema.
- A separate hidden transient `#peak_page` patch parameter selects track, waveform
  and page. Do not add it to musical State or shift existing parameter indices.
- The widget respects widget/screen visibility (`shown` / `zyngui_control.shown`)
  and throttles Jalv `get_monitors()` IPC to ~10 Hz (100 ms) normally and ~4 Hz
  (250 ms) while encoders are actively turned (redrawing parameter changes
  immediately without blocking on monitor IPC), while keeping fast polling (25 ms)
  during active peak-page acquisition or live recording/overdubbing. Copy and
  validate monitor packets, assemble only matching captures, prioritise
  recording/overdub and sum previews, and fetch layer colours progressively.
  Completed unchanged waves send no requests. Large sets of layer waveforms take
  longer to acquire; audio is independent of UI.
- Keep retained Canvas/image rendering. Hide/change/destroy cancel touch holds,
  finish owned momentary commands and reject stale callbacks. No polling timer,
  file access, mappings or threads in the widget.
- Capture/publication is bounded and allocation-free in run; retry busy worker
  snapshots on a later audio block, never spin or wait. Guards use a busy marker
  and release fences. Old hosts may leave all new outputs disconnected.

Validation: exact codec/revision/part/worker-busy and optional-port native tests,
widget views/gestures/idle/lifecycle tests, existing plugin/core/session checks,
ASan/UBSan, ARM compilation/tests and CI packaging.
