#!/usr/bin/python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Zynthian widget for Eka Press (class and file name: zynthian_widget_eka_press).
import math
import time
import tkinter

from zyngui import zynthian_gui_config
from zyngui import zynthian_widget_base

MULTI_INSTANCE = True

REFRESH_SEC = 0.10
KNOB_ACTIVE_HOLD_SEC = 0.30
KNOB_MONITOR_SEC = 0.25
DRAG_THROTTLE_SEC = 0.04
LONG_PRESS_MS = 500
LONG_PRESS_SLOP = 16
TRACE_STEPS = 40
CURVE_STEPS = 32
FLOOR_DB = -60.0
CEIL_DB = 0.0
MAX_GR_DB = 24.0
SC_FREQ_MIN = 20.0
SC_FREQ_MAX = 20000.0
SC_LOG_MIN = math.log10(SC_FREQ_MIN)
SC_LOG_MAX = math.log10(SC_FREQ_MAX)
SC_DB_MIN = -24.0
SC_DB_MAX = 24.0
SC_CURVE_STEPS = 48

SC_FILTER_PRESETS = (
    ("full",  "FULL",   20.0,  20000.0, 0.0),
    ("kick",  "KICK",   30.0,  200.0,   0.0),
    ("nosub", "NO SUB", 120.0, 20000.0, 0.0),
)

PARAM_KEYS = (
    "threshold",
    "ratio",
    "makeup",
    "mix",
    "attack",
    "release",
    "knee",
    "mode",
    "sc_hpf",
    "sc_lpf",
    "sc_gain",
    "stereo_link",
    "auto_release",
    "sc_listen",
    "sc_source",
    "drive",
    "auto_makeup",
    "soft_clip",
    "output",
    "bypass",
)

COMPRESSOR_MODES = (
    ("CLEAN", "#4dabf7"),
    ("OPTO",  "#63e6be"),
    ("PUNCH", "#ff8787"),
    ("GLUE",  "#ffd43b"),
)

SWITCH_BUTTONS = (
    ("auto_release", "AUTO REL",  "#4dabf7"),
    ("auto_makeup",  "AUTO GAIN", "#63e6be"),
    ("sc_source",    "EXT SC",    "#ffd43b"),
    ("sc_listen",    "SC LSTN",   "#ffa94d"),
    ("soft_clip",    "SOFT CLIP", "#b197fc"),
)

PANEL_BG   = "#16191e"
BUTTON_BG  = "#1f242c"
LINE_DIM   = "#2f3640"
GRID_COL   = "#262c35"
LABEL_DIM  = "#8b949e"
LABEL_HI   = "#e6edf3"
IN_FILL    = "#36506c"
OUT_STROKE = "#63e6be"
GR_STROKE  = "#ff922b"
GR_FILL    = "#5c3314"
HOT_RED    = "#ff6b6b"
IN_BAR_COL = "#4dabf7"
SC_BADGE_C = "#ffa94d"

# Monochrome greyscale palette used when bypass is active
BYP_ACCENT   = "#888888"
BYP_STROKE   = "#6e6e6e"
BYP_IN_FILL  = "#2c2c2c"
BYP_GR_FILL  = "#343434"
BYP_TEXT     = "#909090"
BYP_TEXT_DIM = "#666666"
BYP_BTN_ON   = "#4e4e4e"
BYP_BTN_TEXT = "#d0d0d0"


def _limit(val, lo, hi):
    if val < lo:
        return lo
    if val > hi:
        return hi
    return val


def static_reduction_db(level_db, threshold_db, ratio, knee_db):
    r = _limit(ratio, 1.0, 20.0)
    inv_r = 0.0 if r >= 19.9 else 1.0 / r
    slope = 1.0 - inv_r
    if slope <= 1e-6:
        return 0.0
    excess = level_db - threshold_db
    w = _limit(knee_db, 0.0, 30.0)
    if w <= 0.05:
        return slope * excess if excess > 0.0 else 0.0
    half = 0.5 * w
    if excess <= -half:
        return 0.0
    if excess >= half:
        return slope * excess
    t = excess + half
    return slope * (t * t) / (2.0 * w)


def mode_knee_db(knee_db, mode_idx):
    if mode_idx == 1:
        return _limit(knee_db + 6.0, 0.0, 24.0)
    if mode_idx == 2:
        return knee_db * 0.65
    if mode_idx == 3:
        return _limit(knee_db + 3.0, 0.0, 21.0)
    return knee_db


def sc_filter_response_db(freq_hz, hpf_hz, lpf_hz, gain_db):
    f = max(1.0, float(freq_hz))
    db = float(gain_db)
    if hpf_hz > 20.5:
        r = hpf_hz / f
        r2 = r * r
        db -= 10.0 * math.log10(1.0 + r2 * r2)
    if lpf_hz < 19900.0:
        r = f / max(20.0, lpf_hz)
        r2 = r * r
        db -= 10.0 * math.log10(1.0 + r2 * r2)
    return db


def _fmt_hz(hz):
    if hz >= 1000.0:
        v = hz / 1000.0
        return f"{v:.0f}k" if v >= 10.0 else f"{v:.1f}k"
    return f"{hz:.0f}Hz"


class zynthian_widget_eka_press(zynthian_widget_base.zynthian_widget_base):
    def __init__(self, parent):
        super().__init__(parent)
        self._next_sample = 0.0
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None
        self.in_ring = [FLOOR_DB] * TRACE_STEPS
        self.out_ring = [FLOOR_DB] * TRACE_STEPS
        self.gr_ring = [0.0] * TRACE_STEPS
        self._ring_ver = 0
        self.hold_in = FLOOR_DB
        self.hold_out = FLOOR_DB
        self.hold_sc = FLOOR_DB
        self.hold_gr = 0.0
        self.hit_rects = {}
        self.active_drag = None
        self._drag_last_ts = 0.0
        self._drag_pending = None
        self.graph_box = (0.0, 0.0, 1.0, 1.0)
        self.sc_graph_box = (0.0, 0.0, 1.0, 1.0)
        self._view = "main"
        self._mode_pressed = False
        self._mode_press_ts = 0.0
        self._mode_long_fired = False
        self._mode_after_id = None

        # Retained canvas item handles and dirty-tracking caches
        self._layout_size = None
        self._geom = None
        self._trace_xs = ()
        self._items = {}
        self._main_static_ids = ()
        self._sc_static_ids = ()
        self._reset_caches()

        self.widget_canvas = tkinter.Canvas(
            self,
            highlightthickness=0,
            relief="flat",
            bg=zynthian_gui_config.color_bg,
        )
        self.widget_canvas.grid(row=0, column=0, sticky="news")
        self.widget_canvas.bind("<ButtonPress-1>", self._handle_press)
        self.widget_canvas.bind("<B1-Motion>", self._handle_motion)
        self.widget_canvas.bind("<ButtonRelease-1>", self._handle_release)
        self.widget_canvas.bind("<Destroy>", self._handle_destroy)

    def _reset_caches(self):
        self._render_key = None
        self._c_palette = None
        self._c_thresh_px = None
        self._c_curve = None
        self._c_op = None
        self._c_p1_mode = None
        self._c_p1_tr = None
        self._c_gr_txt = None
        self._c_sc_badge = None
        self._c_status = None
        self._c_sw = [None] * len(SWITCH_BUTTONS)
        self._c_mode_btn = None
        self._c_meters = [None, None, None]
        self._c_trace_audio_flat = None
        self._c_trace_gr_flat = None
        self._c_view = None
        self._c_sc_curve = None
        self._c_sc_hdr = None
        self._c_sc_meters = [None, None]
        self._c_sc_thresh = None
        self._c_sc_vals = None
        self._c_sc_btns = [None] * 6
        self._c_view_btn = None

    def _read_param_snapshot(self):
        proc = self.processor
        if proc is None:
            return None
        ctrls = getattr(proc, "controllers_dict", None)
        if not ctrls:
            return None
        return tuple(ctrls[sym].value if sym in ctrls else None for sym in PARAM_KEYS)

    def _is_visible(self):
        if not getattr(self, "shown", True):
            return False
        zc = getattr(self, "zyngui_control", None)
        if zc is not None and not getattr(zc, "shown", True):
            return False
        return True

    def update(self):
        if not self._is_visible():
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
        elif params_changed and self._layout_size is not None:
            # Fast incremental redraw without blocking on Jalv monitor IPC
            self.refresh_gui(sample_telemetry=False)

    def set_processor(self, processor):
        super().set_processor(processor)
        self._next_sample = 0.0
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None

    def on_size(self, event):
        if not super().on_size(event):
            return
        self.widget_canvas.grid(row=0, column=0, sticky="news")
        self._layout_size = None
        self.refresh_gui(sample_telemetry=False)

    def _param(self, sym, fallback=0.0):
        try:
            v = float(self.processor.controllers_dict[sym].value)
            return v if math.isfinite(v) else fallback
        except (AttributeError, KeyError, TypeError, ValueError):
            return fallback

    def _write_param(self, sym, val):
        try:
            ctrl = self.processor.controllers_dict.get(sym)
            if ctrl is not None:
                ctrl.set_value(val)
                return True
        except Exception:
            pass
        return False

    def _meter(self, sym, fallback=0.0):
        try:
            v = float((self.monitors or {}).get(sym, fallback))
            return v if math.isfinite(v) else fallback
        except (TypeError, ValueError):
            return fallback

    def _cancel_mode_timer(self):
        if self._mode_after_id is not None:
            try:
                self.after_cancel(self._mode_after_id)
            except Exception:
                pass
            self._mode_after_id = None

    def _cancel_interaction(self):
        self._cancel_mode_timer()
        self._mode_pressed = False
        self._mode_long_fired = False
        self.active_drag = None
        self._drag_pending = None

    def hide(self):
        self._cancel_interaction()
        super().hide()

    def _handle_destroy(self, _event=None):
        self._cancel_interaction()

    def _toggle_bypass(self):
        cur = 1 if self._param("bypass", 0.0) >= 0.5 else 0
        self._write_param("bypass", 0 if cur else 1)
        self.refresh_gui(sample_telemetry=False)

    def _on_mode_long_press(self):
        self._mode_after_id = None
        if not self._mode_pressed:
            return
        if not self._is_visible():
            self._cancel_interaction()
            return
        self._mode_long_fired = True
        self._toggle_bypass()

    def _set_view(self, view):
        if view not in ("main", "sc") or view == self._view:
            return
        self._cancel_interaction()
        self._view = view
        self.refresh_gui(sample_telemetry=False)

    def _apply_sc_filter(self, sym, freq_hz, gain_db):
        changed = False
        if abs(freq_hz - self._param(sym, 20.0 if sym == "sc_hpf" else 20000.0)) > 1e-3:
            self._write_param(sym, freq_hz)
            changed = True
        if abs(gain_db - self._param("sc_gain", 0.0)) > 1e-3:
            self._write_param("sc_gain", gain_db)
            changed = True
        if changed:
            self.refresh_gui(sample_telemetry=False)

    def _drag_sc_filter(self, px, py, force=False):
        fx0, fy0, fx1, fy1 = self.sc_graph_box
        nx = _limit((px - fx0) / max(1.0, fx1 - fx0), 0.0, 1.0)
        ny = _limit((py - fy0) / max(1.0, fy1 - fy0), 0.0, 1.0)
        freq = 10.0 ** (SC_LOG_MIN + nx * (SC_LOG_MAX - SC_LOG_MIN))
        if self.active_drag == "sc_hpf":
            lpf = self._param("sc_lpf", 20000.0)
            freq = round(_limit(freq, 20.0, min(500.0, lpf)), 1)
            sym = "sc_hpf"
        else:
            hpf = self._param("sc_hpf", 20.0)
            freq = round(_limit(freq, max(100.0, hpf), 20000.0), 1)
            sym = "sc_lpf"
        gain = round(_limit(SC_DB_MAX - ny * (SC_DB_MAX - SC_DB_MIN), -12.0, 24.0) * 2.0) * 0.5
        now = time.monotonic()
        if not force and (now - self._drag_last_ts) < DRAG_THROTTLE_SEC:
            self._drag_pending = (sym, freq, gain)
            return
        self._drag_last_ts = now
        self._drag_pending = None
        self._apply_sc_filter(sym, freq, gain)

    def _handle_press(self, event):
        px, py = event.x, event.y
        self.active_drag = None
        self._drag_pending = None
        self._cancel_mode_timer()
        self._mode_pressed = False
        self._mode_long_fired = False

        vbox = self.hit_rects.get("view_toggle")
        if vbox and vbox[0] <= px <= vbox[2] and vbox[1] <= py <= vbox[3]:
            self._set_view("sc" if self._view == "main" else "main")
            return

        if self._view == "sc":
            box = self.hit_rects.get("sc_btn_src")
            if box and box[0] <= px <= box[2] and box[1] <= py <= box[3]:
                cur = 1 if self._param("sc_source", 0.0) >= 0.5 else 0
                self._write_param("sc_source", 0 if cur else 1)
                self.refresh_gui(sample_telemetry=False)
                return

            box = self.hit_rects.get("sc_btn_lstn")
            if box and box[0] <= px <= box[2] and box[1] <= py <= box[3]:
                cur = 1 if self._param("sc_listen", 0.0) >= 0.5 else 0
                self._write_param("sc_listen", 0 if cur else 1)
                self.refresh_gui(sample_telemetry=False)
                return

            for slug, _lbl, p_hpf, p_lpf, p_gain in SC_FILTER_PRESETS:
                box = self.hit_rects.get(f"sc_btn_{slug}")
                if box and box[0] <= px <= box[2] and box[1] <= py <= box[3]:
                    self._write_param("sc_hpf", p_hpf)
                    self._write_param("sc_lpf", p_lpf)
                    self._write_param("sc_gain", p_gain)
                    self.refresh_gui(sample_telemetry=False)
                    return

            box = self.hit_rects.get("sc_btn_back")
            if box and box[0] <= px <= box[2] and box[1] <= py <= box[3]:
                self._set_view("main")
                return

            fx0, fy0, fx1, fy1 = self.sc_graph_box
            if fx0 <= px <= fx1 and fy0 <= py <= fy1:
                hpf = _limit(self._param("sc_hpf", 20.0), SC_FREQ_MIN, 500.0)
                lpf = _limit(self._param("sc_lpf", 20000.0), 100.0, SC_FREQ_MAX)
                span = max(1.0, fx1 - fx0)
                hx = fx0 + ((math.log10(hpf) - SC_LOG_MIN) / (SC_LOG_MAX - SC_LOG_MIN)) * span
                lx = fx0 + ((math.log10(lpf) - SC_LOG_MIN) / (SC_LOG_MAX - SC_LOG_MIN)) * span
                self.active_drag = "sc_hpf" if abs(px - hx) <= abs(px - lx) else "sc_lpf"
                self._drag_last_ts = 0.0
                self._drag_sc_filter(px, py, force=True)
            return

        box = self.hit_rects.get("mode_cycle")
        if box and box[0] <= px <= box[2] and box[1] <= py <= box[3]:
            self._mode_pressed = True
            self._mode_press_ts = time.monotonic()
            if hasattr(self, "after"):
                try:
                    self._mode_after_id = self.after(LONG_PRESS_MS, self._on_mode_long_press)
                except Exception:
                    self._mode_after_id = None
            return

        for sym, _, _ in SWITCH_BUTTONS:
            box = self.hit_rects.get(f"sw_{sym}")
            if box and box[0] <= px <= box[2] and box[1] <= py <= box[3]:
                cur = 1 if self._param(sym, 0.0) >= 0.5 else 0
                self._write_param(sym, 0 if cur else 1)
                self.refresh_gui(sample_telemetry=False)
                return

        gx0, gy0, gx1, gy1 = self.graph_box
        if gx0 <= px <= gx1 and gy0 <= py <= gy1:
            self.active_drag = "transfer"
            self._drag_last_ts = 0.0
            self._drag_transfer(px, py, force=True)

    def _handle_motion(self, event):
        if self._mode_pressed:
            box = self.hit_rects.get("mode_cycle")
            if not box or not (
                box[0] - LONG_PRESS_SLOP <= event.x <= box[2] + LONG_PRESS_SLOP
                and box[1] - LONG_PRESS_SLOP <= event.y <= box[3] + LONG_PRESS_SLOP
            ):
                self._cancel_mode_timer()
                self._mode_pressed = False
            return
        if self.active_drag == "transfer":
            self._drag_transfer(event.x, event.y, force=False)
        elif self.active_drag in ("sc_hpf", "sc_lpf"):
            self._drag_sc_filter(event.x, event.y, force=False)

    def _handle_release(self, _event):
        if not self._is_visible():
            self._cancel_interaction()
            return
        if self.active_drag == "transfer" and self._drag_pending is not None:
            thresh, ratio = self._drag_pending
            self._drag_pending = None
            self._apply_transfer(thresh, ratio)
        elif self.active_drag in ("sc_hpf", "sc_lpf") and self._drag_pending is not None:
            sym, freq, gain = self._drag_pending
            self._drag_pending = None
            self._apply_sc_filter(sym, freq, gain)
        self.active_drag = None
        if self._mode_pressed:
            self._cancel_mode_timer()
            self._mode_pressed = False
            if not self._mode_long_fired:
                if (time.monotonic() - self._mode_press_ts) >= (LONG_PRESS_MS / 1000.0):
                    self._toggle_bypass()
                else:
                    cur_mode = int(_limit(round(self._param("mode", 0.0)), 0, len(COMPRESSOR_MODES) - 1))
                    self._write_param("mode", (cur_mode + 1) % len(COMPRESSOR_MODES))
                    self.refresh_gui(sample_telemetry=False)
            self._mode_long_fired = False

    def _apply_transfer(self, thresh, ratio):
        changed = False
        if abs(thresh - self._param("threshold", -18.0)) > 1e-4:
            self._write_param("threshold", thresh)
            changed = True
        if abs(ratio - self._param("ratio", 4.0)) > 1e-4:
            self._write_param("ratio", ratio)
            changed = True
        if changed:
            self.refresh_gui(sample_telemetry=False)

    def _drag_transfer(self, px, py, force=False):
        gx0, gy0, gx1, gy1 = self.graph_box
        nx = _limit((px - gx0) / max(1.0, gx1 - gx0), 0.0, 1.0)
        ny = _limit((py - gy0) / max(1.0, gy1 - gy0), 0.0, 1.0)
        thresh = round(FLOOR_DB + nx * (CEIL_DB - FLOOR_DB), 1)
        ratio = round(_limit(20.0 ** ny, 1.0, 20.0), 2)
        now = time.monotonic()
        if not force and (now - self._drag_last_ts) < DRAG_THROTTLE_SEC:
            self._drag_pending = (thresh, ratio)
            return
        self._drag_last_ts = now
        self._drag_pending = None
        self._apply_transfer(thresh, ratio)

    def _build_layout(self, w, h):
        cv = self.widget_canvas
        cv.delete("all")
        self._items = {}
        self.hit_rects = {}
        self._reset_caches()

        margin = 8
        bot_pad = 4
        footer_h = max(28, int(h * 0.10))
        strip_h = 20
        top_y = margin
        body_h = max(110, h - footer_h - strip_h - margin * 2 - bot_pad - 4)
        bot_y = top_y + body_h

        curve_w = int((w - margin * 4) * 0.36)
        meter_w = max(84, int((w - margin * 4) * 0.19))
        trace_w = max(100, w - margin * 4 - curve_w - meter_w)

        gx0 = margin
        gx1 = gx0 + curve_w
        tx0 = gx1 + margin
        tx1 = tx0 + trace_w
        mx0 = tx1 + margin
        mx1 = w - margin
        self.graph_box = (gx0, top_y, gx1, bot_y)

        mp = 6
        bar_y0 = top_y + 18
        bar_h = body_h - 24
        bar_y1 = bar_y0 + bar_h
        col_w = (meter_w - mp * 4) / 3.0
        meter_cols = []
        for col_idx in range(3):
            bx0 = mx0 + mp + col_idx * (col_w + mp)
            bx1 = bx0 + col_w
            meter_cols.append((int(round(bx0)), int(round(bx1))))

        self._geom = {
            "w": w, "h": h,
            "top_y": top_y, "bot_y": bot_y, "body_h": body_h,
            "gx0": gx0, "gx1": gx1, "curve_w": curve_w,
            "tx0": tx0, "tx1": tx1, "trace_w": trace_w,
            "mx0": mx0, "mx1": mx1, "meter_w": meter_w,
            "bar_y0": bar_y0, "bar_y1": bar_y1, "bar_h": bar_h,
            "meter_cols": meter_cols,
        }

        step_x = trace_w / max(1, TRACE_STEPS - 1)
        self._trace_xs = tuple(int(round(tx0 + i * step_x)) for i in range(TRACE_STEPS))

        font_sm = ("DejaVu Sans", max(8, int(h * 0.028)))
        font_md = ("DejaVu Sans", max(9, int(h * 0.032)), "bold")
        font_gr = ("DejaVu Sans", max(11, int(h * 0.044)), "bold")

        items = self._items

        self._main_static_ids = ()
        self._sc_static_ids = ()
        main_static = []
        sc_static = []
        m_st = "normal" if self._view == "main" else "hidden"
        s_st = "normal" if self._view == "sc" else "hidden"

        # Panel 1: Transfer Curve (static chrome + dynamic items)
        main_static.append(cv.create_rectangle(gx0, top_y, gx1, bot_y, fill=PANEL_BG, outline=LINE_DIM, width=1, state=m_st))
        for tick in (-48, -36, -24, -12):
            f = (tick - FLOOR_DB) / (CEIL_DB - FLOOR_DB)
            vx = int(round(gx0 + f * curve_w))
            hy = int(round(bot_y - f * body_h))
            main_static.append(cv.create_line(vx, top_y, vx, bot_y, fill=GRID_COL, state=m_st))
            main_static.append(cv.create_line(gx0, hy, gx1, hy, fill=GRID_COL, state=m_st))
        main_static.append(cv.create_line(gx0, bot_y, gx1, top_y, fill="#39414d", dash=(3, 3), state=m_st))

        items["p1_thresh"] = cv.create_line(gx0, top_y, gx0, bot_y, fill=COMPRESSOR_MODES[0][1], dash=(2, 3), state=m_st)
        items["p1_curve"] = cv.create_line(gx0, bot_y, gx1, top_y, fill=COMPRESSOR_MODES[0][1], width=2, state=m_st)
        items["p1_drop"] = cv.create_line(gx0, bot_y, gx0, bot_y, fill=GR_STROKE, width=2, state="hidden")
        items["p1_dot"] = cv.create_oval(
            gx0 - 4, bot_y - 4, gx0 + 4, bot_y + 4,
            fill=LABEL_HI, outline=COMPRESSOR_MODES[0][1], width=2, state=m_st,
        )
        items["p1_mode_txt"] = cv.create_text(
            gx0 + 6, top_y + 5, anchor="nw", text="", fill=COMPRESSOR_MODES[0][1], font=font_md, state=m_st,
        )
        items["p1_tr_txt"] = cv.create_text(
            gx1 - 6, top_y + 6, anchor="ne", text="", fill=LABEL_HI, font=font_sm, state=m_st,
        )

        # Panel 2: Scrolling Timeline
        main_static.append(cv.create_rectangle(tx0, top_y, tx1, bot_y, fill=PANEL_BG, outline=LINE_DIM, width=1, state=m_st))
        for tick in (-48, -36, -24, -12):
            gy = int(round(bot_y - ((tick - FLOOR_DB) / (CEIL_DB - FLOOR_DB)) * body_h))
            main_static.append(cv.create_line(tx0, gy, tx1, gy, fill=GRID_COL, state=m_st))
        items["p2_thresh"] = cv.create_line(tx0, bot_y, tx1, bot_y, fill=COMPRESSOR_MODES[0][1], dash=(2, 4), state=m_st)

        items["p2_in_poly"] = cv.create_polygon(
            tx0, bot_y, tx1, bot_y, tx1, bot_y, fill=IN_FILL, outline="", state="hidden",
        )
        items["p2_out_line"] = cv.create_line(tx0, bot_y, tx1, bot_y, fill=OUT_STROKE, width=1.5, state=m_st)
        items["p2_gr_poly"] = cv.create_polygon(
            tx0, top_y, tx1, top_y, tx1, top_y, fill=GR_FILL, outline="", state="hidden",
        )
        items["p2_gr_line"] = cv.create_line(tx0, top_y, tx1, top_y, fill=GR_STROKE, width=2, state=m_st)
        items["p2_gr_txt"] = cv.create_text(
            tx1 - 8, top_y + 6, anchor="ne", text="GR 0.0 dB", fill=LABEL_DIM, font=font_gr, state=m_st,
        )
        items["p2_sc_txt"] = cv.create_text(
            tx0 + 8, top_y + 6, anchor="nw", text="SC LISTEN",
            fill=SC_BADGE_C, font=font_md, state="hidden",
        )

        # Panel 3: Vertical Peak Meters
        main_static.append(cv.create_rectangle(mx0, top_y, mx1, bot_y, fill=PANEL_BG, outline=LINE_DIM, width=1, state=m_st))
        titles = ("IN", "GR", "OUT")
        m_titles = []
        m_bars = []
        m_peaks = []
        for idx, title in enumerate(titles):
            bx0, bx1 = meter_cols[idx]
            m_titles.append(cv.create_text(
                (bx0 + bx1) * 0.5, top_y + 9, text=title,
                fill=GR_STROKE if idx == 1 else LABEL_DIM, font=font_sm, state=m_st,
            ))
            main_static.append(cv.create_rectangle(bx0, bar_y0, bx1, bar_y1, fill="#0e1116", outline="", state=m_st))
            init_y = bar_y0 if idx == 1 else bar_y1
            m_bars.append(cv.create_rectangle(
                bx0 + 1, init_y, bx1 - 1, init_y,
                fill=GR_STROKE if idx == 1 else (IN_BAR_COL if idx == 0 else OUT_STROKE),
                outline="", state="hidden",
            ))
            m_peaks.append(cv.create_line(bx0, init_y, bx1, init_y, fill=LABEL_HI, width=2, state=m_st))
        items["m_titles"] = m_titles
        items["m_bars"] = m_bars
        items["m_peaks"] = m_peaks

        # Sidechain Tab: Pre-Filter EQ Graph (left) + SC/Thresh/GR Detector (right)
        sc_w = int((w - margin * 3) * 0.68)
        fx0 = margin
        fx1 = fx0 + sc_w
        dx0 = fx1 + margin
        dx1 = w - margin
        self.sc_graph_box = (fx0, top_y, fx1, bot_y)
        sc_det_w = max(84, dx1 - dx0)
        sc_bar_y0 = top_y + 20
        sc_bar_y1 = bot_y - 20
        sc_bar_h = max(40, sc_bar_y1 - sc_bar_y0)
        sc_col_w = (sc_det_w - mp * 3) / 2.0
        sc_cols = (
            (int(round(dx0 + mp)), int(round(dx0 + mp + sc_col_w))),
            (int(round(dx0 + mp * 2 + sc_col_w)), int(round(dx0 + mp * 2 + sc_col_w * 2))),
        )
        self._geom.update({
            "fx0": fx0, "fx1": fx1, "sc_w": sc_w,
            "dx0": dx0, "dx1": dx1,
            "sc_bar_y0": sc_bar_y0, "sc_bar_y1": sc_bar_y1, "sc_bar_h": sc_bar_h,
            "sc_cols": sc_cols,
        })

        sc_static.append(cv.create_rectangle(fx0, top_y, fx1, bot_y, fill=PANEL_BG, outline=LINE_DIM, width=1, state=s_st))
        for f_tick, f_lbl in ((50, "50"), (100, "100"), (250, "250"), (500, "500"),
                              (1000, "1k"), (2000, "2k"), (5000, "5k"), (10000, "10k")):
            frac = (math.log10(f_tick) - SC_LOG_MIN) / (SC_LOG_MAX - SC_LOG_MIN)
            vx = int(round(fx0 + frac * sc_w))
            sc_static.append(cv.create_line(vx, top_y, vx, bot_y, fill=GRID_COL, state=s_st))
            sc_static.append(cv.create_text(vx, bot_y - 7, text=f_lbl, fill=LABEL_DIM, font=font_sm, state=s_st))
        for db_tick in (12, 0, -12):
            frac = (SC_DB_MAX - db_tick) / (SC_DB_MAX - SC_DB_MIN)
            hy = int(round(top_y + frac * body_h))
            sc_static.append(cv.create_line(
                fx0, hy, fx1, hy,
                fill="#39414d" if db_tick == 0 else GRID_COL,
                dash=(3, 3) if db_tick == 0 else (),
                state=s_st,
            ))

        items["sc_fill"] = cv.create_polygon(fx0, bot_y, fx1, bot_y, fx1, bot_y, fill=IN_FILL, outline="", state=s_st)
        items["sc_curve"] = cv.create_line(fx0, top_y, fx1, top_y, fill="#ffd43b", width=2, state=s_st)
        items["sc_hpf_line"] = cv.create_line(fx0, top_y, fx0, bot_y, fill=IN_BAR_COL, dash=(2, 3), state=s_st)
        items["sc_lpf_line"] = cv.create_line(fx1, top_y, fx1, bot_y, fill=OUT_STROKE, dash=(2, 3), state=s_st)
        items["sc_hpf_dot"] = cv.create_oval(fx0 - 5, top_y - 5, fx0 + 5, top_y + 5, fill=LABEL_HI, outline=IN_BAR_COL, width=2, state=s_st)
        items["sc_lpf_dot"] = cv.create_oval(fx1 - 5, top_y - 5, fx1 + 5, top_y + 5, fill=LABEL_HI, outline=OUT_STROKE, width=2, state=s_st)
        items["sc_hdr_l"] = cv.create_text(fx0 + 6, top_y + 5, anchor="nw", text="SC FILTER", fill="#ffd43b", font=font_md, state=s_st)
        items["sc_hdr_r"] = cv.create_text(fx1 - 6, top_y + 6, anchor="ne", text="", fill=LABEL_HI, font=font_sm, state=s_st)

        sc_static.append(cv.create_rectangle(dx0, top_y, dx1, bot_y, fill=PANEL_BG, outline=LINE_DIM, width=1, state=s_st))
        sc_m_titles = []
        sc_m_bars = []
        sc_m_peaks = []
        sc_val_txts = []
        for idx, title in enumerate(("SC", "GR")):
            bx0, bx1 = sc_cols[idx]
            cx = (bx0 + bx1) * 0.5
            sc_m_titles.append(cv.create_text(
                cx, top_y + 10, text=title,
                fill=SC_BADGE_C if idx == 0 else GR_STROKE, font=font_sm, state=s_st,
            ))
            sc_static.append(cv.create_rectangle(bx0, sc_bar_y0, bx1, sc_bar_y1, fill="#0e1116", outline="", state=s_st))
            init_y = sc_bar_y0 if idx == 1 else sc_bar_y1
            sc_m_bars.append(cv.create_rectangle(
                bx0 + 1, init_y, bx1 - 1, init_y,
                fill=SC_BADGE_C if idx == 0 else GR_STROKE, outline="", state="hidden",
            ))
            sc_m_peaks.append(cv.create_line(bx0, init_y, bx1, init_y, fill=LABEL_HI, width=2, state=s_st))
            sc_val_txts.append(cv.create_text(cx, bot_y - 10, text="", fill=LABEL_DIM, font=font_sm, state=s_st))
        items["sc_m_titles"] = sc_m_titles
        items["sc_m_bars"] = sc_m_bars
        items["sc_m_peaks"] = sc_m_peaks
        items["sc_val_txts"] = sc_val_txts
        items["sc_thresh_ln"] = cv.create_line(
            sc_cols[0][0] - 2, sc_bar_y1, sc_cols[0][1] + 2, sc_bar_y1,
            fill=COMPRESSOR_MODES[0][1], width=2, dash=(3, 2), state=s_st,
        )

        # Compact status readout line + view tab button (SC / MAIN)
        sy = bot_y + margin
        tab_w = max(58, int(w * 0.10))
        tab_x1 = w - margin
        tab_x0 = tab_x1 - tab_w
        items["status_txt"] = cv.create_text(
            (margin + tab_x0) * 0.5, sy + strip_h * 0.5, text="", fill=LABEL_DIM, font=font_sm,
        )
        items["view_rect"] = cv.create_rectangle(
            tab_x0, sy - 1, tab_x1, sy + strip_h + 1, fill=BUTTON_BG, outline=LINE_DIM, width=1,
        )
        items["view_txt"] = cv.create_text(
            (tab_x0 + tab_x1) * 0.5, sy + strip_h * 0.5, text="SC ▸", fill=LABEL_HI, font=font_sm,
        )
        self.hit_rects["view_toggle"] = (tab_x0, sy - 1, tab_x1, sy + strip_h + 1)

        # Footer: single row of toggle buttons + mode/bypass button (MAIN tab)
        fy0 = sy + strip_h + 4
        fy1 = h - bot_pad
        gap = 5
        n_btns = len(SWITCH_BUTTONS) + 1
        bw = (w - margin * 2 - gap * (n_btns - 1)) / float(n_btns)

        sw_rects = []
        sw_txts = []
        for i, (sym, lbl, _col) in enumerate(SWITCH_BUTTONS):
            x0 = margin + i * (bw + gap)
            x1 = x0 + bw
            sw_rects.append(cv.create_rectangle(x0, fy0, x1, fy1, fill=BUTTON_BG, outline=LINE_DIM, width=1, state=m_st))
            sw_txts.append(cv.create_text((x0 + x1) * 0.5, (fy0 + fy1) * 0.5, text=lbl, fill=LABEL_DIM, font=font_sm, state=m_st))
            self.hit_rects[f"sw_{sym}"] = (x0, fy0, x1, fy1)
        items["sw_rects"] = sw_rects
        items["sw_txts"] = sw_txts

        mx_b0 = margin + len(SWITCH_BUTTONS) * (bw + gap)
        mx_b1 = mx_b0 + bw
        items["mode_rect"] = cv.create_rectangle(
            mx_b0, fy0, mx_b1, fy1, fill=COMPRESSOR_MODES[0][1], outline=COMPRESSOR_MODES[0][1], width=2, state=m_st,
        )
        items["mode_txt"] = cv.create_text(
            (mx_b0 + mx_b1) * 0.5, (fy0 + fy1) * 0.5, text=COMPRESSOR_MODES[0][0], fill="#0b0d10", font=font_md, state=m_st,
        )
        self.hit_rects["mode_cycle"] = (mx_b0, fy0, mx_b1, fy1)

        # Footer (SC tab): INT/EXT, SC LSTN, FULL, KICK, NO SUB, MAIN
        sc_btn_specs = (
            ("sc_btn_src",   "INT SC"),
            ("sc_btn_lstn",  "SC LSTN"),
            ("sc_btn_full",  "FULL"),
            ("sc_btn_kick",  "KICK"),
            ("sc_btn_nosub", "NO SUB"),
            ("sc_btn_back",  "◂ MAIN"),
        )
        sc_bw = (w - margin * 2 - gap * (len(sc_btn_specs) - 1)) / float(len(sc_btn_specs))
        sc_btn_rects = []
        sc_btn_txts = []
        for i, (key, lbl) in enumerate(sc_btn_specs):
            x0 = margin + i * (sc_bw + gap)
            x1 = x0 + sc_bw
            sc_btn_rects.append(cv.create_rectangle(x0, fy0, x1, fy1, fill=BUTTON_BG, outline=LINE_DIM, width=1, state=s_st))
            sc_btn_txts.append(cv.create_text((x0 + x1) * 0.5, (fy0 + fy1) * 0.5, text=lbl, fill=LABEL_DIM, font=font_sm, state=s_st))
            self.hit_rects[key] = (x0, fy0, x1, fy1)
        items["sc_btn_rects"] = sc_btn_rects
        items["sc_btn_txts"] = sc_btn_txts

        self._main_static_ids = tuple(main_static)
        self._sc_static_ids = tuple(sc_static)
        self._c_view = self._view
        self._layout_size = (w, h)

    def _apply_view_visibility(self):
        cv = self.widget_canvas
        items = self._items
        is_main = (self._view == "main")
        m_st = "normal" if is_main else "hidden"
        s_st = "hidden" if is_main else "normal"

        for iid in self._main_static_ids:
            cv.itemconfigure(iid, state=m_st)
        for iid in self._sc_static_ids:
            cv.itemconfigure(iid, state=s_st)

        main_always = (
            "p1_thresh", "p1_curve", "p1_dot", "p1_mode_txt", "p1_tr_txt",
            "p2_thresh", "p2_out_line", "p2_gr_line", "p2_gr_txt",
            "mode_rect", "mode_txt",
        )
        for k in main_always:
            cv.itemconfigure(items[k], state=m_st)
        for k in ("m_titles", "m_peaks", "sw_rects", "sw_txts"):
            for iid in items[k]:
                cv.itemconfigure(iid, state=m_st)
        if not is_main:
            for k in ("p1_drop", "p2_in_poly", "p2_gr_poly", "p2_sc_txt"):
                cv.itemconfigure(items[k], state="hidden")
            for iid in items["m_bars"]:
                cv.itemconfigure(iid, state="hidden")

        sc_always = (
            "sc_fill", "sc_curve", "sc_hpf_line", "sc_lpf_line",
            "sc_hpf_dot", "sc_lpf_dot", "sc_hdr_l", "sc_hdr_r", "sc_thresh_ln",
        )
        for k in sc_always:
            cv.itemconfigure(items[k], state=s_st)
        for k in ("sc_m_titles", "sc_m_peaks", "sc_val_txts", "sc_btn_rects", "sc_btn_txts"):
            for iid in items[k]:
                cv.itemconfigure(iid, state=s_st)
        if is_main:
            for iid in items["sc_m_bars"]:
                cv.itemconfigure(iid, state="hidden")
            self._c_op = None
            self._c_sc_badge = None
            self._c_trace_audio_flat = None
            self._c_trace_gr_flat = None
            self._c_meters = [None, None, None]
        else:
            self._c_sc_curve = None
            self._c_sc_hdr = None
            self._c_sc_meters = [None, None]
            self._c_sc_thresh = None
            self._c_sc_vals = None
            self._c_sc_btns = [None] * 6
        self._c_status = None
        self._c_view = self._view

    def refresh_gui(self, sample_telemetry=True):
        if self.processor is None:
            return
        cv = self.widget_canvas
        w = max(320, self.width or cv.winfo_width() or 600)
        h = max(200, self.height or cv.winfo_height() or 360)

        if self._layout_size != (w, h):
            self._build_layout(w, h)

        g = self._geom
        items = self._items

        thresh = self._param("threshold", -18.0)
        ratio = self._param("ratio", 4.0)
        mix = self._param("mix", 100.0)
        atk = self._param("attack", 10.0)
        rel = self._param("release", 150.0)
        knee = self._param("knee", 6.0)
        mode_idx = int(_limit(round(self._param("mode", 0.0)), 0, len(COMPRESSOR_MODES) - 1))
        hpf = self._param("sc_hpf", 20.0)
        lpf = self._param("sc_lpf", 20000.0)
        sc_gain = self._param("sc_gain", 0.0)
        link = self._param("stereo_link", 100.0)
        drive = self._param("drive", 0.0)
        auto_rel = self._param("auto_release", 0.0) >= 0.5
        auto_mk = self._param("auto_makeup", 0.0) >= 0.5
        sc_ext = self._param("sc_source", 0.0) >= 0.5
        sc_lstn = self._param("sc_listen", 0.0) >= 0.5
        sclip = self._param("soft_clip", 1.0) >= 0.5
        bypassed = self._param("bypass", 0.0) >= 0.5

        in_db = _limit(self._meter("in_peak", FLOOR_DB), FLOOR_DB, 6.0)
        out_db = _limit(self._meter("out_peak", FLOOR_DB), FLOOR_DB, 6.0)
        sc_db = _limit(self._meter("sc_peak", FLOOR_DB), FLOOR_DB, 6.0)
        gr_db = 0.0 if bypassed else _limit(self._meter("gr_db", 0.0), 0.0, 36.0)

        now = time.monotonic()
        advance_trace = sample_telemetry and now >= self._next_sample
        # Native/MIDI bypass may arrive on a sample tick too: clear GR immediately.
        if bypassed:
            self.hold_gr = 0.0
            if any(v > 0.0 for v in self.gr_ring):
                self.gr_ring = [0.0] * TRACE_STEPS
                self._c_trace_gr_flat = None
                self._ring_ver += 1
        if advance_trace:
            self._next_sample = now + REFRESH_SEC
            ring_changed = (
                any(v != in_db for v in self.in_ring)
                or any(v != out_db for v in self.out_ring)
                or any(v != gr_db for v in self.gr_ring)
            )
            self.in_ring.pop(0)
            self.in_ring.append(in_db)
            self.out_ring.pop(0)
            self.out_ring.append(out_db)
            self.gr_ring.pop(0)
            self.gr_ring.append(gr_db)
            if ring_changed:
                self._ring_ver += 1

            self.hold_in = max(in_db, self.hold_in - 1.2)
            self.hold_out = max(out_db, self.hold_out - 1.2)
            self.hold_sc = max(sc_db, self.hold_sc - 1.2)
            self.hold_gr = 0.0 if bypassed else max(gr_db, self.hold_gr - 0.8)
        else:
            if not bypassed:
                if in_db > self.hold_in:
                    self.hold_in = in_db
                if out_db > self.hold_out:
                    self.hold_out = out_db
                if sc_db > self.hold_sc:
                    self.hold_sc = sc_db
                if gr_db > self.hold_gr:
                    self.hold_gr = gr_db

        render_key = (self._view, w, h, thresh, ratio, mix, atk, rel, knee, mode_idx,
                      hpf, lpf, sc_gain, link, drive,
                      auto_rel, auto_mk, sc_ext, sc_lstn, sclip, bypassed,
                      round(in_db, 1), round(out_db, 1), round(sc_db, 1), round(gr_db, 1),
                      round(self.hold_in, 1), round(self.hold_out, 1),
                      round(self.hold_sc, 1), round(self.hold_gr, 1),
                      self._ring_ver)
        if render_key == self._render_key:
            return

        if self._view != self._c_view:
            self._apply_view_visibility()

        mode_label, raw_accent = COMPRESSOR_MODES[mode_idx]
        accent = BYP_ACCENT if bypassed else raw_accent
        in_fill_c = BYP_IN_FILL if bypassed else IN_FILL
        out_stroke_c = BYP_STROKE if bypassed else OUT_STROKE
        gr_fill_c = BYP_GR_FILL if bypassed else GR_FILL
        gr_stroke_c = BYP_STROKE if bypassed else GR_STROKE
        hot_c = BYP_TEXT if bypassed else HOT_RED
        hi_text_c = BYP_TEXT if bypassed else LABEL_HI
        dim_text_c = BYP_TEXT_DIM if bypassed else LABEL_DIM
        in_bar_c = BYP_STROKE if bypassed else IN_BAR_COL
        sc_badge_c = BYP_STROKE if bypassed else SC_BADGE_C
        sc_curve_c = BYP_ACCENT if bypassed else "#ffd43b"
        eff_k = mode_knee_db(knee, mode_idx)

        top_y = g["top_y"]
        bot_y = g["bot_y"]
        body_h = g["body_h"]
        gx0 = g["gx0"]
        curve_w = g["curve_w"]
        tx0 = g["tx0"]
        tx1 = g["tx1"]
        db_span = CEIL_DB - FLOOR_DB
        inv_db_span = 1.0 / db_span

        # 1. Palette updates (only when mode accent or bypass changes)
        pal_key = (mode_idx, bypassed)
        if pal_key != self._c_palette:
            self._c_palette = pal_key
            cv.itemconfigure(items["p1_thresh"], fill=accent)
            cv.itemconfigure(items["p1_curve"], fill=accent)
            cv.itemconfigure(items["p1_drop"], fill=gr_stroke_c)
            cv.itemconfigure(items["p1_dot"], fill=hi_text_c, outline=accent)
            cv.itemconfigure(items["p2_thresh"], fill=accent)
            cv.itemconfigure(items["p2_in_poly"], fill=in_fill_c)
            cv.itemconfigure(items["p2_out_line"], fill=out_stroke_c)
            cv.itemconfigure(items["p2_gr_poly"], fill=gr_fill_c)
            cv.itemconfigure(items["p2_gr_line"], fill=gr_stroke_c)
            cv.itemconfigure(items["m_titles"][0], fill=dim_text_c)
            cv.itemconfigure(items["m_titles"][1], fill=gr_stroke_c)
            cv.itemconfigure(items["m_titles"][2], fill=dim_text_c)
            for idx in range(3):
                cv.itemconfigure(items["m_peaks"][idx], fill=hi_text_c)
            cv.itemconfigure(items["status_txt"], fill=dim_text_c)
            # Sidechain tab palette (kept greyscale in bypass even when hidden)
            cv.itemconfigure(items["sc_fill"], fill=in_fill_c)
            cv.itemconfigure(items["sc_curve"], fill=sc_curve_c)
            cv.itemconfigure(items["sc_hpf_line"], fill=in_bar_c)
            cv.itemconfigure(items["sc_lpf_line"], fill=out_stroke_c)
            cv.itemconfigure(items["sc_hpf_dot"], fill=hi_text_c, outline=in_bar_c)
            cv.itemconfigure(items["sc_lpf_dot"], fill=hi_text_c, outline=out_stroke_c)
            cv.itemconfigure(items["sc_hdr_l"], fill=sc_curve_c)
            cv.itemconfigure(items["sc_hdr_r"], fill=hi_text_c)
            cv.itemconfigure(items["sc_m_titles"][0], fill=sc_badge_c)
            cv.itemconfigure(items["sc_m_titles"][1], fill=gr_stroke_c)
            cv.itemconfigure(items["sc_m_bars"][0], fill=sc_badge_c)
            cv.itemconfigure(items["sc_m_bars"][1], fill=gr_stroke_c)
            cv.itemconfigure(items["sc_m_peaks"][0], fill=hi_text_c)
            cv.itemconfigure(items["sc_m_peaks"][1], fill=hi_text_c)
            cv.itemconfigure(items["sc_val_txts"][0], fill=dim_text_c)
            cv.itemconfigure(items["sc_val_txts"][1], fill=dim_text_c)
            cv.itemconfigure(items["sc_thresh_ln"], fill=accent)

        # View tab toggle button (always visible)
        view_btn_key = (self._view, sc_ext, bypassed)
        if view_btn_key != self._c_view_btn:
            self._c_view_btn = view_btn_key
            if self._view == "sc":
                v_txt = "◂ MAIN"
                v_fill = BYP_BTN_ON if bypassed else accent
                v_out = BYP_ACCENT if bypassed else accent
                v_fg = BYP_BTN_TEXT if bypassed else "#0b0d10"
            else:
                v_txt = "SC ▸"
                v_fill = BUTTON_BG
                v_out = BYP_STROKE if bypassed else (sc_curve_c if sc_ext else LINE_DIM)
                v_fg = BYP_TEXT if bypassed else (sc_curve_c if sc_ext else LABEL_HI)
            cv.itemconfigure(items["view_rect"], fill=v_fill, outline=v_out)
            cv.itemconfigure(items["view_txt"], text=v_txt, fill=v_fg)

        if self._view == "sc":
            self._refresh_sc_view(
                g, items, thresh, hpf, lpf, sc_gain, link,
                sc_ext, sc_lstn, bypassed, sc_db, gr_db,
                sc_curve_c, sc_badge_c, gr_stroke_c, hot_c, hi_text_c, dim_text_c,
                accent, inv_db_span,
            )
            self._render_key = render_key
            return

        # 2. Threshold lines (Panel 1 vertical + Panel 2 horizontal)
        tf = _limit((thresh - FLOOR_DB) * inv_db_span, 0.0, 1.0)
        tx_px = int(round(gx0 + tf * curve_w))
        ty_px = int(round(bot_y - tf * body_h))
        thresh_key = (tx_px, ty_px)
        if thresh_key != self._c_thresh_px:
            self._c_thresh_px = thresh_key
            cv.coords(items["p1_thresh"], tx_px, top_y, tx_px, bot_y)
            cv.coords(items["p2_thresh"], tx0, ty_px, tx1, ty_px)

        # 3. Transfer Curve (only when threshold/ratio/eff_knee actually changed)
        curve_key = (round(thresh, 2), round(ratio, 3), round(eff_k, 2))
        if curve_key != self._c_curve:
            self._c_curve = curve_key
            pts = []
            inv_n = 1.0 / CURVE_STEPS
            for i in range(CURVE_STEPS + 1):
                frac = i * inv_n
                lv = FLOOR_DB + db_span * frac
                y_db = _limit(lv - static_reduction_db(lv, thresh, ratio, eff_k), FLOOR_DB, CEIL_DB)
                pts.append(int(round(gx0 + frac * curve_w)))
                pts.append(int(round(bot_y - ((y_db - FLOOR_DB) * inv_db_span) * body_h)))
            cv.coords(items["p1_curve"], *pts)

        # 4. Panel 1 Operating Point & GR drop line
        sc_cl = _limit(sc_db, FLOOR_DB, CEIL_DB)
        op_y_db = _limit(sc_cl - gr_db, FLOOR_DB, CEIL_DB)
        dx_pt = int(round(gx0 + ((sc_cl - FLOOR_DB) * inv_db_span) * curve_w))
        dy_pt = int(round(bot_y - ((op_y_db - FLOOR_DB) * inv_db_span) * body_h))
        dy_raw = int(round(bot_y - ((sc_cl - FLOOR_DB) * inv_db_span) * body_h))
        drop_vis = gr_db > 0.2
        op_key = (dx_pt, dy_pt, dy_raw, drop_vis)
        if op_key != self._c_op:
            prev_drop_vis = self._c_op[3] if self._c_op is not None else None
            self._c_op = op_key
            if drop_vis:
                cv.coords(items["p1_drop"], dx_pt, dy_raw, dx_pt, dy_pt)
                if prev_drop_vis is not True:
                    cv.itemconfigure(items["p1_drop"], state="normal")
            elif prev_drop_vis is not False:
                cv.itemconfigure(items["p1_drop"], state="hidden")
            cv.coords(items["p1_dot"], dx_pt - 4, dy_pt - 4, dx_pt + 4, dy_pt + 4)

        # 5. Panel 1 Header texts
        p1_mode_txt = f"{mode_label} (BYP)" if bypassed else mode_label
        p1_mode_key = (p1_mode_txt, accent)
        if p1_mode_key != self._c_p1_mode:
            self._c_p1_mode = p1_mode_key
            cv.itemconfigure(items["p1_mode_txt"], text=p1_mode_txt, fill=accent)

        r_txt = "LIM" if ratio >= 19.9 else f"{ratio:.1f}:1"
        p1_tr_txt = f"{thresh:.0f}dB {r_txt}"
        p1_tr_key = (p1_tr_txt, hi_text_c)
        if p1_tr_key != self._c_p1_tr:
            self._c_p1_tr = p1_tr_key
            cv.itemconfigure(items["p1_tr_txt"], text=p1_tr_txt, fill=hi_text_c)

        # 6. Panel 2 Scrolling Timeline (skip polygon/line writes when flat)
        if advance_trace or self._c_trace_audio_flat is None:
            audio_flat = (
                max(self.in_ring) <= FLOOR_DB + 0.05
                and max(self.out_ring) <= FLOOR_DB + 0.05
            )
            if audio_flat:
                if self._c_trace_audio_flat is not True:
                    self._c_trace_audio_flat = True
                    cv.itemconfigure(items["p2_in_poly"], state="hidden")
                    cv.coords(items["p2_out_line"], tx0, bot_y, tx1, bot_y)
            else:
                was_flat = self._c_trace_audio_flat is not False
                self._c_trace_audio_flat = False
                xs = self._trace_xs
                in_poly = [tx0, bot_y]
                out_pts = []
                in_r = self.in_ring
                out_r = self.out_ring
                for i in range(TRACE_STEPS):
                    px = xs[i]
                    yi = int(round(bot_y - _limit((in_r[i] - FLOOR_DB) * inv_db_span, 0.0, 1.0) * body_h))
                    yo = int(round(bot_y - _limit((out_r[i] - FLOOR_DB) * inv_db_span, 0.0, 1.0) * body_h))
                    in_poly.append(px)
                    in_poly.append(yi)
                    out_pts.append(px)
                    out_pts.append(yo)
                in_poly.append(tx1)
                in_poly.append(bot_y)
                cv.coords(items["p2_in_poly"], *in_poly)
                if was_flat:
                    cv.itemconfigure(items["p2_in_poly"], state="normal")
                cv.coords(items["p2_out_line"], *out_pts)

        if advance_trace or self._c_trace_gr_flat is None:
            gr_flat = max(self.gr_ring) <= 0.05
            if gr_flat:
                if self._c_trace_gr_flat is not True:
                    self._c_trace_gr_flat = True
                    cv.itemconfigure(items["p2_gr_poly"], state="hidden")
                    cv.coords(items["p2_gr_line"], tx0, top_y, tx1, top_y)
            else:
                was_flat = self._c_trace_gr_flat is not False
                self._c_trace_gr_flat = False
                xs = self._trace_xs
                gr_poly = [tx0, top_y]
                gr_pts = []
                gr_r = self.gr_ring
                gr_scale = (body_h * 0.72) / MAX_GR_DB
                for i in range(TRACE_STEPS):
                    px = xs[i]
                    yg = int(round(top_y + _limit(gr_r[i], 0.0, MAX_GR_DB) * gr_scale))
                    gr_poly.append(px)
                    gr_poly.append(yg)
                    gr_pts.append(px)
                    gr_pts.append(yg)
                gr_poly.append(tx1)
                gr_poly.append(top_y)
                cv.coords(items["p2_gr_poly"], *gr_poly)
                if was_flat:
                    cv.itemconfigure(items["p2_gr_poly"], state="normal")
                cv.coords(items["p2_gr_line"], *gr_pts)

        # Panel 2 GR readout + SC LISTEN badge
        if bypassed:
            gr_txt = "BYPASS"
            gr_txt_c = BYP_TEXT
        else:
            gr_label = f"-{gr_db:.1f} dB" if gr_db >= 0.05 else "0.0 dB"
            gr_txt = f"GR {gr_label}"
            gr_txt_c = gr_stroke_c if gr_db >= 0.5 else LABEL_DIM
        gr_txt_key = (gr_txt, gr_txt_c)
        if gr_txt_key != self._c_gr_txt:
            self._c_gr_txt = gr_txt_key
            cv.itemconfigure(items["p2_gr_txt"], text=gr_txt, fill=gr_txt_c)

        if sc_ext and sc_lstn:
            sc_badge_txt = "EXT SC · LISTEN"
        elif sc_ext:
            sc_badge_txt = "EXT SC"
        elif sc_lstn:
            sc_badge_txt = "SC LISTEN"
        else:
            sc_badge_txt = ""
        sc_badge_key = (sc_badge_txt, sc_badge_c)
        if sc_badge_key != self._c_sc_badge:
            self._c_sc_badge = sc_badge_key
            if sc_badge_txt:
                cv.itemconfigure(
                    items["p2_sc_txt"],
                    text=sc_badge_txt,
                    fill=sc_badge_c,
                    state="normal",
                )
            else:
                cv.itemconfigure(items["p2_sc_txt"], fill=sc_badge_c, state="hidden")

        # 7. Panel 3: Vertical Peak Meters (integer pixel dirty check)
        bar_y0 = g["bar_y0"]
        bar_y1 = g["bar_y1"]
        bar_h = g["bar_h"]
        meter_cols = g["meter_cols"]
        meter_specs = (
            (0, in_db,  self.hold_in,  in_bar_c,     False),
            (1, gr_db,  self.hold_gr,  gr_stroke_c,  True),
            (2, out_db, self.hold_out, out_stroke_c, False),
        )
        m_bars = items["m_bars"]
        m_peaks = items["m_peaks"]
        for col_idx, val, pk, col, downward in meter_specs:
            bx0, bx1 = meter_cols[col_idx]
            if downward:
                frac = _limit(val / MAX_GR_DB, 0.0, 1.0)
                pfrac = _limit(pk / MAX_GR_DB, 0.0, 1.0)
                fill_c = col
                vis = frac > 0.005
                by0 = bar_y0
                by1 = int(round(bar_y0 + frac * bar_h))
                py = int(round(bar_y0 + pfrac * bar_h))
            else:
                frac = _limit((val - FLOOR_DB) * inv_db_span, 0.0, 1.0)
                pfrac = _limit((pk - FLOOR_DB) * inv_db_span, 0.0, 1.0)
                fill_c = hot_c if val > -0.5 else col
                vis = frac > 0.005
                by0 = int(round(bar_y1 - frac * bar_h))
                by1 = bar_y1
                py = int(round(bar_y1 - pfrac * bar_h))

            m_key = (vis, by0, by1, py, fill_c)
            prev = self._c_meters[col_idx]
            if m_key != prev:
                self._c_meters[col_idx] = m_key
                prev_vis = prev[0] if prev is not None else None
                prev_fill = prev[4] if prev is not None else None
                prev_py = prev[3] if prev is not None else None
                if vis:
                    if prev is None or by0 != prev[1] or by1 != prev[2]:
                        cv.coords(m_bars[col_idx], bx0 + 1, by0, bx1 - 1, by1)
                    if fill_c != prev_fill or prev_vis is not True:
                        cv.itemconfigure(m_bars[col_idx], fill=fill_c, state="normal")
                else:
                    if fill_c != prev_fill or prev_vis is not False:
                        cv.itemconfigure(m_bars[col_idx], fill=fill_c, state="hidden")
                if py != prev_py:
                    cv.coords(m_peaks[col_idx], bx0, py, bx1, py)

        # 8. Compact status readout line
        hpf_str = "OFF" if hpf <= 20.5 else f"{hpf:.0f}Hz"
        info = (
            f"A {atk:.1f}ms  R {rel:.0f}ms  K {knee:.0f}dB  "
            f"HPF {hpf_str}  DRV {drive:.0f}%  MIX {mix:.0f}%"
        )
        if info != self._c_status:
            self._c_status = info
            cv.itemconfigure(items["status_txt"], text=info)

        # 9. Footer toggle buttons (only update changed buttons)
        sw_states = (auto_rel, auto_mk, sc_ext, sc_lstn, sclip)
        sw_rects = items["sw_rects"]
        sw_txts = items["sw_txts"]
        for i, (_sym, _lbl, col) in enumerate(SWITCH_BUTTONS):
            on = sw_states[i]
            sw_key = (on, bypassed)
            if sw_key != self._c_sw[i]:
                self._c_sw[i] = sw_key
                if bypassed:
                    btn_fill = BYP_BTN_ON if on else BUTTON_BG
                    btn_out = BYP_STROKE if on else LINE_DIM
                    btn_txt = "#16191e" if on else BYP_TEXT_DIM
                else:
                    btn_fill = col if on else BUTTON_BG
                    btn_out = col if on else LINE_DIM
                    btn_txt = "#0b0d10" if on else LABEL_DIM
                cv.itemconfigure(sw_rects[i], fill=btn_fill, outline=btn_out, width=2 if on else 1)
                cv.itemconfigure(sw_txts[i], fill=btn_txt)

        # 10. Mode / Bypass button
        mode_btn_key = (mode_idx, bypassed)
        if mode_btn_key != self._c_mode_btn:
            self._c_mode_btn = mode_btn_key
            if bypassed:
                cv.itemconfigure(items["mode_rect"], fill=BYP_BTN_ON, outline=BYP_ACCENT)
                cv.itemconfigure(items["mode_txt"], text="BYPASS", fill=BYP_BTN_TEXT)
            else:
                cv.itemconfigure(items["mode_rect"], fill=accent, outline=accent)
                cv.itemconfigure(items["mode_txt"], text=mode_label, fill="#0b0d10")
        self._render_key = render_key

    def _refresh_sc_view(self, g, items, thresh, hpf, lpf, sc_gain, link,
                         sc_ext, sc_lstn, bypassed, sc_db, gr_db,
                         sc_curve_c, sc_badge_c, gr_stroke_c, hot_c,
                         hi_text_c, dim_text_c, accent, inv_db_span):
        cv = self.widget_canvas
        top_y = g["top_y"]
        bot_y = g["bot_y"]
        body_h = g["body_h"]
        fx0 = g["fx0"]
        fx1 = g["fx1"]
        sc_w = g["sc_w"]
        db_span_sc = SC_DB_MAX - SC_DB_MIN

        # 1. Pre-filter EQ response curve + HPF/LPF handles
        curve_key = (round(hpf, 1), round(lpf, 1), round(sc_gain, 1))
        if curve_key != self._c_sc_curve:
            self._c_sc_curve = curve_key
            pts = []
            poly = [fx0, bot_y]
            inv_n = 1.0 / SC_CURVE_STEPS
            for i in range(SC_CURVE_STEPS + 1):
                frac = i * inv_n
                freq = 10.0 ** (SC_LOG_MIN + frac * (SC_LOG_MAX - SC_LOG_MIN))
                resp = _limit(sc_filter_response_db(freq, hpf, lpf, sc_gain), SC_DB_MIN, SC_DB_MAX)
                px = int(round(fx0 + frac * sc_w))
                py = int(round(top_y + ((SC_DB_MAX - resp) / db_span_sc) * body_h))
                pts.append(px)
                pts.append(py)
                poly.append(px)
                poly.append(py)
            poly.append(fx1)
            poly.append(bot_y)
            cv.coords(items["sc_fill"], *poly)
            cv.coords(items["sc_curve"], *pts)

            hpf_cl = _limit(hpf, SC_FREQ_MIN, 500.0)
            lpf_cl = _limit(lpf, 100.0, SC_FREQ_MAX)
            hx = int(round(fx0 + ((math.log10(hpf_cl) - SC_LOG_MIN) / (SC_LOG_MAX - SC_LOG_MIN)) * sc_w))
            lx = int(round(fx0 + ((math.log10(lpf_cl) - SC_LOG_MIN) / (SC_LOG_MAX - SC_LOG_MIN)) * sc_w))
            h_resp = _limit(sc_filter_response_db(hpf_cl, hpf, lpf, sc_gain), SC_DB_MIN, SC_DB_MAX)
            l_resp = _limit(sc_filter_response_db(lpf_cl, hpf, lpf, sc_gain), SC_DB_MIN, SC_DB_MAX)
            hy = int(round(top_y + ((SC_DB_MAX - h_resp) / db_span_sc) * body_h))
            ly = int(round(top_y + ((SC_DB_MAX - l_resp) / db_span_sc) * body_h))
            cv.coords(items["sc_hpf_line"], hx, top_y, hx, bot_y)
            cv.coords(items["sc_lpf_line"], lx, top_y, lx, bot_y)
            cv.coords(items["sc_hpf_dot"], hx - 5, hy - 5, hx + 5, hy + 5)
            cv.coords(items["sc_lpf_dot"], lx - 5, ly - 5, lx + 5, ly + 5)

        # 2. Graph headers
        hpf_s = "OFF" if hpf <= 20.5 else _fmt_hz(hpf)
        lpf_s = "OFF" if lpf >= 19900.0 else _fmt_hz(lpf)
        hdr_l = f"SC FILTER · {'EXT' if sc_ext else 'INT'}"
        if bypassed:
            hdr_l += " (BYP)"
        hdr_r = f"HPF {hpf_s}  LPF {lpf_s}  {sc_gain:+.1f}dB"
        hdr_key = (hdr_l, hdr_r, sc_curve_c, hi_text_c)
        if hdr_key != self._c_sc_hdr:
            self._c_sc_hdr = hdr_key
            cv.itemconfigure(items["sc_hdr_l"], text=hdr_l, fill=sc_curve_c)
            cv.itemconfigure(items["sc_hdr_r"], text=hdr_r, fill=hi_text_c)

        # 3. Detector bars (SC Peak with Threshold marker + GR)
        sc_bar_y0 = g["sc_bar_y0"]
        sc_bar_y1 = g["sc_bar_y1"]
        sc_bar_h = g["sc_bar_h"]
        sc_cols = g["sc_cols"]

        tf = _limit((thresh - FLOOR_DB) * inv_db_span, 0.0, 1.0)
        ty = int(round(sc_bar_y1 - tf * sc_bar_h))
        if ty != self._c_sc_thresh:
            self._c_sc_thresh = ty
            cv.coords(items["sc_thresh_ln"], sc_cols[0][0] - 2, ty, sc_cols[0][1] + 2, ty)

        det_specs = (
            (0, sc_db, self.hold_sc, sc_badge_c,  False),
            (1, gr_db, self.hold_gr, gr_stroke_c, True),
        )
        m_bars = items["sc_m_bars"]
        m_peaks = items["sc_m_peaks"]
        for idx, val, pk, col, downward in det_specs:
            bx0, bx1 = sc_cols[idx]
            if downward:
                frac = _limit(val / MAX_GR_DB, 0.0, 1.0)
                pfrac = _limit(pk / MAX_GR_DB, 0.0, 1.0)
                fill_c = col
                vis = frac > 0.005
                by0 = sc_bar_y0
                by1 = int(round(sc_bar_y0 + frac * sc_bar_h))
                py = int(round(sc_bar_y0 + pfrac * sc_bar_h))
            else:
                frac = _limit((val - FLOOR_DB) * inv_db_span, 0.0, 1.0)
                pfrac = _limit((pk - FLOOR_DB) * inv_db_span, 0.0, 1.0)
                fill_c = hot_c if val > -0.5 else col
                vis = frac > 0.005
                by0 = int(round(sc_bar_y1 - frac * sc_bar_h))
                by1 = sc_bar_y1
                py = int(round(sc_bar_y1 - pfrac * sc_bar_h))

            m_key = (vis, by0, by1, py, fill_c)
            prev = self._c_sc_meters[idx]
            if m_key != prev:
                self._c_sc_meters[idx] = m_key
                prev_vis = prev[0] if prev is not None else None
                prev_fill = prev[4] if prev is not None else None
                prev_py = prev[3] if prev is not None else None
                if vis:
                    if prev is None or by0 != prev[1] or by1 != prev[2]:
                        cv.coords(m_bars[idx], bx0 + 1, by0, bx1 - 1, by1)
                    if fill_c != prev_fill or prev_vis is not True:
                        cv.itemconfigure(m_bars[idx], fill=fill_c, state="normal")
                else:
                    if fill_c != prev_fill or prev_vis is not False:
                        cv.itemconfigure(m_bars[idx], fill=fill_c, state="hidden")
                if py != prev_py:
                    cv.coords(m_peaks[idx], bx0, py, bx1, py)

        sc_val_s = "-inf" if sc_db <= FLOOR_DB + 0.1 else f"{sc_db:.0f}dB"
        gr_val_s = "BYP" if bypassed else (f"-{gr_db:.1f}" if gr_db >= 0.05 else "0.0")
        vals_key = (sc_val_s, gr_val_s, dim_text_c, gr_stroke_c if gr_db >= 0.5 else dim_text_c)
        if vals_key != self._c_sc_vals:
            self._c_sc_vals = vals_key
            cv.itemconfigure(items["sc_val_txts"][0], text=sc_val_s, fill=dim_text_c)
            cv.itemconfigure(items["sc_val_txts"][1], text=gr_val_s, fill=vals_key[3])

        # 4. Status strip (SC parameters summary)
        info = (
            f"SRC {'EXT' if sc_ext else 'INT'}  HPF {hpf_s}  LPF {lpf_s}  "
            f"GAIN {sc_gain:+.1f}dB  LINK {link:.0f}%  THR {thresh:.0f}dB"
        )
        if info != self._c_status:
            self._c_status = info
            cv.itemconfigure(items["status_txt"], text=info)

        # 5. SC Footer buttons
        is_full = (hpf <= 20.5 and lpf >= 19900.0 and abs(sc_gain) < 0.25)
        is_kick = (25.0 <= hpf <= 35.0 and 180.0 <= lpf <= 220.0)
        is_nosub = (110.0 <= hpf <= 130.0 and lpf >= 19900.0)
        btn_specs = (
            ("EXT SC" if sc_ext else "INT SC", sc_ext,  "#ffd43b"),
            ("SC LSTN",                        sc_lstn, "#ffa94d"),
            ("FULL",                           is_full, "#4dabf7"),
            ("KICK",                           is_kick, "#ff8787"),
            ("NO SUB",                         is_nosub,"#63e6be"),
            ("◂ MAIN",                         True,    accent),
        )
        sc_rects = items["sc_btn_rects"]
        sc_txts = items["sc_btn_txts"]
        for i, (lbl, on, col) in enumerate(btn_specs):
            b_key = (lbl, on, bypassed, col)
            if b_key != self._c_sc_btns[i]:
                self._c_sc_btns[i] = b_key
                if bypassed:
                    fill = BYP_BTN_ON if on else BUTTON_BG
                    out = BYP_STROKE if on else LINE_DIM
                    fg = "#16191e" if on else BYP_TEXT_DIM
                else:
                    fill = col if on else BUTTON_BG
                    out = col if on else LINE_DIM
                    fg = "#0b0d10" if on else LABEL_DIM
                cv.itemconfigure(sc_rects[i], fill=fill, outline=out, width=2 if on else 1)
                cv.itemconfigure(sc_txts[i], text=lbl, fill=fg)
