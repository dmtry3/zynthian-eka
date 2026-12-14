# Eka Pads for Zynthian

**English** · [Русский](README.ru.md)

A **16-pad drum sampler, modulation engine, and polyrhythmic scene sequencer** for [Zynthian](https://zynthian.org), implemented as an **LV2 instrument plugin** (MIDI in, main stereo out + 4 stereo Aux sends, LV2 `time:Position` transport sync) plus a **5-tab touch widget** (`Play`, `Pads`, `Mod`, `Seq`, `Kit`) designed for live finger-drumming with pad controllers like **M-VAVE SMC-PAD Pocket** over Bluetooth MIDI.

Made for four encoders: **Auto-Select** follows the last hit pad and keeps Zynthian's 4 physical encoders synced to that pad across seven clean knob pages without value jumps.

> Tested on: Zynthian **Vangelis** (stable 2610), Raspberry Pi 5, V5 kit, 800×480 touchscreen.
> Other versions/hardware are untested.

## Features

- **16 independent pads (4×4 grid)** with async background sample loading (`libsndfile`: `WAV`, `FLAC`, `AIFF`, `OGG`, `MP3`) via LV2 Worker, quick `< / >` sample stepping, `Load Folder Kit`, and a built-in 16-sample factory drum kit (`samples/`).
- **Per-pad DSP engine:**
  - Anti-aliased windowed sinc `Pitch` (`±24 st`), exponential `Attack` (`0..500 ms`), `Decay` (`0..100%`), bipolar DJ `Filter` (`LP` / Open / `HP`) with resonance `Reso` (`0..100%`), `Level`.
  - `Start` / `End` waveform trim, 5 playback modes (`One-Shot`, `Gate`, `Rev Shot`, `Rev Gate`, `Loop`), transient `Punch` (`-100..+100%`), `Drive` (soft saturation + bitcrush).
  - `Pan`, `Vel Sens`, 4 click-free `Choke` groups (2 ms fade), bipolar `Width` (`-100..+100%`, all-pass + dual-Haas stereo enhancer), `Mute`, `Solo`, pad `Link` (`Layer` / `Round-Robin`), **Auto-Slice** (4/8/16 grid or transient detection), and **Copy / Swap Pad**.
  - **Master `Bus Glue` compressor (`0..100%`)** ahead of the soft limiter.
- **Dedicated `Play` Performance Tab:**
  - **Choke Group Mute / Solo (`G1..G4` + `All On`):** click-free live stem muting (short tap) and soloing (long press) for Choke Groups `1..4` with activity meters, independent of per-pad mutes.
  - **Direct `Note Repeat` (`Off | 1/8 | 1/16 | 16T | 1/32`) & `16 Levels` (`Norm | Chrm | 16Vl | 16Fl`):** one-tap access during live play (also available as compact pills on other tabs).
  - **Master DJ Filter XY-Pad:** `LP ← Open → HP` + `Reso` with `Mom` (auto-return on release) and `Hold` modes.
  - **Momentary Punch-in FX (hold):** tempo-synced `Stut 1/4`, `Stut 1/8`, `Stut 1/16`, `Tape Stop`, `Break` (mutes Main Out while Aux reverb/delay tails ring out), and `Aux1 Throw` (100% Aux 1 send throw).
  - **Full-width Scene Bar (`A..E`) + 4-beat bar progress strip:** tap to queue scene, long-press for 1-bar Fill.
- **4 Stereo Aux Sends (`Aux 1..4`):** per-pad send levels routed directly to Zynthian Mixbuses from the `Kit` tab.
- **Per-pad Modulation Matrix (`Mod` tab):**
  - 4 modulation slots per pad: sources (`Off`, `Vel`, `Rand`, `LFO1`, `LFO2`, `Env`) → destinations (`Pitch`, `Decay`, `Filter`, `Level`, `Start`, `Drive`, `Pan`, `Width`, `Aux1`, `Aux2`) with bipolar amount (`-100..+100%`).
  - 2 independent LFOs per pad (`Sine`, `Tri`, `Saw`, `Sqr`, `S&H`, `Free` `0.05..20 Hz` or tempo `Sync` `4/1..1/16T`) with a waveform preview popup, plus an Envelope Follower.
- **Polyrhythmic Scene Sequencer (`Seq` tab):**
  - Up to **32 steps** per pad with independent `Beg..End` loop range (`1..32`), `Swing` (`50..75%`), smooth `Quantize` (`0..100%` with real microtiming), `Velocity` (`0..127`), `Chance` (`10..100%`), ratchet `Roll` (`1x..4x`), and per-step **Parameter Locks** (`Pitch`, `Filter`, `Microtiming`).
  - **Euclidean Rhythm Generator (`Euclid Hits/Rot`)**, `< Shift / Shift >` pattern rotate, **Metronome** (`Off / Rec / On`), 1-bar **Count-in**, and **Undo Dub**.
  - **5 large scenes (`A..E`)** on screen (8 scenes internally, `A..H`), quantized switching at bar boundaries via touchscreen or MIDI notes `52..56`, **Scene Chain** (up to 8 bars), and **1-bar Fill** via long-press on `A..E`.
  - **Live Overdub (`Dub/Rec`)** from MIDI pads, tightly phase-locked (`<0.25 ms`) to Zynthian / `Eka Roll` Host Transport (`time:Position`) or internal BPM (`40..240`).
  - **One-tap export to ZynSeq (`->ZSeq`)** with automatic bar-count calculation from the LCM of polyrhythmic pad lengths.
- **Controller-ready (`M-VAVE SMC-PAD Pocket`):** Auto-Select, one-tap MIDI Learn, and a hardware trigger filter (`Retrig`, `MinVel`, `XTalk`) to eliminate double/phantom hits.
- **Full Snapshot Persistence:** all 16 sample paths, pad parameters, modulation, sequencer patterns, and Aux routes are saved in Zynthian snapshots (`LV2 State`).

## Screenshots

| | |
|---|---|
| ![Pads](docs/1-pads.png) | ![Mod](docs/2-mod.png) |
| **Pads:** 4×4 pad grid with choke groups, waveform inspector, `Aux 1..4` send sliders and `Sc A..E` scene bar | **Mod:** `LFO 1` & `LFO 2` buttons, 4-slot modulation matrix with bipolar depth sliders and 16-pad strip |
| ![Seq](docs/3-seq.png) | ![Kit](docs/4-kit.png) |
| **Seq:** scenes `A..E`, `Q` quantize, `->ZSeq` export, polyrhythmic `Beg..End` steps slider and 4×8 step grid | **Kit:** factory kit loader, `MIDI Learn`, `Reset All`, `Retrig`/`MinVel`/`XTalk` filters and `Aux 1..4 -> Mixbus` routing |

## Installation

Requires Zynthian with `zyngui:widget` support (Tomita).
From an existing checkout of the monorepository:

```bash
cd /root/zynthian-eka
git pull
sudo make install-pads
systemctl restart zynthian
```

Installation builds only this plugin and copies the complete bundle to
`/zynthian/zynthian-plugins/lv2/eka-pads.lv2/`. Its widget, factory presets and samples live
inside the bundle. Zynthian files and user data are left alone.
The host manages user presets and file selection.
Remove it with `sudo make uninstall-pads` from the monorepository root.
On first installation, refresh the LV2 plugin list and enable the plugin in webconf.

### Optional Patch: M-VAVE SMC-PAD over USB

**M-VAVE SMC-PAD** / **SMC-PAD Pocket** uses a SINCO USB chip and exposes the port `SINCO IN 2` — the same identifier as the **SINCO SMK25** keyboard. On connection, Zynthian autoloads `zyngine/ctrldev/zynthian_ctrldev_sinco_smk25.py`, which writes an SMK25 SysEx preset to the controller and overwrites the SMC-PAD pad layout.

An optional patch script disables autoloading of that driver (`autoload_flag = False`; it can still be enabled manually in Zynthian UI if needed):

```bash
cd /root/zynthian-eka/plugins/pads && sudo make patch-smcpad && systemctl restart zynthian
```

To check status or revert the patch:

```bash
./scripts/patch-smcpad.sh --status
sudo ./scripts/patch-smcpad.sh --revert && systemctl restart zynthian
```

> Note: Zynthian software updates overwrite `/zynthian/zynthian-ui/`, so re-run `sudo make patch-smcpad && systemctl restart zynthian` after updating Zynthian.

### Freesound Sample Search (API Key Setup)

Eka Pads includes a built-in **Freesound** browser (accessible from an empty pad's 2×2 grid, `Kit -> Freesound`, or `FS` in the Sample popup) to search by words, quick tags, and duration (`<2s`, `<5s`, `<15s`, `Any`) and download HQ OGG previews directly to a pad. Auditioned samples that are not kept on any pad are automatically removed when switching or closing.

1. Create a free API token at `https://freesound.org/apiv2/apply/`.
2. Enter the key directly on Zynthian via **Freesound -> `Key`** (touchscreen keyboard), **or** save it over SSH:

```bash
mkdir -p /zynthian/zynthian-my-data/files/Samples/Freesound
echo "YOUR_API_KEY" > /zynthian/zynthian-my-data/files/Samples/Freesound/.freesound_api_key
```

You can also provide it via the `FREESOUND_API_KEY` environment variable. Kept samples are stored in `/zynthian/zynthian-my-data/files/Samples/Freesound/` so Zynthian snapshots and presets always find them offline.

## Controls

Eleven pages of 4 encoders (pages 1–3 are live MIDI-mappable Play performance controls shown when the `Play` tab is active; pages 4–8 follow the currently selected pad; page 11 follows the active row in the `Pad MIDI Notes` window):

| Page | Knob 1 | Knob 2 | Knob 3 | Knob 4 |
|---|---|---|---|---|
| **1. Play FX** | `Mst Filter` (`-100..+100%`) | `Mst Reso` (`0..100%`) | `Stutter` (`Off / 1/4 / 1/8 / 1/16`) | `Aux1 Throw` (`Off / On`) |
| **2. Play Mutes** | `Mute G1` (`Off / On`) | `Mute G2` (`Off / On`) | `Mute G3` (`Off / On`) | `Mute G4` (`Off / On`) |
| **3. Play Perf** | `Tape Stop` (`Off / On`) | `Break` (`Off / On`) | `Note Rpt` (`Off..1/32`) | `16 Levels` (`Normal / Chrom / 16 Vel / 16 Flt`) |
| **4. Pad Sound** | `Pitch` (`-24..+24 st`) | `Decay` (`0..100%`) | `Filter` (`-100..+100%`) | `Level` (`0..100%`) |
| **5. Pad Shape** | `Start` (`0..99%`) | `Mode` (`One-Shot/Gate/Rev Shot/Rev Gate/Loop`) | `Punch` (`-100..+100%`) | `Drive` (`0..100%`) |
| **6. Pad Mix** | `Pan` (`-100..+100%`) | `Vel Sens` (`0..100%`) | `Choke` (`Off / Grp 1..4`) | `Width` (`-100..+100%`) |
| **7. Pad Sends** | `Aux 1` (`0..100%`) | `Aux 2` (`0..100%`) | `Aux 3` (`0..100%`) | `Aux 4` (`0..100%`) |
| **8. Pad Mod** | `LFO 1 Hz` (`0.05..20 Hz`) | `LFO 2 Hz` (`0.05..20 Hz`) | `Mod 1 Amt` (`-100..+100%`) | `Mod 2 Amt` (`-100..+100%`) |
| **9. Seq & Master** | `Seq` (`Stop / Play / Rec`) | `Scene` (`Scene A..E`) | `Swing` (`50..75%`) | `Master` (`0..100%`) |
| **10. Steps & Stereo** | `Stereo` (`0..200%`) | `Steps` (`1..32`) | `Beg Step` (`1..32`) | `Bus Glue` (`0..100%`) |
| **11. Pad Notes** | `Note 1` (`0..127`) | `Note 2` (`0..127`) | `Note 3` (`0..127`) | `Note 4` (`0..127`) |

## Widget & Gestures

Five tabs along the top bar (`Play | Pads | Mod | Seq | Kit`):

- **`Play` tab:**
  - **Left column:** 4 large `Choke Mute` buttons (`G1..G4`, tap = Mute, hold = Solo, `All On` reset), 5 direct `Note Repeat` buttons (`Off..1/32`), and 4 direct `16 Levels` buttons (`Norm..16Fl`).
  - **Right column:** `Master Filter` XY-pad (`LP/HP` + `Reso`, `Mom`/`Hold` toggle) and 6 momentary `Punch-in FX` hold buttons (`Stut 1/4`, `Stut 1/8`, `Stut 1/16`, `Tape Stop`, `Break`, `Aux1 Throw`).
  - **Bottom:** 4-beat bar progress strip and 5 full-width Scene buttons (`A..E`, hold = 1-bar Fill).

- **`Pads` tab:**
  - **Left 4×4 pad grid:** tap a pad to trigger and select it; **long press** toggles `Mute`.
  - **Right inspector:** `Load`, `Mute`, `Solo`, `Auto/Lock` (Auto-Select); interactive waveform box (drag left/right edges to trim `Start`/`End`, **long press** opens the Sample Settings popup with `Pitch / Level / Decay / Filter / Start / End / Punch / Drive / Pan / Width / Mode / Choke`, or tap empty slot to load WAV/FLAC); compact `Aux 1..4` horizontal send sliders; large `Sc A..E` scene launch bar at the bottom.
- **`Mod` tab:**
  - **Top `LFO 1` & `LFO 2` buttons:** tap to open the LFO popup with live waveform preview, `Free / Sync` toggle, wave selector (`Sine..S&H`), and `Rate` slider.
  - **4 Matrix rows:** tap source/destination buttons to cycle, drag the bipolar slider (`-100..+100%`) for modulation depth.
  - **Bottom 16-pad strip:** tap to switch pad, long press to `Mute`.
- **`Seq` tab:**
  - **Top bar:** large scene buttons `A..E`, horizontal `Q` quantize slider (`Off / 1..100%`), `Copy` scene, `Clr` pad lane, and `->ZSeq` export.
  - **Second bar:** `Play/Stop`, `Dub/Rec`, draggable `BPM`, and horizontal `Beg..End` steps range slider (`1..32`) for polyrhythms.
  - **4×8 LED step grid:** short tap toggles a step; drag up/down adjusts `Velocity`; **long press** opens the step popup with `Velocity` (`0..127`), `Chance` (`10..100%`), and `Roll` (`1x..4x`) sliders.
  - **Bottom 16-pad strip:** tap to select lane, long press to `Mute / Unmute`.
- **`Kit` tab:**
  - `Load Factory 16-Pad Kit`, `Pad MIDI Notes` (dedicated 16-pad note-mapping window: pick a row `R1..R4` to map the 4 pads with encoders `Note 1..4`, drag vertically on a pad, arm `Learn` for the selected pad, or reset to `36..51` via `Def`), `Clear Scene`, `Unload Pad`, `Reset All` (two-tap confirmation to reset all settings, scenes, and samples to default).
  - Hardware pad filter sliders: `Retrig` (`0..80 ms`), `MinVel` (`0..40`), `XTalk` (`0..60%`).
  - `Aux 1..4 -> Mixbus` routing buttons (tap to cycle available Zynthian Mixbuses).

## Building & Testing on Linux / WSL

```bash
make -C plugins/pads                 # build build/eka-pads.lv2
make -C plugins/pads test            # DSP core, LV2 host and widget tests
```

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). Changes: [CHANGELOG.md](CHANGELOG.md).
