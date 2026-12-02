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
- The widget inherits the host's refresh cadence (no background `after()` timer
  or custom `update()` throttle), retains Tk canvas items across frames with
  zero Tk calls on idle frames, and cancels hold timers, momentary FX and
  pending sequencer exports on `hide`, `destroy` or processor changes.

Validation: `tools/check-pads-transport.py` (native LV2 transport, worker
peaks, optional ports, instance isolation, State exclusion, RT heap=0, ASan/UBSan
and live C->Python `%f` pipe), `tools/check-pads-widget.py` (retained canvas,
zero idle cost across all tabs/popups/sizes, torn-packet rejection and lifecycle),
plus existing `plugins/pads/test/` checks and CI bundle validation.
