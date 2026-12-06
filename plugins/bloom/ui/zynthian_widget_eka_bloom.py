#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Touchscreen editor of the Eka Bloom pattern steps.
# Step values live in plugin parameters (prob1..16, shift1..16, vel1..16, gate1..16, ratch1..16);
# the widget only writes them through regular Zynthian controllers, so snapshots keep them.
# The view follows Zynthian's knob page (as in Eka Fold): the Arp page shows the roll of the notes Bloom
# has played, read from bounded LV2 monitor pages (see publish_roll in
# eka_bloom.c); the Play page shows pads and an XY pad for live effects (held = on, released = off);
# the Scale page a keyboard (tap = Key), the scales and the degrees (tap = the arpeggio moves to that chord
# of the key); the other pages show the step editor.
import logging
import math
import time
import tkinter
import tkinter.font

from zyngui import zynthian_gui_config
from zyngui import zynthian_widget_base

MULTI_INSTANCE = True

REFRESH_SEC = 0.10
KNOB_ACTIVE_HOLD_SEC = 0.30
KNOB_MONITOR_SEC = 0.25
DRAG_INTERVAL = 0.033

NSTEPS = 16
GATE_VALUES = [0] + list(range(5, 101, 5)) + [101]      # Global, 5..100 %, Tie
# key, tab title, min, max, default; each row has its own length port len_<key> (polyrhythm)
LANES = [
    ("prob", "Prob", 0, 100, 100),
    ("shift", "Shift", -24, 24, 0),
    ("vel", "Vel", 0, 200, 100),
    ("gate", "Gate", 0, 101, 0),
    ("ratch", "Ratch", 1, 4, 1),      # hits inside the step; drawn as that many slim bars
]
LANE_COLORS = ["#4dabf7", "#ffa94d", "#69db7c", "#9775fa", "#ff6b6b"]
KEYS = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
SCALES = ["Chromatic", "major", "minor", "dorian", "phrygian", "lydian", "mixolydian",
          "harm. minor", "mel. minor", "major pent.", "minor pent.", "blues"]
# semitones of each scale above the tonic (same table as arp_core.c)
SCALE_STEPS = [list(range(12)), [0, 2, 4, 5, 7, 9, 11], [0, 2, 3, 5, 7, 8, 10], [0, 2, 3, 5, 7, 9, 10],
               [0, 1, 3, 5, 7, 8, 10], [0, 2, 4, 6, 7, 9, 11], [0, 2, 4, 5, 7, 9, 10], [0, 2, 3, 5, 7, 8, 11],
               [0, 2, 3, 5, 7, 9, 11], [0, 2, 4, 7, 9], [0, 3, 5, 7, 10], [0, 3, 5, 6, 7, 10]]
MUT_MAX = (3, 3, 3, 4)      # drift limits per row (prob, shift, vel, gate), as in arp_core.h; Ratch doesn't drift
DOUBLE_TAP = 0.35            # seconds: second tap on the same step resets it
RATCH_TOP = 0.8              # Ratch bars use 80 % of the height: the "every N" label sits above them

# ---------- views by knob page ----------
PAGE_VIEWS = {"g_arp": "roll", "g_play": "play", "g_scale": "scale"}   # port group -> view; others: editor

# ---------- Play view ----------
# pads: (fx value, title, subtitle); held = the effect, released = Off (values as in arp_core.h ARP_FX_*)
PLAY_PADS = [(1, "Roll", "1/8"), (2, "Roll", "1/16"), (3, "Roll", "1/32"), (4, "Fill", "x3"),
             (5, "Oct", "+1"), (6, "Half", "time"), (7, "Drop", "mute"), (8, "Rev", "order")]
PAD_COLS = 4
ROLL_PAD_COLOR = "#f783ac"
FX_PAD_COLOR = "#38d9a9"
XY_COLOR = "#74c0fc"
LATCH_COLOR = "#ffd43b"

# ---------- Scale view ----------
SCALE_COLOR = "#b197fc"
SCALE_SHORT = ["Chromatic", "Major", "Minor", "Dorian", "Phrygian", "Lydian", "Mixolyd.", "Harm. m",
               "Mel. m", "Maj pent", "Min pent", "Blues"]
WHITE_PCS = [0, 2, 4, 5, 7, 9, 11]
BLACK_PCS = [(1, 1), (3, 2), (6, 4), (8, 5), (10, 6)]     # (pitch class, white key it sits before)
ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII"]


def degree_chord(steps, i):
    """(label, chord suffix) of degree i of a 7-note scale: case and sign by its triad."""
    r = steps[i]
    third = (steps[(i + 2) % 7] - r) % 12
    fifth = (steps[(i + 4) % 7] - r) % 12
    if third == 4 and fifth == 7:
        return ROMAN[i], ""
    if third == 3 and fifth == 7:
        return ROMAN[i].lower(), "m"
    if third == 3 and fifth == 6:
        return ROMAN[i].lower() + "\u00b0", "\u00b0"
    if third == 4 and fifth == 8:
        return ROMAN[i] + "+", "+"
    return ROMAN[i], ""
ROLL_COLOR = "#ffd43b"
ROLL_BARS = (1, 2, 4)        # window lengths, a tap on the roll cycles them
PPQN = 960
_NO_ROLL_FRAME = object()
BLACK_KEYS = (1, 3, 6, 8, 10)
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]



def dim(col, f):
    r, g, b = int(col[1:3], 16), int(col[3:5], 16), int(col[5:7], 16)
    return "#%02x%02x%02x" % (int(r * f), int(g * f), int(b * f))


def gate_label(v):
    if v <= 0:
        return "G"
    if v >= 101:
        return "Tie"
    return "%d" % v


class zynthian_widget_eka_bloom(zynthian_widget_base.zynthian_widget_base):

    def __init__(self, parent):
        super().__init__(parent)
        self._item_coords = {}
        self._item_options = {}
        self._layers = {}
        self._building = {}
        self._reorder = {}
        self._layer_order = {}
        self.latch_box = (0, 0, 0, 0)
        self._latch_stop_ack = None
        self._latch_need_fresh = True
        self._latch_await_token = None
        self._roll_visible = False
        self._scale_visible = False
        self._scale_data = ([], None)
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None
        self._last_drag_ts = 0.0
        self._pending_drag = None
        self._reset_roll()
        self.rows = max(2, self.rows - 1)
        self.lane = 0
        self.drag = None             # (lane, last column, last y) while a finger is on the grid
        self.last_tap = (-1, -1, 0.0)  # (lane, column, time) for double tap
        self.geo = None
        self.roll_bars = 2           # Roll window in bars
        self.font_cache = {}         # (family, size, text) -> width in pixels
        self.view = "steps"          # "steps" (editor), "roll" or "play", by the knob page
        self.touch_values = {}
        self.touch = None            # Play: "pad" or "xy" while a finger is down
        self.scale_boxes = []        # Scale: (x0, y0, x1, y1, kind, value) of what a tap can hit
        self.last_group = None       # knob page (port group symbol) seen on the previous redraw
        self.widget_canvas = tkinter.Canvas(
            self, highlightthickness=0, relief='flat',
            bg=zynthian_gui_config.color_bg)
        self.widget_canvas.grid(sticky='news')
        self.widget_canvas.bind("<ButtonPress-1>", self._on_press)
        self.widget_canvas.bind("<B1-Motion>", self._on_motion)
        self.widget_canvas.bind("<ButtonRelease-1>", self._on_release)
        self.widget_canvas.bind("<Unmap>", self._on_unmap)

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
        self._building[tag] = []
        self._reorder[tag] = False

    def _create(self, kind, *coords, **options):
        tags = options.get("tags", ())
        tag = tags if isinstance(tags, str) else tags[0]
        if tag not in self._building:
            # Items outside a rebuilt layer are created once by their view.
            item = getattr(self.widget_canvas, "create_" + kind)(*coords, **options)
            self._item_coords[item] = coords
            self._item_options[item] = dict(options)
            return item
        index = len(self._building[tag])
        key = (tag, index, kind, tuple(sorted(options)))
        previous = self._layer_order.get(tag, ())
        if index >= len(previous) or previous[index] != key:
            self._reorder[tag] = True
        self._building[tag].append(key)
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
            if self._reorder[tag]:
                self.widget_canvas.tag_raise(item)
        return item

    def _finish_layers(self):
        if not self._building:
            return
        used = {tag: set(keys) for tag, keys in self._building.items()}
        for key, item in self._layers.items():
            if key[0] in used and key not in used[key[0]]:
                self._configure(item, state="hidden")
        self._layer_order.update(self._building)
        self._building.clear()

    def hide(self):
        self.drag = None
        self.last_tap = (-1, -1, 0.0)
        self._play_release(redraw=False)
        super().hide()

    def destroy(self):
        self.hide()
        super().destroy()

    def show(self):
        if not self.shown:
            self._reset_roll()
            self._scale_visible = False
            self._latch_need_fresh = True
            self._latch_await_token = None
            self._last_monitor_ts = 0.0
        super().show()

    def _read_param_snapshot(self):
        proc = self.processor
        if proc is None:
            return None
        ctrls = getattr(proc, "controllers_dict", None)
        if not ctrls:
            return None
        return tuple((key, ctrl.value) for key, ctrl in ctrls.items() if key != "roll_cursor")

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
        elif params_changed or self._current_group() != self.last_group:
            # Fast incremental redraw without blocking on Jalv monitor IPC
            self.refresh_gui()

    def set_processor(self, processor):
        if self.processor is not processor:
            self._play_release(redraw=False)
            self.drag = None
            self._latch_stop_ack = None
            self._scale_visible = False
            self._scale_data = ([], None)
            self.monitors = None
            self._latch_need_fresh = True
            self._latch_await_token = None
            self._reset_roll()
            self._rendered = None
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None
        self._last_drag_ts = 0.0
        self._pending_drag = None
        super().set_processor(processor)

    def on_size(self, event):
        if not super().on_size(event):
            return
        self.widget_canvas.grid(row=0, column=0, sticky='news')
        self._draw()

    # ---------- controller access ----------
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
            if (self.touch == "pad" and sym == "fx") or (self.touch == "xy" and sym in ("density", "dynamics")):
                self.touch_values[sym] = value
            return True
        except Exception as e:
            logging.debug("Eka Bloom widget: can't set %s => %s", sym, e)
            return False

    def _lane_len(self, lane):
        return min(max(int(round(self._zval("len_" + LANES[lane][0], NSTEPS))), 1), NSTEPS)

    def _step_val(self, lane, i):
        key, _, lo, hi, dflt = LANES[lane]
        return int(round(self._zval("%s%d" % (key, i + 1), dflt)))

    # ---------- geometry ----------
    def _layout(self):
        w, h = max(self.width, 80), max(self.height, 60)
        pad = 4
        tab_h = max(18, int(h * 0.17))
        num_h = max(14, int(h * 0.12))
        x0, x1 = pad, w - pad
        y0, y1 = tab_h + pad, h - num_h - 2
        cw = (x1 - x0) / float(NSTEPS)
        self.geo = (w, h, pad, tab_h, num_h, x0, x1, y0, y1, cw)
        return self.geo

    def _frac(self, lane, v):
        key, _, lo, hi, _ = LANES[lane]
        if key == "gate":
            v = min(GATE_VALUES, key=lambda g: abs(g - v))
            return GATE_VALUES.index(v) / float(len(GATE_VALUES) - 1)
        if key == "ratch":                                   # 1 hit = a quarter of RATCH_TOP, 4 hits = RATCH_TOP
            return v / float(hi) * RATCH_TOP
        return (v - lo) / float(hi - lo)

    def _value_at(self, lane, y):
        w, h, pad, tab_h, num_h, x0, x1, y0, y1, cw = self.geo
        f = min(max((y1 - y) / float(max(1, y1 - y0)), 0.0), 1.0)
        key, _, lo, hi, _ = LANES[lane]
        if key == "gate":
            return GATE_VALUES[int(round(f * (len(GATE_VALUES) - 1)))]
        if key == "ratch":
            return min(max(int(f / RATCH_TOP * hi + 0.5), lo), hi)
        v = lo + f * (hi - lo)
        if key == "shift":
            return self._snap_shift(v)
        return int(round(v))

    def _scale(self):
        sc = int(round(self._zval("scale", 0)))
        return sc if 0 <= sc < len(SCALE_STEPS) else 0

    def _snap_shift(self, v):
        """With a scale, Shift values stick to the scale intervals above the tonic (0, 2, 3, 5 ... for minor)."""
        steps = SCALE_STEPS[self._scale()]
        allowed = [x for x in range(-24, 25) if x % 12 in steps]
        return min(allowed, key=lambda x: (abs(x - v), abs(x)))

    def _remap_shift(self, v, old, new):
        """Shift value after the scale changed from old to new: between 7-note scales the degree
        and octave are kept (minor +3 -> major +4), otherwise the nearest allowed semitone."""
        so, sn = SCALE_STEPS[old], SCALE_STEPS[new]
        if new == 0:
            return v
        if len(so) == 7 and len(sn) == 7 and v % 12 in so:
            r = (v // 12) * 12 + sn[so.index(v % 12)]
            if -24 <= r <= 24:
                return r
        return self._snap_shift(v)

    def _remap_shifts(self, old, new):
        """Move every Shift step into the new scale (only when the user picks a scale on the Scale view)."""
        if new == old:
            return
        for i in range(NSTEPS):
            v = self._step_val(1, i)
            self._zset("shift%d" % (i + 1), self._remap_shift(v, old, new))

    def _drift(self, lane, i):
        """Drift of row `lane` of step i in notches, from the dev<i> output port of the plugin."""
        if lane >= len(MUT_MAX):
            return 0
        try:
            packed = int(round(float((self.monitors or {}).get("dev%d" % (i + 1), 0))))
        except Exception:
            return 0
        if packed <= 0:
            return 0
        for r in range(lane):
            packed //= 2 * MUT_MAX[r] + 1
        return packed % (2 * MUT_MAX[lane] + 1) - MUT_MAX[lane]

    def _drifted(self, lane, v, d):
        """The value that plays: drawn value v moved by d notches (same rules as arp_drifted)."""
        if d == 0:
            return v
        key = LANES[lane][0]
        if key == "prob":
            return min(max(v + 20 * d, 0), 100)
        if key == "vel":
            return min(max(v + 20 * d, 0), 200)
        if key == "gate":
            if v >= 101:
                n = 20
            else:
                pct = self._zval("gate", 50) if v <= 0 else v
                n = min(max(int(pct + 2) // 5 - 1, 0), 19)
            n = min(max(n + d, 0), 20)
            return 101 if n == 20 else (n + 1) * 5
        # shift: d scale notes (semitones with Chromatic); the plugin moves the played note,
        # here it is shown from the tonic, which is exact for Chromatic and close otherwise
        steps = SCALE_STEPS[self._scale()]
        allowed = [x for x in range(-27, 28) if x % 12 in steps]
        k = min(range(len(allowed)), key=lambda j: abs(allowed[j] - v))
        return allowed[min(max(k + d, 0), len(allowed) - 1)]

    def _col_at(self, x):
        w, h, pad, tab_h, num_h, x0, x1, y0, y1, cw = self.geo
        return min(max(int((x - x0) / cw), 0), NSTEPS - 1)

    # ---------- touch ----------
    def _on_press(self, event):
        if not self.shown or not self.zyngui_control.shown:
            return
        if not self.geo:
            self._layout()
        w, h, pad, tab_h, num_h, x0, x1, y0, y1, cw = self.geo
        if self.view == "play":
            self._play_press(event.x, event.y)
            return
        if self.view == "scale":
            self._scale_press(event.x, event.y)
            return
        if self.view == "roll":                              # tap on the roll: 1 / 2 / 4 bars
            k = ROLL_BARS.index(self.roll_bars) if self.roll_bars in ROLL_BARS else 0
            self.roll_bars = ROLL_BARS[(k + 1) % len(ROLL_BARS)]
            self._draw()
            return
        if event.y < tab_h:                                  # row tabs
            self.last_tap = (-1, -1, 0.0)
            tw = w / float(len(LANES))
            i = int(event.x / tw)
            if 0 <= i < len(LANES):
                self.lane = i
                self._draw()
            return
        col = self._col_at(event.x)
        if event.y > y1:                                     # step numbers: length of this row
            self.last_tap = (-1, -1, 0.0)
            self._zset("len_" + LANES[self.lane][0], col + 1)
            self._draw()
            return
        now = time.monotonic()
        if self.last_tap[:2] == (self.lane, col) and now - self.last_tap[2] < DOUBLE_TAP:
            key, _, lo, hi, dflt = LANES[self.lane]
            self._zset("%s%d" % (key, col + 1), dflt)
            self.last_tap = (-1, -1, 0.0)
            self.drag = None
            self._draw()
            return
        self.last_tap = (self.lane, col, now)
        self.drag = (self.lane, col, event.y)
        self._paint(col, event.y)

    def _apply_step_drag(self, x, y):
        if not self.drag:
            return
        lane, last_col, last_y = self.drag
        col = self._col_at(x)
        if col != self.last_tap[1]:
            self.last_tap = (-1, -1, 0.0)                     # moved to another step: not a double tap
        # fill the columns crossed by a fast swipe, interpolating the height
        step = 1 if col >= last_col else -1
        n = abs(col - last_col)
        for k in range(1, n + 1):
            c = last_col + k * step
            yy = last_y + (y - last_y) * k / float(n)
            self._paint(c, yy, redraw=False)
        if n == 0:
            self._paint(col, y, redraw=False)
        self.drag = (lane, col, y)
        self._draw()

    def _on_motion(self, event):
        if not self.shown or not self.zyngui_control.shown:
            return
        if self.view != "play" and not self.drag:
            return
        now = time.monotonic()
        if (now - self._last_drag_ts) < DRAG_INTERVAL:
            self._pending_drag = (event.x, event.y)
            return
        self._last_drag_ts = now
        self._last_param_ts = now
        self._pending_drag = None
        if self.view == "play":
            self._play_move(event.x, event.y)
            return
        self._apply_step_drag(event.x, event.y)

    def _on_release(self, event):
        if not self.shown or not self.zyngui_control.shown:
            return
        if self._pending_drag is not None:
            px, py = self._pending_drag
            self._pending_drag = None
            if self.view == "play":
                self._play_move(px, py)
            elif self.drag:
                self._apply_step_drag(px, py)
        self.drag = None
        self._play_release()

    def _on_unmap(self, event=None):
        self._pending_drag = None
        self.drag = None
        self._play_release(redraw=False)

    def _paint(self, col, y, redraw=True):
        key = LANES[self.lane][0]
        self._zset("%s%d" % (key, col + 1), self._value_at(self.lane, y))
        if redraw:
            self._draw()

    # ---------- drawing ----------
    def refresh_gui(self):
        self._sync_latch_state()
        self._draw()

    def _current_group(self):
        """Port group symbol of Zynthian's knob page now shown, if it is a page of this plugin."""
        try:
            info = self.zyngui_control.screen_info
            if info and len(info) >= 5 and info[3] is self.processor:
                return info[0]
        except Exception:
            pass
        return None

    def _follow_page(self):
        """The knob page changed (encoder, menu): show its view. Unknown pages keep the view."""
        group = self._current_group()
        if group == self.last_group:
            return
        self.last_group = group
        if group:
            if self.view == "play":
                self._play_release()                         # never leave an effect held
            self.view = PAGE_VIEWS.get(group, "steps")
            self.drag = None

    def _draw(self):
        self._render()
        self._finish_layers()

    def _render(self):
        if not self.processor:
            return
        self._follow_page()
        if self.view == "roll" and not self._roll_visible:
            self._reset_roll()
        self._roll_visible = self.view == "roll"
        if self.view == "scale" and not self._scale_visible:
            self._request_roll(-1, force=True)
        self._scale_visible = self.view == "scale"
        scale_state = self._current_scale_state() if self.view == "scale" else None
        viz_frame = self._read_viz() if self.view == "roll" else None
        viz_key = (viz_frame[0], viz_frame[1], tuple(viz_frame[2]), tuple(viz_frame[3])) if viz_frame else None
        frame = (id(self.processor), self.width, self.height, self.view, self.lane,
                 self.roll_bars, self.touch, viz_key,
                 (tuple(scale_state[0]), scale_state[1]) if scale_state else None,
                 tuple((key, value.value) for key, value in self.processor.controllers_dict.items() if key != "roll_cursor"),
                 tuple((k, v) for k, v in (self.monitors or {}).items() if not k.startswith("roll_")) if self.view == "steps" else None)
        if frame == getattr(self, "_rendered", None):
            return
        self._rendered = frame
        size = (self.width, self.height, self.view)
        if getattr(self, "_canvas_view", None) != size:
            self._canvas_view = size
            self.widget_canvas.delete("all")
            self._item_coords.clear()
            self._item_options.clear()
            self._layers.clear()
            self._building.clear()
            self._layer_order.clear()
            self._reorder.clear()
        self._begin_layer("dyn")
        w, h, pad, tab_h, num_h, x0, x1, y0, y1, cw = self._layout()
        fam = zynthian_gui_config.font_family
        tx = zynthian_gui_config.color_tx
        tx_off = zynthian_gui_config.color_tx_off
        fs_tab = max(7, int(tab_h * 0.4))
        fs_val = max(7, min(int(cw * 0.32), (y1 - y0) // 7))
        fs_num = max(7, num_h // 2 + 1)

        m = self.monitors or {}
        try:
            count = int(m.get("step_count", 0))
        except Exception:
            count = 0
        lane = self.lane

        if self.view == "roll":
            self._draw_roll(viz_frame)
            return
        if self.view == "play":
            self._draw_play()
            return
        if self.view == "scale":
            self._draw_scale()
            return

        # tabs of the rows; one font size that fits the widest label
        tw = w / float(len(LANES))
        labels = ["%s %d" % (LANES[i][1], self._lane_len(i)) for i in range(len(LANES))]
        colors = LANE_COLORS
        fs_tab = min(self._fit_size(fam, t, tw - 8, fs_tab) for t in labels)
        for i in range(len(LANES)):
            sel = (i == lane)
            tcol = colors[i]
            text = labels[i]
            self._create("rectangle", int(i * tw) + 1, 1, int((i + 1) * tw) - 2, tab_h - 2, tags="dyn",
                               fill=(tcol if sel else ""), outline=tcol)
            self._create("text", int((i + 0.5) * tw), tab_h // 2, text=text, tags="dyn",
                          fill=("#000000" if sel else tcol), font=(fam, fs_tab))

        length = self._lane_len(lane)
        cur = (count - 1) % length + 1 if count > 0 else 0     # step playing in this row
        key, title, lo, hi, dflt = LANES[lane]
        col = LANE_COLORS[lane]

        # reference lines
        def yv(v):
            return y1 - self._frac(lane, v) * (y1 - y0)
        if key == "shift":
            base = yv(0)
            for v in (-12, 12):
                self._create("line", x0, yv(v), x1, yv(v), fill="#303030", dash=(2, 4), tags="dyn")
            self._create("line", x0, base, x1, base, fill="#606060", tags="dyn")
        else:
            base = y1
        if key == "vel":
            self._create("line", x0, yv(100), x1, yv(100), fill="#606060", dash=(3, 3), tags="dyn")
        rat_off = False                                      # Ratch every N: this pass plays one hit per step
        if key == "ratch":
            every = min(max(int(round(self._zval("ratch_every", 1))), 1), 8)
            if every > 1:
                k = ((count - 1) // length) % every + 1 if count > 0 else 0
                rat_off = count > 0 and k != every
                unit = "every %d \u00b7 pass %d/%d" % (every, k, every) if k else "every %d passes" % every
                self._create("text", x1 - 2, y0 + 1, anchor="ne", text=unit, tags=("dyn", "every"),
                              fill=(LANE_COLORS[lane] if not rat_off else tx_off),
                              font=(fam, max(6, int(tab_h * 0.26))))
        if key == "shift":                                   # Shift sticks to this scale (nothing for Chromatic)
            sc = self._scale()
            if sc > 0:
                k = int(round(self._zval("key", 0)))
                unit = "%s %s" % (KEYS[k] if 0 <= k < 12 else "Auto", SCALES[sc])   # 12 = Auto (lowest key)
                self._create("text", x1 - 2, y0 + 1, anchor="ne", text=unit, tags="dyn", fill=tx_off,
                              font=(fam, max(6, int(tab_h * 0.22))))

        # bars
        for i in range(NSTEPS):
            v = self._step_val(lane, i)
            active = i < length
            bx0, bx1 = x0 + i * cw + 1, x0 + (i + 1) * cw - 2
            if i + 1 == cur:
                self._create("rectangle", bx0 - 1, y0, bx1 + 1, y1, fill="#2a2a2a", outline="#ffffff", tags="dyn")
            fill = col if active else dim(col, 0.3)
            if rat_off and v > 1:                            # hits wait for the N-th pass
                fill = dim(col, 0.45)
            vy = yv(v)
            if key == "gate" and v <= 0:
                self._create("rectangle", bx0, y1 - 3, bx1, y1, fill=dim(fill, 0.6), width=0, tags="dyn")
            elif key == "ratch":                             # one slim bar per hit
                n = min(max(v, 1), hi)
                gap = 2 if (bx1 - bx0) > 4 * n else 1
                sw = (bx1 - bx0 - gap * (n - 1)) / float(n)
                for k in range(n):
                    sx = bx0 + k * (sw + gap)
                    self._create("rectangle", sx, vy, sx + sw, base, fill=fill, width=0, tags=("dyn", "hit"))
            elif vy != base:
                self._create("rectangle", bx0, min(vy, base), bx1, max(vy, base), fill=fill, width=0, tags="dyn")
            if key == "gate":
                label = gate_label(v)
            elif key == "ratch":
                label = "x%d" % v if v > 1 else "1"
            elif key == "shift":
                label = "%+d" % v if v else "0"
            else:
                label = "%d" % v
            ty = (min(vy, base) - 2) if not (key == "shift" and v < 0) else (max(vy, base) + 2)
            anchor = "s" if not (key == "shift" and v < 0) else "n"
            ty = min(max(ty, y0 + fs_val + 2), y1 - 1) if anchor == "s" else min(ty, y1 - fs_val - 2)
            self._create("text", (bx0 + bx1) / 2, ty, anchor=anchor, text=label, tags="dyn",
                          fill=(tx if active else tx_off), font=(fam, fs_val))
            d = self._drift(lane, i) if active else 0
            if d:                                            # mutation: where this step has drifted to
                my = min(max(yv(self._drifted(lane, v, d)), y0 + 1), y1 - 1)
                self._create("line", bx0 - 1, my, bx1 + 1, my, fill="#ffffff", width=3, tags=("dyn", "drift"))

        # step numbers (tap = Length)
        for i in range(NSTEPS):
            cx = x0 + (i + 0.5) * cw
            self._create("text", cx, h - num_h // 2 - 1, text=str(i + 1), tags="dyn",
                          fill=(tx if i < length else tx_off),
                          font=(fam, fs_num, "bold" if i + 1 == length else "normal"))

    def _text_w(self, fam, size, text, weight="normal"):
        k = (fam, size, text, weight)
        if k not in self.font_cache:
            try:
                self.font_cache[k] = tkinter.font.Font(family=fam, size=size, weight=weight).measure(text)
            except Exception:
                self.font_cache[k] = int(len(text) * size * 0.75)
        return self.font_cache[k]

    def _fit_size(self, fam, text, maxw, start, weight="normal"):
        """Largest font size <= start (down to 6) at which text is at most maxw pixels wide."""
        size = start
        while size > 6 and self._text_w(fam, size, text, weight) > maxw:
            size -= 1
        return size

    # ---------- LV2 note-history pages ----------
    def _reset_roll(self):
        self._roll_epoch = None
        self._roll_meter = None
        self._roll_records = {}
        self._roll_data = None
        self._roll_request = -2
        self._roll_wait = 0
        self._roll_backfill = None
        self._roll_end = 0
        self._roll_latest = None
        self._roll_raw = None
        self._roll_signature = None
        self._roll_wraps = 0.0

    def _request_roll(self, cursor, force=False):
        self._roll_request = cursor
        self._roll_wait = 0
        try:
            controller = self.processor.controllers_dict["roll_cursor"]
            if force and controller.value == cursor:
                controller.send_value()
            else:
                controller.set_value(cursor)
        except Exception as error:
            logging.debug("Eka Bloom roll request: %s", error)

    def _roll_packet(self):
        # jalv updates its monitor dictionary asynchronously, in port order.
        values = dict(self.monitors or {})
        try:
            token = float(values["roll_a"])
            if not math.isfinite(token) or token != values["roll_b"] or token != int(token) or not 0 <= token < 16777216:
                return None
            head = float(values["roll_head"])
            meta = float(values["roll_meta"])
            raw = float(values["roll_clock"])
            if any(not math.isfinite(v) for v in (head, meta, raw)) or not 0 <= raw < 4000000:
                return None
            if head != int(head) or meta != int(meta) or not 0 <= head < 16777216 or not 0 <= meta < 16777216:
                return None
            return values, int(token) & 65535, int(head), int(meta), raw
        except (KeyError, ValueError, TypeError, OverflowError):
            return None

    def _sync_latch_state(self):
        packet = self._roll_packet()
        if packet is None:
            return
        token = packet[0]["roll_a"]
        if self._latch_need_fresh:
            if self._latch_await_token is None:
                self._latch_await_token = token
                return
            if token == self._latch_await_token:
                return
            self._latch_need_fresh = False
            self._latch_stop_ack = None
        head = packet[2]
        epoch = (head >> 18) & 15
        if head & (1 << 22) and epoch != self._latch_stop_ack:
            # The DSP already released Latch. Align the visible input once per stop;
            # a delayed monitor reply must not undo the user's next Latch gesture.
            self._zset("latch", 0)
            self._latch_stop_ack = epoch

    @staticmethod
    def _held_from_packet(values, meta):
        nh = (meta >> 4) & 63
        if nh > 32:
            raise ValueError("held count")
        held = []
        for i in range(10):
            value = float(values["roll_held%d" % (i + 1)])
            if not math.isfinite(value) or value != int(value) or not 0 <= value < 2097152:
                raise ValueError("held packet")
            held.extend((int(value) >> (7 * j)) & 127 for j in range(3))
        held.extend(((meta >> 10) & 127, (meta >> 17) & 127))
        return held[:nh]

    def _current_scale_state(self):
        packet = self._roll_packet()
        if packet is None:
            return self._scale_data
        values, first, word, meta, _ = packet
        try:
            held = self._held_from_packet(values, meta)
            sounding = None
            if ((word >> 16) & 3) == 0:
                count = min(16, ((word & 65535) - first) & 65535)
                for i in range(count - 1, max(-1, count - 9), -1):
                    value = float(values["roll_note%d" % (i + 1)])
                    if not math.isfinite(value) or value != int(value) or not 0 <= value < 16777216:
                        raise ValueError("note packet")
                    if int(value) >> 14 == 1023:
                        sounding = (int(value) & 127) % 12
                        break
            self._scale_data = (held, sounding)
        except (KeyError, ValueError, TypeError, OverflowError):
            pass
        return self._scale_data

    def _read_viz(self):
        packet = self._roll_packet()
        if packet is None:
            return self._roll_data
        values, first, word, meta, raw = packet
        epoch, mode, head = (word >> 18) & 15, (word >> 16) & 3, word & 65535
        bpb, nh = (meta & 15) + 1, (meta >> 4) & 63
        if epoch == 0 or mode == 3 or nh > 32:
            return self._roll_data
        if epoch != self._roll_epoch or bpb != self._roll_meter:
            self._reset_roll()
            self._roll_epoch, self._roll_meter = epoch, bpb
            self._request_roll(-2, force=True)
            return self._roll_data
        wanted = 2 if self._roll_request == -2 else 0 if self._roll_request == -1 else 1
        if mode != wanted or (mode == 1 and first != self._roll_request):
            self._roll_wait += 1
            if self._roll_wait >= 8:
                self._request_roll(self._roll_request, force=True)
            return self._roll_data
        count = min(16, (head - first) & 65535)
        signature = (first, tuple((key, value) for key, value in values.items()
                                  if key.startswith("roll_") and key not in ("roll_a", "roll_b")))
        if signature == self._roll_signature:
            return self._roll_data
        records = []
        window = bpb * 4 * PPQN
        wrap = window * 64
        wraps = self._roll_wraps
        if self._roll_raw is not None and raw < self._roll_raw - wrap / 2:
            wraps += wrap
        clock = raw + wraps
        try:
            held = self._held_from_packet(values, meta)
            for i in range(count):
                on = float(values["roll_on%d" % (i + 1)])
                packed = float(values["roll_note%d" % (i + 1)])
                if not math.isfinite(on) or not -1 <= on <= 0 or not math.isfinite(packed) or packed != int(packed) or not 0 <= packed < 16777216:
                    return self._roll_data
                packed = int(packed)
                start = clock + on * window
                duration = packed >> 14
                off = -1.0 if duration == 1023 else start + duration / 1022 * window
                records.append(((first + i) & 65535, (start, off, packed & 127, (packed >> 7) & 127)))
        except (KeyError, ValueError, TypeError, OverflowError):
            return self._roll_data
        self._roll_signature = signature
        self._roll_raw, self._roll_wraps = raw, wraps
        if self._roll_latest is None or ((head - self._roll_latest) & 65535) < 32768:
            self._roll_latest = head
        for key, record in records:
            old = self._roll_records.get(key)
            if old:
                off = old[1] if old[1] >= 0 and record[1] < 0 else record[1]
                record = (min(old[0], record[0]), off, record[2], record[3])
            self._roll_records[key] = record
        self._roll_records = {key: value for key, value in self._roll_records.items()
                              if 0 < ((self._roll_latest - key) & 65535) <= 512}
        notes = sorted(self._roll_records.values())
        self._roll_data = (clock, bpb, held[:nh], notes)
        after = (first + count) & 65535
        if mode == 2:
            self._roll_end = head
            self._roll_backfill = after if after != head else None
            self._request_roll(-1)
        elif mode == 1:
            self._roll_backfill = after if after != self._roll_end else None
            self._request_roll(-1)
        elif self._roll_backfill is not None:
            self._request_roll(self._roll_backfill)
        elif len(records) and self._roll_latest is not None:
            # A dense burst can exceed one live page. Freeze a complete history
            # for backfill if the preceding note was never observed.
            before = (first - 1) & 65535
            if len(self._roll_records) < 512 and before not in self._roll_records and len(self._roll_records) > count:
                self._request_roll(-2)
        return self._roll_data

    def _scale_set(self, held):
        """Pitch classes of the current scale (None for Chromatic); Key Auto follows the lowest held key."""
        sc = self._scale()
        if sc == 0:
            return None
        k = int(round(self._zval("key", 0)))
        if k >= 12:
            if not held:
                return None
            k = min(held) % 12
        return set((k + x) % 12 for x in SCALE_STEPS[sc])

    def _draw_roll(self, viz_frame=_NO_ROLL_FRAME):
        w, h, pad, tab_h, num_h, x0, x1, y0, y1, cw = self.geo
        fam = zynthian_gui_config.font_family
        tx_off = zynthian_gui_config.color_tx_off
        fs = max(6, int(tab_h * 0.3))
        fs_head = self._fit_size(fam, "Played notes", (x1 - x0) / 2.0 - 8, max(7, int(tab_h * 0.4)))
        bars_text = "%d bar%s" % (self.roll_bars, "s" if self.roll_bars > 1 else "")
        self._create("text", x0 + 2, tab_h // 2, anchor="w", text="Played notes", tags="dyn", fill=ROLL_COLOR,
                      font=(fam, fs_head))
        self._create("text", x1 - 2, tab_h // 2, anchor="e", text=bars_text, tags=("dyn", "bars"), fill=ROLL_COLOR,
                      font=(fam, fs_head))
        viz = self._read_viz()
        if viz is None:
            self._create("text", (x0 + x1) // 2, (y0 + y1) // 2, text="no data from the plugin", tags="dyn",
                          fill=tx_off, font=(fam, fs + 2))
            return
        clk, bpb, held, notes = viz
        bar_t = bpb * PPQN
        W = self.roll_bars * bar_t
        sweep0 = math.floor(clk / W) * W                    # start of the window the playhead is in
        start = clk - W
        vis = [nt for nt in notes if start < (nt[1] if nt[1] >= 0 else clk) and nt[0] <= clk]

        # pitch range: whole octaves around the shown and held notes (changes only across an octave)
        pitches = [nt[2] for nt in vis] + held
        if pitches:
            lo = 12 * (min(pitches) // 12)
            hi = 12 * (max(pitches) // 12) + 11
        else:
            lo, hi = 48, 71
        span = hi - lo + 1
        kw = max(8, int(cw * 0.6))                           # key strip on the left
        nx0, nx1 = x0 + kw + 2, x1
        nw = float(nx1 - nx0)
        rh = (y1 - y0) / float(span)

        def ry(p):
            return y1 - (p - lo + 1) * rh

        scale = self._scale_set(held)
        held_set = set(held)
        for p in range(lo, hi + 1):
            pc = p % 12
            in_sc = (pc in scale) if scale is not None else (pc not in BLACK_KEYS)
            if in_sc:                                        # rows of the scale (white keys for Chromatic)
                self._create("rectangle", nx0, ry(p), nx1, ry(p) + rh, fill="#161616", width=0, tags="dyn")
            key_col = "#3a3a3a" if pc in BLACK_KEYS else "#9a9a9a"
            if p in held_set:
                key_col = ROLL_COLOR
            self._create("rectangle", x0, ry(p) + 0.5, x0 + kw, ry(p) + rh - 0.5, fill=key_col, width=0,
                               tags=("dyn", "held") if p in held_set else "dyn")
            if pc == 0 and rh * 12 >= 3 * fs:                # octave label on C
                self._create("text", nx0 + 2, ry(p) + rh / 2.0, anchor="w", text="C%d" % (p // 12 - 1), tags="dyn",
                              fill=tx_off, font=(fam, fs))
        # beats and bars
        nbeats = self.roll_bars * bpb
        for b in range(nbeats + 1):
            x = nx0 + nw * b / nbeats
            self._create("line", x, y0, x, y1, fill=("#5a5a5a" if b % bpb == 0 else "#2a2a2a"), tags="dyn")

        def tx(t, prev):
            return nx0 + nw * (t - (sweep0 - W if prev else sweep0)) / W

        # notes: this pass bright, the previous pass dim ahead of the playhead (overwritten as it moves)
        n_drawn = 0
        for (on, off, note, vel) in vis:
            if not (lo <= note <= hi):
                continue
            end = off if off >= 0 else clk
            f = 0.35 + 0.65 * min(vel, 127) / 127.0
            yt, yb = ry(note) + 0.5, ry(note) + max(2.0, rh - 0.5)
            for (a, b, prev) in ((max(on, start), min(end, sweep0), True), (max(on, sweep0), end, False)):
                if b <= a and not (b == a and not prev and off < 0):
                    continue
                xa, xb = tx(a, prev), tx(b, prev)
                self._create("rectangle", xa, yt, max(xb, xa + 2), yb, width=0, tags=("dyn", "note"),
                                   fill=dim(ROLL_COLOR, f * (0.35 if prev else 1.0)))
                n_drawn += 1
        # playhead
        px = tx(clk, False)
        self._create("line", px, y0, px, y1, fill="#ffffff", width=2, tags=("dyn", "playhead"))
        self._create("rectangle", nx0, y0, nx1, y1, outline="#555555", tags="dyn")
        # bar numbers of the song under the roll, window length in the corner
        first_bar = int(sweep0 // bar_t)
        for k in range(self.roll_bars):
            self._create("text", nx0 + nw * k / self.roll_bars + 3, h - num_h // 2 - 1, anchor="w",
                          text=str(first_bar + k + 1), tags="dyn", fill=tx_off, font=(fam, max(7, num_h // 2 + 1)))
        if not vis:
            self._create("text", (nx0 + nx1) // 2, (y0 + y1) // 2, text="play a chord", tags="dyn",
                          fill=tx_off, font=(fam, fs + 2))


    # ---------- Play view: pads and XY pad, held = on ----------
    def _play_geo(self):
        w, h, pad, tab_h, num_h, x0, x1, y0, y1, cw = self.geo
        gap = 4
        bottom = h - pad
        split = x0 + (x1 - x0) * 0.6                        # pads on the left, XY pad on the right
        lh = max(24, int((bottom - y0) * 0.17))             # Latch button under the pads
        pbot = bottom - lh - gap
        rows = (len(PLAY_PADS) + PAD_COLS - 1) // PAD_COLS
        pw = (split - x0 - gap * PAD_COLS) / float(PAD_COLS)
        ph = (pbot - y0 - gap * (rows - 1)) / float(rows)
        pads = []
        for k in range(len(PLAY_PADS)):
            r, col = divmod(k, PAD_COLS)
            a, b = x0 + col * (pw + gap), y0 + r * (ph + gap)
            pads.append((a, b, a + pw, b + ph))
        xy = (split + gap, y0, x1, bottom)
        self.latch_box = (x0, bottom - lh, split - gap, bottom)
        return pads, xy

    def _pad_at(self, x, y):
        pads, xy = self._play_geo()
        for k, (a, b, c_, d) in enumerate(pads):
            if a <= x <= c_ and b <= y <= d:
                return k
        return None

    def _xy_set(self, x, y):
        pads, (a, b, c_, d) = self._play_geo()
        fx_ = min(max((x - a) / float(c_ - a), 0.0), 1.0)
        fy = min(max((d - y) / float(d - b), 0.0), 1.0)
        self._zset("density", int(round(fx_ * 100)))
        self._zset("dynamics", int(round(fy * 100)))

    def _play_press(self, x, y):
        if not self.geo:
            self._layout()
        pads, (a, b, c_, d) = self._play_geo()
        k = self._pad_at(x, y)
        la, lb, lc, ld = self.latch_box
        if k is not None:
            self.touch = "pad"
            self._zset("fx", PLAY_PADS[k][0])
        elif la <= x <= lc and lb <= y <= ld:                # Latch: tap toggles
            self._zset("latch", 0 if self._zval("latch", 0) >= 0.5 else 1)
        elif a <= x <= c_ and b <= y <= d:
            self.touch = "xy"
            self._xy_set(x, y)
        self._draw()

    def _play_move(self, x, y):
        if self.touch == "pad":                             # slide to another pad: its effect
            k = self._pad_at(x, y)
            if k is not None:
                self._zset("fx", PLAY_PADS[k][0])
        elif self.touch == "xy":
            self._xy_set(x, y)
        else:
            return
        self._draw()

    def _play_release(self, redraw=True):
        touch, self.touch = self.touch, None
        owned, self.touch_values = self.touch_values, {}
        resets = {"fx": 0} if touch == "pad" else {"density": 50, "dynamics": 50} if touch == "xy" else {}
        for symbol, value in resets.items():
            if symbol in owned and self._zval(symbol, value) == owned[symbol]:
                self._zset(symbol, value)
        if touch and redraw:
            self._draw()

    def _draw_play(self):
        w, h, pad, tab_h, num_h, x0, x1, y0, y1, cw = self.geo
        fam = zynthian_gui_config.font_family
        tx = zynthian_gui_config.color_tx
        tx_off = zynthian_gui_config.color_tx_off
        fs_head = self._fit_size(fam, "Play: hold a pad", (x1 - x0) * 0.6 - 8, max(7, int(tab_h * 0.4)))
        self._create("text", x0 + 2, tab_h // 2, anchor="w", text="Play: hold a pad", tags="dyn", fill=FX_PAD_COLOR,
                      font=(fam, fs_head))
        cur = int(round(self._zval("fx", 0)))
        dens = int(round(self._zval("density", 50)))
        dyn = int(round(self._zval("dynamics", 50)))
        pads, (a, b, c_, d) = self._play_geo()
        pw, ph = pads[0][2] - pads[0][0], pads[0][3] - pads[0][1]
        fs_t = min(self._fit_size(fam, t, pw - 8, max(8, int(ph * 0.28)), "bold") for (_, t, _) in PLAY_PADS)
        fs_s = min(self._fit_size(fam, st, pw - 6, max(7, int(ph * 0.18))) for (_, _, st) in PLAY_PADS)
        for k, (val, title, sub) in enumerate(PLAY_PADS):
            pa, pb, pc, pd = pads[k]
            col = ROLL_PAD_COLOR if val <= 3 else FX_PAD_COLOR
            on = (val == cur)
            self._create("rectangle", pa, pb, pc, pd, fill=(col if on else "#161616"), outline=col, width=(2 if on else 1),
                               tags=("dyn", "pad"))
            self._create("text", (pa + pc) / 2.0, (pb + pd) / 2.0 - ph * 0.1, text=title, tags="dyn",
                          fill=("#000000" if on else col), font=(fam, fs_t, "bold"))
            self._create("text", (pa + pc) / 2.0, (pb + pd) / 2.0 + ph * 0.2, text=sub, tags="dyn",
                          fill=("#000000" if on else tx_off), font=(fam, fs_s))
        # Latch: keys stay on after release; switched off when the transport stops
        la, lb, lc, ld = self.latch_box
        lon = self._zval("latch", 0) >= 0.5
        self._create("rectangle", la, lb, lc, ld, fill=(LATCH_COLOR if lon else "#161616"), outline=LATCH_COLOR,
                           width=(2 if lon else 1), tags=("dyn", "latch"))
        fs_lt = self._fit_size(fam, "LATCH  on", (lc - la) - 8, max(8, int((ld - lb) * 0.45)), "bold")
        self._create("text", (la + lc) / 2.0, (lb + ld) / 2.0, text="LATCH  %s" % ("on" if lon else "off"), tags="dyn",
                      fill=("#000000" if lon else LATCH_COLOR), font=(fam, fs_lt, "bold"))
        # XY pad: x = density (sparse .. dense), y = dynamics (soft and short .. loud and long)
        live = self.touch == "xy" or dens != 50 or dyn != 50
        self._create("rectangle", a, b, c_, d, fill="#101010", outline=XY_COLOR, width=(2 if live else 1), tags=("dyn", "xy"))
        mx, my = (a + c_) / 2.0, (b + d) / 2.0
        self._create("line", mx, b + 1, mx, d - 1, fill="#2a2a2a", dash=(2, 4), tags="dyn")
        self._create("line", a + 1, my, c_ - 1, my, fill="#2a2a2a", dash=(2, 4), tags="dyn")
        fs_l = self._fit_size(fam, "sparse", (c_ - a) / 2.0 - 6, max(6, int(tab_h * 0.28)))
        for (xx, yy, anc, t) in ((a + 3, d - 2, "sw", "sparse"), (c_ - 3, d - 2, "se", "dense"),
                                 (a + 3, b + 2, "nw", "loud"), (a + 3, my + 2, "nw", "soft")):
            self._create("text", xx, yy, anchor=anc, text=t, tags="dyn", fill=tx_off, font=(fam, fs_l))
        px = a + (c_ - a) * dens / 100.0
        py = d - (d - b) * dyn / 100.0
        r = max(5, int(min(c_ - a, d - b) * 0.06))
        self._create("oval", px - r, py - r, px + r, py + r, fill=(XY_COLOR if live else ""), outline=XY_COLOR, width=2,
                      tags=("dyn", "xydot"))
        self._create("text", c_ - 2, tab_h // 2, anchor="e", text="dens %d  dyn %d" % (dens, dyn), tags="dyn",
                      fill=(XY_COLOR if live else tx_off), font=(fam, fs_l))

    # ---------- Scale view: keyboard = Key, scales, degrees ----------
    def _scale_press(self, x, y):
        for (a, b, c_, d, kind, val) in self.scale_boxes:
            if a <= x <= c_ and b <= y <= d:
                if kind == "key":
                    self._zset("key", val)
                elif kind == "scale":
                    old = self._scale()
                    self._zset("scale", val)
                    self._remap_shifts(old, val)
                elif kind == "degree":
                    self._zset("degree", val)
                self._draw()
                return

    def _draw_scale(self):
        w, h, pad, tab_h, num_h, x0, x1, y0, y1, cw = self.geo
        fam = zynthian_gui_config.font_family
        tx = zynthian_gui_config.color_tx
        tx_off = zynthian_gui_config.color_tx_off
        self.scale_boxes = []
        sc = self._scale()
        steps = SCALE_STEPS[sc]
        key_v = int(round(self._zval("key", 0)))
        auto = key_v >= 12
        held, sounding = self._scale_data
        key = (min(held) % 12 if held else None) if auto else key_v
        deg = min(max(int(round(self._zval("degree", 0))), 0), 6)
        in_scale = set(((key or 0) + x) % 12 for x in steps) if key is not None else set()

        # header: what is chosen
        if sc == 0:
            head = "Scale: Chromatic"
        else:
            kname = ("Auto (%s)" % NOTE_NAMES[key] if key is not None else "Auto") if auto else NOTE_NAMES[key]
            head = "Scale: %s %s" % (kname, SCALE_SHORT[sc].lower())
            if deg and len(steps) == 7:
                head += "  \u00b7  on %s" % degree_chord(steps, deg)[0]
            elif deg:
                head += "  \u00b7  degree %d" % (deg + 1)
        fs_head = self._fit_size(fam, head, x1 - x0 - 4, max(7, int(tab_h * 0.4)))
        self._create("text", x0 + 2, tab_h // 2, anchor="w", text=head, tags=("dyn", "scalehead"), fill=SCALE_COLOR,
                      font=(fam, fs_head))

        gap = 4
        bottom = h - pad
        total = bottom - y0
        kb_h = total * 0.40
        sc_h = (total * 0.34 - gap) / 2.0
        dg_y = y0 + kb_h + gap + 2 * (sc_h + gap)
        dg_h = bottom - dg_y

        # keyboard: 7 white keys and the Auto button
        auto_w = (x1 - x0) / 8.5 * 1.5
        kx1 = x1 - auto_w - gap
        ww = (kx1 - x0) / 7.0
        ky0, ky1 = y0, y0 + kb_h
        fs_k = self._fit_size(fam, "C#", ww * 0.6 - 2, max(7, int(kb_h * 0.16)))

        def key_fill(pc, white):
            if key is not None and pc == key:
                return SCALE_COLOR
            if pc in in_scale and sc != 0:
                return "#d6ccff" if white else "#5f4b9a"
            return "#9a9a9a" if white else "#2a2a2a"

        def marks(pc, cx_, by):
            if pc in set(n % 12 for n in held):              # held key: a dot
                self._create("oval", cx_ - 4, by - 12, cx_ + 4, by - 4, fill=ROLL_COLOR, outline="", tags=("dyn", "heldpc"))
            if sounding == pc:                               # the note sounding now: a ring
                self._create("oval", cx_ - 7, by - 15, cx_ + 7, by - 1, outline="#ffffff", width=2, tags=("dyn", "nowpc"))

        for j, pc in enumerate(WHITE_PCS):
            a = x0 + j * ww
            self._create("rectangle", a + 1, ky0, a + ww - 1, ky1, fill=key_fill(pc, True), outline="#000000",
                               tags=("dyn", "key"))
            self._create("text", a + ww / 2.0, ky1 - 3, anchor="s", text=NOTE_NAMES[pc], tags="dyn", fill="#000000",
                          font=(fam, fs_k))
            marks(pc, a + ww / 2.0, ky1 - fs_k * 1.6)
            self.scale_boxes.append((a, ky0 + kb_h * 0.6, a + ww, ky1, "key", pc))
        bw = ww * 0.6
        for pc, before in BLACK_PCS:
            a = x0 + before * ww - bw / 2.0
            self._create("rectangle", a, ky0, a + bw, ky0 + kb_h * 0.6, fill=key_fill(pc, False), outline="#000000",
                               tags=("dyn", "key"))
            marks(pc, a + bw / 2.0, ky0 + kb_h * 0.6 - 2)
            self.scale_boxes.insert(0, (a, ky0, a + bw, ky0 + kb_h * 0.6, "key", pc))   # black keys win
        for j, pc in enumerate(WHITE_PCS):                   # upper part of a white key between the black ones
            a = x0 + j * ww
            self.scale_boxes.append((a, ky0, a + ww, ky0 + kb_h * 0.6, "key", pc))
        aa = kx1 + gap
        self._create("rectangle", aa, ky0, x1, ky1, fill=(SCALE_COLOR if auto else "#161616"), outline=SCALE_COLOR,
                           tags=("dyn", "auto"))
        fs_a = self._fit_size(fam, "Auto", auto_w - 6, max(7, int(kb_h * 0.2)))
        self._create("text", (aa + x1) / 2.0, (ky0 + ky1) / 2.0, text="Auto", tags="dyn",
                      fill=("#000000" if auto else SCALE_COLOR), font=(fam, fs_a))
        self.scale_boxes.insert(0, (aa, ky0, x1, ky1, "key", 12))

        # scales: 2 rows of 6
        sw = (x1 - x0 - gap * 5) / 6.0
        fs_s = min(self._fit_size(fam, t, sw - 6, max(7, int(sc_h * 0.4))) for t in SCALE_SHORT)
        for i, name in enumerate(SCALE_SHORT):
            r, col = divmod(i, 6)
            a = x0 + col * (sw + gap)
            b = y0 + kb_h + gap + r * (sc_h + gap)
            sel = (i == sc)
            self._create("rectangle", a, b, a + sw, b + sc_h, fill=(SCALE_COLOR if sel else "#161616"), outline=SCALE_COLOR,
                               tags=("dyn", "scalebtn"))
            self._create("text", a + sw / 2.0, b + sc_h / 2.0, text=name, tags="dyn",
                          fill=("#000000" if sel else tx), font=(fam, fs_s))
            self.scale_boxes.append((a, b, a + sw, b + sc_h, "scale", i))

        # degrees: the arpeggio moves to that chord of the key
        if sc == 0:
            self._create("text", (x0 + x1) / 2.0, dg_y + dg_h / 2.0, text="choose a scale to move by degrees", tags="dyn",
                          fill=tx_off, font=(fam, fs_s))
            return
        n = len(steps)
        dw = (x1 - x0 - gap * (n - 1)) / float(n)
        labels = []
        for i in range(n):
            if n == 7:
                lab, suf = degree_chord(steps, i)
                chord = (NOTE_NAMES[(key + steps[i]) % 12] + suf) if key is not None else ""
            else:
                lab, chord = str(i + 1), (NOTE_NAMES[(key + steps[i]) % 12] if key is not None else "")
            labels.append((lab, chord))
        fs_d = min(self._fit_size(fam, l_, dw - 6, max(8, int(dg_h * 0.34)), "bold") for (l_, _) in labels)
        fs_c = min([self._fit_size(fam, ch, dw - 6, max(7, int(dg_h * 0.22))) for (_, ch) in labels if ch] or [7])
        for i, (lab, chord) in enumerate(labels):
            a = x0 + i * (dw + gap)
            sel = (i == deg)
            self._create("rectangle", a, dg_y, a + dw, bottom, fill=(SCALE_COLOR if sel else "#161616"), outline=SCALE_COLOR,
                               tags=("dyn", "degbtn"))
            self._create("text", a + dw / 2.0, dg_y + dg_h * 0.38, text=lab, tags="dyn",
                          fill=("#000000" if sel else tx), font=(fam, fs_d, "bold"))
            if chord:
                self._create("text", a + dw / 2.0, dg_y + dg_h * 0.75, text=chord, tags="dyn",
                              fill=("#000000" if sel else tx_off), font=(fam, fs_c))
            self.scale_boxes.append((a, dg_y, a + dw, bottom, "degree", i))
