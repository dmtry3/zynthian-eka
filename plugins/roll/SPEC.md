# Eka Roll LV2 widget contract

Preserve the URI, existing symbols/indices, musical State, recording, layers,
editing, slots and export features. No new dependencies.

User decision: use common JACK/LV2 transport by default, with an optional independent
Free transport mode (`#sync`: 0 = JACK, 1 = Free) that ignores JACK Start/Stop while
keeping host BPM/meter. Decouple from the bar grid via `launch = 0` (Free), `#grid`
(0 = Bars, 1 = Free: immediate start/stop, hides bar grid and metronome, displays
duration in seconds) and `#rec_trig` (0 = Button, 1 = 1st Note). All three settings are
persisted in LV2 State and edited via a top-right gear icon Settings overlay (Eka Tape
style). All widget views use full height. Recorded slots show 24x8 mini piano-roll
thumbnails computed by the LV2 Worker during `scan_slots` and transferred via optional
monitor pages `4990..4992` (version advertised in live metadata word `v[42]`).
Stopping only sequencer scenes while JACK continues running does not stop Roll. Remove
the zynseq heartbeat; MIDI/audio behaviour must not depend on showing the widget.

Replace mapped snapshot/commands with private per-instance storage and
bounded paged LV2 monitor/controller exchange; retain exact event data and edits.
Widget refresh belongs to the host, with retained Canvas items and no own polling,
file readers or threads. CC following uses the explicit user decision below. MIDI file export belongs in the existing worker;
explicit sequencer export is a user action, not transport polling.

## Agreed CC behaviour and implemented protocol

User decision: Roll always emits recorded CC on its MIDI output. MIDI Learn controls
in other processors follow those CC only while the widget is open. Showing the widget
establishes a new CC baseline; it does not replay cached controller changes.

- Private per-instance snapshot/export buffers and command state replace mapped files.
  All existing port indices 0..47 remain. Append 53 optional monitors, for 64 total.
- `view_a/b` bracket packets with a busy marker and publication sequence. Request,
  capture ID, current source version, byte size and 47 packed 24-bit words carry exact
  little-endian event data, 141 bytes per page. No notes or CC are dropped for export.
- Hidden transient `#view_page`: -2 selects live CC/Shift/export metadata, -1 reads
  the immutable export snapshot, -3..-65538 capture a fresh view with a widget nonce,
  and 0..5000 read frozen pages. Capture IDs prevent mixing snapshots.
- CC mode carries all 32 latest entries, a used mask and 6-bit update ages. Alternate
  CC mode with every fourth history packet; idle views stay in CC mode without
  repeated controller writes. A 100-note snapshot takes about half a second; a
  completely full 32000-note/16384-CC snapshot can take about three minutes. Show
  progress, keep playing, and never export partial data into the sequencer.
- Transient `#ui_*` patch parameters carry exact touch arguments and context; action
  controllers synchronously return to zero. Do not persist these in plugin State.
  Stale snapshot coordinates cannot add/delete notes in a changed loop; refresh first.
- Shift accumulation and Apply live in the DSP; the widget only selects step size
  and previews the pending shift. Default step remains 1/16 without a widget.
- Slots and MIDI file export use LV2 Worker, including the initial slot scan. No own
  worker thread/semaphore or file I/O in run. MIDI export applies mute, transpose,
  velocity and exact timing to a frozen snapshot, independently of any widget.
  Explicit sequencer export uses that same snapshot through Zynthian's existing API
  while shown. Hidden widgets do not later replay old export requests.
- Retain all Canvas items in `dyn`/`roll` groups. Skip unchanged frames, preserve
  drawing order, and cancel owned Undo pulses, drags and deferred layout on hide,
  destroy or processor changes. `update()` enforces visibility guards and throttles
  Jalv monitor IPC (10 Hz idle, 4 Hz while turning knobs with immediate redraws, and
  40 Hz while paged view transfers are in flight) without own timers or threads.

Validation: `tools/check-roll-engine.py` promotes the existing Undo/Redo/edit/slot/
State regression checks and adds native Shift, JACK stop/start, guarded snapshots,
all 48384 events byte-for-byte, stale edits, transient State exclusion, Worker MIDI
export and zero RT heap calls. It parses the actual MIDI file and feeds the actual
C publisher to `tools/check-roll-widget.py` for views/idle/CC/export/lifecycle tests.
ASan/UBSan, ARM compilation/tests and CI packaging run the same public checks.
