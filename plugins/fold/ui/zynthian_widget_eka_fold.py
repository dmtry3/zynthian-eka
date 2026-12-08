#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Eka Fold widget. Tabs (top left): Osc, Mod, Fold, Gate, Env, Delay, Play, Matrix.
# The skeleton follows the Eka Mist widget:
# - update() respects widget/screen visibility and throttles Jalv monitor IPC (~10 Hz idle, ~4 Hz while knobs move);
#   parameter changes redraw immediately without blocking on monitor IPC; retained canvas items receive only changed values.
# - Curves are computed here from the parameters and redrawn only when a parameter changed, at most every
#   CURVE_PERIOD; only small marks (notes, level) move with the live data, and only when they changed.
# - Live data from the plugin's output ports (self.monitors): note1..4 = MIDI note of each voice, -1 = idle;
#   out_peak = output peak, dB; mod_phase = Mod OSC phase 0..1 of the newest voice, -1 = none.
# - Tabs and knob pages go together: a tap on a tab selects its knob page through Zynthian's control screen;
#   turning to such a page shows its tab. Pages without a tab (Env, for now) keep the tab shown.
# - At the top right, in a small font: the name of the current knob page (screen_title of Zynthian's control screen).
# Osc:
# - Source tiles Sine / VA / FM2 / Wave (a tap selects; the Source knob). Pitch (semitones) and Fine (cents):
#   LV2 parameters set here, a finger up/down on their box, a double tap resets.
# - The Principal waveform over 2 periods for the Source and its knobs Harmonics, Color, Morph, computed with
#   the formulas of src/plaits/engines.cc (without the band-limiting); Wave reads the wave table the build
#   writes next to the plugin (build/eka-fold.lv2/engine_tables.bin). A line says what the knobs do now.
# - The sounding notes with their frequency (Pitch and Fine included) and a small output level meter.
# Mod:
# - Mod OSC block (one period of its shape) -> arrows FM / AM / Sync / Timbre -> Principal block. A tap on an
#   arrow switches that route (LV2 parameters route_fm, route_am, route_sync, route_timbre, 0/1, saved in the
#   snapshot). Timbre: the Mod OSC moves the Timbre knob of the Fold tab.
# - The Principal block shows the result: a sine Principal modulated by the Mod OSC over a few periods,
#   computed here with the plugin's formulas (linear FM, AM, hard sync), whatever the Source. In Free mode the
#   Mod frequency is absolute, so the result is drawn for C4.
# - A running mark of the Mod phase (output mod_phase) on the Mod OSC shape, only while it is slow
#   (Free mode, up to MARK_MAX_HZ): an LFO is seen "breathing"; at audio rates a mark would only flicker.
# - At the bottom: the Mod Index, large, and what the Mod Freq knob means in this Mod Mode
#   (Free: Hz, Keytrack: semitones, Ratio: x p/q), with the shape.
# Fold:
# - Left: the transfer curve of the Timbre section (input -1..1 -> output) for Timbre, Order, Symmetry, Drive.
#   Right: what it makes of the Principal (the Source's wave), 2 periods, without its DC (the plugin removes it).
#   The formulas of fold_core.c: folder (gain 1..8), Saw / M (Chebyshev sums, drawn with FC_CHEB_MAX terms,
#   as a low note gets), Drive (tanh).
# - At the bottom: the Order line Folder - Saw - M with its mark, and the knob values.
# Gate:
# - Buttons VCA / LP / Combo (the Gate Mode knob). The response of the lopass gate for the vactrol open, at 3/4,
#   1/2 and 1/4 (level x low-pass, the formulas of fold_core.c: cutoff 20 Hz..20 kHz exponential in g, a TPT
#   state-variable filter whose |H| is the analog one at w = tan(pi f / sr) / tan(pi fc / sr), at the 2x rate):
#   it shows how the gate closes in each mode. Live: the vactrol of the newest voice (output gate_level) as a
#   bar, and its cutoff as a mark on the frequency axis (LP, Combo).
# - At the bottom: Decay (ms), Resonance, Level.
# Env:
# - FG1 (-> Gate) and FG2 (-> Timbre): Rise, Hold (Gate mode), Fall drawn with log-scaled lengths (5 ms and 2 s
#   both readable), two cycles in Cycle mode; a running point from the outputs fg1, fg2 (0..1 rising, 1.5
#   holding, 2..3 falling, 3 ended). Buttons Once / Gate / Cycle (LV2 parameters fg1_mode, fg2_mode).
# - FG2 -> Timbre depth (LV2 parameter m_fg2_timbre, -100..100 %, the same cell as on the Matrix tab): a finger
#   up/down on its box, a double tap resets it.
# Delay:
# - Buttons Off / Tuned / Free (the Delay knob). Left: the shaper in the loop (line output -> what goes back, Shaper
#   0 = straight, 1 = tanh, then the limit at 2); right: the response of the peaking EQ in the loop (per pass: in
#   Tuned it acts hundreds of times a second), with a live bar of the newest voice's line (output delay_level).
# - Shaper %, EQ Freq, EQ Gain (LV2 parameters delay_shaper, delay_eq_freq, delay_eq_gain in tenths of a dB): sliders,
#   a finger left/right (the bar inside shows the value; EQ Gain from the middle), a double tap resets. The bottom line: Time (Tuned: semitones and the frequency
#   for the sounding note, or A4; Free: ms), Feedback, Mix. The formulas of fold_core.c.
# Play:
# - Tiles Poly / Mono / Legato (the Play knob). Eight voice slots: the sounding note in each (outputs note1..8),
#   the slots beyond Voices dimmed (in Mono / Legato all but the first); a tap on a slot sets Voices to it.
# - What Glide does: the pitch from one note to the next over its time (linear in semitones; Legato only over a
#   held key). The bottom line: Voices, Glide (ms), Bend range.
# Matrix (no knob page; the page shown stays):
# - The mod matrix as in Eka Mist: sources (rows) x destinations (columns), LV2 parameters m_<source>_<destination>,
#   -100..100 %. Colour = sign (blue +, orange -), brightness = depth; the names of the sources in use are lit.
#   A finger up/down on a cell changes it, a double tap resets it; the line below tells what the touched cell does.

import array
import logging
import math
import os
import sys
import time
import tkinter
import tkinter.font

from zyngui import zynthian_gui_config
from zyngui import zynthian_widget_base

MULTI_INSTANCE = True

TABS = ["Osc", "Mod", "Fold", "Gate", "Env", "Delay", "Play", "Matrix"]
TAB_GROUPS = ["g_osc", "g_mod", "g_timbre", "g_gate", "g_env", "g_delay", "g_play", None]  # knob page of each tab
DELAY_TAB = 5
PLAY_TAB = 6
MATRIX_TAB = 7
PLAY_MODES = ["Poly", "Mono", "Legato"]       # FC_PLAY_* of fold_core.h, the Play knob
GLIDE_MAX_MS = 2000.0                         # FC_GLIDE_MAX_MS: Glide 0..100 = 2 s x (Glide / 100)^2
DL_MODES = ["Off", "Tuned", "Free", "Modal", "String"]   # FC_DL_* of fold_core.h, the Delay knob
DL_SEMIS = 24.0                               # FC_DL_SEMIS, FC_DL_MIN_MS, FC_DL_MAX_MS, FC_DL_EQ_*, FC_DL_LIM
DL_MIN_MS, DL_MAX_MS = 1.0, 2000.0          # Free: DL_MAX_MS x (Time / 100)^3
DL_EQ_MIN_HZ, DL_EQ_MAX_HZ, DL_EQ_Q = 100.0, 10000.0, 0.7
DL_LIM = 2.0
DL_DRIVE = 9.0                                # FC_DL_DRIVE
DL_DEFAULTS = {"delay_shaper": 30, "delay_eq_freq": 50, "delay_eq_gain": 0,       # what a double tap resets to
               "res_structure": 25, "res_brightness": 50, "res_position": 0}
DL_BAR_DB = 60.0                              # the line's level bar: -60..0 dB
SLIDER_COLOR = "#1f4f73"                      # the bar inside a slider
# Mod matrix: FC_MS_* and FC_MD_* of fold_core.h, in their order (symbol, name on the grid, what it is)
MATRIX_SRCS = [("fg1", "FG1", "FG1"), ("fg2", "FG2", "FG2"), ("mod", "Mod", "Mod OSC"), ("rnd", "Rnd", "Random"),
               ("vel", "Vel", "Velocity"), ("key", "Key", "Key"), ("wheel", "Wheel", "Mod wheel"),
               ("at", "AT", "Aftertouch")]
MATRIX_DSTS = [("pitch", "Pitch", "Pit"), ("harmonics", "Harm", "Hrm"), ("color", "Color", "Col"),
               ("morph", "Morph", "Mor"), ("index", "Index", "Idx"), ("order", "Order", "Ord"),
               ("symmetry", "Sym", "Sym"), ("timbre", "Timbre", "Tim"), ("lpg", "LPG", "LPG"),
               ("dtime", "DTime", "DTm"), ("dfb", "DFb", "DFb")]
MATRIX_DST_NAMES = ["Pitch", "Harmonics", "Color", "Morph", "Mod Index", "Order", "Symmetry", "Timbre", "LPG",
                    "Delay Time", "Delay Feedback"]
MOD_SEMIS = 12.0                 # FC_MOD_SEMIS: Pitch 100 % = 12 semitones
MOD_POS = (77, 171, 247)         # positive cells: blue (as in Eka Mist)
MOD_NEG = (255, 146, 43)         # negative cells: orange
CELL_BG = (34, 34, 34)
SOURCES = ["Sine", "VA", "FM2", "Wave", "Harm", "PD"]   # Source tiles: FC_SRC_* of fold_core.h, Source's scale points
HARMONICS = 24                   # FE_HARMONICS
VA_INTERVALS = (0.0, 7.01, 12.01, 19.01, 24.01)   # src/plaits/engines.cc
WAVE_LEN = 128
WAVE_STRIDE = 132
NWAVES = 192
FM_QUANT_SIZE = 130
STIFFNESS_SIZE = 65               # FR_STIFFNESS_SIZE
RES_MODES = 24                   # FR_MODES
NVOICES = 8
TAB_COLOR = "#4dabf7"
WAVE_COLOR = "#4dabf7"
AXIS_COLOR = "#2a2a2a"
NOTE_COLOR = "#ffd43b"
METER_COLOR = "#51cf66"
METER_HOT = "#ff6b6b"            # above -6 dB
TILE_ON = "#4dabf7"
TILE_OFF = "#2a2a2a"
ROUTE_ON = "#4dabf7"
ROUTE_OFF = "#505050"
MARK_COLOR = "#ffd43b"
LABEL_COLOR = "#909090"
MARK_MAX_HZ = 8.0                # the phase mark is shown up to this Mod frequency
CURVE_PERIOD = 0.15              # s: curves redrawn at most this often
REFRESH_SEC = 0.10               # s: normal Jalv monitor poll (~10 Hz)
KNOB_ACTIVE_HOLD_SEC = 0.30      # s: keep reduced monitor poll rate after a parameter change
KNOB_MONITOR_SEC = 0.25          # s: monitor poll while encoders are moving (~4 Hz)
DRAG_INTERVAL = 0.033            # s: ~30 Hz touch-drag IPC/redraw cap
METER_DB = 48.0                  # the meter shows -48..0 dB
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
MOD_SHAPES = ["Triangle", "Sine", "Saw", "Square"]   # Mod Shape knob, as FC_MOD_* in fold_core.h
MOD_MODES = ["Free", "Keytrack", "Ratio"]            # Mod Mode knob, as FC_MODE_*
ROUTES = [("route_fm", "FM"), ("route_am", "AM"), ("route_sync", "Sync"), ("route_timbre", "Timbre")]
ROUTE_DEFAULTS = {"route_fm": 1, "route_am": 0, "route_sync": 0, "route_timbre": 0}
# Mod Freq knob 0..100, read by the mode: the formulas of fold_core.c
FREQ_MAX = 100.0
FREE_MIN, FREE_MAX = 0.01, 10000.0
KEY_RANGE = 48.0
RATIOS = [(1, 8), (1, 6), (1, 4), (1, 3), (1, 2), (2, 3), (3, 4), (1, 1), (5, 4), (4, 3), (3, 2), (5, 3), (2, 1),
          (5, 2), (3, 1), (7, 2), (4, 1), (5, 1), (6, 1), (7, 1), (8, 1), (9, 1), (10, 1), (12, 1), (16, 1)]
FM_DEPTH = 4.0                   # FC_FM_DEPTH: Mod Index 100 % swings the Principal frequency by 4 x itself
FOLD_GAIN = 8.0                  # FC_FOLD_GAIN, FC_CHEB_MAX, FC_DRIVE_K of fold_core.h
CHEB_MAX = 32
DRIVE_K = 4.0
ORDER_NAMES = ["Folder", "Saw", "M"]
CURVE2_COLOR = "#ffd43b"         # the wave over the transfer curve
GATE_MODES = ["VCA", "LP", "Combo"]   # FC_GATE_* of fold_core.h, Gate Mode knob
FG_MODES = ["Once", "Gate", "Cycle"]  # FC_FG_*
LPG_FMIN, LPG_FMAX = 20.0, 20000.0    # FC_LPG_FMIN, FC_LPG_FMAX, FC_DECAY_MIN_MS, FC_DECAY_MAX_MS of fold_core.h
DECAY_MIN_MS, DECAY_MAX_MS = 10.0, 2000.0
VOICE_SR = 96000.0               # the voices' rate (2x of 48 kHz): the filter's warping
VAC_LEVELS = (1.0, 0.75, 0.5, 0.25)   # vactrol states drawn on the Gate tab
DB_TOP, DB_BOTTOM = 30.0, -48.0
HOLD_W = 1.5                     # Env: width of the hold, in the units of log10(ms) + 1
DOUBLE_TAP = 0.35                # s
DRAG_PX = 1.5                    # px of finger movement per step (1 %, 1 cent)
PITCH_DRAG_PX = 6.0              # px per semitone
C4_HZ = 261.626


def note_name(n):
    return "%s%d" % (NOTE_NAMES[n % 12], n // 12 - 1)


def note_freq(n, pitch, fine):
    return 440.0 * 2.0 ** ((n - 69 + pitch + fine / 100.0) / 12.0)


def _clamp(u, lo, hi):
    return lo if u < lo else hi if u > hi else u


def free_hz(u):
    return FREE_MIN * (FREE_MAX / FREE_MIN) ** (_clamp(u, 0.0, FREQ_MAX) / FREQ_MAX)


def key_semis(u):
    return (_clamp(u, 0.0, FREQ_MAX) / FREQ_MAX * 2.0 - 1.0) * KEY_RANGE


def ratio_index(u):
    # lrintf rounds halves to even; the knob rarely sits on a half step, round() does the same
    return int(round(_clamp(u, 0.0, FREQ_MAX) * (len(RATIOS) - 1) / FREQ_MAX))


def ratio_text(i):
    p, q = RATIOS[i]
    return "%d" % p if q == 1 else "%d/%d" % (p, q)


def hz_text(hz):
    if hz >= 1000.0:
        return "%.2f kHz" % (hz / 1000.0)
    if hz >= 100.0:
        return "%.0f Hz" % hz
    if hz >= 10.0:
        return "%.1f Hz" % hz
    return "%.2f Hz" % hz


def freq_text(mode, u):
    """What the Mod Freq knob means in this mode."""
    if mode == 0:
        return "Free " + hz_text(free_hz(u))
    if mode == 1:
        return "Keytrack %+.1f st" % key_semis(u)
    return "Ratio \u00d7" + ratio_text(ratio_index(u))


def mod_ratio(mode, u):
    """Mod frequency over the Principal's (Free: for C4)."""
    if mode == 0:
        return free_hz(u) / C4_HZ
    if mode == 1:
        return 2.0 ** (key_semis(u) / 12.0)
    p, q = RATIOS[ratio_index(u)]
    return p / q


def mod_value(shape, ph):
    """Mod OSC -1..1 at phase 0..1 (without the band-limiting of the plugin)."""
    if shape == 0:
        return 4.0 * ph if ph < 0.25 else 2.0 - 4.0 * ph if ph < 0.75 else 4.0 * ph - 4.0
    if shape == 2:
        return 2.0 * ph - 1.0
    if shape == 3:
        return 1.0 if ph < 0.5 else -1.0
    return math.sin(2.0 * math.pi * ph)


def result_values(rel, shape, index, fm, am, sync, n, cycles, sub=8):
    """The Principal modulated by the Mod OSC, n + 1 values over `cycles` Principal periods.
    rel = Mod frequency / Principal frequency. Linear FM, AM and hard sync as in fold_core.c."""
    out = []
    ph = mph = 0.0
    dt = cycles / (n * sub)
    fmd = FM_DEPTH * index if fm else 0.0
    ama = index if am else 0.0
    for i in range(n + 1):
        m = mod_value(shape, mph)
        out.append(math.sin(2.0 * math.pi * ph) * ((1.0 - ama) + ama * m))
        for _ in range(sub):
            m = mod_value(shape, mph)
            ph = (ph + dt * (1.0 + fmd * m)) % 1.0
            mph += dt * rel
            if mph >= 1.0:
                mph -= math.floor(mph)
                if sync:
                    ph = 0.0
    return out


def fold(u):
    s = (u + 1.0) * 0.25
    s -= math.floor(s)
    return 4.0 * s - 1.0 if s < 0.5 else 3.0 - 4.0 * s


def fast_tanh(x):
    if x > 3.0:
        return 1.0
    if x < -3.0:
        return -1.0
    x2 = x * x
    return x * (27.0 + x2) / (27.0 + 9.0 * x2)


def order_weights(o):
    """(folder, Saw, M) shares of Order 0..1."""
    if o < 0.5:
        return 1.0 - 2.0 * o, 2.0 * o, 0.0
    return 0.0, 2.0 - 2.0 * o, 2.0 * o - 1.0


def cheb_coefs(ws, wm, n=CHEB_MAX):
    hs = sum(1.0 / k for k in range(1, n + 1))
    hm = sum(1.0 / k for k in range(1, n + 1, 2))
    tot = ws + wm if ws + wm > 1e-6 else 1.0
    return [0.0] + [(ws / hs + (wm / hm if k & 1 else 0.0)) / (k * tot) for k in range(1, n + 1)]


def chebyshev(a, u):
    b1 = b2 = 0.0
    for k in range(len(a) - 1, 0, -1):
        b1, b2 = a[k] + 2.0 * u * b1 - b2, b1
    return u * b1 - b2


def shape(x, timbre, order, sym, drive, a=None):
    """The Timbre section of fold_core.c for one input value (without ADAA and the DC blocker)."""
    wf, ws, wm = order_weights(order)
    sh = wf * fold((1.0 + (FOLD_GAIN - 1.0) * timbre) * x + sym) if wf > 0.0 else 0.0
    if wf < 1.0:
        uc = max(-1.0, min(1.0, x + sym))
        ch = chebyshev(a if a is not None else cheb_coefs(ws, wm), uc) if timbre > 0.0 else 0.0
        sh += (1.0 - wf) * ((1.0 - timbre) * x + timbre * ch)
    if drive > 1e-4:
        kd = 1.0 + DRIVE_K * drive
        sh = (1.0 - drive) * sh + drive * fast_tanh(kd * sh) / fast_tanh(kd)
    return sh


def decay_ms(d):
    return DECAY_MIN_MS * (DECAY_MAX_MS / DECAY_MIN_MS) ** max(0.0, min(1.0, d))


def lpg_db(f, g, mode, res, sr=VOICE_SR):
    """Level of the lopass gate at f Hz for the vactrol state g, dB (fold_core.c: lpg_coefs and the gain)."""
    wv = 1.0 if mode != 1 else 0.0          # VCA share (VCA, Combo)
    wl = 1.0 if mode != 0 else 0.0          # LP share (LP, Combo)
    gain = 1.0 - wv + wv * g
    h = 1.0
    if wl > 0.0:
        fmax = min(LPG_FMAX, 0.45 * sr / 2)
        fc = LPG_FMIN * (fmax / LPG_FMIN) ** (1.0 - wl + wl * g)
        w = math.tan(math.pi * min(f, 0.49 * sr) / sr) / math.tan(math.pi * fc / sr)
        k = math.sqrt(2.0) * (1.0 - 0.96 * res)
        h = 1.0 / math.sqrt((1.0 - w * w) ** 2 + (k * w) ** 2)
    return 20.0 * math.log10(max(gain * h, 1e-9))


def lpg_cutoff(g, mode, sr=VOICE_SR):
    if mode == 0:
        return None
    fmax = min(LPG_FMAX, 0.45 * sr / 2)
    return LPG_FMIN * (fmax / LPG_FMIN) ** g


def fg_units(ms):
    return math.log10(max(1.0, min(10000.0, ms))) + 1.0


def fg_shape(rise, fall, mode):
    """Segments of a function generator curve, [(width units, level from, level to)]."""
    r, f = fg_units(rise), fg_units(fall)
    if mode == 1:
        return [(r, 0.0, 1.0), (HOLD_W, 1.0, 1.0), (f, 1.0, 0.0)]
    if mode == 2:
        return [(r, 0.0, 1.0), (f, 1.0, 0.0), (r, 0.0, 1.0), (f, 1.0, 0.0)]
    return [(r, 0.0, 1.0), (f, 1.0, 0.0)]


def fg_point(pos, rise, fall, mode):
    """(x as a share of the curve width, level) of an fg output, or None."""
    if pos < 0.0 or pos >= 3.0:
        return None
    segs = fg_shape(rise, fall, mode)
    total = sum(w for w, a, b in segs)
    r, f = segs[0][0], fg_units(fall)
    if pos < 1.0:
        return pos * r / total, pos
    if pos < 2.0:
        if mode == 1:
            return (r + HOLD_W / 2.0) / total, 1.0
        return r / total, 1.0
    lvl = 3.0 - pos
    start = r + (HOLD_W if mode == 1 else 0.0)
    return (start + (1.0 - lvl) * f) / total, lvl


def ms_text(ms):
    return "%.1f s" % (ms / 1000.0) if ms >= 1000.0 else "%d ms" % round(ms)


# ---------- the Principal sources (src/plaits/engines.cc, without its band-limiting) ----------
_TABLES = None                   # (waves, fm quantizer) from build/eka-fold.lv2/engine_tables.bin, or False


def engine_tables():
    """The tables the build writes next to the plugin (scripts/dump_waves.c); False if missing."""
    global _TABLES
    if _TABLES is None:
        _TABLES = False
        try:
            here = os.path.dirname(os.path.realpath(__file__))
            path = os.path.join(here, "..", "build", "eka-fold.lv2", "engine_tables.bin")
            with open(path, "rb") as f:
                data = f.read()
            waves = array.array("h")
            waves.frombytes(data[:2 * NWAVES * WAVE_STRIDE])
            fmq = array.array("f")
            at = 2 * NWAVES * WAVE_STRIDE
            fmq.frombytes(data[at:at + 4 * FM_QUANT_SIZE])
            stiff = array.array("f")
            stiff.frombytes(data[at + 4 * FM_QUANT_SIZE:at + 4 * FM_QUANT_SIZE + 4 * STIFFNESS_SIZE])
            if sys.byteorder == "big":
                waves.byteswap()
                fmq.byteswap()
                stiff.byteswap()
            if len(waves) == NWAVES * WAVE_STRIDE and len(fmq) == FM_QUANT_SIZE:
                _TABLES = (waves, fmq, stiff if len(stiff) == STIFFNESS_SIZE else None)
        except Exception as e:
            logging.debug("Eka Fold widget: no engine tables => %s", e)
    return _TABLES


def va_detune(h):
    """Interval of the second VA oscillator, semitones (ComputeDetuning)."""
    d = _clamp(2.05 * h - 1.025, -1.0, 1.0)
    sign = -1.0 if d < 0.0 else 1.0
    d = d * sign * 3.9999
    i = int(d)
    f = d - i
    sq = lambda x: x * x * (3.0 - 2.0 * x)
    return (VA_INTERVALS[i] + (VA_INTERVALS[i + 1] - VA_INTERVALS[i]) * sq(sq(f))) * sign


def va_shape(k):
    """(waveshape, pulse width) of a VA oscillator for its knob 0..1."""
    return _clamp(k * 1.5, 0.0, 1.0), _clamp(0.5 + (k - 0.66) * 1.4, 0.5, 0.99)


def va_shape_name(k):
    ws, pw = va_shape(k)
    if pw > 0.505:
        return "pulse %d%%" % round(pw * 100)
    if ws < 0.02:
        return "tri"
    if abs(ws - 0.5) < 0.02:
        return "saw"
    if ws > 0.98:
        return "square"
    return "tri-saw" if ws < 0.5 else "saw-sq"


def va_value(ph, ws, pw):
    sq = (ws - 0.5) * 2.0 if ws > 0.5 else 0.0
    ta = 1.0 - 2.0 * ws if ws < 0.5 else 0.0
    square = 0.0 if ph < pw else 1.0
    tri = ph / pw if ph < pw else 1.0 - (ph - pw) / (1.0 - pw)
    v = ph + (square - ph) * sq
    v += (tri - v) * ta
    return 2.0 * v - 1.0


def fm_semis(h, fmq):
    x = _clamp(h, 0.0, 1.0) * 128.0
    i = min(int(x), FM_QUANT_SIZE - 2)
    return fmq[i] + (fmq[i + 1] - fmq[i]) * (x - i)


def fm_params(h, c, m, fmq, note=60):
    """(ratio, index, carrier -> modulator frequency, modulator -> itself) as in fe_block."""
    semis = fm_semis(h, fmq)
    taming = _clamp(1.0 - (note + semis - 72.0) * 0.025, 0.0, 1.0) ** 2
    fb = 2.0 * m - 1.0
    return (2.0 ** (semis / 12.0), 2.0 * c * c * taming, 0.5 * fb * fb if fb < 0.0 else 0.0,
            0.25 * fb * fb if fb > 0.0 else 0.0)


def wave_coords(h, c, m):
    """(column, row, bank) of Wave, snapped in the upper half of Harmonics, as in fe_block."""
    out = []
    v = (c * 6.9999, m * 6.9999, h * 6.9999)
    q = _clamp(v[2] - 3.0, 0.0, 1.0)
    for x in v:
        i = math.floor(x)
        f = x - i
        f += q * (_clamp((f - 0.5) * 16.0, -0.5, 0.5) + 0.5 - f)
        out.append(i + f)
    return out


def _wave_offset(x, y, z):
    if z >= 4:
        z = 7 - z
    i = x + y * 8 + z * 64
    if z == 3:
        i = i * 101 % NWAVES
    return i * WAVE_STRIDE


def _hermite_slope(t, o, i, f):
    xm1, x0, x1, x2 = t[o + i], t[o + i + 1], t[o + i + 2], t[o + i + 3]
    c = (x1 - xm1) * 0.5
    v = x0 - x1
    w = c + v
    a = w + v + (x2 - x0) * 0.5
    b = w + a
    return (3.0 * a * f - 2.0 * b) * f + c


def wave_value(waves, coords, ph):
    """The blended wave at phase ph, -1..1 (the slope of its integral)."""
    p = (ph % 1.0) * WAVE_LEN
    pi = min(int(p), WAVE_LEN - 1)
    pf = p - pi
    x, y, z = coords
    xi, yi, zi = int(x), int(y), int(z)
    xf, yf, zf = x - xi, y - yi, z - zi
    out = 0.0
    for k in range(8):
        dx, dy, dz = k & 1, (k >> 1) & 1, k >> 2
        w = (xf if dx else 1.0 - xf) * (yf if dy else 1.0 - yf) * (zf if dz else 1.0 - zf)
        if w:
            out += w * _hermite_slope(waves, _wave_offset(xi + dx, yi + dy, zi + dz), pi, pf)
    return out / 1024.0


def harm_amps(h, c, m, hz=0.0):
    """Harm: the amplitudes of the 24 harmonics (src/plaits/engines.cc, settled: no glide), normalized, with the
    roll-off towards 24 kHz for a note at hz (0 = none)."""
    raw_slope = (1.0 - 0.6 * h) * m
    slope = 0.01 + 1.99 * raw_slope ** 3
    bumps = 16.0 * h * h
    n = HARMONICS - 1.0
    margin = (1.0 / slope - 1.0) / (1.0 + bumps)
    center = c * (n + margin) - 0.5 * margin
    gains = []
    for i in range(HARMONICS):
        order = abs(i - center) * slope
        g = 1.0 - order
        g = (g + abs(g)) ** 2
        g *= 1.0 + math.sin(2.0 * math.pi * (0.25 + order * bumps))
        gains.append((g * g) ** 2)
    total = sum(gains) + 0.001
    return [g / total * (1.0 - 2.0 * min(0.5, hz * (i + 1) / 48000.0)) for i, g in enumerate(gains)]


def harm_value(amps, ph, dt=0.0, top_inc=0.5):
    """sum amps[n] T_(n+1)(sin 2 pi ph), the harmonics below top_inc (cycles per sample) for the increment dt"""
    x = math.sin(2.0 * math.pi * ph)
    top = HARMONICS if dt <= 1e-9 else min(HARMONICS, int(top_inc / dt))
    prev, cur, total = 1.0, x, 0.0
    for i in range(top):
        total += amps[i] * cur
        prev, cur = cur, 2.0 * x * cur - prev
    return total


def pd_params(h, c, m, fmq, hz=C4_HZ):
    """PD: (ratio, amount, skew) as src/plaits/engines.cc"""
    ratio = 2.0 ** (fm_semis(h, fmq) / 12.0)
    mf = _clamp(hz * ratio / 96000.0, 0.0, 0.25)
    pw = 0.5 + m * 0.49
    amount = 8.0 * c * c * (1.0 - mf * 3.8)
    steep = ratio * (1.0 / (1.0 - pw) if pw > 0.5 else 1.0 / pw)       # held under 18 kHz, as the engine
    most = (18000.0 / max(hz, 1.0) - (1.0 + 6.0 * abs(pw - 0.5))) / steep
    return ratio, min(amount, max(most, 0.0)), pw


def pd_value(params, ph):
    """PD at the master phase ph 0..1 (without the band-limiting)"""
    ratio, amount, pw = params
    sl = (ratio * ph) % 1.0
    tri = sl / pw if sl < pw else 1.0 - (sl - pw) / (1.0 - pw)
    w = 4.0 * (1.0 - ph) * ph
    phasor = ph + (ph ** 4 - ph) * abs(pw - 0.5) * 2.0
    return math.sin(2.0 * math.pi * (phasor + amount * tri * w * (2.0 - w) + 0.25))


def principal_values(source, h, c, m, n, periods=2.0):
    """The Principal, n + 1 values over `periods` periods, for Source and its knobs 0..1."""
    tables = engine_tables()
    if source == 1:
        r = 2.0 ** (va_detune(h) / 12.0)
        s1, s2 = va_shape(c), va_shape(m)
        return [0.5 * (va_value((periods * i / n) % 1.0, *s1) + va_value((periods * i / n * r) % 1.0, *s2))
                for i in range(n + 1)]
    if source == 2 and tables:
        ratio, amount, pfb, mfb = fm_params(h, c, m, tables[1])
        steps = 256                                          # per period; 2 periods of settling first
        coef = 1.0 - math.exp(-2.0 * math.pi * 1530.0 / (steps * C4_HZ))
        cph = mph = fb = 0.0
        ys = []
        total = int((periods + 2.0) * steps)
        for k in range(total + 1):
            mph += ratio * (1.0 + fb * pfb) / steps
            cph += 1.0 / steps
            mod = math.sin(2.0 * math.pi * (mph + mfb * fb))
            y = math.sin(2.0 * math.pi * (cph + amount * mod))
            fb += (y - fb) * coef
            ys.append(y)
        ys = ys[2 * steps:]
        return [ys[min(int(i * (len(ys) - 1) / n), len(ys) - 1)] for i in range(n + 1)]
    if source == 3 and tables:
        coords = wave_coords(h, c, m)
        return [wave_value(tables[0], coords, periods * i / n) for i in range(n + 1)]
    if source == 4:
        amps = harm_amps(h, c, m)
        return [harm_value(amps, (periods * i / n) % 1.0) for i in range(n + 1)]
    if source == 5 and tables:
        params = pd_params(h, c, m, tables[1])
        return [pd_value(params, (periods * i / n) % 1.0) for i in range(n + 1)]
    return [math.sin(2.0 * math.pi * periods * i / n) for i in range(n + 1)]


def source_text(source, h, c, m):
    """What Harmonics, Color and Morph do now, short."""
    tables = engine_tables()
    if source == 1:
        return "2nd osc %+.1f st   1: %s   2: %s" % (va_detune(h), va_shape_name(c), va_shape_name(m))
    if source == 2 and tables:
        ratio, amount, pfb, mfb = fm_params(h, c, m, tables[1])
        fb = round((2.0 * m - 1.0) * 100)
        return "ratio %.2f   index %.2f   feedback %+d%%" % (ratio, amount, fb)
    if source == 3:
        x, y, z = wave_coords(h, c, m)
        zz = int(z)
        bank = (7 - zz if zz >= 4 else zz) + 1
        return "bank %d%s   column %.1f   row %.1f" % (bank, " stepped" if z >= 4.0 else "", x + 1, y + 1)
    if source == 4:
        amps = harm_amps(h, c, m)
        top = max(range(HARMONICS), key=lambda i: amps[i]) + 1
        used = sum(1 for a in amps if a > 0.01 * max(amps))
        return "strongest h%d   %d harmonics   bumps %.0f" % (top, used, 16.0 * h * h)
    if source == 5 and tables:
        ratio, amount, pw = pd_params(h, c, m, tables[1])
        return "ratio %.2f   amount %.2f   skew %d%%" % (ratio, amount, round(pw * 100))
    return "Harmonics, Color, Morph: not used by Sine"


def wave_points(values, x0, x1, y0, y1):
    """Points of values over the box, DC removed (the plugin removes it)."""
    mid, amp = (y0 + y1) / 2.0, (y1 - y0) / 2.0 * 0.9
    n = len(values) - 1
    mean = sum(values[:-1]) / n
    pts = []
    for i, y in enumerate(values):
        pts += [x0 + i * (x1 - x0) / n, mid - _clamp(y - mean, -1.1, 1.1) * amp]
    return pts


def glide_ms(u):
    return GLIDE_MAX_MS * (_clamp(u, 0.0, 100.0) / 100.0) ** 2


def dl_semis(u):
    return (_clamp(u, 0.0, 100.0) / 100.0 * 2.0 - 1.0) * DL_SEMIS


def dl_ms(u):
    return max(DL_MIN_MS, DL_MAX_MS * (_clamp(u, 0.0, 100.0) / 100.0) ** 3)


def dl_eq_hz(u):
    """EQ Freq parameter 0..100 -> Hz"""
    return DL_EQ_MIN_HZ * (DL_EQ_MAX_HZ / DL_EQ_MIN_HZ) ** (_clamp(u, 0.0, 100.0) / 100.0)


def dl_shape(e, k):
    """The loop's shaper of fold_core.c delay_tick: tanh(g e) / g, g = 1 + DL_DRIVE k^2, blended in over the first
    quarter, then the limit (straight up to 1, softly to DL_LIM)."""
    if k > 0.0:
        g = 1.0 + DL_DRIVE * k * k
        e += min(1.0, 4.0 * k) * (fast_tanh(g * e) / g - e)
    a = abs(e)
    if a <= 1.0:
        return e
    lim = 1.0 + (DL_LIM - 1.0) * fast_tanh((a - 1.0) / (DL_LIM - 1.0))
    return lim if e > 0 else -lim


def peaking_db(f, f0, gain_db, sr=VOICE_SR):
    """|H| in dB of the RBJ peaking EQ of fold_core.c at f."""
    f0 = min(f0, 0.45 * sr / 2)
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * f0 / sr
    al, cw = math.sin(w0) / (2.0 * DL_EQ_Q), math.cos(w0)
    b = (1.0 + al * A, -2.0 * cw, 1.0 - al * A)
    a = (1.0 + al / A, -2.0 * cw, 1.0 - al / A)
    w = 2.0 * math.pi * min(f, 0.49 * sr) / sr
    z1, z2 = complex(math.cos(w), -math.sin(w)), complex(math.cos(2 * w), -math.sin(2 * w))
    h = (b[0] + b[1] * z1 + b[2] * z2) / (a[0] + a[1] * z1 + a[2] * z2)
    return 20.0 * math.log10(max(abs(h), 1e-9))


def tx_or_dim(on):
    return zynthian_gui_config.color_tx if on else "#505050"


def modal_modes(structure, brightness, damping, position, stiff):
    """Modal: (ratio to the note, relative level) of its modes, as src/plaits/resonators.cc fr_modal_block (the level:
    the mode's amplitude for Position times how its Q falls with Brightness)."""
    x = _clamp(structure, 0.0, 1.0) * 64.0
    i = min(int(x), STIFFNESS_SIZE - 2)
    s = stiff[i] + (stiff[i + 1] - stiff[i]) * (x - i) if stiff else 0.0
    st, k = 1.0, s                                    # NthHarmonicCompensation(3)
    for _ in range(2):
        st += k
        k *= 0.93 if k < 0.0 else 0.98
    comp = 1.0 / st
    b = brightness * (1.0 - structure * 0.3) * (1.0 - damping * 0.3)
    q_loss = b * (2.0 - b) * 0.85 + 0.15
    freq, sign = _clamp(position, 0.0, 1.0) - 0.25, 16.0     # the approximate cosine oscillator
    if freq < 0.0:
        freq = -freq
    elif freq > 0.5:
        freq -= 0.5
    else:
        sign = -16.0
    kk = sign * freq * (1.0 - 2.0 * freq)
    y1, y0 = kk * 0.25, 0.5
    out, stretch, q = [], 1.0, 1.0
    for n in range(RES_MODES):
        t = y0
        y0, y1 = kk * y0 - y1, t
        out.append(((n + 1) * comp * stretch, abs(t + 0.5) * q))
        stretch += s
        s *= 0.93 if s < 0.0 else 0.98
        q *= q_loss
    return out


def mix(rgb, f, bg=CELL_BG):
    """rgb blended into the cell background: f = 0 background, 1 the colour."""
    f = max(0.0, min(1.0, f))
    return "#%02x%02x%02x" % tuple(int(b + (c - b) * f) for c, b in zip(rgb, bg))


def cell_sym(si, di):
    return "m_%s_%s" % (MATRIX_SRCS[si][0], MATRIX_DSTS[di][0])


def cell_text(si, di, v):
    """What a cell does, for the line under the grid."""
    head = "%s \u2192 %s %+d%%" % (MATRIX_SRCS[si][2], MATRIX_DST_NAMES[di], v)
    if di == 0 and v:
        head += " (%+.1f semitones at the top)" % (MOD_SEMIS * v / 100.0)
    elif MATRIX_DSTS[di][0] == "lpg" and v:
        head += " (the gate %s)" % ("opens wider" if v > 0 else "closes")
    elif MATRIX_DSTS[di][0] == "dtime" and v:
        head += " (Tuned %+.0f st at the top)" % (2 * DL_SEMIS * v / 100.0)
    return head


class zynthian_widget_eka_fold(zynthian_widget_base.zynthian_widget_base):

    def __init__(self, parent):
        super().__init__(parent)
        self.header_h = {}           # font size -> line height
        self._item_coords = {}
        self._item_options = {}
        self._layers = {}
        self._building = {}
        self._layer_used = {}
        self._live_items = {}
        self.tab = 0
        self.tab_boxes = []          # (x0, x1) of each tab
        self.last_group = None       # knob page (port group symbol) seen on the previous refresh
        self.widget_canvas = tkinter.Canvas(
            self, highlightthickness=0, relief='flat',
            bg=zynthian_gui_config.color_bg)
        self.widget_canvas.grid(sticky='news')
        self.widget_canvas.bind("<ButtonPress-1>", self._on_press)
        self.widget_canvas.bind("<B1-Motion>", self._on_motion)
        self.widget_canvas.bind("<ButtonRelease-1>", self._on_release)
        self.widget_canvas.bind("<Unmap>", self._on_unmap)
        self.drag = None             # (symbol, start value, start y, min, max, px per step) on a value box
        self.hdrag = None            # the same with x, on a slider (Delay tab)
        self._last_drag_ts = 0.0
        self._pending_drag = None
        self.last_tap = (None, 0.0)  # (symbol, time) for a double tap
        self.mx_sel = None           # Matrix: the cell touched last (si, di)
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None
        self._clear()

    def _coords(self, item, *coords):
        if self._item_coords.get(item) != coords:
            self.widget_canvas.coords(item, *coords)
            self._item_coords[item] = coords

    def _configure(self, item, **options):
        previous = self._item_options.setdefault(item, {})
        changed = {key: value for key, value in options.items()
                   if key not in previous or previous[key] != value}
        if changed:
            self.widget_canvas.itemconfigure(item, **changed)
            previous.update(changed)

    def _begin_layer(self, tag):
        self._building[tag] = 0
        self._layer_used[tag] = set()

    def _create(self, kind, *coords, **options):
        # Reuse the ordered items of a parameter-dependent layer. A mode may
        # need fewer items; hide its unused tail after the complete frame.
        tag = options["tags"]
        index = self._building[tag]
        self._building[tag] += 1
        key = (tag, index, kind, tuple(sorted(options)))
        self._layer_used[tag].add(key)
        item = self._layers.get(key)
        options.setdefault("state", "normal")
        if item is None:
            item = getattr(self.widget_canvas, "create_" + kind)(*coords, **options)
            self._layers[key] = item
            self._item_coords[item] = coords
            self._item_options[item] = dict(options)
        else:
            self._coords(item, *coords)
            self._configure(item, **options)
            self.widget_canvas.tag_raise(item)
        return item

    def _finish_layers(self):
        if not self._building:
            return
        for key, item in self._layers.items():
            tag = key[0]
            if tag in self._building and key not in self._layer_used[tag]:
                self._configure(item, state="hidden")
        self._building.clear()

    def _live(self, key, kind, *coords, visible=True, **options):
        item = self._live_items.get(key)
        options["state"] = "normal" if visible else "hidden"
        if item is None:
            item = getattr(self.widget_canvas, "create_" + kind)(*coords, **options)
            self._live_items[key] = item
            self._item_coords[item] = coords
            self._item_options[item] = dict(options)
        else:
            self._coords(item, *coords)
            self._configure(item, **options)
        return item

    def hide(self):
        self.drag = self.hdrag = None
        self.last_tap = (None, 0.0)
        super().hide()

    def destroy(self):
        self.hide()
        super().destroy()

    def _read_param_snapshot(self):
        proc = self.processor
        if proc is None:
            return None
        ctrls = getattr(proc, "controllers_dict", None)
        if not ctrls:
            return None
        return tuple((sym, ctrl.value) for sym, ctrl in ctrls.items())

    def update(self):
        if not getattr(self, "shown", True):
            return
        zc = getattr(self, "zyngui_control", None)
        if zc is not None and not getattr(zc, "shown", True):
            return
        if self.processor is None:
            return

        now = time.monotonic()
        snap = self._read_param_snapshot()
        params_changed = (snap != self._last_update_params)
        if params_changed:
            self._last_update_params = snap
            self._last_param_ts = now

        knob_active = (now - self._last_param_ts) < KNOB_ACTIVE_HOLD_SEC
        interval = KNOB_MONITOR_SEC if knob_active else REFRESH_SEC

        if self._last_monitor_ts <= 0.0 or (now - self._last_monitor_ts) >= interval:
            self._last_monitor_ts = now
            super().update()
            return

        want_title = self._page_title() if getattr(self, "title_shown", True) else ""
        page_changed = (self._current_group() != self.last_group or want_title != self.title or self.tabs_drawn is None)
        if params_changed or page_changed:
            self.refresh_gui()

    def set_processor(self, processor):
        if self.processor is not processor:
            self.drag = self.hdrag = None
            self.last_tap = (None, 0.0)
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None
        super().set_processor(processor)

    def on_size(self, event):
        if not super().on_size(event):
            return
        self.widget_canvas.grid(row=0, column=0, sticky='news')
        self._clear()
        self.refresh_gui()

    def _clear(self):
        """Empty canvas: everything is drawn again on the next refresh (tab switch, resize)."""
        self.widget_canvas.delete("all")
        self._item_coords.clear()
        self._item_options.clear()
        self._layers.clear()
        self._building.clear()
        self._layer_used.clear()
        self._live_items.clear()
        self.title = None            # knob page name shown now
        self.tabs_drawn = None       # (tab, size, title) the tab bar was drawn for
        self.wave_view = None        # values the waveform was drawn for
        self.wave_drawn = 0.0        # when it was drawn
        self.tiles_view = None
        self.tile_boxes = []         # (x0, y0, x1, y1, source index)
        self.value_boxes = []        # Osc: (x0, y0, x1, y1, symbol, min, max, px per step): Pitch, Fine
        self.info_view = None
        self.info_params = None
        self.notes_view = None       # text of the sounding notes shown now
        self.meter_view = None       # meter height shown now
        self.mod_view = None         # values the Mod tab curves were drawn for
        self.mod_drawn = 0.0
        self.route_boxes = []        # (x0, y0, x1, y1, symbol)
        self.mark_view = object()        # where the phase mark is shown, None = hidden
        self.mark_item = None
        self.fold_view = None        # values the Fold tab was drawn for
        self.fold_drawn = 0.0
        self.gate_view = None        # values the Gate tab was drawn for
        self.gate_drawn = 0.0
        self.gate_live = None        # bar height and cutoff mark drawn
        self.gate_buttons = []       # (x0, y0, x1, y1, value)
        self.env_view = None
        self.env_drawn = 0.0
        self.env_points = [object(), object()]   # point position drawn per FG
        self.env_buttons = []        # (x0, y0, x1, y1, symbol, value)
        self.depth_box = None        # FG2 -> Timbre box
        self.env_curves = [None, None]   # (x0, y0, x1, y1) of each curve area
        self.mx_items = None         # Matrix: (si, di) -> (rectangle, text)
        self.mx_vals = {}            # (si, di) -> value drawn
        self.mx_labels = []          # source name items
        self.mx_info = None          # text of the line under the grid
        self.dl_view = None          # values the Delay tab was drawn for
        self.dl_drawn = 0.0
        self.dl_live = None          # level bar drawn
        self.dl_buttons = []         # (x0, y0, x1, y1, value)
        self.dl_boxes = []           # (x0, y0, x1, y1, symbol, min, max, px per step)
        self.play_view = None        # values the Play tab was drawn for
        self.play_drawn = 0.0
        self.play_slots = None       # what the voice slots show
        self.play_buttons = []       # (x0, y0, x1, y1, value)
        self.slot_boxes = []         # (x0, y0, x1, y1, voices)

    # ---------- plugin access ----------
    def _page_title(self):
        try:
            return str(self.zyngui_control.screen_title or "")
        except Exception:
            return ""

    def _zval(self, sym, default):
        try:
            return float(self.processor.controllers_dict[sym].value)
        except Exception:
            return default

    def _zset(self, sym, value):
        try:
            z = self.processor.controllers_dict[sym]
            if z.value != value:
                z.set_value(value)
            return True
        except Exception as e:
            logging.debug("Eka Fold widget: can't set %s => %s", sym, e)
            return False

    def _route(self, sym):
        return 1 if self._zval(sym, ROUTE_DEFAULTS[sym]) >= 0.5 else 0

    def _mon(self, key, default=0.0):
        try:
            return float((self.monitors or {}).get(key, default))
        except Exception:
            return default

    def _fit_font(self, text, room, size=None):
        """The largest font from `size` (default: the normal one) down to 7 in which text is at most room wide.
        Remembered: measuring makes Tk fonts, slow on the Pi."""
        fam = zynthian_gui_config.font_family
        top = size or self._font_size()
        key = (text, int(room), top)
        cache = self.__dict__.setdefault("fit_cache", {})
        if key in cache:
            return cache[key]
        if len(cache) > 500:
            cache.clear()
        fonts = self.__dict__.setdefault("fit_fonts", {})
        out = (fam, 7)
        for fs in range(top, 6, -1):
            try:
                if fs not in fonts:
                    fonts[fs] = tkinter.font.Font(family=fam, size=fs)
                if fonts[fs].measure(text) <= room:
                    out = (fam, fs)
                    break
            except Exception:
                out = (fam, fs)
                break
        cache[key] = out
        return out

    def _font_size(self):
        return max(8, min(max(self.height, 20) // 14, 13))

    def _font(self, size=None):
        return (zynthian_gui_config.font_family, size or self._font_size())

    def _btn_h(self):
        """Height of a row of touch buttons or sliders, sized for fingers."""
        fs = self._font_size()
        h = max(int(self.height), 60)
        return max(2 * fs + 6, min(60, int(h * 0.135)))

    def _btn_font_size(self):
        fs = self._font_size()
        return min(15, fs + 2) if self._btn_h() >= 46 else fs

    def _line_h(self):
        """Height reserved for a single-line status caption at the bottom."""
        fs = self._font_size()
        return max(20, fs + 12)

    def _header_h(self):
        """Height of the tab bar, sized for fingers."""
        fs = self._font_size()
        if fs not in self.header_h:
            try:
                f = tkinter.font.Font(family=zynthian_gui_config.font_family, size=fs)
                self.header_h[fs] = f.metrics("linespace") + 4
            except Exception:
                self.header_h[fs] = 2 * fs
        h = max(int(self.height), 60)
        return max(self.header_h[fs], min(54, int(h * 0.12)))

    # ---------- tab <-> knob page ----------
    def _page_rows(self):
        """Zynthian's list of control pages: (index, group symbol) of this processor's pages."""
        try:
            rows = self.zyngui_control.list_data
        except Exception:
            return []
        out = []
        for i, row in enumerate(rows):
            if len(row) >= 5 and row[0] and row[3] is self.processor:
                out.append((i, row[0]))
        return out

    def _select_page(self, tab):
        for i, group in self._page_rows():
            if group == TAB_GROUPS[tab]:
                try:
                    self.zyngui_control.select(i)
                except Exception as e:
                    logging.debug("Eka Fold widget: can't select page %s => %s", group, e)
                return

    def _current_group(self):
        try:
            info = self.zyngui_control.screen_info
            if info and len(info) >= 5 and info[3] is self.processor:
                return info[0]
        except Exception:
            pass
        return None

    def _follow_page(self):
        """The knob page changed (a knob or the menu): show its tab. Pages without a tab keep the tab."""
        group = self._current_group()
        if group == self.last_group:
            return
        self.last_group = group
        if group and group in TAB_GROUPS and TAB_GROUPS.index(group) != self.tab:
            self.tab = TAB_GROUPS.index(group)
            self._clear()

    @staticmethod
    def _hit(x0, y0, x1, y1, x, y, pad=2):
        return x0 - pad <= x <= x1 + pad and y0 - pad <= y <= y1 + pad

    # ---------- touch ----------
    def _on_press(self, event):
        if not self.shown or not self.zyngui_control.shown:
            return
        if event.y < self._header_h():                              # tab bar
            for i, (x0, x1) in enumerate(self.tab_boxes):
                if x0 <= event.x < x1:
                    if i != self.tab:
                        self.tab = i
                        self._clear()
                    if TAB_GROUPS[i]:                                # Matrix has no page: the page stays
                        self.last_group = TAB_GROUPS[i]
                        self._select_page(i)                        # a tap on the shown tab also brings its page back
                    self.refresh_gui()
            return
        if self.tab == 1:
            for x0, y0, x1, y1, sym in self.route_boxes:
                if self._hit(x0, y0, x1, y1, event.x, event.y):
                    self._zset(sym, 1 - self._route(sym))
                    self.mod_view = None
                    self.mod_drawn = 0.0                    # a tap shows at once
                    self.refresh_gui()
                    return
        if self.tab == 3:
            for x0, y0, x1, y1, value in self.gate_buttons:
                if self._hit(x0, y0, x1, y1, event.x, event.y):
                    self._zset("gate_mode", value)
                    self.gate_view = None
                    self.gate_drawn = 0.0
                    self.refresh_gui()
                    return
        if self.tab == 4:
            for x0, y0, x1, y1, sym, value in self.env_buttons:
                if self._hit(x0, y0, x1, y1, event.x, event.y):
                    self._zset(sym, value)
                    self.env_view = None
                    self.env_drawn = 0.0
                    self.refresh_gui()
                    return
            b = self.depth_box
            if b and self._hit(b[0], b[1], b[2], b[3], event.x, event.y):
                now = time.monotonic()
                sym = "m_fg2_timbre"
                if self.last_tap[0] == sym and now - self.last_tap[1] < DOUBLE_TAP:
                    self._zset(sym, 0)                      # double tap: reset
                    self.last_tap = (None, 0.0)
                    self.drag = None
                    self.env_view = None
                    self.env_drawn = 0.0
                    self.refresh_gui()
                    return
                self.last_tap = (sym, now)
                self.drag = (sym, int(round(self._zval(sym, 0))), event.y, -100, 100, DRAG_PX)
        if self.tab == DELAY_TAB:
            for x0, y0, x1, y1, value in self.dl_buttons:
                if self._hit(x0, y0, x1, y1, event.x, event.y):
                    self._zset("delay_mode", value)
                    self.dl_view = None
                    self.dl_drawn = 0.0
                    self.refresh_gui()
                    return
            for x0, y0, x1, y1, sym, lo, hi, px in self.dl_boxes:
                if self._hit(x0, y0, x1, y1, event.x, event.y):
                    now = time.monotonic()
                    if self.last_tap[0] == sym and now - self.last_tap[1] < DOUBLE_TAP:
                        self._zset(sym, DL_DEFAULTS[sym])  # double tap: reset
                        self.last_tap = (None, 0.0)
                        self.hdrag = None
                        self.dl_view = None
                        self.dl_drawn = 0.0
                        self.refresh_gui()
                        return
                    self.last_tap = (sym, now)
                    self.hdrag = (sym, int(round(self._zval(sym, DL_DEFAULTS[sym]))), event.x, lo, hi, px)
                    return
        if self.tab == PLAY_TAB:
            for x0, y0, x1, y1, value in self.play_buttons:
                if self._hit(x0, y0, x1, y1, event.x, event.y):
                    self._zset("play_mode", value)
                    self.play_view = self.play_slots = None
                    self.play_drawn = 0.0
                    self.refresh_gui()
                    return
            for x0, y0, x1, y1, n in self.slot_boxes:
                if self._hit(x0, y0, x1, y1, event.x, event.y):
                    self._zset("voices", n)
                    self.play_view = self.play_slots = None
                    self.play_drawn = 0.0
                    self.refresh_gui()
                    return
            return
        if self.tab == MATRIX_TAB:
            cell = self._mx_cell(event.x, event.y)
            if cell:
                sym = cell_sym(*cell)
                self.mx_sel = cell
                now = time.monotonic()
                if self.last_tap[0] == sym and now - self.last_tap[1] < DOUBLE_TAP:
                    self._zset(sym, 0)                      # double tap: reset
                    self.last_tap = (None, 0.0)
                    self.drag = None
                else:
                    self.last_tap = (sym, now)
                    self.drag = (sym, int(round(self._zval(sym, 0))), event.y, -100, 100, DRAG_PX)
                self.refresh_gui()
            return
        if self.tab == 0:
            for x0, y0, x1, y1, i in self.tile_boxes:
                if self._hit(x0, y0, x1, y1, event.x, event.y):
                    self._zset("source", i)
                    self.tiles_view = self.wave_view = self.info_view = None
                    self.wave_drawn = 0.0
                    self.refresh_gui()
                    return
            for x0, y0, x1, y1, sym, lo, hi, px in self.value_boxes:
                if self._hit(x0, y0, x1, y1, event.x, event.y):
                    now = time.monotonic()
                    if self.last_tap[0] == sym and now - self.last_tap[1] < DOUBLE_TAP:
                        self._zset(sym, 0)                  # double tap: reset
                        self.last_tap = (None, 0.0)
                        self.drag = None
                        self.tiles_view = self.notes_view = None
                        self.refresh_gui()
                        return
                    self.last_tap = (sym, now)
                    self.drag = (sym, int(round(self._zval(sym, 0))), event.y, lo, hi, px)
                    return

    def _apply_drag(self, x, y):
        if self.hdrag:                                  # a slider: left / right
            sym, start, x0, lo, hi, px = self.hdrag
            value = max(lo, min(hi, start + int((x - x0) / px)))
            if value != int(round(self._zval(sym, start))):
                self._zset(sym, value)
                self.dl_view = None
                self.dl_drawn = 0.0
                self.refresh_gui()
            return
        if not self.drag:
            return
        sym, start, y0, lo, hi, px = self.drag
        value = max(lo, min(hi, start + int((y0 - y) / px)))
        if value != int(round(self._zval(sym, 0))):
            self._zset(sym, value)
            self.env_view = self.tiles_view = self.notes_view = self.dl_view = None
            self.dl_drawn = 0.0
            self.refresh_gui()

    def _on_motion(self, event):
        if not self.shown or not self.zyngui_control.shown:
            return
        if not (self.hdrag or self.drag):
            return
        now = time.monotonic()
        if (now - self._last_drag_ts) < DRAG_INTERVAL:
            self._pending_drag = (event.x, event.y)
            return
        self._last_drag_ts = now
        self._last_param_ts = now
        self._pending_drag = None
        self._apply_drag(event.x, event.y)

    def _on_unmap(self, event=None):
        self._pending_drag = None
        self.drag = None
        self.hdrag = None

    def _on_release(self, event):
        if not self.shown or not self.zyngui_control.shown:
            return
        if self._pending_drag is not None:
            px, py = self._pending_drag
            self._pending_drag = None
            self._apply_drag(px, py)
        self.drag = None
        self.hdrag = None

    # ---------- drawing ----------
    def refresh_gui(self):
        if not self.processor:
            return
        self._follow_page()
        self._draw_tabs()
        self._draw_title()
        if self.tab == 0:
            self._draw_osc()
        elif self.tab == 1:
            self._draw_mod()
        elif self.tab == 2:
            self._draw_fold()
        elif self.tab == 3:
            self._draw_gate()
        elif self.tab == 4:
            self._draw_env()
        elif self.tab == DELAY_TAB:
            self._draw_delay()
        elif self.tab == PLAY_TAB:
            self._draw_play()
        elif self.tab == MATRIX_TAB:
            self._draw_matrix()
        self._finish_layers()

    @staticmethod
    def _stretch_tabs(widths, target):
        """Grow the narrowest tabs first until the row fills target, giving every tab a wide touch target."""
        extra = target - sum(widths)
        if extra <= 0:
            return widths
        ws = [float(x) for x in widths]
        while extra > 0.5:
            lo = min(ws)
            lows = [i for i, x in enumerate(ws) if x <= lo + 0.5]
            higher = [x for x in ws if x > lo + 0.5]
            step = min(extra / len(lows), (min(higher) - lo) if higher else extra / len(lows))
            for i in lows:
                ws[i] += step
            extra -= step * len(lows)
        return [int(x) for x in ws]

    def _tab_metrics(self, title):
        """(font size, padding, widths, title shown): the tabs and the page title share the top line. Narrow tabs
        grow to fill all available width so every tab stays wide and in a fixed place across pages."""
        fam, fs = zynthian_gui_config.font_family, self._font_size()
        title_fs = max(7, fs - 2)
        gap = 3

        fonts = self.__dict__.setdefault("fit_fonts", {})
        known = self.__dict__.setdefault("tab_widths", {})    # (size, text) -> px: the tab names do not change

        def measure(size, text):
            if (size, text) in known:
                return known[(size, text)]
            try:
                if size not in fonts:
                    fonts[size] = tkinter.font.Font(family=fam, size=size)
                px = fonts[size].measure(text)
            except Exception:
                px = len(text) * size
            if len(known) > 300:
                known.clear()
            known[(size, text)] = px
            return px
        w = max(self.width, 80)
        title_w = max(measure(title_fs, "Timbre"), measure(title_fs, title)) if title else 0
        for show in ((True, False) if title else (False,)):
            avail = w - 4 - (title_w + 12 if show else 0)
            target = avail - gap * len(TABS)
            for size in range(fs, max(7, fs - 4) - 1, -1):
                for pad in (size, size // 2, 4):
                    widths = [measure(size, t) + pad for t in TABS]
                    if sum(widths) <= target:
                        return size, pad, self._stretch_tabs(widths, target), show
        size = max(7, fs - 4)
        return size, 4, [measure(size, t) + 4 for t in TABS], False

    def _draw_tabs(self):
        title = self._page_title()
        key = (self.tab, self.width, self.height, title)
        if key == self.tabs_drawn:
            return
        self.tabs_drawn = key
        self._begin_layer("tabs")
        hh = self._header_h()
        size, pad, widths, show = self._tab_metrics(title)
        self.title_shown = show
        self.title = None                                 # the title follows (shown or not)
        x = 2
        self.tab_boxes = []
        for i, (t, tw) in enumerate(zip(TABS, widths)):
            sel = i == self.tab
            self._create("rectangle", x, 1, x + tw, hh - 2, outline=TAB_COLOR, fill=(TAB_COLOR if sel else ""), tags="tabs")
            self._create("text", x + tw / 2, hh / 2, text=t, font=self._font(size), tags="tabs",
                          fill=("#000000" if sel else TAB_COLOR))
            self.tab_boxes.append((max(0, x - 2), x + tw + 1))
            x += tw + 3

    def _draw_title(self):
        title = self._page_title()
        if not getattr(self, "title_shown", True):
            title = ""                                    # no room beside the tabs
        if title == self.title:
            return
        self.title = title
        self._begin_layer("title")
        self._create("text", max(self.width, 20) - 6, self._header_h() / 2, anchor="e", text=title, tags="title",
                      fill=zynthian_gui_config.color_tx_off, font=self._font(max(7, self._font_size() - 2)))

    # ---------- Osc tab ----------
    def _osc_layout(self):
        """Boxes: the top row (Source tiles, then Pitch and Fine), the waveform, the meter at its right, the line
        of what the knobs do, the notes line."""
        w, h = max(int(self.width), 60), max(int(self.height), 60)
        hh, fs, bh, lh = self._header_h(), self._font_size(), self._btn_h(), self._line_h()
        tiles = (4, hh + 4, w - 4, hh + 4 + bh)
        meter_w = max(6, fs // 2 + 2)
        notes_y = h - lh // 2 - 2
        info_y = notes_y - fs - 6
        wave = (4, tiles[3] + 6, w - meter_w - 12, info_y - fs // 2 - 4)
        meter = (w - meter_w - 4, wave[1], w - 4, wave[3])
        return tiles, wave, meter, notes_y, info_y

    def _source(self):
        return int(_clamp(round(self._zval("source", 0)), 0, len(SOURCES) - 1))

    def _knobs(self):
        return tuple(_clamp(self._zval(k, 50.0) / 100.0, 0.0, 1.0) for k in ("harmonics", "color", "morph"))

    def _draw_osc(self):
        tiles, wave, meter, notes_y, info_y = self._osc_layout()
        self._draw_tiles(tiles)
        self._draw_wave(wave)
        self._draw_info(info_y)
        self._draw_meter(meter)
        self._draw_notes(notes_y)

    def _draw_tiles(self, box):
        source = self._source()
        pitch, fine = int(round(self._zval("pitch", 0))), int(round(self._zval("fine", 0)))
        view = (box, source, pitch, fine)
        if view == self.tiles_view:
            return
        self.tiles_view = view
        self._begin_layer("tiles")
        self.tile_boxes = []
        self.value_boxes = []
        x0, y0, x1, y1 = box
        # the largest font in which the six tiles and the two boxes fit side by side; on a very narrow screen the
        # boxes say only P and F
        fonts = self.__dict__.setdefault("fit_fonts", {})
        fam = zynthian_gui_config.font_family
        top_fs = self._font_size()
        key = (x1 - x0, top_fs)
        fit = self.__dict__.setdefault("tile_fit", {}).get(key)
        for short in (() if fit else (False, True)):
            for fs in range(top_fs, 6, -1):
                try:
                    if fs not in fonts:
                        fonts[fs] = tkinter.font.Font(family=fam, size=fs)
                    bw = fonts[fs].measure("F +100" if short else "Fine +100") + 8
                    need = max(fonts[fs].measure(n) for n in SOURCES) + 4
                except Exception:
                    bw, need = 9 * fs, 5 * fs
                tw = min((x1 - x0 - 2 * bw - 8) / len(SOURCES), 140)
                last = (short, fs, bw, tw)
                if tw - 4 >= need:
                    fit = last
                    break
            if fit:
                break
        if not fit:
            fit = last                                    # the smallest: short labels, 7 pt
        self.tile_fit[key] = fit
        short, fs, bw, tw = fit
        font = (fam, fs)
        for i, name in enumerate(SOURCES):
            bx = x0 + i * tw
            on = i == source
            self._create("rectangle", bx, y0, bx + tw - 4, y1, outline=TILE_ON, fill=(TILE_ON if on else TILE_OFF),
                               tags="tiles")
            self._create("text", bx + (tw - 4) / 2, (y0 + y1) / 2, text=name, font=font,
                          fill=("#000000" if on else zynthian_gui_config.color_tx), tags="tiles")
            self.tile_boxes.append((bx, y0, bx + tw - 4, y1, i))
        names = ("P", "F") if short else ("Pitch", "Fine")
        for k, (sym, text, lo, hi, px) in enumerate((("pitch", "%s %+d" % (names[0], pitch), -24, 24, PITCH_DRAG_PX),
                                                    ("fine", "%s %+d" % (names[1], fine), -100, 100, DRAG_PX))):
            bx1 = x1 - (1 - k) * (bw + 4)
            bx0 = bx1 - bw
            self._create("rectangle", bx0, y0, bx1, y1, outline=ROUTE_OFF, tags="tiles")
            self._create("text", (bx0 + bx1) / 2, (y0 + y1) / 2, text=text, font=font,
                          fill=zynthian_gui_config.color_tx, tags="tiles")
            self.value_boxes.append((bx0, y0, bx1, y1, sym, lo, hi, px))

    def _draw_wave(self, box):
        source, knobs = self._source(), self._knobs()
        view = (box, source, knobs if source else None)
        if view == self.wave_view:
            return
        now = time.monotonic()
        if self.wave_view is not None and now - self.wave_drawn < CURVE_PERIOD:
            return                                        # changed again: drawn on a later refresh
        self.wave_view = view
        self.wave_drawn = now
        self._begin_layer("wave")
        x0, y0, x1, y1 = box
        mid = (y0 + y1) / 2
        self._create("rectangle", x0, y0, x1, y1, outline=AXIS_COLOR, tags="wave")
        self._create("line", x0, mid, x1, mid, fill=AXIS_COLOR, tags="wave")
        n = max(int((x1 - x0) / 2), 8)
        values = principal_values(source, *knobs, n)
        self._create("line", *wave_points(values, x0, x1, y0, y1), fill=WAVE_COLOR, width=2, tags="wave")

    def _draw_info(self, y):
        params = (y, self.width, self._source(), self._knobs())
        if params == self.info_params:
            return
        self.info_params = params
        text = source_text(self._source(), *self._knobs())
        view = (y, self.width, text)
        if view == self.info_view:
            return
        self.info_view = view
        self._begin_layer("info")
        self._create("text", 6, y, anchor="w", text=text, font=self._font(max(7, self._font_size() - 2)),
                      fill=LABEL_COLOR, tags="info")

    def _draw_meter(self, box):
        x0, y0, x1, y1 = box
        db = self._mon("out_peak", -100.0)
        frac = min(max((db + METER_DB) / METER_DB, 0.0), 1.0)
        hpx = int(round(frac * (y1 - y0)))
        view = (box, hpx, db > -6.0)
        if view == self.meter_view:
            return
        self.meter_view = view
        self._begin_layer("meter")
        self._create("rectangle", x0, y0, x1, y1, outline=AXIS_COLOR, tags="meter")
        if hpx > 0:
            self._create("rectangle", x0 + 1, y1 - hpx, x1 - 1, y1 - 1, outline="",
                               fill=(METER_HOT if db > -6.0 else METER_COLOR), tags="meter")

    def _notes_text(self):
        pitch, fine = self._zval("pitch", 0.0), self._zval("fine", 0.0)
        notes = []
        for i in range(NVOICES):
            n = int(round(self._mon("note%d" % (i + 1), -1.0)))
            if 0 <= n <= 127 and n not in notes:
                notes.append(n)
        if not notes:
            return ""
        return "   ".join("%s %.1f Hz" % (note_name(n), note_freq(n, pitch, fine)) for n in sorted(notes))

    def _draw_notes(self, y):
        text = self._notes_text()
        view = (y, self.width, text)
        if view == self.notes_view:
            return
        self.notes_view = view
        self._begin_layer("notes")
        self._create("text", 6, y, anchor="w", text=text, font=self._fit_font(text, self.width - 12), fill=NOTE_COLOR,
                      tags="notes")

    # ---------- Mod tab ----------
    def _mod_layout(self):
        """Boxes: Mod OSC (left), the route arrows (middle), Principal (right); the bottom line (Index, mode)."""
        w, h = max(int(self.width), 60), max(int(self.height), 60)
        hh, fs = self._header_h(), self._font_size()
        bottom = 2 * fs + 10                            # the Index is drawn larger than the rest
        y0, y1 = hh + 4, h - bottom - 4
        xa, xb = int(w * 0.34), int(w * 0.66)
        left = (4, y0, xa - 4, y1)
        mid = (xa + 4, y0, xb - 4, y1)
        right = (xb + 4, y0, w - 4, y1)
        return left, mid, right, h - bottom / 2 - 2

    def _mod_values(self):
        return (int(round(self._zval("mod_shape", 1))), int(round(self._zval("mod_mode", 2))),
                self._zval("mod_freq", 30.0), self._zval("mod_index", 0.0) / 100.0,
                self._route("route_fm"), self._route("route_am"), self._route("route_sync"),
                self._route("route_timbre"))

    def _draw_mod(self):
        left, mid, right, bottom_y = self._mod_layout()
        vals = self._mod_values()
        view = (left, mid, right, vals)
        if view != self.mod_view:
            now = time.monotonic()
            if self.mod_view is None or now - self.mod_drawn >= CURVE_PERIOD:
                self.mod_view = view
                self.mod_drawn = now
                self._draw_mod_static(left, mid, right, bottom_y, vals)
                self.mark_view = object()
        self._draw_mod_mark(left, vals)

    def _box_label(self, box, text, tag):
        self._create("text", box[0] + 4, box[1] + 2, anchor="nw", text=text, fill=LABEL_COLOR,
                                       font=self._font(max(7, self._font_size() - 2)), tags=tag)

    def _curve_box(self, box):
        """The part of a block under its label."""
        lh = self._font_size() + 6
        return box[0] + 4, box[1] + lh, box[2] - 4, box[3] - 4

    def _draw_mod_static(self, left, mid, right, bottom_y, vals):
        shape, mode, u, index, fm, am, sync, timb = vals
        self._begin_layer("mod")
        fs = self._font_size()
        # Mod OSC block: one period of its shape
        self._create("rectangle", *left, outline=AXIS_COLOR, tags="mod")
        self._box_label(left, "Mod OSC", "mod")
        x0, y0, x1, y1 = self._curve_box(left)
        mid_y, amp = (y0 + y1) / 2.0, (y1 - y0) / 2.0 * 0.85
        n = max(int((x1 - x0) / 2), 8)
        pts = []
        for i in range(n + 1):
            pts += [x0 + i * (x1 - x0) / n, mid_y - mod_value(shape, i / n) * amp]
        self._create("line", x0, mid_y, x1, mid_y, fill=AXIS_COLOR, tags="mod")
        self._create("line", *pts, fill=WAVE_COLOR, width=2, tags="mod")
        # the route arrows
        self.route_boxes = []
        mx0, my0, mx1, my1 = mid
        gap = 6
        bh = (my1 - my0 - (len(ROUTES) - 1) * gap) / float(len(ROUTES))
        for i, (sym, name) in enumerate(ROUTES):
            on = (fm, am, sync, timb)[i]
            by0 = my0 + i * (bh + gap)
            by1 = by0 + bh
            col = ROUTE_ON if on else ROUTE_OFF
            self._create("rectangle", mx0, by0, mx1, by1, outline=col, fill=(col if on else ""), tags="mod")
            self._create("text", (mx0 + mx1) / 2, (by0 + by1) / 2, text=name + " \u2192",
                          font=self._fit_font(name + " \u2192", mx1 - mx0 - 8, self._btn_font_size()),
                          fill=("#000000" if on else zynthian_gui_config.color_tx), tags="mod")
            self.route_boxes.append((mx0, by0, mx1, by1, sym))
        # Principal block: the result
        self._create("rectangle", *right, outline=AXIS_COLOR, tags="mod")
        self._box_label(right, "Principal" + (" at C4" if mode == 0 else ""), "mod")
        x0, y0, x1, y1 = self._curve_box(right)
        mid_y, amp = (y0 + y1) / 2.0, (y1 - y0) / 2.0 * 0.85
        rel = mod_ratio(mode, u)
        cycles = 2.0
        if rel >= 0.25:                                 # show whole Mod periods when the Mod OSC is slower
            cycles = min(max(2.0, 2.0 / rel), 8.0)
        n = max(int((x1 - x0) / 2), 8)
        vals_y = result_values(rel, shape, index, fm, am, sync, n, cycles)   # before the Timbre section
        pts = []
        for i, y in enumerate(vals_y):
            pts += [x0 + i * (x1 - x0) / n, mid_y - y * amp]
        self._create("line", x0, mid_y, x1, mid_y, fill=AXIS_COLOR, tags="mod")
        self._create("line", *pts, fill=WAVE_COLOR, width=2, tags="mod")
        # bottom: the Index (large) and the Mod Freq meaning
        self._create("text", 6, bottom_y, anchor="w", text="Index", fill=LABEL_COLOR, font=self._font(), tags="mod")
        try:
            iw = tkinter.font.Font(family=zynthian_gui_config.font_family, size=fs).measure("Index ")
        except Exception:
            iw = 6 * fs
        self._create("text", 6 + iw, bottom_y, anchor="w", text="%d%%" % round(index * 100), fill=NOTE_COLOR,
                      font=(zynthian_gui_config.font_family, int(fs * 1.6), "bold"), tags="mod")
        self._create("text", max(self.width, 60) - 6, bottom_y, anchor="e",
                      text="%s \u00b7 %s" % (freq_text(mode, u), MOD_SHAPES[shape % len(MOD_SHAPES)]),
                      fill=zynthian_gui_config.color_tx, font=self._font(), tags="mod")

    def _draw_mod_mark(self, left, vals):
        """The Mod phase on the Mod OSC shape, while the Mod OSC is slow; moved, not recreated."""
        mshape, mode, u = vals[0], vals[1], vals[2]
        ph = self._mon("mod_phase", -1.0)
        show = mode == 0 and free_hz(u) <= MARK_MAX_HZ and 0.0 <= ph <= 1.0
        x0, y0, x1, y1 = self._curve_box(left)
        if show:
            mid_y, amp = (y0 + y1) / 2.0, (y1 - y0) / 2.0 * 0.85
            x = int(round(x0 + ph * (x1 - x0)))
            y = int(round(mid_y - mod_value(mshape, ph) * amp))
            view = (x, y)
        else:
            view = None
        if view == self.mark_view:
            return
        self.mark_view = view
        r = max(3, self._font_size() // 3)
        x, y = view if view is not None else (0, 0)
        self.mark_item = self._live("modmark", "oval", x - r, y - r, x + r, y + r,
                                    visible=view is not None, fill=MARK_COLOR, outline="", tags="modmark")
        self.widget_canvas.tag_raise("modmark")

    # ---------- Fold tab ----------
    def _fold_layout(self):
        """Boxes: transfer curve (left), wave (right); the bottom: Order line (left half), values (right half)."""
        w, h = max(int(self.width), 60), max(int(self.height), 60)
        hh, fs = self._header_h(), self._font_size()
        bottom = 2 * fs + 12
        y0, y1 = hh + 4, h - bottom - 4
        xa = int(w * 0.45)
        left = (4, y0, xa - 4, y1)
        right = (xa + 4, y0, w - 4, y1)
        order = (10, h - bottom + 2, int(w * 0.42), h - 4)
        return left, right, order, h - bottom / 2 - 2

    def _fold_values(self):
        return (self._zval("timbre", 0.0) / 100.0, self._zval("order", 0.0) / 100.0,
                self._zval("symmetry", 0.0) / 100.0, self._zval("drive", 0.0) / 100.0)

    def _fold_source(self):
        source = self._source()
        return (source, self._knobs() if source else None)

    def _draw_fold(self):
        left, right, order, bottom_y = self._fold_layout()
        vals = self._fold_values()
        src = self._fold_source()
        view = (left, right, vals, src)
        if view == self.fold_view:
            return
        now = time.monotonic()
        if self.fold_view is not None and now - self.fold_drawn < CURVE_PERIOD:
            return                                        # changed again: drawn on a later refresh
        self.fold_view = view
        self.fold_drawn = now
        timbre, o, sym, drive = vals
        self._begin_layer("fold")
        wf, ws, wm = order_weights(o)
        a = cheb_coefs(ws, wm) if wf < 1.0 and timbre > 0.0 else None
        # transfer curve, with the diagonal (no change) behind it
        self._create("rectangle", *left, outline=AXIS_COLOR, tags="fold")
        self._box_label(left, "In \u2192 Out", "fold")
        x0, y0, x1, y1 = self._curve_box(left)
        side = min(x1 - x0, y1 - y0)
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        half = side / 2.0 * 0.92
        self._create("line", cx - half, cy, cx + half, cy, fill=AXIS_COLOR, tags="fold")
        self._create("line", cx, cy - half, cx, cy + half, fill=AXIS_COLOR, tags="fold")
        self._create("line", cx - half, cy + half, cx + half, cy - half, fill=AXIS_COLOR, dash=(2, 3), tags="fold")
        n = max(int(side / 2), 16)
        pts = []
        for i in range(n + 1):
            xin = -1.0 + 2.0 * i / n
            pts += [cx + xin * half, cy - shape(xin, timbre, o, sym, drive, a) * half]
        self._create("line", *pts, fill=WAVE_COLOR, width=2, tags="fold")
        # the Principal (the Source's wave) through it, 2 periods, DC removed
        self._create("rectangle", *right, outline=AXIS_COLOR, tags="fold")
        self._box_label(right, "Principal \u2192 Timbre", "fold")
        x0, y0, x1, y1 = self._curve_box(right)
        mid_y, amp = (y0 + y1) / 2.0, (y1 - y0) / 2.0 * 0.85
        n = max(int((x1 - x0) / 2), 16)
        ys = [shape(x, timbre, o, sym, drive, a) for x in principal_values(src[0], *(src[1] or (0, 0, 0)), n)]
        mean = sum(ys[:-1]) / n
        pts = []
        for i, y in enumerate(ys):
            pts += [x0 + i * (x1 - x0) / n, mid_y - (y - mean) * amp]
        self._create("line", x0, mid_y, x1, mid_y, fill=AXIS_COLOR, tags="fold")
        self._create("line", *pts, fill=CURVE2_COLOR, width=2, tags="fold")
        # Order line: Folder - Saw - M, the mark at Order
        ox0, oy0, ox1, oy1 = order
        ly = oy0 + (oy1 - oy0) * 0.35
        fs = self._font_size()
        small = self._font(max(7, fs - 2))
        self._create("line", ox0, ly, ox1, ly, fill=ROUTE_OFF, width=2, tags="fold")
        for k, name in enumerate(ORDER_NAMES):
            x = ox0 + k * (ox1 - ox0) / 2.0
            share = (wf, ws, wm)[k]
            self._create("oval", x - 3, ly - 3, x + 3, ly + 3, fill=(ROUTE_ON if share > 0.0 else ROUTE_OFF), outline="",
                          tags="fold")
            self._create("text", x, oy1, anchor=("sw" if k == 0 else "se" if k == 2 else "s"), text=name, font=small,
                          fill=(zynthian_gui_config.color_tx if share > 0.0 else LABEL_COLOR), tags="fold")
        mx = ox0 + o * (ox1 - ox0)
        r = max(4, fs // 2)
        self._create("oval", mx - r, ly - r, mx + r, ly + r, fill=MARK_COLOR, outline="", tags="fold")
        vals_t = (round(timbre * 100), round(sym * 100), round(drive * 100))
        text = "Timbre %d%%  Sym %+d  Drive %d%%" % vals_t
        room = max(self.width, 60) - 6 - ox1 - 2 * fs   # right of the Order line
        try:
            if tkinter.font.Font(family=zynthian_gui_config.font_family, size=fs).measure(text) > room:
                text = "T %d  S %+d  D %d" % vals_t
        except Exception:
            pass
        self._create("text", max(self.width, 60) - 6, bottom_y, anchor="e", text=text,
                      fill=zynthian_gui_config.color_tx, font=self._font(), tags="fold")

    # ---------- Gate tab ----------
    def _gate_layout(self):
        """Buttons row (full width), the response box, the vactrol bar at its right, the bottom line."""
        w, h = max(int(self.width), 60), max(int(self.height), 60)
        hh, fs, bh, lh = self._header_h(), self._font_size(), self._btn_h(), self._line_h()
        buttons = (4, hh + 4, w - 4, hh + 4 + bh)
        bar_w = max(8, fs)
        bottom = h - lh // 2 - 2
        plot = (4, buttons[3] + 6, w - bar_w - 14, h - lh - 4)
        bar = (w - bar_w - 4, plot[1], w - 4, plot[3])
        return buttons, plot, bar, bottom

    def _gate_values(self):
        return (int(round(self._zval("gate_mode", 2))), self._zval("gate_decay", 30.0) / 100.0,
                self._zval("gate_res", 0.0) / 100.0, self._zval("level", 80.0) / 100.0)

    @staticmethod
    def _fx(f, x0, x1):
        return x0 + (x1 - x0) * math.log10(f / LPG_FMIN) / math.log10(LPG_FMAX / LPG_FMIN)

    @staticmethod
    def _dby(db, y0, y1):
        db = max(DB_BOTTOM, min(DB_TOP, db))
        return y0 + (y1 - y0) * (DB_TOP - db) / (DB_TOP - DB_BOTTOM)

    def _draw_gate(self):
        buttons, plot, bar, bottom = self._gate_layout()
        vals = self._gate_values()
        view = (buttons, plot, bar, vals)
        if view != self.gate_view:
            now = time.monotonic()
            if self.gate_view is None or now - self.gate_drawn >= CURVE_PERIOD:
                self.gate_view = view
                self.gate_drawn = now
                self._draw_gate_static(buttons, plot, bar, bottom, vals)
                self.gate_live = None
        self._draw_gate_live(plot, bar, vals[0])

    def _draw_gate_static(self, buttons, plot, bar, bottom, vals):
        mode, decay, res, level = vals
        self._begin_layer("gate")
        # mode buttons
        self.gate_buttons = []
        bx0, by0, bx1, by1 = buttons
        bw = (bx1 - bx0) / 3.0
        for i, name in enumerate(GATE_MODES):
            on = i == mode
            x0 = bx0 + i * bw
            self._create("rectangle", x0, by0, x0 + bw - 4, by1, outline=ROUTE_ON if on else ROUTE_OFF,
                               fill=(ROUTE_ON if on else ""), tags="gate")
            self._create("text", x0 + (bw - 4) / 2, (by0 + by1) / 2, text=name,
                          font=self._fit_font(name, bw - 10, self._btn_font_size()),
                          fill=("#000000" if on else zynthian_gui_config.color_tx), tags="gate")
            self.gate_buttons.append((x0, by0, x0 + bw - 4, by1, i))
        # response for a few vactrol states, brightest = open
        x0, y0, x1, y1 = plot
        self._create("rectangle", *plot, outline=AXIS_COLOR, tags="gate")
        for f in (100.0, 1000.0, 10000.0):
            x = self._fx(f, x0, x1)
            self._create("line", x, y0, x, y1, fill=AXIS_COLOR, tags="gate")
            self._create("text", x + 2, y1 - 2, anchor="sw", text=("%dk" % (f / 1000) if f >= 1000 else "%d" % f),
                          fill=LABEL_COLOR, font=self._font(max(7, self._font_size() - 3)), tags="gate")
        y = self._dby(0.0, y0, y1)
        self._create("line", x0, y, x1, y, fill=AXIS_COLOR, dash=(2, 3), tags="gate")
        n = max(int((x1 - x0) / 3), 16)
        shades = ["#4dabf7", "#3a82bd", "#2c6190", "#204766"]
        for k, g in enumerate(VAC_LEVELS):
            pts = []
            for i in range(n + 1):
                f = LPG_FMIN * (LPG_FMAX / LPG_FMIN) ** (i / n)
                pts += [x0 + (x1 - x0) * i / n, self._dby(lpg_db(f, g, mode, res), y0, y1)]
            self._create("line", *pts, fill=shades[k], width=(2 if k == 0 else 1), tags="gate")
        self._box_label(plot, "g = 1, 3/4, 1/2, 1/4", "gate")
        # the vactrol bar frame
        self._create("rectangle", *bar, outline=AXIS_COLOR, tags="gate")
        # bottom: Decay, Resonance, Level
        self._create("text", 6, bottom, anchor="w", text="Decay %s  Res %d%%  Level %d%%" % (
            ms_text(decay_ms(decay)), round(res * 100), round(level * 100)),
            fill=zynthian_gui_config.color_tx, font=self._font(), tags="gate")

    def _draw_gate_live(self, plot, bar, mode):
        """The vactrol bar and the cutoff mark: redrawn only when they changed (two small items)."""
        g = self._mon("gate_level", -1.0)
        bx0, by0, bx1, by1 = bar
        hpx = int(round(max(0.0, min(1.0, g)) * (by1 - by0))) if g >= 0.0 else 0
        fcut = lpg_cutoff(g, mode) if g >= 0.0 else None
        mx = int(round(self._fx(max(LPG_FMIN, min(LPG_FMAX, fcut)), plot[0], plot[2]))) if fcut else None
        view = (hpx, mx)
        if view == self.gate_live:
            return
        self.gate_live = view
        self._live("gatebar", "rectangle", bx0 + 1, by1 - hpx, bx1 - 1, by1 - 1,
                   visible=hpx > 0, fill=MARK_COLOR, outline="", tags="gatelive")
        r = max(3, self._font_size() // 3)
        x = mx if mx is not None else plot[0]
        self._live("gatecut", "polygon", x - r, plot[1], x + r, plot[1], x, plot[1] + 2 * r,
                   visible=mx is not None, fill=MARK_COLOR, outline="", tags="gatelive")
        self.widget_canvas.tag_raise("gatelive")

    # ---------- Env tab ----------
    def _env_layout(self):
        """Two rows (FG1, FG2): label column, curve, mode buttons stacked at the right."""
        w, h = max(int(self.width), 60), max(int(self.height), 60)
        hh, fs = self._header_h(), self._font_size()
        top = hh + 4
        rh = (h - top - 4) / 2.0
        label_w = max(int(w * 0.27), 8 * fs)
        btn_w = max(int(w * 0.24), 6 * fs)
        rows = []
        for i in range(2):
            y0 = top + i * rh
            y1 = y0 + rh - 6
            rows.append(((4, y0, label_w, y1), (label_w + 6, y0, w - btn_w - 10, y1), (w - btn_w - 4, y0, w - 4, y1)))
        return rows

    def _env_values(self):
        fg2_other = tuple(name for sym, name, _ in MATRIX_DSTS
                          if sym != "timbre" and int(round(self._zval("m_fg2_%s" % sym, 0))) != 0)
        return (self._zval("fg1_rise", 5.0), self._zval("fg1_fall", 300.0), int(round(self._zval("fg1_mode", 1))),
                self._zval("fg2_rise", 300.0), self._zval("fg2_fall", 800.0), int(round(self._zval("fg2_mode", 1))),
                int(round(self._zval("m_fg2_timbre", 0))), fg2_other)

    def _draw_env(self):
        rows = self._env_layout()
        vals = self._env_values()
        view = (rows, vals)
        if view != self.env_view:
            now = time.monotonic()
            if self.env_view is None or now - self.env_drawn >= CURVE_PERIOD or self.drag:
                self.env_view = view
                self.env_drawn = now
                self._draw_env_static(rows, vals)
                self.env_points = [object(), object()]
        self._draw_env_points(vals)

    def _draw_env_static(self, rows, vals):
        self._begin_layer("env")
        self.env_buttons = []
        self.env_curves = [None, None]
        fs = self._font_size()
        small = self._font(max(7, fs - 2))
        for i in range(2):
            rise, fall, mode = vals[3 * i], vals[3 * i + 1], vals[3 * i + 2]
            lab, curve, btns = rows[i]
            # label column
            self._create("text", lab[0] + 2, lab[1] + 2, anchor="nw", text="FG%d → %s" % (i + 1, "Gate" if i == 0 else "Timbre"),
                          fill=zynthian_gui_config.color_tx, font=self._font(), tags="env")
            self._create("text", lab[0] + 2, lab[1] + fs + 10, anchor="nw",
                          text="↗ %s\n↘ %s" % (ms_text(rise), ms_text(fall)),
                          fill=LABEL_COLOR, font=small, tags="env")
            if i == 1:
                depth = vals[6]
                fg2_other = vals[7]
                bh = min(self._btn_h(), max(2 * fs + 6, int((lab[3] - lab[1]) * 0.38)))
                box = (lab[0] + 2, lab[3] - bh, lab[2] - 4, lab[3])
                if fg2_other:
                    extra = "+ " + ", ".join(fg2_other[:2]) + (" +%d" % (len(fg2_other) - 2) if len(fg2_other) > 2 else "")
                    ey = box[1] - 3
                    if ey > lab[1] + fs + 10 + 2 * max(7, fs - 2):
                        self._create("text", lab[0] + 2, ey, anchor="sw", text=extra, fill=NOTE_COLOR,
                                      font=self._fit_font(extra, lab[2] - lab[0] - 6, max(7, fs - 2)), tags="env")
                col = ROUTE_ON if depth else ROUTE_OFF
                self._create("rectangle", *box, outline=col, tags="env")
                dtext = "Timbre %+d%%" % depth
                self._create("text", (box[0] + box[2]) / 2, (box[1] + box[3]) / 2, text=dtext,
                              fill=(NOTE_COLOR if depth else LABEL_COLOR),
                              font=self._fit_font(dtext, box[2] - box[0] - 8, self._btn_font_size()), tags="env")
                self.depth_box = box
            # curve
            self._create("rectangle", *curve, outline=AXIS_COLOR, tags="env")
            x0, y0, x1, y1 = curve[0] + 4, curve[1] + 6, curve[2] - 4, curve[3] - 4
            self.env_curves[i] = (x0, y0, x1, y1)
            segs = fg_shape(rise, fall, mode)
            total = sum(wd for wd, a, b in segs)
            x = x0
            pts = [x0, y1]
            for wd, a, b in segs:
                x += (x1 - x0) * wd / total
                pts += [x, y1 - (y1 - y0) * b]
            self._create("line", *pts, fill=WAVE_COLOR, width=2, tags="env")
            # mode buttons, stacked
            bx0, by0, bx1, by1 = btns
            bh = (by1 - by0 - 8) / 3.0
            bfont = self._fit_font(max(FG_MODES, key=len), bx1 - bx0 - 8, self._btn_font_size())
            for k, name in enumerate(FG_MODES):
                on = k == mode
                yy = by0 + k * (bh + 4)
                self._create("rectangle", bx0, yy, bx1, yy + bh, outline=ROUTE_ON if on else ROUTE_OFF,
                                   fill=(ROUTE_ON if on else ""), tags="env")
                self._create("text", (bx0 + bx1) / 2, yy + bh / 2, text=name, font=bfont,
                              fill=("#000000" if on else zynthian_gui_config.color_tx), tags="env")
                self.env_buttons.append((bx0, yy, bx1, yy + bh, "fg%d_mode" % (i + 1), k))

    def _draw_env_points(self, vals):
        r = max(3, self._font_size() // 3)
        changed = False
        for i in range(2):
            box = self.env_curves[i]
            pos = self._mon("fg%d" % (i + 1), -1.0)
            pt = fg_point(pos, vals[3 * i], vals[3 * i + 1], vals[3 * i + 2]) if box else None
            view = (int(round(box[0] + pt[0] * (box[2] - box[0]))), int(round(box[3] - pt[1] * (box[3] - box[1])))) \
                if pt else None
            if view == self.env_points[i]:
                continue
            changed = True
            self.env_points[i] = view
            tag = "envpt%d" % i
            x, y = view if view is not None else (0, 0)
            self._live(tag, "oval", x - r, y - r, x + r, y + r, visible=view is not None,
                       fill=MARK_COLOR, outline="", tags=(tag, "envpt"))
        if changed and any(self.env_points):
            self.widget_canvas.tag_raise("envpt")

    # ---------- Delay tab ----------
    def _delay_layout(self):
        """Buttons row, the shaper box (left), the EQ box, the level bar at its right, the value boxes, the bottom
        line."""
        w, h = max(int(self.width), 60), max(int(self.height), 60)
        hh, fs, bh, lh = self._header_h(), self._font_size(), self._btn_h(), self._line_h()
        buttons = (4, hh + 4, w - 4, hh + 4 + bh)                     # five modes: the whole width
        bottom = h - lh // 2 - 2
        vy1 = h - lh - 4
        vy0 = vy1 - bh
        bar_w = max(8, fs)
        py0, py1 = buttons[3] + 6, vy0 - 6
        shaper = (4, py0, 4 + max(30, min(int(w * 0.3), py1 - py0)), py1)
        eq = (shaper[2] + 8, py0, w - bar_w - 14, py1)
        bar = (w - bar_w - 4, py0, w - 4, py1)
        values = (4, vy0, w - 4, vy1)
        return buttons, shaper, eq, bar, values, bottom

    def _delay_values(self):
        notes = [int(self._mon("note%d" % (i + 1), -1)) for i in range(NVOICES)]
        note = next((n for n in notes if n >= 0), -1)
        return (int(round(self._zval("delay_mode", 0))), self._zval("delay_time", 50.0), self._zval("delay_fb", 50.0),
                self._zval("delay_mix", 30.0), int(round(self._zval("delay_shaper", 30))),
                int(round(self._zval("delay_eq_freq", 50))), int(round(self._zval("delay_eq_gain", 0))), note,
                int(round(self._zval("pitch", 0))), int(round(self._zval("fine", 0))),
                int(round(self._zval("res_structure", 25))), int(round(self._zval("res_brightness", 50))),
                int(round(self._zval("res_position", 0))))

    def _delay_time_text(self, mode, u, note, pitch, fine):
        if mode == 2:
            ms = dl_ms(u)
            return ("%.0f ms" % ms) if ms >= 10 else ("%.1f ms" % ms)
        st = dl_semis(u)
        n = note if note >= 0 else 69
        hz = note_freq(n, pitch, fine) * 2.0 ** (st / 12.0)
        return "%+.1f st: %s (%s)" % (st, hz_text(hz), note_name(n))

    def _draw_delay(self):
        buttons, shaper, eq, bar, values, bottom = self._delay_layout()
        vals = self._delay_values()
        view = (buttons, shaper, eq, vals)
        if view != self.dl_view:
            now = time.monotonic()
            if self.dl_view is None or now - self.dl_drawn >= CURVE_PERIOD:
                self.dl_view = view
                self.dl_drawn = now
                self._draw_delay_static(buttons, shaper, eq, bar, values, bottom, vals)
                self.dl_live = None
        self._draw_delay_live(bar)

    def _draw_delay_static(self, buttons, shaper, eq, bar, values, bottom, vals):
        mode, time_u, fb, dmix, shp, eqf, eqg, note, pitch, fine, rs, rb, rp = vals
        self._begin_layer("delay")
        tx, small = zynthian_gui_config.color_tx, self._font(max(7, self._font_size() - 3))
        self.dl_buttons = []
        bx0, by0, bx1, by1 = buttons
        bw = (bx1 - bx0) / float(len(DL_MODES))
        bfont = self._fit_font(max(DL_MODES, key=len), bw - 10, self._btn_font_size())
        for i, name in enumerate(DL_MODES):
            on = i == mode
            x0 = bx0 + i * bw
            self._create("rectangle", x0, by0, x0 + bw - 4, by1, outline=ROUTE_ON if on else ROUTE_OFF,
                               fill=(ROUTE_ON if on else ""), tags="delay")
            self._create("text", x0 + (bw - 4) / 2, (by0 + by1) / 2, text=name, font=bfont,
                          fill=("#000000" if on else tx), tags="delay")
            self.dl_buttons.append((x0, by0, x0 + bw - 4, by1, i))
        col = WAVE_COLOR if mode else ROUTE_OFF            # Off: the curves are grey
        self._create("rectangle", *bar, outline=AXIS_COLOR, tags="delay")
        if mode in (3, 4):
            self._draw_resonator(mode, (shaper[0], shaper[1], eq[2], eq[3]), rs / 100.0, rb / 100.0, rp / 100.0,
                                 min(abs(fb), 100.0) / 100.0, small)
            texts = [("res_structure", "Structure %d%%" % rs, 0, 100, rs, False),
                     ("res_brightness", "Bright %d%%" % rb, 0, 100, rb, False)]
            if mode == 3:
                texts.append(("res_position", "Position %d%%" % rp, 0, 100, rp, False))
            self._draw_delay_sliders(values, texts, tx)
            line = "%s   Decay %d%%   Mix %d%%" % (self._delay_time_text(mode, time_u, note, pitch, fine),
                                                  round(min(abs(fb), 100)), round(dmix))
            self._create("text", 6, bottom, anchor="w", text=line, fill=tx, font=self._fit_font(line, self.width - 10),
                          tags="delay")
            return
        # the shaper: line output -1.5..1.5 -> back into the line, -2..2
        x0, y0, x1, y1 = shaper
        self._create("rectangle", *shaper, outline=AXIS_COLOR, tags="delay")
        self._create("line", x0, (y0 + y1) / 2, x1, (y0 + y1) / 2, fill=AXIS_COLOR, tags="delay")
        self._create("line", (x0 + x1) / 2, y0, (x0 + x1) / 2, y1, fill=AXIS_COLOR, tags="delay")
        n = max(int(x1 - x0) // 2, 16)
        pts = []
        for i in range(n + 1):
            e = -1.5 + 3.0 * i / n
            pts += [x0 + (x1 - x0) * i / n, (y0 + y1) / 2 - dl_shape(e, shp / 100.0) / 2.0 * (y1 - y0) / 2]
        self._create("line", *pts, fill=col, width=2, tags="delay")
        self._box_label(shaper, "Shaper", "delay")
        # the EQ: 20 Hz..20 kHz, the scale follows the gain (tenths matter in Tuned)
        x0, y0, x1, y1 = eq
        self._create("rectangle", *eq, outline=AXIS_COLOR, tags="delay")
        g = eqg / 10.0
        span = max(1.0, abs(g) * 1.25)
        for f in (100.0, 1000.0, 10000.0):
            x = self._fx(f, x0, x1)
            self._create("line", x, y0, x, y1, fill=AXIS_COLOR, tags="delay")
            self._create("text", x + 2, y1 - 2, anchor="sw", text=("%dk" % (f / 1000) if f >= 1000 else "%d" % f),
                          fill=LABEL_COLOR, font=small, tags="delay")
        ym = (y0 + y1) / 2
        self._create("line", x0, ym, x1, ym, fill=AXIS_COLOR, dash=(2, 3), tags="delay")
        n = max(int((x1 - x0) / 3), 16)
        pts = []
        f0 = dl_eq_hz(eqf)
        for i in range(n + 1):
            f = LPG_FMIN * (LPG_FMAX / LPG_FMIN) ** (i / n)
            pts += [x0 + (x1 - x0) * i / n, ym - peaking_db(f, f0, g) / span * (y1 - y0) / 2 * 0.9]
        self._create("line", *pts, fill=col, width=2, tags="delay")
        self._box_label(eq, "EQ per pass, \u00b1%.1f dB" % span, "delay")
        self._draw_delay_sliders(values, [("delay_shaper", "Shaper %d%%" % shp, 0, 100, shp, False),
                                          ("delay_eq_freq", "EQ %s" % hz_text(f0), 0, 100, eqf, False),
                                          ("delay_eq_gain", "EQ %+.1f dB" % g, -180, 180, eqg, True)], tx)
        # bottom: Time, Feedback, Mix
        line = "%s   Fb %+d%%   Mix %d%%" % (self._delay_time_text(mode, time_u, note, pitch, fine), round(fb),
                                              round(dmix)) if mode else "Delay off (no CPU)"
        self._create("text", 6, bottom, anchor="w", text=line, fill=tx, font=self._fit_font(line, self.width - 10),
                      tags="delay")

    def _draw_resonator(self, mode, box, structure, brightness, position, decay, small):
        """Modal: its modes as bars over the ratio to the note (0..13); String: the Structure line Sitar - String -
        Bell with its mark, and how its partials fall with Brightness."""
        x0, y0, x1, y1 = box
        self._create("rectangle", *box, outline=AXIS_COLOR, tags="delay")
        if mode == 3:
            top = 13.0
            for k in range(1, 13):
                x = x0 + (x1 - x0) * k / top
                self._create("line", x, y0, x, y1, fill=AXIS_COLOR, tags="delay")
            tables = engine_tables()
            modes = modal_modes(structure, brightness, decay, position, tables[2] if tables else None)
            peak = max(a for _, a in modes) or 1.0
            for ratio, a in modes:
                if ratio >= top:
                    break
                x = x0 + (x1 - x0) * ratio / top
                h = (y1 - y0 - 4) * a / peak
                self._create("line", x, y1 - 1, x, y1 - 1 - h, fill=WAVE_COLOR, width=3, tags="delay")
            self._box_label(box, "modes x1..x12 of the note", "delay")
            return
        ym = y0 + (y1 - y0) * 0.35
        lx0, lx1 = x0 + 10, x1 - 10
        self._create("line", lx0, ym, lx1, ym, fill=ROUTE_OFF, width=2, tags="delay")
        for f, name, anchor in ((0.0, "Sitar", "nw"), (0.25, "String", "n"), (1.0, "Bell", "ne")):
            x = lx0 + (lx1 - lx0) * f
            self._create("line", x, ym - 5, x, ym + 5, fill=LABEL_COLOR, tags="delay")
            self._create("text", x, ym + 7, anchor=anchor, text=name, fill=LABEL_COLOR, font=small, tags="delay")
        xm = lx0 + (lx1 - lx0) * structure
        self._create("polygon", xm - 6, ym - 12, xm + 6, ym - 12, xm, ym - 2, fill=MARK_COLOR, outline="", tags="delay")
        # the partials' level after a while: the damping low-pass sits 12 + 60 d^2 + 24 b semitones above the note
        cut = 2.0 ** ((12.0 + decay * decay * 60.0 + brightness * brightness * 24.0) / 12.0)
        by = ym + 7 + 2 * self._font_size()
        n = 16
        for k in range(1, n + 1):
            x = lx0 + (lx1 - lx0) * (k - 0.5) / n
            lvl = 1.0 / (1.0 + (k / cut) ** 4)
            self._create("line", x, y1 - 1, x, y1 - 1 - (y1 - by - 2) * lvl / k ** 0.5, fill=WAVE_COLOR, width=3,
                          tags="delay")
        self._box_label(box, "partials 1..16", "delay")

    def _draw_delay_sliders(self, values, texts, tx):
        """Sliders (symbol, text, min, max, value, from the middle): the bar inside shows the value."""
        self.dl_boxes = []
        vx0, vy0, vx1, vy1 = values
        bw = (vx1 - vx0) / float(max(len(texts), 1))
        for i, (sym, text, lo, hi, v, mid) in enumerate(texts):
            x = vx0 + i * bw
            sx0, sx1 = x, x + bw - 6
            self._create("rectangle", sx0, vy0, sx1, vy1, outline=ROUTE_OFF, fill=TILE_OFF, tags="delay")
            # the bar: from the left (or from the middle for EQ Gain) to the value
            f = (v - lo) / float(hi - lo)
            xv = sx0 + 1 + f * (sx1 - sx0 - 2)
            xa = (sx0 + sx1) / 2.0 if mid else sx0 + 1
            if abs(xv - xa) >= 1:
                self._create("rectangle", min(xa, xv), vy0 + 1, max(xa, xv), vy1 - 1, outline="", fill=SLIDER_COLOR,
                                   tags="delay")
            self._create("line", xv, vy0 + 1, xv, vy1 - 1, fill=MARK_COLOR, width=2, tags="delay")   # the knob of the slider
            self._create("text", (sx0 + sx1) / 2, (vy0 + vy1) / 2, text=text,
                          font=self._fit_font(text, bw - 10, self._btn_font_size()), fill=tx, tags="delay")
            # px per step: the whole range over the slider's width (EQ Gain, 360 tenths, at least 1 px each)
            px = max(1.0, (sx1 - sx0) / float(hi - lo))
            self.dl_boxes.append((sx0, vy0, sx1, vy1, sym, lo, hi, px))

    def _draw_delay_live(self, bar):
        """The level bar of the newest voice's line, -60..0 dB: one small item, redrawn when it moved."""
        lv = self._mon("delay_level", -1.0)
        bx0, by0, bx1, by1 = bar
        if lv > 1e-6:
            f = max(0.0, min(1.0, 1.0 + 20.0 * math.log10(min(lv, 1.0)) / DL_BAR_DB))
            hpx = int(round(f * (by1 - by0)))
        else:
            hpx = 0
        if hpx == self.dl_live:
            return
        self.dl_live = hpx
        self._live("delaybar", "rectangle", bx0 + 1, by1 - hpx, bx1 - 1, by1 - 1,
                   visible=hpx > 0, fill=MARK_COLOR, outline="", tags="delaylive")
        self.widget_canvas.tag_raise("delaylive")

    # ---------- Play tab ----------
    def _play_layout(self):
        """Buttons row, the voice slots row, the glide box, the bottom line."""
        w, h = max(int(self.width), 60), max(int(self.height), 60)
        hh, bh, lh = self._header_h(), self._btn_h(), self._line_h()
        buttons = (4, hh + 4, w - 4, hh + 4 + bh)
        slots = (4, buttons[3] + 6, w - 4, buttons[3] + 6 + bh)
        bottom = h - lh // 2 - 2
        glide = (4, slots[3] + 8, w - 4, h - lh - 4)
        return buttons, slots, glide, bottom

    def _play_values(self):
        return (int(round(self._zval("play_mode", 0))), int(round(self._zval("voices", NVOICES))),
                self._zval("glide", 0.0), int(round(self._zval("bend_range", 2))))

    def _draw_play(self):
        buttons, slots, glide, bottom = self._play_layout()
        vals = self._play_values()
        view = (buttons, slots, glide, vals)
        if view != self.play_view:
            now = time.monotonic()
            if self.play_view is None or now - self.play_drawn >= CURVE_PERIOD:
                self.play_view = view
                self.play_drawn = now
                self._draw_play_static(buttons, glide, bottom, vals)
                self.play_slots = None
        self._draw_play_slots(slots, vals)

    def _draw_play_static(self, buttons, glide, bottom, vals):
        mode, voices, gl, bend = vals
        self._begin_layer("play")
        tx = zynthian_gui_config.color_tx
        small = self._font(max(7, self._font_size() - 3))
        self.play_buttons = []
        bx0, by0, bx1, by1 = buttons
        bw = (bx1 - bx0) / 3.0
        for i, name in enumerate(PLAY_MODES):
            on = i == mode
            x0 = bx0 + i * bw
            self._create("rectangle", x0, by0, x0 + bw - 4, by1, outline=ROUTE_ON if on else ROUTE_OFF,
                               fill=(ROUTE_ON if on else ""), tags="play")
            self._create("text", x0 + (bw - 4) / 2, (by0 + by1) / 2, text=name,
                          font=self._fit_font(name, bw - 10, self._btn_font_size()),
                          fill=("#000000" if on else tx), tags="play")
            self.play_buttons.append((x0, by0, x0 + bw - 4, by1, i))
        # Glide: one note to the next, a fifth up, over the Glide time (the box spans 2 s or the time, the larger)
        ms = glide_ms(gl)
        x0, y0, x1, y1 = glide
        self._create("rectangle", *glide, outline=AXIS_COLOR, tags="play")
        span = max(500.0, ms * 1.5)
        lo, hi = y1 - (y1 - y0) * 0.25, y0 + (y1 - y0) * 0.25
        xs = x0 + (x1 - x0) * 0.2                         # the new key
        xe = xs + (x1 - x0) * 0.8 * ms / span
        self._create("line", xs, y0 + 2, xs, y1 - 2, fill=AXIS_COLOR, dash=(2, 3), tags="play")
        self._create("line", x0 + 2, lo, xs, lo, xe, hi, x1 - 2, hi, fill=WAVE_COLOR, width=2, tags="play")
        self._create("text", xs + 3, y1 - 2, anchor="sw", text="new key", fill=LABEL_COLOR, font=small, tags="play")
        if ms > 0.5:
            self._create("text", xe + 3, hi + 3, anchor="nw", text=ms_text(ms), fill=LABEL_COLOR, font=small, tags="play")
        what = {0: "Glide: each voice from its last note", 1: "Glide: from the last note, every key",
                2: "Glide: only over a held key"}[mode] if ms > 0.5 else "Glide off: the pitch jumps"
        self._box_label(glide, what, "play")
        line = "%s   Glide %s   Bend \u00b1%d st" % (
            ("%d voices" % voices) if mode == 0 else "1 voice", ms_text(ms) if ms > 0.5 else "0", bend)
        self._create("text", 6, bottom, anchor="w", text=line, fill=tx, font=self._fit_font(line, self.width - 10),
                      tags="play")

    def _draw_play_slots(self, slots, vals):
        """The voice slots: the note of each voice (live), the ones beyond the limit dimmed. Redrawn only when they
        changed."""
        mode, voices = vals[0], vals[1]
        limit = voices if mode == 0 else 1
        notes = tuple(int(round(self._mon("note%d" % (i + 1), -1.0))) for i in range(NVOICES))
        view = (slots, limit, notes)
        if view == self.play_slots:
            return
        self.play_slots = view
        self._begin_layer("playslots")
        x0, y0, x1, y1 = slots
        sw = (x1 - x0) / float(NVOICES)
        self.slot_boxes = []
        for i in range(NVOICES):
            sx = x0 + i * sw
            on = notes[i] >= 0
            inside = i < limit
            fill = NOTE_COLOR if on else (TILE_OFF if inside else "")
            self._create("rectangle", sx, y0, sx + sw - 4, y1, outline=(ROUTE_ON if inside else AXIS_COLOR), fill=fill,
                               tags="playslots")
            text = note_name(notes[i]) if on else str(i + 1)
            self._create("text", sx + (sw - 4) / 2, (y0 + y1) / 2, text=text, tags="playslots",
                          font=self._fit_font(text, sw - 8, self._btn_font_size()),
                          fill=("#000000" if on else tx_or_dim(inside)))
            self.slot_boxes.append((sx, y0, sx + sw - 4, y1, i + 1))

    # ---------- Matrix tab ----------
    def _mx_layout(self):
        """(gx0, gy0, gx1, gy1, cw, ch, info_y, small font, column names): the grid under the column names, the
        source names at its left, a line under it."""
        w, h = max(self.width, 80), max(self.height, 60)
        pad = 4
        fam, fs = zynthian_gui_config.font_family, self._font_size()
        small = max(6, fs - 3)
        key = (w, h, small)
        if getattr(self, "mx_metrics", (None,))[0] != key:
            try:
                f = tkinter.font.Font(family=fam, size=small)
                label_w = max(f.measure(n) for _, n, _ in MATRIX_SRCS) + 5
                line = f.metrics("linespace")
                cw = (w - pad - pad - label_w) / float(len(MATRIX_DSTS))
                names = [d[1] for d in MATRIX_DSTS]
                if max(f.measure(n) for n in names) > cw - 3:
                    names = [d[2] for d in MATRIX_DSTS]
            except Exception:
                label_w, line, names = small * 5, small * 2, [d[2] for d in MATRIX_DSTS]
            self.mx_metrics = (key, label_w, line, names)
        _, label_w, line, names = self.mx_metrics
        top = self._header_h() + 2
        gx0, gx1 = pad + label_w, w - pad
        gy0 = top + line + 2
        info_y = h - pad - line / 2.0
        gy1 = info_y - line / 2.0 - 2
        cw = (gx1 - gx0) / float(len(MATRIX_DSTS))
        ch = (gy1 - gy0) / float(len(MATRIX_SRCS))
        return gx0, gy0, gx1, gy1, cw, ch, info_y, small, names

    def _mx_cell(self, x, y):
        gx0, gy0, gx1, gy1, cw, ch = self._mx_layout()[:6]
        if not (gx0 <= x < gx1 and gy0 <= y < gy1):
            return None
        return (min(int((y - gy0) / ch), len(MATRIX_SRCS) - 1), min(int((x - gx0) / cw), len(MATRIX_DSTS) - 1))

    def _draw_matrix(self):
        gx0, gy0, gx1, gy1, cw, ch, info_y, small, names = self._mx_layout()
        fam = zynthian_gui_config.font_family
        if self.mx_items is None:                        # the static part: once per size / tab switch
            self._begin_layer("matrix")
            self.mx_items, self.mx_vals, self.mx_labels, self.mx_info = {}, {}, [], None
            for di, name in enumerate(names):
                self._create("text", gx0 + (di + 0.5) * cw, gy0 - 2, anchor="s", text=name, font=(fam, small),
                              fill=zynthian_gui_config.color_tx_off, tags="matrix")
            for si, (_, name, _) in enumerate(MATRIX_SRCS):
                self.mx_labels.append(self._create("text", gx0 - 4, gy0 + (si + 0.5) * ch, anchor="e", text=name,
                                                    font=(fam, small), fill="#606060", tags="matrix"))
                for di in range(len(MATRIX_DSTS)):
                    x0, y0 = gx0 + di * cw + 1, gy0 + si * ch + 1
                    r = self._create("rectangle", x0, y0, x0 + cw - 2, y0 + ch - 2, fill=mix(MOD_POS, 0), width=0,
                                           tags="matrix")
                    t = self._create("text", x0 + cw / 2 - 1, y0 + ch / 2 - 1, text="", font=(fam, small), fill="#000000",
                                      tags="matrix")
                    self.mx_items[(si, di)] = (r, t)
            self.mx_line = self._create("text", 6, info_y, anchor="w", text="",
                                         font=(fam, small), fill=zynthian_gui_config.color_tx_off, tags="matrix")
        used = [False] * len(MATRIX_SRCS)                # the cells: only the changed ones are touched
        for (si, di), (r, t) in self.mx_items.items():
            v = int(round(self._zval(cell_sym(si, di), 0)))
            used[si] = used[si] or v != 0
            if self.mx_vals.get((si, di)) == v:
                continue
            self.mx_vals[(si, di)] = v
            f = min(abs(v), 100) / 100.0
            self._configure(r, fill=mix(MOD_POS if v >= 0 else MOD_NEG, 0.25 + 0.75 * f if v else 0))
            self._configure(t, text=("%+d" % v) if v else "", fill=("#000000" if f > 0.5 else "#e0e0e0"))
        for si, item in enumerate(self.mx_labels):
            want = zynthian_gui_config.color_tx if used[si] else "#606060"
            self._configure(item, fill=want)
        if self.mx_sel:
            si, di = self.mx_sel
            text = cell_text(si, di, self.mx_vals.get((si, di), 0))
        else:
            text = "A finger up / down on a cell: its depth; a double tap: 0"
        if text != self.mx_info:
            self.mx_info = text
            self._configure(self.mx_line, text=text, font=self._fit_font(text, self.width - 12, small))
