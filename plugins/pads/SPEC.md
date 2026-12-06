# Eka Pads LV2 widget contract

Preserve the URI, all existing port indices/symbols (0..76), musical State,
16-pad sampler, 8-scene polyrhythmic sequencer, Aux 1..4 sends, Auto-Slice,
Play performance mode and gestures. No new dependencies.

- Replace the `/dev/shm` mapped snapshot with private per-instance storage and
  43 appended optional LV2 output control ports (indices 77..119, 64 total
  output control ports). Old hosts may leave all new outputs disconnected.
- Always-live monitors (`out_data_seq`, `out_wave_seq`, `out_hit_pack`,
  `out_live_flags`, `out_live_seq2`, `out_bpm`, `out_bar_phase`) deliver live
  performance flags, MIDI hits, sequencer status and tempo with zero paging
  latency.
- Guarded paged payload (`out_view_a/b` with `-1` busy marker and release
  fences, `out_view_req`, `out_view_meta`, and 32 packed 24-bit words = 96
  bytes per page) transfers Header (2 pages), per-pad `EpPadParams` (2 pages
  per pad), per-scene `EpScene` (27 pages per scene) and 256-column signed
  8-bit waveform peaks (6 pages per pad).
- Waveform peaks (`int8_t peaks[512]`) are precomputed inside `ep_sample_load()`
  in the LV2 Worker thread; the widget never opens audio files or spawns threads.
  Auto-Slice transient detection uses those same LV2 worker peaks.
- A hidden transient `#view_page` patch parameter selects the requested page
  and is excluded from LV2 State. Idle synced views send no controller writes.
- Discrete live monitors (`out_sel_pad`, `out_seq_step`, `out_seq_scene`,
  `out_seq_pend`, `out_data_seq`, `out_wave_seq`, `out_hit_pack`,
  `out_live_flags`, `out_live_seq2`) are written immediately on change
  (diff-gated), while continuous telemetry (`out_pad_lvl1..16`,
  `out_pad_playhead`, `out_bar_phase`, `out_bpm`) is throttled to ~25 Hz
  (40 ms, max-accumulated for pad levels) and quantized before diff-gated writes.
- `update()` respects widget/screen visibility (`shown` / `zyngui_control.shown`)
  and throttles Jalv `get_monitors()` IPC to ~10 Hz (100 ms) normally and ~4 Hz
  (250 ms) while encoders are actively turned (redrawing parameter changes
  immediately without blocking on monitor IPC), while keeping fast polling
  (25 ms) whenever paged view requests are actively loading. The widget uses no
  background `after()` timer, retains Tk canvas items across frames with zero Tk
  calls on idle frames, and cancels hold timers, momentary FX and pending
  sequencer exports on `hide`, `destroy` or processor changes.

Validation: `tools/check-pads-transport.py` (native LV2 transport, worker
peaks, optional ports, instance isolation, State exclusion, RT heap=0, ASan/UBSan
and live C->Python `%f` pipe), `tools/check-pads-widget.py` (retained canvas,
zero idle cost across all tabs/popups/sizes, torn-packet rejection and lifecycle),
plus existing `plugins/pads/test/` checks and CI bundle validation.
