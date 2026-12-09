#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Zynthian finds this widget by the plugin's name: "Eka Grain Flow" -> zynthian_widget_eka_grain_flow
# (lower case, spaces to _); the file and the class must both have that name.
# Eka Grain Flow widget. One screen:
# - Left column: tall stream buttons 1 / 2 / 3. Top line: Freeze, Mod, page title and grain count.
#   A tap on an unselected tab selects that stream (the Stream knob) and shows the Grain page; a tap on the
#   already-selected tab turns that stream on or off (LV2 parameter sN_on). A stream that is off has a dim, outlined tab.
# - The buffer: the input level of the last Buffer seconds, the newest at the right (the write head).
#   It is drawn from the plugin's "peak" output, sampled here; it stands still and turns blue while frozen.
#   Over it the sounding grains (outputs grain1..16: stream + seconds behind the head / 20), one colour per
#   stream, higher for a higher Pitch. The Offset of the selected stream is a dashed line; the part closer to
#   the head than the shortest Offset (pitch up needs room, output min_offset) is shaded.
# - Bottom row: continuous grain Shape, Buffer length (- / +), Sync.
#   Per-stream Scan, Fine, Intervals and Spread live on the Flow encoder page.
# - Mod (button in the top line) shows the modulation page instead of the buffer: LFO 1 and LFO 2 (a tap on
#   the shape changes it: Sine, Tri, Drift = smooth random, S&H; Rate: finger up / down, double tap = default;
#   a dot runs on the shape from the plugin's outputs lfo1, lfo2), and the depth grid of the selected stream:
#   LFO 1 / LFO 2 onto Pitch, Offset, Length and Level (LV2 parameters m<lfo>_s<stream>_<destination>,
#   -100..100 %): finger up / down (up increases), double tap = 0.
#
# The Grain, Flow and Out knob pages act on the SELECTED stream. The plugin keeps the values of all streams; when
# the selection changes (here or with the Stream knob) or a preset is loaded (output "loads" counts up), this
# widget moves the knobs to the values the plugin shows for the selected stream (outputs sel, cur_*). It waits
# until the plugin's "sel" matches the Stream knob, so it never copies the values of the previous stream.
#
# update() respects visibility and throttles Jalv monitor IPC (10 Hz idle, 4 Hz during knob turns),
# redrawing parameter changes immediately without blocking on monitor IPC. Header, profile and markers
# reuse canvas items; only monitor refreshes sample the level profile, at the buffer's column cadence.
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

STREAMS = 3
POOL = 48                       # GX_POOL in grain_fx.h
NGRAINS = 16                    # grain output ports
NCOLS = 96                      # columns of the level profile
LONG_PRESS = 0.6                # s: a long press on Freeze resets Amount
STREAM_COLORS = ["#4dabf7", "#ffd43b", "#ff8787"]
DIM = "#505050"
FREEZE_COLOR = "#74c0fc"
LEVEL_COLOR = "#3a4a5a"
FROZEN_LEVEL_COLOR = "#1c7ed6"
HEAD_COLOR = "#ffffff"
FACES = ["offset", "rate", "length", "pitch", "reverse", "filter", "spray", "level",
         "scan", "fine", "interval", "spread", "pan", "grain_shape", "fb_send", "drive"]  # port order; pages Grain, Out, Flow, Layer
DIV_NAMES = ["1/64", "1/32T", "1/64.", "1/32", "1/16T", "1/32.", "1/16", "1/8T", "1/16.", "1/8", "1/4T", "1/8.",
             "1/4", "1/2T", "1/4.", "1/2", "1/2.", "1 bar", "2 bars", "4 bars"]          # gx_div_names
DIV_BEATS = [1 / 16.0, 1 / 12.0, 3 / 32.0, 1 / 8.0, 1 / 6.0, 3 / 16.0, 1 / 4.0, 1 / 3.0,
             3 / 8.0, 1 / 2.0, 2 / 3.0, 3 / 4.0, 1.0, 4 / 3.0, 3 / 2.0, 2.0, 3.0, 4.0, 8.0, 16.0]
STREAM_GROUPS = ("g_grain", "g_flow", "g_out", "g_layer")
MIX_COLOR = "#63e6be"
LEVEL_DEFAULTS = (0.0, -3.0, -3.0)
MAX_PITCH = 24.0
BUFFER_MIN, BUFFER_MAX = 1, 8
LFO_SHAPES = ["Sine", "Tri", "Drift", "S&H"]   # GX_LFO_*
LFO_MIN_HZ, LFO_MAX_HZ = 0.02, 20.0
LFO_DEFAULT_HZ = (0.3, 1.0)
LFO_COLORS = ["#b197fc", "#63e6be", "#ffa94d"]   # LFO 1, LFO 2, Env
SRC_NAMES = ["LFO 1", "LFO 2", "Env"]
MOD_DSTS = [("pitch", "Pitch"), ("offset", "Offset"), ("length", "Length"), ("level", "Level"), ("filter", "Filter"), ("scan", "Scan")]
CELL_PER_PX = 1 / 1.5           # % per px
RATE_OCT_PER_PX = 1 / 18.0      # octaves of LFO rate per vertical px
DOUBLE_TAP = 0.35               # s


class zynthian_widget_eka_grain_flow(zynthian_widget_base.zynthian_widget_base):

    def __init__(self, parent):
        super().__init__(parent)
        self._chrome = {}
        self._coord_cache = {}
        self._config_cache = {}
        self._level_view = None
        self.levels = [0.0] * NCOLS     # level profile, oldest first
        self.last_sample = None          # when the profile last moved
        self.drawn = None               # (width, height) the static items were drawn for
        self.level_poly = None          # single-polygon level profile item
        self.grain_items = []
        self.top_view = None            # values the top line was drawn for
        self.bottom_view = None         # values the bottom row was drawn for
        self._bottom_shape_view = None
        self._bottom_info_view = None
        self.offset_view = None         # values the Offset line was drawn for
        self.tab_boxes = []             # (x0, y0, x1, y1), vertical stream buttons
        self.tab_view = None
        self.freeze_box = None
        self.bottom_boxes = {}          # name -> (x0, y0, x1, y1)
        self.press = None               # (what, time) of the finger down
        self.drag = None                # (symbol, start value, start coordinate, kind) while dragging
        self._last_drag_ts = 0.0
        self._pending_drag = None
        self.last_tap = (None, 0.0)     # (symbol, time) of the last tap on a value, for a double tap
        self.env_view = False
        self.view = 0                   # 0 buffer, 1 mod, 2 mix
        self.buf_box = None             # the Buf tab
        self.mod_box = None             # the Mod tab
        self.mix_box = None             # the Mix tab
        self.mod_view = None            # values the mod page was drawn for
        self.mix_view = None            # values the mix page was drawn for
        self._mod_layout_key = None
        self._mod_items = {}
        self._mod_vals = {}
        self.mod_boxes = []             # mod page: (x0, y0, x1, y1, kind, arg)
        self._mix_layout_key = None
        self._mix_items = {}
        self._mix_vals = {}
        self.mix_boxes = []             # mix page: (x0, y0, x1, y1, kind, arg)
        self.lfo_dots = []
        self.env_bar = None
        self.env_bar_box = None
        self.env_meter = None
        self.env_meter_box = None
        self.freeze_slid = False         # distinguish a horizontal slide from a full-capture tap
        self.sync_pending = True        # move the Grain/Flow/Out knobs to the selected stream when the plugin is ready
        self.last_stream = None
        self.last_loads = None
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None
        self.widget_canvas = tkinter.Canvas(self, highlightthickness=0, relief='flat',
                                            bg=zynthian_gui_config.color_bg)
        self.widget_canvas.grid(sticky='news')
        self.widget_canvas.bind("<ButtonPress-1>", self._on_press)
        self.widget_canvas.bind("<B1-Motion>", self._on_motion)
        self.widget_canvas.bind("<ButtonRelease-1>", self._on_release)
        self.widget_canvas.bind("<Unmap>", self._on_unmap)

    def _coords(self, item, *coords):
        if self._coord_cache.get(item) != coords:
            self.widget_canvas.coords(item, *coords)
            self._coord_cache[item] = coords

    def _configure(self, item, **options):
        previous = self._config_cache.setdefault(item, {})
        changed = {key: value for key, value in options.items() if previous.get(key) != value}
        if changed:
            self.widget_canvas.itemconfig(item, **changed)
            previous.update(changed)

    def _item(self, key, kind, *coords, **options):
        item = self._chrome.get(key)
        if item is None:
            item = getattr(self.widget_canvas, "create_" + kind)(*coords, **options)
            self._chrome[key] = item
            self._coord_cache[item] = coords
            self._config_cache[item] = dict(options)
        else:
            self._coords(item, *coords)
            self._configure(item, **options)
        return item

    def _clear_canvas(self):
        self.widget_canvas.delete("all")
        self._chrome.clear()
        self._coord_cache.clear()
        self._config_cache.clear()
        self._level_view = None
        self._bottom_shape_view = None
        self._bottom_info_view = None
        self._mod_layout_key = None
        self._mod_items.clear()
        self._mod_vals.clear()
        self._mix_layout_key = None
        self._mix_items.clear()
        self._mix_vals.clear()
        self.mix_view = None
        self.mix_boxes = []

    def _forget_mod_markers(self):
        for item in (*self.lfo_dots, self.env_bar, self.env_meter):
            self._coord_cache.pop(item, None)
            self._config_cache.pop(item, None)

    def _read_param_snapshot(self):
        proc = self.processor
        if proc is None:
            return None
        ctrls = getattr(proc, "controllers_dict", None)
        if not ctrls:
            return None
        return tuple(z.value for z in ctrls.values())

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
            self._last_update_params = self._read_param_snapshot()
        elif params_changed and self.drawn is not None:
            # Fast incremental redraw without blocking on Jalv monitor IPC
            self.refresh_gui(sample_telemetry=False)

    def set_processor(self, processor):
        super().set_processor(processor)
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None
        self._last_drag_ts = 0.0
        self._pending_drag = None
        self.drag = None
        self.press = None

    def on_size(self, event):
        if not super().on_size(event):
            return
        self.widget_canvas.grid(row=0, column=0, sticky='news')
        self.drawn = None
        self.refresh_gui(sample_telemetry=False)

    # ---------- plugin access ----------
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
            logging.debug("Eka Grain Flow widget: can't set %s => %s", sym, e)
            return False

    def _mon(self, key, default=0.0):
        try:
            return float((self.monitors or {}).get(key, default))
        except Exception:
            return default

    def _stream(self):
        return min(max(int(round(self._zval("stream", 1))), 1), STREAMS)

    def _has_ctrl(self, sym):
        try:
            return sym in self.processor.controllers_dict
        except Exception:
            return False

    def _stream_param(self, s, param_sym, face_sym, default):
        """Read a per-stream parameter; for the selected stream prefer its live encoder value."""
        if s == self._stream() and not self.sync_pending and face_sym and self._has_ctrl(face_sym):
            return self._zval(face_sym, default)
        full = "s%d_%s" % (s, param_sym)
        if self._has_ctrl(full):
            return self._zval(full, default)
        return default

    def _stream_shape01(self, s):
        if self._has_ctrl("s%d_shape" % s):
            return min(max(self._stream_param(s, "shape", "grain_shape", 0.0) / 100.0, 0.0), 1.0)
        return min(max(self._zval("shape", 0.0), 0.0), 1.0)

    def _on_mask(self):
        return int(round(self._mon("on_mask", 1)))

    def _page_title(self):
        try:
            return str(self.zyngui_control.screen_title or "")
        except Exception:
            return ""

    # ---------- knob pages ----------
    def _page_rows(self):
        """(index, group symbol) of this processor's pages in Zynthian's list of control pages."""
        try:
            rows = self.zyngui_control.list_data
        except Exception:
            return []
        return [(i, row[0]) for i, row in enumerate(rows) if len(row) >= 5 and row[0] and row[3] is self.processor]

    def _current_group(self):
        try:
            info = self.zyngui_control.screen_info
            if info and len(info) >= 5 and info[3] is self.processor:
                return info[0]
        except Exception:
            pass
        return None

    def _show_grain_page(self):
        """After choosing a stream: show Grain unless a per-stream page is already shown."""
        if self._current_group() in STREAM_GROUPS:
            return
        for i, group in self._page_rows():
            if group == "g_grain":
                try:
                    self.zyngui_control.select(i)
                except Exception as e:
                    logging.debug("Eka Grain Flow widget: can't select the Grain page => %s", e)
                return

    def _sync_faces(self):
        """Move the Grain/Flow/Out knobs to the selected stream, once the plugin shows that stream."""
        stream, loads = self._stream(), self._mon("loads", 0)
        if stream != self.last_stream or loads != self.last_loads:
            self.last_stream, self.last_loads = stream, loads
            self.sync_pending = True
        if not self.sync_pending or not self.monitors:
            return
        if int(round(self._mon("sel", 0))) != stream:
            return                                       # the plugin has not seen the new selection yet
        for sym in FACES:
            key = "cur_" + sym
            if key in self.monitors:
                self._zset(sym, self._mon(key))
        self.sync_pending = False

    # ---------- layout ----------
    def _font_size(self):
        return max(8, min(max(self.height, 20) // 14, 13))

    def _fit_font(self, text, room, size=None):
        fam = zynthian_gui_config.font_family
        top = size or self._font_size()
        key = (text, int(room), top)
        cache = self.__dict__.setdefault("fit_cache", {})
        if key in cache:
            return cache[key]
        if len(cache) > 400:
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

    def _header_h(self):
        """Height of the top control bar, sized for fingers (matches Eka Fold)."""
        fs = self._font_size()
        h = max(int(self.height), 60)
        return max(2 * fs + 6, min(54, int(h * 0.12)))

    def _btn_h(self):
        """Height of touch buttons and sliders, sized for fingers (matches Eka Fold)."""
        fs = self._font_size()
        h = max(int(self.height), 60)
        return max(2 * fs + 6, min(60, int(h * 0.135)))

    def _btn_font_size(self):
        fs = self._font_size()
        return min(15, fs + 2) if self._btn_h() >= 46 else fs

    def _tab_w(self):
        """Width of the left vertical stream tabs, sized for fingers."""
        w = max(int(self.width), 80)
        return max(44, min(68, int(w * 0.11)))

    def _line_h(self):
        return self._header_h()

    def _content_x(self):
        return self._tab_w() + 8

    def _area(self):
        """x0, y0, x1, y1 of the buffer view."""
        return self._content_x(), self._header_h() + 4, max(self.width, 80) - 2, max(self.height, 60) - self._btn_h() - 6

    def _buffer_s(self):
        return min(max(int(round(self._zval("buffer", 4))), BUFFER_MIN), BUFFER_MAX)

    def _x_of(self, seconds_back):
        x0, _, x1, _ = self._area()
        span = float(self._buffer_s())
        return x1 - (x1 - x0) * min(max(seconds_back / span, 0.0), 1.0)

    # ---------- drawing ----------
    def refresh_gui(self, sample_telemetry=True):
        if not self.processor:
            return
        self._sync_faces()
        if sample_telemetry:
            self._sample_levels()
        c = self.widget_canvas
        size = (self.width, self.height, self.view)
        if self.view == 1:
            if self.drawn != size:
                self.drawn = size
                self._clear_canvas()
                self.tab_view = None
                self.top_view = self.bottom_view = self.offset_view = self.mod_view = self.mix_view = None
                self.level_poly = None
                self.grain_items, self.lfo_dots = [], []
                self.env_bar = self.env_bar_box = self.env_meter = self.env_meter_box = None
                self.bottom_boxes = {}
            self._draw_top()
            self._draw_mod()
            return
        if self.view == 2:
            if self.drawn != size:
                self.drawn = size
                self._clear_canvas()
                self.tab_view = None
                self.top_view = self.bottom_view = self.offset_view = self.mod_view = self.mix_view = None
                self.level_poly = None
                self.grain_items, self.lfo_dots = [], []
                self.env_bar = self.env_bar_box = self.env_meter = self.env_meter_box = None
                self.bottom_boxes = {}
                self.mod_boxes = []
            self._draw_top()
            self._draw_mix()
            return
        if self.drawn != size:
            self.drawn = size
            self._clear_canvas()
            self.tab_view = None
            self.mod_boxes = []
            self.grain_items = []
            self.top_view = self.bottom_view = self.offset_view = None
            x0, y0, x1, y1 = self._area()
            c.create_rectangle(x0, y0, x1, y1, outline=DIM, tags="frame")
            self.level_poly = c.create_polygon(0, 0, 0, 0, fill=LEVEL_COLOR, outline="", tags="level")
            c.create_line(x1, y0, x1, y1, fill=HEAD_COLOR, width=2, tags="head")
            c.create_rectangle(0, 0, 0, 0, fill="#2b2b2b", outline="", tags="minoff")
            c.create_line(0, 0, 0, 0, fill=HEAD_COLOR, dash=(3, 3), tags="offset")
            for i in range(NGRAINS):
                self.grain_items.append(c.create_rectangle(0, 0, 0, 0, outline="", state="hidden", tags="grain"))
            c.tag_lower("minoff")
            c.tag_raise("level")
            c.tag_raise("offset")
            c.tag_raise("grain")
        self._draw_top()
        self._draw_levels()
        self._draw_offset()
        self._draw_grains()
        self._draw_bottom()

    def _draw_tabs(self):
        stream, mask = self._stream(), self._on_mask()
        view = (self.width, self.height, stream, mask)
        if view == self.tab_view:
            return
        self.tab_view = view
        c = self.widget_canvas
        bfs = self._btn_font_size()
        width = self._tab_w()
        height = (max(self.height, 60) - 12) / 3.0
        self.tab_boxes = []
        for i in range(STREAMS):
            x0, y0 = 2, 2 + i * (height + 4)
            x1, y1 = x0 + width, y0 + height
            on = bool(mask & (1 << i))
            col = STREAM_COLORS[i] if on else DIM
            selected = i + 1 == stream
            self._item(("tab_rect", i), "rectangle", x0, y0, x1, y1, outline=col, width=2 if selected else 1,
                               fill=col if selected else "", tags="tabs")
            label = str(i + 1) if on else "%d\noff" % (i + 1)
            font = self._fit_font("off" if not on else str(i + 1), width - 8, bfs)
            self._item(("tab_text", i), "text", (x0 + x1) / 2, (y0 + y1) / 2,
                          text=label, font=font,
                          fill=("#000000" if on else zynthian_gui_config.color_tx) if selected else col, tags="tabs")
            self.tab_boxes.append((x0, y0, x1, y1))

    def _draw_top(self):
        self._draw_tabs()
        stream, mask = self._stream(), self._on_mask()
        frozen = self._zval("freeze", 0) >= 0.5 or self._zval("freeze_amount", 0) >= 100
        active = int(self._mon("active", 0))
        title = self._page_title()
        amount = int(round(self._zval("freeze_amount", 0)))
        view = (self.width, self.height, stream, mask, frozen, amount, active, title, self.view)
        if view == self.top_view:
            return
        self.top_view = view
        c = self.widget_canvas
        fs = self._font_size()
        bfs = self._btn_font_size()
        hh = self._header_h()
        fx0 = self._content_x()
        avail = max(self.width, 80) - fx0 - 4
        tw = max(48, min(78, int(avail * 0.11)))
        fw = max(72, min(118, int(avail * 0.17)))
        tgap = 4
        bx0 = fx0
        self.buf_box = (bx0, bx0 + tw)
        buf_on = self.view == 0
        self._item("buf_rect", "rectangle", bx0, 2, bx0 + tw, hh - 2,
                   outline=FREEZE_COLOR, fill=(FREEZE_COLOR if buf_on else "#1b1b1b"), tags="top")
        self._item("buf_text", "text", bx0 + tw / 2, hh / 2, text="Buf",
                   font=self._fit_font("Buf", tw - 8, bfs),
                   fill=("#000000" if buf_on else FREEZE_COLOR), tags="top")
        xx0 = bx0 + tw + tgap
        self.mix_box = (xx0, xx0 + tw)
        mix_on = self.view == 2
        self._item("mix_rect", "rectangle", xx0, 2, xx0 + tw, hh - 2,
                   outline=MIX_COLOR, fill=(MIX_COLOR if mix_on else "#1b1b1b"), tags="top")
        self._item("mix_text", "text", xx0 + tw / 2, hh / 2, text="Mix",
                   font=self._fit_font("Mix", tw - 8, bfs),
                   fill=("#000000" if mix_on else MIX_COLOR), tags="top")
        mx0 = xx0 + tw + tgap
        self.mod_box = (mx0, mx0 + tw)
        mod_on = self.view == 1
        self._item("mod_rect", "rectangle", mx0, 2, mx0 + tw, hh - 2,
                   outline=LFO_COLORS[0], fill=(LFO_COLORS[0] if mod_on else "#1b1b1b"), tags="top")
        self._item("mod_text", "text", mx0 + tw / 2, hh / 2, text="Mod",
                   font=self._fit_font("Mod", tw - 8, bfs),
                   fill=("#000000" if mod_on else LFO_COLORS[0]), tags="top")
        frz0 = mx0 + tw + 10
        self.freeze_box = (frz0, frz0 + fw)
        ftext = "Frz %d%%" % amount
        self._item("freeze_rect", "rectangle", frz0, 2, frz0 + fw, hh - 2,
                   outline=FREEZE_COLOR, fill=(FREEZE_COLOR if frozen else ""), tags="top")
        self._item("freeze_text", "text", frz0 + fw / 2, hh / 2, text=ftext,
                   font=self._fit_font(ftext, fw - 10, bfs),
                   fill=("#000000" if frozen else FREEZE_COLOR), tags="top")
        small = (zynthian_gui_config.font_family, max(7, fs - 2))
        right = "%s · %d/%d" % (title, active, POOL) if title else "%d/%d" % (active, POOL)
        self._item("top_status", "text", max(self.width, 80) - 4, hh / 2, text=right, anchor="e", font=small,
                      fill=zynthian_gui_config.color_tx_off, tags="top")

    def _sample_levels(self):
        """Keep the level profile going (also while the mod page is shown)."""
        frozen = self._zval("freeze", 0) >= 0.5 or self._zval("freeze_amount", 0) >= 100
        now = time.monotonic()
        if self.last_sample is None:
            self.last_sample = now
            return
        # one column per (buffer / NCOLS) seconds: the profile scrolls at the speed of the buffer
        step = self._buffer_s() / float(NCOLS)
        pk = min(max(self._mon("peak", 0.0), 0.0), 1.0)
        loop = self._mon("freeze_phase", -1) >= 0
        if loop:
            pk = min(max(self._mon("record_peak", pk), 0.0), 1.0)
        if frozen and not loop:
            self.last_sample = now
        elif now - self.last_sample >= step:
            n = min(int((now - self.last_sample) / step), NCOLS)
            self.levels = self.levels[n:] + [pk] * n
            # Discard elapsed columns beyond the visible buffer instead of slowly
            # catching up from process uptime or a long-hidden screen.
            self.last_sample = now - ((now - self.last_sample) % step)

    def _draw_levels(self):
        if self.level_poly is None:
            return
        frozen = self._zval("freeze", 0) >= 0.5 or self._zval("freeze_amount", 0) >= 100
        x0, y0, x1, y1 = self._area()
        mid, half = (y0 + y1) / 2.0, (y1 - y0) / 2.0 - 2
        w = (x1 - x0) / float(NCOLS)
        loop = self._mon("freeze_phase", -1) >= 0
        col = FROZEN_LEVEL_COLOR if frozen and not loop else LEVEL_COLOR
        view = (x0, y0, x1, y1, col, tuple(self.levels))
        if view == self._level_view:
            return
        self._level_view = view
        pts = []
        levels = self.levels
        for i in range(NCOLS):
            h = max(1.0, levels[i] ** 0.5 * half)   # square root: quiet input still shows
            x = round(x0 + (i + 0.5) * w, 1)
            pts.append(x)
            pts.append(round(mid - h, 1))
        for i in range(NCOLS - 1, -1, -1):
            h = max(1.0, levels[i] ** 0.5 * half)
            x = round(x0 + (i + 0.5) * w, 1)
            pts.append(x)
            pts.append(round(mid + h, 1))
        self._coords(self.level_poly, *pts)
        self._configure(self.level_poly, fill=col)

    def _draw_offset(self):
        s = self._stream()
        sync = self._zval("sync", 0) >= 0.5
        odiv = int(round(self._mon("offset_div", -1)))
        bpm = self._mon("bpm", 120.0)
        if sync and 0 <= odiv < len(DIV_BEATS) and bpm > 0:
            off = DIV_BEATS[odiv] * 60.0 / bpm
        else:
            off = self._zval("offset", 100) / 1000.0
        minoff = self._mon("min_offset", 0) / 1000.0
        view = (self.width, self.height, s, round(off, 3), round(minoff, 3), self._buffer_s(), sync, odiv, round(bpm, 1))
        if view == self.offset_view:
            return
        self.offset_view = view
        x0, y0, x1, y1 = self._area()
        c = self.widget_canvas
        xo = self._x_of(max(off, minoff))
        self._coords("offset", xo, y0 + 1, xo, y1 - 1)
        self._configure("offset", fill=STREAM_COLORS[s - 1])
        xm = self._x_of(minoff)
        self._coords("minoff", xm, y0 + 1, x1, y1 - 1)

    def _draw_grains(self):
        x0, y0, x1, y1 = self._area()
        mid, half = (y0 + y1) / 2.0, (y1 - y0) / 2.0 - 6
        gw = max(3, (x1 - x0) // 120)
        gh = max(4, (y1 - y0) // 20)
        hw = gw // 2
        hh = gh // 2
        c = self.widget_canvas
        mons = self.monitors or {}
        for i, item in enumerate(self.grain_items):
            v = self._mon("grain%d" % (i + 1), -1)
            if v < 0:
                self._configure(item, state="hidden")
                continue
            s = min(int(v), STREAMS - 1)
            back = (v - int(v)) * 20.0
            pkey = "grain_pitch%d" % (i + 1)
            pitch = self._mon(pkey) if pkey in mons else self._zval("s%d_pitch" % (s + 1), 0)
            pitch = min(max(pitch, -MAX_PITCH), MAX_PITCH)
            x = int(round(self._x_of(back)))
            y = int(round(mid - pitch / MAX_PITCH * half))
            self._coords(item, x - hw, y - hh, x - hw + gw, y - hh + gh)
            self._configure(item, fill=STREAM_COLORS[s], state="normal")

    def _draw_bottom(self):
        shape = self._stream_shape01(self._stream())
        buf = self._buffer_s()
        minoff = int(round(self._mon("min_offset", 0)))
        sync = self._zval("sync", 0) >= 0.5
        bpm = int(round(self._mon("bpm", 120)))
        rdiv, odiv = int(round(self._mon("rate_div", -1))), int(round(self._mon("offset_div", -1)))
        length_ms = max(10, self._zval("length", 500))
        fs = self._font_size()
        bfs = self._btn_font_size()
        bh = self._btn_h()
        y1 = max(self.height, 60) - 2
        y0 = y1 - bh
        x_start = self._content_x()
        avail = max(self.width, 80) - 2 - x_start
        gap_total = 4 * 4 + 4
        usable = max(avail - gap_total, 180)
        pm_w = max(36, min(bh, int(usable * 0.13)))
        buf_lbl_w = max(48, min(80, int(usable * 0.17)))
        rest = max(usable - 2 * pm_w - buf_lbl_w, 80)
        shp_w = int(rest * 0.56)
        sync_w = rest - shp_w

        bar_view = (self.width, self.height, buf, sync, bpm)
        if bar_view != self.bottom_view:
            self.bottom_view = bar_view
            x = x_start
            self.bottom_boxes = {}

            def button(name, text, on, width, draw_text=True):
                nonlocal x
                col = zynthian_gui_config.color_tx if on else zynthian_gui_config.color_tx_off
                outline = FREEZE_COLOR if on else col
                fill = FREEZE_COLOR if on else ""
                tcol = "#000000" if on else col
                self._item(("bot_rect", name), "rectangle", x, y0, x + width, y1,
                           outline=outline, fill=fill, tags="bottom")
                if draw_text:
                    self._item(("bot_text", name), "text", x + width / 2, (y0 + y1) / 2,
                               text=text, font=self._fit_font(text, width - 8, bfs),
                               fill=tcol, tags="bottom")
                self.bottom_boxes[name] = (x, y0, x + width, y1)
                x += width + 4

            button("shape", "", False, shp_w, draw_text=False)
            sx0, sy0, sx1, _ = self.bottom_boxes["shape"]
            pic_h = max(24, min(36, int(bh * 0.65)))
            pic_bottom, pic_top = sy0 - 5, sy0 - 5 - pic_h
            self._item("bot_shape_bg", "rectangle", sx0, pic_top, sx1, pic_bottom,
                       outline=DIM, fill="#181818", tags="bottom")
            button("buf-", "-", False, pm_w)
            btext = "Buf %d s" % buf
            self._item("bot_buf_lbl", "text", x + buf_lbl_w / 2, (y0 + y1) / 2, text=btext,
                       font=self._fit_font(btext, buf_lbl_w - 4, bfs),
                       fill=zynthian_gui_config.color_tx, tags="bottom")
            x += buf_lbl_w + 4
            button("buf+", "+", False, pm_w)
            x += 4
            button("sync", "Sync %d" % bpm if sync else "Sync", sync, sync_w)

        shape_view = (self.width, self.height, round(shape, 3), round(length_ms, 1))
        if shape_view != self._bottom_shape_view and "shape" in self.bottom_boxes:
            self._bottom_shape_view = shape_view
            sx0, sy0, sx1, sy1 = self.bottom_boxes["shape"]
            stext = "Shp %d%%" % round(shape * 100)
            self._item(("bot_text", "shape"), "text", (sx0 + sx1) / 2, (sy0 + sy1) / 2,
                       text=stext, font=self._fit_font(stext, sx1 - sx0 - 8, bfs),
                       fill=zynthian_gui_config.color_tx_off, tags="bottom")
            pic_h = max(24, min(36, int(bh * 0.65)))
            pic_bottom, pic_top = sy0 - 5, sy0 - 5 - pic_h
            taper = min(1, max(1.0 - 0.98 * shape, 2.0 / length_ms))
            # Include the exact knees even at 100%, where a uniform miniature would miss them.
            phases = sorted(set([i / 48.0 for i in range(49)] + [taper / 2, 1 - taper / 2]))
            pts = []
            for ph in phases:
                edge = min(ph, 1.0 - ph)
                amp = 0.5 - 0.5 * math.cos(math.pi * min(2 * edge / taper, 1))
                pts.append(round(sx0 + 4 + (sx1 - sx0 - 8) * ph, 1))
                pts.append(round(pic_bottom - 3 - amp * (pic_h - 6), 1))
            self._item("bot_shape_curve", "line", *pts, fill=zynthian_gui_config.color_tx, width=2, tags="bottom")

        info_view = (self.width, self.height, sync, rdiv, odiv, minoff)
        if info_view != self._bottom_info_view:
            self._bottom_info_view = info_view
            ax0, ay0, _, _ = self._area()
            small = (zynthian_gui_config.font_family, max(7, fs - 3))
            info = []
            if sync and 0 <= rdiv < len(DIV_NAMES) and 0 <= odiv < len(DIV_NAMES):
                info.append("Rate %s · Offset %s" % (DIV_NAMES[rdiv], DIV_NAMES[odiv]))
            if minoff > 0:
                info.append("min Offset %d ms" % minoff)
            self._item("bot_info", "text", ax0 + 6, ay0 + fs, text="   ".join(info), anchor="w", font=small,
                       fill=zynthian_gui_config.color_tx_off, state="normal" if info else "hidden", tags="bottom")

    # ---------- mod page ----------
    def _lfo_rate(self, l):
        return min(max(self._zval("lfo%d_rate" % (l + 1), LFO_DEFAULT_HZ[l]), LFO_MIN_HZ), LFO_MAX_HZ)

    def _lfo_shape(self, l):
        return min(max(int(round(self._zval("lfo%d_shape" % (l + 1), 0))), 0), len(LFO_SHAPES) - 1)

    def _cell_sym(self, l, s, d):
        return "m%d_s%d_%s" % (l + 1, s, MOD_DSTS[d][0])

    @staticmethod
    def _shape_value(shape, ph):
        """The LFO's shape for the little picture (drift and S&H drawn as a fixed example)."""
        if shape == 1:
            return 4 * ph - 1 if ph < 0.5 else 3 - 4 * ph
        if shape == 2:
            return 0.7 * math.sin(2 * math.pi * ph) * math.cos(5 * ph)
        if shape == 3:
            return [0.6, -0.4, 0.9, -0.8, 0.1, 0.5, -0.6, 0.3][min(int(ph * 8), 7)]
        return math.sin(2 * math.pi * ph)

    def _mod_layout(self):
        """(lfo panels, grid) boxes inside the area below the top line."""
        hh = self._header_h()
        w, h = max(self.width, 80), max(self.height, 60)
        y0, y1 = hh + 6, h - 4
        left = self._content_x()
        split = left + int((w - left) * 0.43)
        return (left + 2, y0, split - 4, y1), (split + 4, y0, w - 2, y1)

    def _draw_mod(self):
        s = self._stream()
        cells = tuple(int(round(self._zval(self._cell_sym(l, s, d), 0))) for l in range(3) for d in range(len(MOD_DSTS)))
        lfos = tuple((round(self._lfo_rate(l), 3), self._lfo_shape(l),
                      int(round(self._zval("lfo%d_mode" % (l + 1), 0))),
                      int(round(self._zval("lfo%d_rate_mod" % (l + 1), 0))),
                      int(round(self._zval("lfo%d_smooth" % (l + 1), 0))),
                      int(round(self._zval("lfo%d_sync" % (l + 1), 0))),
                      min(max(int(round(self._zval("lfo%d_div" % (l + 1), 12))), 0), len(DIV_NAMES) - 1)) for l in range(2))
        quantized = 9 <= int(round(self._zval("interval", 0))) <= 13
        env_values = tuple(self._zval(key, default) for key, default in
                           (("env_attack", 0), ("env_release", 300), ("env_sensitivity", 0)))
        view = (self.width, self.height, s, cells, lfos, quantized, self.env_view, env_values)
        c = self.widget_canvas
        (lx0, ly0, lx1, ly1), (gx0, gy0, gx1, gy1) = self._mod_layout()
        fs = self._font_size()
        font = (zynthian_gui_config.font_family, max(7, fs - 1))
        small = (zynthian_gui_config.font_family, max(7, fs - 3))
        matrix_header = (zynthian_gui_config.font_family, max(6, fs - 5))
        matrix_value = (zynthian_gui_config.font_family, max(6, fs - 4))
        ph_h = (ly1 - ly0) / 2.0
        bh = min(self._btn_h(), max(28, int(ph_h * 0.28)))
        bfs = self._btn_font_size()
        layout_key = (self.width, self.height, self.env_view)
        if layout_key != self._mod_layout_key:
            self._mod_layout_key = layout_key
            self._forget_mod_markers()
            c.delete("mod")
            self._mod_items.clear()
            self._mod_vals.clear()
            self.mod_boxes = []
            self.lfo_dots = []
            self.env_bar = self.env_bar_box = self.env_meter = self.env_meter_box = None
            if self.env_view:
                c.create_rectangle(lx0, ly0, lx1, ly1, outline=DIM, tags="mod")
                c.create_text(lx0 + 6, ly0 + bh / 2 + 3, text="Env · Input", anchor="w", font=font,
                              fill=LFO_COLORS[2], tags="mod")
                back_w = max(68, int((lx1 - lx0) * 0.34))
                back = (lx1 - back_w - 3, ly0 + 3, lx1 - 3, ly0 + bh + 3)
                c.create_rectangle(*back, outline=LFO_COLORS[0], tags="mod")
                c.create_text((back[0] + back[2]) / 2, (back[1] + back[3]) / 2,
                              text="LFO", font=self._fit_font("LFO", back_w - 8, bfs), fill=LFO_COLORS[0], tags="mod")
                self.mod_boxes.append((*back, "env_view", None))
                meter_y0 = ly0 + bh + 7
                meter_h = 8
                self.env_meter_box = (lx0 + 5, meter_y0, lx1 - 5, meter_y0 + meter_h)
                c.create_rectangle(*self.env_meter_box, outline=DIM, fill="#181818", tags="mod")
                self.env_meter = c.create_rectangle(lx0 + 5, meter_y0, lx0 + 5, meter_y0 + meter_h,
                                                    outline="", fill=LFO_COLORS[2], tags="mod")
                top = meter_y0 + meter_h + 6
                row_h = (ly1 - top - 8) / 3
                for e in range(3):
                    box = (lx0 + 5, top + row_h * e, lx1 - 5, top + row_h * (e + 1) - 5)
                    c.create_rectangle(*box, outline=LFO_COLORS[2], fill="#202020", tags="mod")
                    self._mod_items[("env_p_txt", e)] = c.create_text(
                        (box[0] + box[2]) / 2, (box[1] + box[3]) / 2,
                        text="", fill=LFO_COLORS[2], tags="mod")
                    self._mod_items[("env_p_w", e)] = box[2] - box[0] - 10
                    self.mod_boxes.append((*box, "env_param", e))
            else:
                panel_w = lx1 - lx0 - 6
                for l in range(2):
                    py0 = ly0 + l * ph_h
                    py1 = py0 + ph_h - 6
                    col = LFO_COLORS[l]
                    c.create_rectangle(lx0, py0, lx1, py1, outline=DIM, tags="mod")
                    gap = 3
                    uw = max(panel_w - 3 * gap, 80)
                    w_sync = int(uw * 0.24)
                    w_pol = int(uw * 0.16)
                    w_shp = int(uw * 0.28)
                    w_rate = uw - w_sync - w_pol - w_shp
                    bx = lx0 + 3
                    sync_box = (bx, py0 + 3, bx + w_sync, py0 + 3 + bh)
                    self._mod_items[("lsync_r", l)] = c.create_rectangle(*sync_box, outline=col, fill="", tags="mod")
                    self._mod_items[("lsync_t", l)] = c.create_text(
                        (sync_box[0] + sync_box[2]) / 2, (sync_box[1] + sync_box[3]) / 2,
                        text="", fill=col, tags="mod")
                    self._mod_items[("lsync_w", l)] = w_sync - 4
                    self.mod_boxes.append((*sync_box, "lsync", l))
                    bx += w_sync + gap
                    pol_box = (bx, py0 + 3, bx + w_pol, py0 + 3 + bh)
                    self._mod_items[("lon_r", l)] = c.create_rectangle(*pol_box, outline=col, fill="", tags="mod")
                    self._mod_items[("lon_t", l)] = c.create_text(
                        (pol_box[0] + pol_box[2]) / 2, (pol_box[1] + pol_box[3]) / 2,
                        text="", fill=col, tags="mod")
                    self._mod_items[("lon_w", l)] = w_pol - 4
                    self.mod_boxes.append((*pol_box, "lon", l))
                    bx += w_pol + gap
                    shp_box = (bx, py0 + 3, bx + w_shp, py0 + 3 + bh)
                    c.create_rectangle(*shp_box, outline=col, tags="mod")
                    self._mod_items[("lshp_t", l)] = c.create_text(
                        (shp_box[0] + shp_box[2]) / 2, (shp_box[1] + shp_box[3]) / 2,
                        text="", fill=col, tags="mod")
                    self._mod_items[("lshp_w", l)] = w_shp - 4
                    self.mod_boxes.append((*shp_box, "lshape", l))
                    bx += w_shp + gap
                    rate_box = (bx, py0 + 3, lx1 - 3, py0 + 3 + bh)
                    c.create_rectangle(*rate_box, outline=col, fill="#202020", tags="mod")
                    self._mod_items[("lrate_t", l)] = c.create_text(
                        (rate_box[0] + rate_box[2]) / 2, (rate_box[1] + rate_box[3]) / 2,
                        text="", fill=zynthian_gui_config.color_tx, tags="mod")
                    self._mod_items[("lrate_w", l)] = w_rate - 4
                    self.mod_boxes.append((*rate_box, "lrate", l))
                    wy0, wy1 = py0 + bh + 8, py1 - bh - 8
                    self._mod_items[("lwave", l)] = c.create_line(0, 0, 0, 0, fill=col, width=2, tags="mod")
                    self._mod_items[("lzero", l)] = c.create_line(lx0 + 8, wy0, lx1 - 8, wy0, fill=DIM, dash=(2, 3), tags="mod")
                    self.lfo_dots.append(c.create_oval(0, 0, 0, 0, fill=col, outline="", tags="mod"))
                    ry0 = py1 - bh - 3
                    split_x = (lx0 + lx1) / 2
                    depth_box = (lx0 + 3, ry0, split_x - 2, py1 - 3)
                    c.create_rectangle(*depth_box, outline=DIM, fill="#202020", tags="mod")
                    self._mod_items[("lrmod_t", l)] = c.create_text(
                        (depth_box[0] + depth_box[2]) / 2, (ry0 + py1 - 3) / 2,
                        text="", fill=col, tags="mod")
                    self._mod_items[("lrmod_w", l)] = depth_box[2] - depth_box[0] - 6
                    self.mod_boxes.append((*depth_box, "lrate_mod", l))
                    smooth_box = (split_x + 2, ry0, lx1 - 3, py1 - 3)
                    c.create_rectangle(*smooth_box, outline=DIM, fill="#202020", tags="mod")
                    self._mod_items[("lsmooth_t", l)] = c.create_text(
                        (smooth_box[0] + smooth_box[2]) / 2, (ry0 + py1 - 3) / 2,
                        text="", fill=col, tags="mod")
                    self._mod_items[("lsmooth_w", l)] = smooth_box[2] - smooth_box[0] - 6
                    self.mod_boxes.append((*smooth_box, "lsmooth", l))
            # depth grid of the selected stream
            self._mod_items["stream_hdr"] = c.create_text(gx0, gy0 + bh / 2, text="", anchor="w", font=font,
                                                          fill=STREAM_COLORS[0], tags="mod")
            hdr = gy0 + bh + 4
            row_w = (gx1 - gx0) * 0.18
            cw = (gx1 - gx0 - row_w) / len(MOD_DSTS)
            for d, (_, name) in enumerate(MOD_DSTS):
                c.create_text(gx0 + row_w + cw * (d + 0.5), hdr + bh / 2, text=name, font=matrix_header,
                              fill=zynthian_gui_config.color_tx_off, tags="mod")
            hint_h = fs * 2 + 4
            gtop = hdr + bh + 2
            ch = (gy1 - hint_h - gtop) / 3.0
            for l in range(3):
                cy0 = gtop + l * ch
                if l == 2:
                    env_box = (gx0, cy0 + 2, gx0 + row_w - 2, cy0 + ch - 2)
                    self.env_bar_box = env_box
                    self.env_bar = c.create_rectangle(env_box[0] + 1, env_box[3] - 1, env_box[2] - 1, env_box[3] - 1,
                                                      outline="", fill="#4a3219", tags="mod")
                    c.create_rectangle(*env_box, outline=LFO_COLORS[2], tags="mod")
                    self.mod_boxes.append((*env_box, "env_view", None))
                label = "Env" if l == 2 else "LFO\n%d" % (l + 1)
                c.create_text(gx0 + (row_w - 2) / 2, cy0 + ch / 2, text=label, font=small,
                              justify="center", fill=LFO_COLORS[l], tags="mod")
                for d in range(len(MOD_DSTS)):
                    x0 = gx0 + row_w + cw * d + 2
                    self._mod_items[("cell_r", l, d)] = c.create_rectangle(
                        x0, cy0 + 2, x0 + cw - 4, cy0 + ch - 2, outline=DIM, fill="#202020", tags="mod")
                    self._mod_items[("cell_t", l, d)] = c.create_text(
                        x0 + (cw - 4) / 2, cy0 + ch / 2, text="0", font=matrix_value,
                        fill=zynthian_gui_config.color_tx, tags="mod")
                    self.mod_boxes.append((x0, cy0 + 2, x0 + cw - 4, cy0 + ch - 2, "cell", (l, d)))
            self._mod_items["hint"] = c.create_text(gx0, gy1 - hint_h / 2, anchor="w", font=small,
                                                    fill=zynthian_gui_config.color_tx_off, text="", tags="mod")
        if view != self.mod_view:
            self.mod_view = view
            mv = self._mod_vals
            if self.env_view:
                for e, label in enumerate(("Attack", "Release", "Sensitivity")):
                    rv = round(env_values[e])
                    if mv.get(("env_p", e)) != rv:
                        mv[("env_p", e)] = rv
                        value = ("%+d dB" % rv) if e == 2 else ("%d ms" % rv)
                        etext = label + "  " + value
                        c.itemconfig(self._mod_items[("env_p_txt", e)], text=etext,
                                     font=self._fit_font(etext, self._mod_items[("env_p_w", e)], bfs))
            else:
                for l in range(2):
                    col = LFO_COLORS[l]
                    sync_on = bool(lfos[l][5])
                    if mv.get(("lsync", l)) != sync_on:
                        mv[("lsync", l)] = sync_on
                        stxt = "Sync" if sync_on else "Free"
                        c.itemconfig(self._mod_items[("lsync_r", l)], fill=col if sync_on else "")
                        c.itemconfig(self._mod_items[("lsync_t", l)], text=stxt,
                                     font=self._fit_font(stxt, self._mod_items[("lsync_w", l)], bfs),
                                     fill="#000000" if sync_on else col)
                    positive = bool(lfos[l][2])
                    if mv.get(("lon", l)) != positive:
                        mv[("lon", l)] = positive
                        ptxt = "+" if positive else "−+"
                        c.itemconfig(self._mod_items[("lon_r", l)], fill=col if positive else "")
                        c.itemconfig(self._mod_items[("lon_t", l)], text=ptxt,
                                     font=self._fit_font(ptxt, self._mod_items[("lon_w", l)], bfs),
                                     fill="#000000" if positive else col)
                    shp = lfos[l][1]
                    if mv.get(("lshp", l)) != shp:
                        mv[("lshp", l)] = shp
                        shptxt = LFO_SHAPES[shp]
                        c.itemconfig(self._mod_items[("lshp_t", l)], text=shptxt,
                                     font=self._fit_font(shptxt, self._mod_items[("lshp_w", l)], bfs))
                    hz = lfos[l][0]
                    rate_val = (sync_on, lfos[l][6] if sync_on else hz)
                    if mv.get(("lrate", l)) != rate_val:
                        mv[("lrate", l)] = rate_val
                        rtxt = DIV_NAMES[lfos[l][6]] if sync_on else (("%.2f Hz" % hz) if hz < 10 else ("%.1f Hz" % hz))
                        c.itemconfig(self._mod_items[("lrate_t", l)], text=rtxt,
                                     font=self._fit_font(rtxt, self._mod_items[("lrate_w", l)], bfs))
                    wave_val = (shp, positive, lfos[l][4])
                    if mv.get(("lwave", l)) != wave_val:
                        mv[("lwave", l)] = wave_val
                        py0 = ly0 + l * ph_h
                        py1 = py0 + ph_h - 6
                        wy0, wy1 = py0 + bh + 8, py1 - bh - 8
                        mid, amp = (wy0 + wy1) / 2.0, max((wy1 - wy0) / 2.0, 2.0)
                        pts = []
                        smooth = lfos[l][4] / 100.0
                        follow = 1 - math.exp(-1 / (40 * 0.5 * smooth * smooth)) if smooth > 0 else 1
                        sv = 0.0
                        for i in range(-160, 41):
                            ph = (i % 40) / 40.0
                            sv += follow * (self._shape_value(shp, ph) - sv)
                            if i < 0:
                                continue
                            shown = (sv + 1.0) * 0.5 if positive else sv
                            y = wy1 - (wy1 - wy0) * shown if positive else mid - amp * shown
                            pts += [round(lx0 + 8 + (lx1 - lx0 - 16) * i / 40.0, 1), round(y, 1)]
                        c.coords(self._mod_items[("lwave", l)], *pts)
                        zero_y = wy1 if positive else mid
                        c.coords(self._mod_items[("lzero", l)], lx0 + 8, zero_y, lx1 - 8, zero_y)
                    rmod = lfos[l][3]
                    if mv.get(("lrmod", l)) != rmod:
                        mv[("lrmod", l)] = rmod
                        dtxt = "%d→Rate %+d%%" % (2 - l, rmod)
                        c.itemconfig(self._mod_items[("lrmod_t", l)], text=dtxt,
                                     font=self._fit_font(dtxt, self._mod_items[("lrmod_w", l)], bfs))
                    sm = lfos[l][4]
                    if mv.get(("lsmooth", l)) != sm:
                        mv[("lsmooth", l)] = sm
                        smtxt = "Smooth %d%%" % sm
                        c.itemconfig(self._mod_items[("lsmooth_t", l)], text=smtxt,
                                     font=self._fit_font(smtxt, self._mod_items[("lsmooth_w", l)], bfs))
            if mv.get("stream_hdr") != s:
                mv["stream_hdr"] = s
                c.itemconfig(self._mod_items["stream_hdr"], text="Stream %d" % s, fill=STREAM_COLORS[s - 1])
            for l in range(3):
                for d in range(len(MOD_DSTS)):
                    v = cells[l * len(MOD_DSTS) + d]
                    if mv.get(("cell", l, d)) != v:
                        mv[("cell", l, d)] = v
                        k = abs(v) / 100.0
                        base = (77, 171, 247) if v > 0 else (255, 146, 43)
                        fill = "#%02x%02x%02x" % tuple(int(32 + (b - 32) * k) for b in base) if v else "#202020"
                        c.itemconfig(self._mod_items[("cell_r", l, d)], fill=fill)
                        c.itemconfig(self._mod_items[("cell_t", l, d)], text=("%+d" % v) if v else "0",
                                     fill=("#000000" if k > 0.6 else zynthian_gui_config.color_tx))
            if mv.get("hint") != quantized:
                mv["hint"] = quantized
                c.itemconfig(self._mod_items["hint"],
                             text="100: Pitch ±%d st%s · Offset/Length ×4\nLevel: to silence · Env = input level" %
                                  (24 if quantized else 2, " (Q)" if quantized else ""))
        # dots: the LFOs now (x: phase is not known, so the dot sits in the middle; y: the value)
        for l, dot in enumerate(self.lfo_dots):
            py0 = ly0 + l * ph_h
            py1 = py0 + ph_h - 6
            wy0, wy1 = py0 + bh + 8, py1 - bh - 8
            mid, amp = (wy0 + wy1) / 2.0, max((wy1 - wy0) / 2.0, 2.0)
            v = min(max(self._mon("lfo%d" % (l + 1), 0.0), -1.0), 1.0)
            if lfos[l][2]:
                v = min(max(v, 0.0), 1.0)
                y = wy1 - (wy1 - wy0) * v
            else:
                y = mid - amp * v
            x = lx1 - 14
            r = 5
            self._coords(dot, x - r, y - r, x + r, y + r)
        ev = min(max(self._mon("env", 0.0), 0.0), 1.0)
        if self.env_bar and self.env_bar_box:
            bx0, by0, bx1, by1 = self.env_bar_box
            self._coords(self.env_bar, bx0 + 1, by1 - 1 - (by1 - by0 - 2) * ev, bx1 - 1, by1 - 1)
        if self.env_meter and self.env_meter_box:
            mx0, my0, mx1, my1 = self.env_meter_box
            self._coords(self.env_meter, mx0, my0, mx0 + (mx1 - mx0) * ev, my1)

    # ---------- mix page ----------
    def _mix_mirror_face(self, sym, value):
        """When editing a per-stream parameter of the selected stream, keep its encoder in sync."""
        if not sym.startswith("s") or "_" not in sym:
            return
        head, tail = sym.split("_", 1)
        if len(head) != 2 or not head[1].isdigit():
            return
        if int(head[1]) != self._stream():
            return
        face_map = {"level": "level", "pan": "pan", "filter": "filter",
                    "shape": "grain_shape", "fb_send": "fb_send", "drive": "drive"}
        face = face_map.get(tail)
        if face and self._has_ctrl(face):
            self._zset(face, value)

    def _draw_mix(self):
        c = self.widget_canvas
        hh = self._header_h()
        w, h = max(self.width, 80), max(self.height, 60)
        x0, y0, x1, y1 = self._content_x(), hh + 6, w - 2, h - 4
        sel = self._stream()
        mask = self._on_mask()
        strips = []
        for i in range(STREAMS):
            s = i + 1
            on = bool(mask & (1 << i))
            lvl = round(self._stream_param(s, "level", "level", LEVEL_DEFAULTS[i]), 1)
            pan = int(round(self._stream_param(s, "pan", "pan", 0.0)))
            flt = int(round(self._stream_param(s, "filter", "filter", 0.0)))
            fb = int(round(self._stream_param(s, "fb_send", "fb_send", 100.0)))
            shp = int(round(self._stream_param(s, "shape", "grain_shape", 0.0)))
            drv = int(round(self._stream_param(s, "drive", "drive", 0.0)))
            strips.append((on, lvl, pan, flt, fb, shp, drv))
        view = (w, h, sel, tuple(strips))
        layout_key = (w, h)
        fs = self._font_size()
        bfs = self._btn_font_size()
        gap = 6
        col_w = (x1 - x0 - gap * (STREAMS - 1)) / float(STREAMS)
        hdr_h = max(24, min(34, int((y1 - y0) * 0.13)))
        bar_kinds = ("mix_pan", "mix_filter", "mix_fb", "mix_shape", "mix_drive")
        if layout_key != self._mix_layout_key:
            self._mix_layout_key = layout_key
            c.delete("mix")
            self._mix_items.clear()
            self._mix_vals.clear()
            self.mix_boxes = []
            for i in range(STREAMS):
                cx0 = x0 + i * (col_w + gap)
                cx1 = cx0 + col_w
                self._mix_items[("frame", i)] = c.create_rectangle(cx0, y0, cx1, y1, outline=DIM, width=1, tags="mix")
                # Header / On-Off toggle
                hx0, hy0, hx1, hy1 = cx0 + 4, y0 + 4, cx1 - 4, y0 + 4 + hdr_h
                self._mix_items[("on_r", i)] = c.create_rectangle(hx0, hy0, hx1, hy1, outline=DIM, fill="", tags="mix")
                self._mix_items[("on_t", i)] = c.create_text((hx0 + hx1) / 2, (hy0 + hy1) / 2, text="", tags="mix")
                self._mix_items[("on_w", i)] = hx1 - hx0 - 8
                self.mix_boxes.append((hx0, hy0, hx1, hy1, "mix_on", i))
                # Body split: left 36% tall vertical Level fader, right 64% 5 stacked horizontal bars
                body_y0, body_y1 = hy1 + 5, y1 - 4
                inner_w = cx1 - cx0 - 8
                fader_w = max(40, int(inner_w * 0.35))
                lx0, lx1 = cx0 + 4, cx0 + 4 + fader_w
                self._mix_items[("lvl_bg", i)] = c.create_rectangle(lx0, body_y0, lx1, body_y1, outline=DIM, fill="#181818", tags="mix")
                self._mix_items[("lvl_fill", i)] = c.create_rectangle(lx0 + 1, body_y1 - 1, lx1 - 1, body_y1 - 1, outline="", fill=DIM, tags="mix")
                # 0 dB reference hairline on the Level fader
                zero_y = body_y1 - 1 - (60.0 / 66.0) * max(body_y1 - body_y0 - 2, 1.0)
                c.create_line(lx0 + 2, zero_y, lx1 - 2, zero_y, fill=DIM, dash=(2, 2), tags="mix")
                self._mix_items[("lvl_t", i)] = c.create_text((lx0 + lx1) / 2, (body_y0 + body_y1) / 2, text="", fill=zynthian_gui_config.color_tx, tags="mix")
                self._mix_items[("lvl_box", i)] = (lx0, body_y0, lx1, body_y1)
                self.mix_boxes.append((lx0, body_y0, lx1, body_y1, "mix_level", i))
                # Right stack: Pan, Filter, FB, Shape, Drive
                rx0, rx1 = lx1 + 5, cx1 - 4
                rgap = 4
                n_bars = len(bar_kinds)
                bh = (body_y1 - body_y0 - rgap * (n_bars - 1)) / float(n_bars)
                rmid = (rx0 + rx1) / 2.0
                for k, kind in enumerate(bar_kinds):
                    by0 = body_y0 + k * (bh + rgap)
                    by1 = by0 + bh
                    self._mix_items[("bar_bg", i, k)] = c.create_rectangle(rx0, by0, rx1, by1, outline=DIM, fill="#1c1c1c", tags="mix")
                    self._mix_items[("bar_fill", i, k)] = c.create_rectangle(rx0 + 1, by0 + 1, rx0 + 1, by1 - 1, outline="", fill=DIM, tags="mix")
                    if k in (0, 1):  # Pan and Filter are bipolar: center reference hairline
                        c.create_line(rmid, by0 + 2, rmid, by1 - 2, fill=DIM, tags="mix")
                    self._mix_items[("bar_t", i, k)] = c.create_text(rmid, (by0 + by1) / 2, text="", fill=zynthian_gui_config.color_tx, tags="mix")
                    self._mix_items[("bar_box", i, k)] = (rx0, by0, rx1, by1)
                    self.mix_boxes.append((rx0, by0, rx1, by1, kind, i))
        if view == self.mix_view:
            return
        self.mix_view = view
        mv = self._mix_vals
        for i in range(STREAMS):
            on, lvl, pan, flt, fb, shp, drv = strips[i]
            selected = (i + 1 == sel)
            col = STREAM_COLORS[i] if on else DIM
            dim_fill = "#2d3a45" if not on else col
            if mv.get(("frame", i)) != (selected, on):
                mv[("frame", i)] = (selected, on)
                c.itemconfig(self._mix_items[("frame", i)], outline=col, width=2 if selected else 1)
                lbl = "Layer %d" % (i + 1) if on else "Layer %d · off" % (i + 1)
                c.itemconfig(self._mix_items[("on_r", i)], outline=col, fill=col if on else "")
                c.itemconfig(self._mix_items[("on_t", i)], text=lbl,
                             font=self._fit_font(lbl, self._mix_items[("on_w", i)], bfs),
                             fill="#000000" if on else col)
            if mv.get(("lvl", i)) != (lvl, on):
                mv[("lvl", i)] = (lvl, on)
                lx0, ly0, lx1, ly1 = self._mix_items[("lvl_box", i)]
                frac = min(max((lvl + 60.0) / 66.0, 0.0), 1.0)
                fy = ly1 - 1 - frac * max(ly1 - ly0 - 2, 1.0)
                c.coords(self._mix_items[("lvl_fill", i)], lx0 + 1, fy, lx1 - 1, ly1 - 1)
                c.itemconfig(self._mix_items[("lvl_fill", i)], fill=dim_fill)
                ltxt = "off" if lvl <= -59.5 else ("%+.0f\ndB" % lvl)
                c.itemconfig(self._mix_items[("lvl_t", i)], text=ltxt,
                             font=self._fit_font("+0 dB", lx1 - lx0 - 6, bfs),
                             fill="#000000" if (on and frac > 0.55) else zynthian_gui_config.color_tx)
            # 0: Pan (-100..100), 1: Filter (-100..100), 2: FB (0..100), 3: Shape (0..100), 4: Drive (0..100)
            bar_specs = (
                (pan, True, "Pan C" if pan == 0 else ("Pan L%d" % -pan if pan < 0 else "Pan R%d" % pan), dim_fill),
                (flt, True, "Flt Off" if flt == 0 else ("LP %d" % -flt if flt < 0 else "HP %d" % flt),
                 ("#2d3a45" if not on else ("#4dabf7" if flt < 0 else "#63e6be"))),
                (fb, False, "FB %d%%" % fb, "#2b4540" if on else "#262626"),
                (shp, False, "Shp %d%%" % shp, "#2b4540" if on else "#262626"),
                (drv, False, "Drv %d%%" % drv, "#4a3219" if on else "#262626"),
            )
            for k, (val, bipolar, txt, fill_col) in enumerate(bar_specs):
                if mv.get(("bar", i, k)) != (val, on):
                    mv[("bar", i, k)] = (val, on)
                    bx0, by0, bx1, by1 = self._mix_items[("bar_box", i, k)]
                    if bipolar:
                        bmid = (bx0 + bx1) / 2.0
                        half = (bx1 - bx0 - 2) / 2.0
                        bpos = bmid + (val / 100.0) * half
                        c.coords(self._mix_items[("bar_fill", i, k)], min(bmid, bpos), by0 + 1, max(bmid, bpos), by1 - 1)
                        tcol = "#000000" if (on and abs(val) > 50) else zynthian_gui_config.color_tx
                    else:
                        frac = min(max(val / 100.0, 0.0), 1.0)
                        c.coords(self._mix_items[("bar_fill", i, k)], bx0 + 1, by0 + 1,
                                 bx0 + 1 + frac * max(bx1 - bx0 - 2, 0.0), by1 - 1)
                        tcol = zynthian_gui_config.color_tx
                    c.itemconfig(self._mix_items[("bar_fill", i, k)], fill=fill_col)
                    c.itemconfig(self._mix_items[("bar_t", i, k)], text=txt,
                                 font=self._fit_font(txt, bx1 - bx0 - 6, max(8, fs - 1)), fill=tcol)

    # ---------- touch ----------
    def _hit(self, event):
        hh = self._header_h()
        for pad in (0, 2):
            for i, (x0, y0, x1, y1) in enumerate(self.tab_boxes):
                if x0 - pad <= event.x <= x1 + pad and y0 - pad <= event.y <= y1 + pad:
                    return ("tab", i)
            if event.y <= hh + pad:
                if self.buf_box and self.buf_box[0] - pad <= event.x <= self.buf_box[1] + pad:
                    return ("buf", None)
                if self.mix_box and self.mix_box[0] - pad <= event.x <= self.mix_box[1] + pad:
                    return ("mix", None)
                if self.mod_box and self.mod_box[0] - pad <= event.x <= self.mod_box[1] + pad:
                    return ("mod", None)
                if self.freeze_box and self.freeze_box[0] - pad <= event.x <= self.freeze_box[1] + pad:
                    return ("freeze", None)
                if pad == 0:
                    continue
                return None
            for name, (x0, y0, x1, y1) in self.bottom_boxes.items():
                if x0 - pad <= event.x <= x1 + pad and y0 - pad <= event.y <= y1 + pad:
                    return (name, None)
            if self.view == 1:
                for x0, y0, x1, y1, kind, arg in self.mod_boxes:
                    if x0 - pad <= event.x <= x1 + pad and y0 - pad <= event.y <= y1 + pad:
                        return (kind, arg)
            if self.view == 2:
                for x0, y0, x1, y1, kind, arg in self.mix_boxes:
                    if x0 - pad <= event.x <= x1 + pad and y0 - pad <= event.y <= y1 + pad:
                        return (kind, arg)
        return None

    def _drag_target(self, what):
        """(symbol, kind, reset value) of a value set by dragging, or None."""
        name, arg = what
        if name == "env_param":
            return (("env_attack", "env_time", 0), ("env_release", "env_time", 300),
                    ("env_sensitivity", "env_sens", 0))[arg]
        if name == "shape":
            s = self._stream()
            if self._has_ctrl("s%d_shape" % s):
                return "s%d_shape" % s, "mix_pct", 0
            return "shape", "shape_value", 0
        if name == "freeze":
            return "freeze_amount", "freeze_value", 0
        if name == "mix_level":
            return "s%d_level" % (arg + 1), "mix_level", LEVEL_DEFAULTS[arg]
        if name == "mix_pan":
            return "s%d_pan" % (arg + 1), "mix_pan", 0
        if name == "mix_filter":
            return "s%d_filter" % (arg + 1), "mix_pan", 0
        if name == "mix_fb":
            return "s%d_fb_send" % (arg + 1), "mix_pct", 100
        if name == "mix_shape":
            return "s%d_shape" % (arg + 1), "mix_pct", 0
        if name == "mix_drive":
            return "s%d_drive" % (arg + 1), "mix_pct", 0
        if name == "cell":
            return self._cell_sym(arg[0], self._stream(), arg[1]), "cell", 0
        if name == "lrate" and self._zval("lfo%d_sync" % (arg + 1), 0) >= 0.5:
            return "lfo%d_div" % (arg + 1), "note", 12
        if name == "lrate":
            return "lfo%d_rate" % (arg + 1), "rate", LFO_DEFAULT_HZ[arg]
        if name == "lsmooth":
            return "lfo%d_smooth" % (arg + 1), "smooth", 0
        if name == "lrate_mod":
            return "lfo%d_rate_mod" % (arg + 1), "depth", 0
        return None

    def _on_press(self, event):
        self.drag = None
        self._pending_drag = None
        self._last_drag_ts = 0.0
        self.freeze_slid = False
        now = time.monotonic()
        self.press = (self._hit(event), now)
        target = self._drag_target(self.press[0]) if self.press[0] else None
        if not target:
            return
        sym, kind, reset = target
        if kind == "freeze_value":
            self.drag = (sym, self._zval(sym, reset), event.x, kind)
            self.last_tap = (None, 0.0)
            return
        if self.last_tap[0] == sym and now - self.last_tap[1] < DOUBLE_TAP:
            self._zset(sym, reset)
            self._mix_mirror_face(sym, reset)
            self._last_param_ts = now
            self.press = None
            self.last_tap = (None, 0.0)
            self.refresh_gui(sample_telemetry=False)
            return
        self.last_tap = (sym, now)
        start = event.y if kind in ("cell", "rate", "env_time", "env_sens", "note", "mix_level") else event.x
        self.drag = (sym, self._zval(sym, reset), start, kind)

    def _apply_drag(self, x, y):
        if not self.drag:
            return
        sym, v0, start, kind = self.drag
        delta = start - y if kind in ("cell", "rate", "env_time", "env_sens", "note", "mix_level") else x - start  # up / right: more
        if kind in ("cell", "depth"):
            v = int(min(max(round(v0 + delta * CELL_PER_PX), -100), 100))
        elif kind == "note":
            v = min(max(round(v0 - delta / 12.0), 0), len(DIV_NAMES) - 1)
        elif kind == "smooth":
            v = min(max(round(v0 + delta * CELL_PER_PX), 0), 100)
        elif kind == "mix_level":
            v = float(min(max(round(v0 + delta * 0.4, 1), -60.0), 6.0))
        elif kind == "mix_pan":
            v = float(min(max(round(v0 + delta * 1.2), -100), 100))
        elif kind == "mix_pct":
            v = float(min(max(round(v0 + delta * CELL_PER_PX), 0), 100))
        elif kind == "env_time":
            lo, hi = (0, 1000) if sym == "env_attack" else (10, 5000)
            v = min(max(round((v0 + 10) * 2 ** (delta / 24.0) - 10), lo), hi)
        elif kind == "env_sens":
            v = min(max(round(v0 + delta / 3.0), -24), 24)
        elif kind == "shape_value":
            v = min(max(round(v0 + delta / 100.0, 2), 0), 1)
        elif kind == "freeze_value":
            if not self.freeze_slid and abs(delta) < 6:
                return
            self.freeze_slid = True
            v = float(min(max(round(v0 + delta * CELL_PER_PX), 0), 100))
        else:
            v = min(max(v0 * 2 ** (delta * RATE_OCT_PER_PX), LFO_MIN_HZ), LFO_MAX_HZ)
            v = round(v, 2 if v < 10 else 1)
        if self._zset(sym, v):
            self._mix_mirror_face(sym, v)
            if kind == "freeze_value":
                self._draw_top()
            elif kind == "shape_value" or (kind == "mix_pct" and self.view == 0):
                self._draw_bottom()
            elif kind in ("mix_level", "mix_pan", "mix_pct"):
                self._draw_mix()
            else:
                self._draw_mod()

    def _on_motion(self, event):
        if not self.drag:
            return
        now = time.monotonic()
        if (now - self._last_drag_ts) < DRAG_INTERVAL:
            self._pending_drag = (event.x, event.y)
            return
        self._last_drag_ts = now
        self._last_param_ts = now
        self._pending_drag = None
        self._apply_drag(event.x, event.y)

    def _on_release(self, event):
        if self._pending_drag is not None:
            px, py = self._pending_drag
            self._pending_drag = None
            if self.drag:
                self._apply_drag(px, py)
        if not self.press:
            self.drag = None
            return
        what, t0 = self.press
        self.press = None
        self.drag = None
        if self.freeze_slid:
            self.freeze_slid = False
            return
        if not what or what != self._hit(event):
            return
        self._last_param_ts = time.monotonic()
        name, i = what
        if name == "tab":
            if i + 1 == self._stream():
                on = bool(self._on_mask() & (1 << i))
                self._zset("s%d_on" % (i + 1), 0 if on else 1)
            else:
                self._zset("stream", i + 1)
                self._show_grain_page()
        elif name == "buf":
            self.view = 0
            self.drawn = None
        elif name == "mod":
            self.view = 0 if self.view == 1 else 1
            self.drawn = None
        elif name == "mix":
            self.view = 0 if self.view == 2 else 2
            self.drawn = None
        elif name == "mix_on":
            on = bool(self._on_mask() & (1 << i))
            self._zset("s%d_on" % (i + 1), 0 if on else 1)
        elif name == "lsync":
            sym = "lfo%d_sync" % (i + 1)
            self._zset(sym, 0 if self._zval(sym, 0) >= 0.5 else 1)
        elif name == "env_view":
            self.env_view = not self.env_view
        elif name == "lshape":
            self._zset("lfo%d_shape" % (i + 1), (self._lfo_shape(i) + 1) % len(LFO_SHAPES))
        elif name == "freeze":
            if time.monotonic() - t0 >= LONG_PRESS and self._zval("freeze_amount", 0) > 0:
                self._zset("freeze_amount", 0)
            else:
                self._zset("freeze", 0 if self._zval("freeze", 0) >= 0.5 else 1)
        elif name == "sync":
            self._zset("sync", 0 if self._zval("sync", 0) >= 0.5 else 1)
        elif name == "lon":
            sym = "lfo%d_mode" % (i + 1)
            self._zset(sym, 0 if self._zval(sym, 0) >= 0.5 else 1)
        elif name in ("buf-", "buf+"):
            b = self._buffer_s() + (1 if name == "buf+" else -1)
            self._zset("buffer", min(max(b, BUFFER_MIN), BUFFER_MAX))
        self.refresh_gui(sample_telemetry=False)

    def _on_unmap(self, event=None):
        self._pending_drag = None
        self.drag = None
        self.press = None
