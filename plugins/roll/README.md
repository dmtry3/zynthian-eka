# Eka Roll for Zynthian

**English** · [Русский](README.ru.md)

Demo video: https://www.youtube.com/watch?v=ChqsykTJQ88

A MIDI looper for [Zynthian](https://zynthian.org) implemented as an **LV2 MIDI-tool plugin** that sits inside a
chain, plus an optional **on-screen widget** (piano roll, layers, slots) for the Zynthian touch UI.

It records and overdubs notes and controller moves, stays locked to the Zynthian transport (JACK/LV2), and can export
a loop to a Standard MIDI File and straight into a `zynseq` pattern.

> Tested on: Zynthian **Vangelis** (stable 2610), Raspberry Pi 5, V5 kit, 800x480 touch screen.
> Other versions/hardware are untested.

## Features

- **Transport-locked looping.** The loop runs only while the Zynthian transport (JACK/LV2) is playing and follows
  tempo changes. Recording starts/stops on a beat/bar/loop boundary (*Launch*), so the first beat always matches.
- **Rec / Overdub / Play / Stop** with up to **8 layers**, per-layer mute, delete, undo/redo.
- **Fixed or free length** (Free, 1, 2, 4, 8, 16 bars); fixed length stops recording automatically.
- **Smart timing.** Notes played slightly before the downbeat while armed are recorded at the start of the bar.
  Notes pressed just before the loop end during overdub are placed at the loop start (no micro-notes).
- **Controllers on a shared lane.** CC, pitch bend and aftertouch are stored on a single lane (not per layer).
  Touching a knob mutes that controller's playback and overwrites its old data while you move it; after 0.5 s of
  inactivity playback resumes.
- **Quantize** (1/4 ... 1/32, strength, starts/ends/both) applied to the layers you pick on screen. Undoable.
- **Edit.** Half / Double loop, **per-layer transposition**, **shift a layer in time** (steps of 1/4 ... 1/64),
  **delete a note by tapping it** on the piano roll. All undoable.
- **16 slots** on disk, picked by touch; auto-load of the selected slot when a Zynthian snapshot is restored.
- **Export** to a `.mid` file and into a `zynseq` pattern (4 steps per beat) with one button.
- **Touch widget.** State, progress, beat/layer indicators; piano roll with bars, notes and a CC lane (Edit page);
  layer selector (Quantize page); slot map (Slots page).
- Live MIDI always passes through; the plugin never blocks your playing.

## Screenshots

| | |
|---|---|
| ![Loop](docs/1-loop.png) | ![Layers](docs/2-layers.png) |
| **Loop:** state, beats, the layer strip and the piano roll with the playhead | **Layers:** pick a layer to mute or delete |
| ![Timing](docs/3-timing.png) | ![Quantize](docs/4-quantize.png) |
| **Timing:** length, launch, Half / Double | **Quantize:** the grid drawn over the roll, the layers to quantize |
| ![Edit](docs/5-edit.png) | ![Slots](docs/6-slots.png) |
| **Edit:** transpose / shift a layer, tap a note to delete it | **Slots:** tap a slot, then Load / Save / Delete / Export |

## Requirements

- Zynthian with JACK/LV2 transport and tempo support.
- `gcc`, `pkg-config`, and LV2 headers (`lv2-dev` or installed from source).
- In the chain's MIDI settings, **"Route CC" must be enabled**, otherwise Zynthian does not pass CC to the chain.

## Installation

Requires Zynthian with `zyngui:widget` support (Tomita).
From an existing checkout of the monorepository:

```bash
cd /root/zynthian-eka
git pull
sudo make install-roll
systemctl restart zynthian
```

Installation builds only this plugin and copies the complete bundle to
`/zynthian/zynthian-plugins/lv2/eka-roll.lv2/`. Its widget, factory presets and samples live
inside the bundle. Zynthian files and user data are left alone.
The host manages user presets and file selection.
Remove it with `sudo make uninstall-roll` from the monorepository root.
On first installation, refresh the LV2 plugin list and enable the plugin in webconf.

## Controls

Controls are grouped into pages (4 controllers per page, matching the 4 zynpots).
All buttons are toggle-type: any change counts as a press.

| Page | Control | Description |
|---|---|---|
| **Loop** | Rec/Dub | Empty: arm recording. Recording: arm stop. Playing: overdub on/off |
| | Play/Stop | Mute / unmute the loop (position keeps running) |
| | Undo/Redo | Turn the knob and back right away (or tap / short push): undo the last action (overdub pass with its notes and CC, Quantize, Half, Double, Transpose), several steps back. Turn it and leave it 0.5 s (or bold touch / push): redo what was undone, in order; the knob returns by itself. Long touch / push (>2 s): Zynthian controller options / MIDI learn. A new overdub or edit clears what could be redone; Clear, Delete layer and loading a slot clear the history. Every Undo/Redo shows what it did at the bottom of the screen |
| | Clear | Erase everything (press twice) |
| **Layers** | Layer | Selects layer for Mute / Delete |
| | L Mute | Mute/unmute selected layer |
| | L Delete | Delete selected layer (press twice) |
| **Timing** | Length | Free, 1, 2, 4, 8, 16 bars |
| | Launch | Beat / Bar / Loop: when recording and play start |
| | Half / Double | Halve / double the loop (also affects the CC lane) |
| **Quantize** | Grid | Off, 1/4, 1/8, 1/16, 1/32 |
| | Strength | 0-100 % |
| | Target | Starts / Ends / Both |
| | Apply | Quantize the layers selected on the widget |
| **Edit** | Layer | Layer to transpose / shift (its notes can be deleted by touch) |
| | Transpose | Semitones to add (-12...+12) |
| | Shift | Move the layer in time: each click = the step picked on the slider that appears on the widget (1/4, 1/8, 1/16, 1/32, 1/64; slide a finger along it). Right = later, left = earlier; steps can be mixed. Notes that pass the loop end come in at the start |
| | Apply | Applies Transpose and Shift to the layer (one Undo step); the knobs return to 0, the slider goes away. Shift is not possible during an overdub |
| **Slots** | Load | Load the slot tapped on the widget (load happens at loop end) |
| | Save | Save to the tapped slot |
| | Delete | Delete the tapped slot's file (press twice) |
| | Export | `.mid` file + `zynseq` pattern |

When the common JACK transport starts, the loop plays from its first bar.

A second Undo/Redo within 0.3 s is ignored (touch screens sometimes report one tap twice).

Stopping only sequencer scenes while JACK keeps rolling does not pause or restart Roll. The plugin follows standard LV2 `time:Position` without a widget heartbeat.

Half, Double, Apply (both) and Export react only to the press (the release of a momentary pedal is ignored), so
they can be mapped to hardware buttons.

### Widget

- All pages: state (EMPTY, ARM REC, REC, OVERDUB, PLAY, STOP, ...), bars/BPM, loop progress, beat blocks, layers
  (each layer has its own colour), messages and confirmations.
- Every page except Slots: piano roll (its frame is there before anything is recorded, as long as Length) with bars/beats, coloured layers and a CC lane underneath; the beat blocks and
  the layer strip on top (tap a layer to select it).
- **Quantize:** the layer strip chooses which layers are quantized (tap to toggle); the chosen grid is drawn in blue
  over the notes (brighter for a moment after it changes).
- **Edit:** white preview outline for the pending transposition and shift; the Shift slider under the layer name
  (with the pending amount, e.g. `+3/16`); tap a note of the selected layer to delete it (Undo brings it back).
- **Slots:** 16-cell map of occupied slots; tap a slot to select it (filled light green). The selected slot is an LV2
  parameter, so Zynthian snapshots keep it.

Loop history loads progressively; large loops show progress. Wait for a fresh view before editing notes.

## Export

MIDI files export in LV2 Worker without the widget. Pattern export needs the open
widget and waits for the complete frozen loop snapshot; large loops take longer.

- `.mid`: `/zynthian/zynthian-my-data/capture/eka_roll_YYYYMMDD_HHMMSS_*.mid` (unmuted layers, transposition
  applied, tempo and time signature included).
- Pattern: if the sequencer cell of the chain (current phrase x chain's MIDI channel) is playing, its pattern is
  overwritten; otherwise the first empty pattern is filled and assigned to that cell if it is free.
  4 steps per beat; sub-step timing is kept with note offsets (`EXPORT_USE_OFFSET` in the widget); CC moves become
  ramps. Edit the constants at the top of `ui/zynthian_widget_eka_roll.py` to change this.

## Limitations

- Needs a running transport. Stopping/relocating the transport or changing tempo during the *first* recording
  cancels that recording.
- Played-back CC also drive Zynthian MIDI-learn bindings (synth and effect parameters, on-screen knobs). This is done by the widget, so it works only while the Eka Roll widget is open. An echo guard prevents feedback loops.
- Capacity: 8 layers x 4000 events, 16384 controller events.
- Snapshots store control values only; loop data lives in slots (the selected slot is auto-loaded on restore).
  Snapshots saved before 0.9 don't remember the slot: tap it once on the Slots page and save the snapshot again.
- Loop timing is tied to the transport position at the moment of recording.

## Troubleshooting

| Problem | Check |
|---|---|
| Plugin not listed | `lv2ls \| grep zynthian-eka/roll`, restart Zynthian |
| CC are not recorded | Enable *Route CC* in the chain; check with `jack_midi_dump` on the chain's router output |
| No widget | Widget is declared in the installed bundle manifest; `journalctl -u zynthian \| grep -i widget` |
| Piano roll is empty | Wait for the LV2 history transfer; reload the processor after updating its ports. |
| Loop does not play | The transport must be running (press Play in zynseq) |

## How it works

- `src/eka_roll.c`: the whole engine. Time is kept in ticks (960 per beat) and slaved to the JACK transport via
  `time:Position`. Playback is sample-accurate inside each audio block.
- Slot files and MIDI exports are written/read by LV2 Worker (never in the audio thread).
- The widget receives exact frozen loop pages and live state through LV2 output ports
  (Zynthian "monitors"). Commands use hidden LV2 patch controllers; no mapped files or widget polling.

## Building manually

```bash
./scripts/build.sh        # output in build/eka-roll.lv2
```

## License

GPL-3.0-or-later, see [LICENSE](LICENSE). Changes: [CHANGELOG.md](CHANGELOG.md).
