# Eka Tape for Zynthian

**English** · [Русский](README.ru.md)

A **live audio looper** for [Zynthian](https://zynthian.org), as an **LV2 audio-effect plugin**, made for the stage:
parts of stereo tracks, played with the feet from a MIDI footswitch, with **on-screen widgets** for the Zynthian
touch UI (Loop, Mixer, Speed, settings). Smooth sound and stability come before new features: every change of the
sound goes through a fade or a crossfade.

> Tested on: Zynthian **Vangelis** (stable 2610), Raspberry Pi 5 (8 GB), V5 kit, 800x480 touch screen.
> Other versions/hardware are untested.

## Features

- **Parts x tracks:** 4 parts of 4 stereo tracks (or 2 x 2, 6 x 6). One part plays, the others wait.
- **Record, overdub, undo, redo** without a limit on layers; RPO or ROP record order; Free or Quantize mode, a fixed
  length per track (1–16 bars) or free; count-in and a signal threshold to start recording.
- **Parts:** **Lock** marks the tracks that go on into the next empty part, in the same phase, without a gap;
  a recorded part starts from its beginning. Part changes and mutes are quantized (now, beat, bar, end of loop).
- **Tempo from Zynthian:** in Quantize the tracks follow tempo changes smoothly like tape and stay on the beat.
- **Speed and pitch per track:** speed 0.5x–2x like tape (free, semitones or octaves, with glide) and **pitch**
  ±12 semitones without changing the tempo (Signalsmith Stretch).
- **Mixer:** level, pan (stereo or split L/R per track), mute, master with a soft limiter, peak meters.
- **Mute, Reverse, Reset** with smooth fades; hold Reset to clear everything.
- **Non-destructive Trim:** long-press a recorded track on the Loop screen to open the Trim window and adjust loop
  start and end markers (`FREE`, `BEAT`, or `BAR` snap); trim boundaries are saved in sessions.
- **Sessions:** a Zynthian preset saves the whole looper with its sound (24-bit WAV), in the background,
  without stopping the loops.
- **Footswitch:** every function is a controller on a knob page, so it maps by Zynthian's MIDI learn; the plugin
  tells a tap from a hold itself.
- **Touch widgets:** Loop (the waves of the tracks, parts, tempo bar, visual metronome), Trim, Mixer, Speed, settings.

## Screenshots

| | |
|---|---|
| ![Loop](docs/1-loops.png) | ![Mixer](docs/2-mixer.png) |
| **Loop:** two recorded tracks, the tempo bar and the parts | **Mixer:** level, pan, ST / M, the master with the limiter |

## Installation

Requires Zynthian with `zyngui:widget` support (Tomita).
From an existing checkout of the monorepository:

```bash
cd /root/zynthian-eka
git pull
sudo make install-tape
systemctl restart zynthian
```

Installation builds only this plugin and copies the complete bundle to
`/zynthian/zynthian-plugins/lv2/eka-tape.lv2/`. Its widget, factory presets and samples live
inside the bundle. Zynthian files and user data are left alone.
The host manages user presets and file selection.
Remove it with `sudo make uninstall-tape` from the monorepository root.
On first installation, refresh the LV2 plugin list and enable the plugin in webconf.

## Controls

Zynthian's processor bypass crossfades to the unprocessed stereo input in about 10 ms.
The looper keeps playing and recording internally: bypass silences its contribution, without stopping it.
Older presets without the new control default to inline.

The settings live on the widget. The knob pages are there for the footswitch and other MIDI controllers:

| Page | 1 | 2 | 3 | 4 |
|---|---|---|---|---|
| **Record** | Rec / Dub | Undo (hold: Redo) | Redo | Reset (hold 1 s: everything) |
| **Track** | Mute | Reverse | Lock | Next track (hold: previous) |
| **Navigate** | Previous track | Next part (hold: previous) | Previous part | Play / Stop |
| **Screens** | Loop widget | Mixer widget | | |
| **Mix** | Track level | Track pan | Master | Track speed |

The action controllers react to 0 → 1, so footswitch buttons must be **momentary** (127 pressed, 0 released).
Hold is 500 ms, full Reset 1 s; both can be changed on the settings screen.

**A song with parts:**
1. Part 1: record a beat on track 1 and a bass on track 2. Lock track 1.
2. Next part: on the bar line an empty part 2 starts, the beat goes on, the bass fades. Record chords on track 2.
3. Hold Next part: back to part 1, beat and bass. Next part again: beat and chords.

## Building and testing (any Linux)

```bash
make            # build/eka-tape.lv2
make test       # the core offline: tracks, layers, parts, crossfades, speed, sessions; the LV2 wrapper
```

## How it works

- `core/`: the sound engine in C++ without LV2 (tested as normal programs); one buffer per track for playback,
  so the load does not grow with overdubs; layers are cut from a memory pool reserved at start.
- `lv2/`: the LV2 wrapper; tempo and position come from Zynthian through `time:Position`.
- `widget/`: the widgets (Python, Tkinter).

## License

GPL-3.0-or-later, see [LICENSE](LICENSE). Pitch uses Signalsmith Stretch (MIT), see
[THIRD_PARTY.md](THIRD_PARTY.md). Changes: [CHANGELOG.md](CHANGELOG.md).

Waveforms use standard LV2 monitor pages. All original 512-column extrema and layer colours are retained; after opening Loop or Trim, waveforms and layers appear progressively. Playback, recording and sessions work without the widget.
