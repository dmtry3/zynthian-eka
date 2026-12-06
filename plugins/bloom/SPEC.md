# Eka Bloom widget and transport contract

Preserve the LV2 URI, existing symbols/ports, arpeggiator parameters, presets and
note history. Transport behavior follows the explicit decision below.

- `update()` respects widget/screen visibility (`shown` / `zyngui_control.shown`)
  and throttles Jalv `get_monitors()` IPC to ~10 Hz (100 ms) normally and ~4 Hz
  (250 ms) while encoders are actively turned, redrawing parameter/page changes
  immediately without blocking on monitor IPC. Retain all four views' Canvas items
  until size/view changes. Hide unused topology variants and keep caches bounded.
  Cache complete unchanged frames; write changed coordinates/options only.
- Preserve five lane editors, interpolated swipes, polyrhythm, ratchets/drift, roll
  history/window, Scale keyboard/degrees, Latch, performance pads and XY.
- Release owned pads/XY on hide/unmap/processor change/destroy. Preserve external
  changes to FX/Density/Dynamics. Ignore hidden touch callbacks.
- Clear cached monitor/history data when changing processor. The widget owns no
  memory mappings or transport timers.

## UI-independent transport and LV2 history

User decision: Bloom follows the common JACK/LV2 transport. Stopping only sequencer
scenes while JACK remains rolling keeps Bloom playing. Remove all `/dev/shm` files,
UI beat feedback, libseq access and background timers.

- Before the first transport start, retain free-running arpeggiation. Actual
  `time:Position` stop releases notes, freezes the roll clock and disables Latch in
  the DSP. Restart begins at step one. Held physical keys remain available.
- Latch input ports are never written by the DSP. A stop override lasts until the
  input changes; output metadata lets the visible widget align the Latch controller
  once per stop, without a delayed reply undoing the next user gesture. After show
  or processor changes, wait for a fresh publication before aligning the control.
- Keep a private 512-note ring and frozen backfill per instance. Matching note-offs
  use a private channel/note index, including notes older than 16 newer entries.
  Prefault storage in instantiate. No allocation, I/O, locks or logging in `run`.
- Append optional outputs 49..95 (47 fields); total output controls: 64. Existing
  indices/symbols and musical State stay unchanged. `#roll_cursor` is a hidden,
  transient patch parameter: -2 captures history, -1 follows the latest 16 notes,
  0..65535 requests a frozen page by note ID; it is excluded from plugin State.
- `roll_a/b` bracket the page with a publication sequence (8 bits) and first note ID
  (16 bits). `roll_head` packs source head (16), mode (2), timeline epoch (4), stop
  override and actual Latch flags. `roll_clock` wraps at 64 four-bar windows.
- `roll_meta` packs meter (4), held count (6) and final two held keys (14).
  `roll_held1..10` each pack three 7-bit notes: all 32 held keys survive transfer.
  `roll_on1..16` encode starts relative to the current four-bar window; paired
  `roll_note1..16` pack note (7), velocity (7), duration (10; 1023 means open).
  Closed-note duration quantization stays under one pixel in an 800px four-bar view.
- The widget copies/validates guarded monitor replies and alternates live tail
  pages with frozen backfill, retaining at most 512 notes. It retries only on host
  ticks, resets on show/timeline/meter changes and unwraps the rolling clock.
  Unchanged packets skip history decoding; Steps/Play ignore roll-clock traffic.
  Scale reads current held/sounding notes from live metadata without backfilling.
  Initial backfill takes about two seconds. At high densities the newest live
  page stays visible while older notes arrive; MIDI generation is unaffected.

Validation: `tools/check-bloom-widget.py` exercises views, gestures, guarded replies,
full history/held-key decoding and absence of timers/private I/O. Native
`tools/check-bloom-transport.py` checks JACK/free transport, Latch without UI,
per-instance history, 512-entry snapshots, ID wrap and RT heap=0, then drives the
real C publisher into the Python widget over test-only pipes using jalv
`%f` formatting, including 16-beat meters and clock wrapping. `make test` and
ARM64/x86_64 CI run it; `SAN=1` enables ASan/UBSan.

Publication throttles roll updates to ~25 Hz (`lround(rate * 0.04)`), flushing
immediately when `roll_head`, `roll_meta`, `roll_held*` or page cursor changes,
and diff-gates all roll, `step_count` and `dev1..16` outputs so paused/idle blocks
never increment `roll_seq` or rewrite unchanged ports. Publication marks both guard
ports busy (-1) before changing payload, uses release fences on ARM and commits
matching tokens afterward. Widgets reject busy tokens.
