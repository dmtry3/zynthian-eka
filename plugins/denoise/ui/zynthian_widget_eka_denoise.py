#!/usr/bin/python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Zynthian widget for Eka Denoise (class and file name: zynthian_widget_eka_denoise).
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

SPEC_BANDS = 16
SPEC_FLOOR_DB = -90.0
SPEC_CEIL_DB = 0.0
GATE_FLOOR_DB = -80.0
GATE_CEIL_DB = 0.0
GATE_GR_MAX_DB = 80.0

PARAM_KEYS = (
    "learn",
    "amount",
    "sensitivity",
    "smooth",
    "gate_thresh",
    "gate_range",
    "gate_attack",
    "gate_release",
    "gate_hold",
    "gate_hyst",
    "sc_hpf",
    "mode",
    "listen",
    "mix",
    "out_gain",
    "lv2_enabled",
)

# Color palette (consistent with Eka Q-4 / Press / Echo)
PANEL_BG     = "#16191e"
METER_BG     = "#0e1116"
BUTTON_BG    = "#1f242c"
LINE_DIM     = "#2f3640"
GRID_COL     = "#252b34"
LABEL_DIM    = "#8b949e"
LABEL_HI     = "#e6edf3"
DARK_TXT     = "#101318"
SPEC_FILL    = "#243a4f"
SPEC_HI      = "#4dabf7"
PROF_LINE    = "#ffd43b"
PROF_LEARN   = "#ff6b6b"
PROF_ADAPT   = "#63e6be"
DET_FILL     = "#63e6be"
DET_CLOSED   = "#3a4d5e"
THRESH_LINE  = "#ffd43b"
HYST_FILL    = "#3a3520"
GR_FILL      = "#ff922b"
STATE_OPEN   = "#63e6be"
STATE_HOLD   = "#ffd43b"
STATE_CLOSED = "#8b949e"
NOISE_ACCENT = "#ffa94d"

# Monochrome greyscale palette when bypassed
BYP_ACCENT   = "#7c8490"
BYP_FILL     = "#2c3038"
BYP_TEXT     = "#9aa2ae"
BYP_TEXT_DIM = "#666d78"
BYP_BTN_ON   = "#4e545e"
BYP_BTN_TEXT = "#e6edf3"

FONT_XS   = ("TkDefaultFont", 7, "bold")
FONT_SM   = ("TkDefaultFont", 8)
FONT_SM_B = ("TkDefaultFont", 8, "bold")
FONT_BTN  = ("TkDefaultFont", 9, "bold")


def _clamp(val, lo, hi):
    if val < lo:
        return lo
    if val > hi:
        return hi
    return val


class zynthian_widget_eka_denoise(zynthian_widget_base.zynthian_widget_base):
    def __init__(self, parent):
        super().__init__(parent)
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None

        self.hit_rects = {}
        self.gate_box = (0.0, 0.0, 1.0, 1.0)
        self.active_drag = None
        self._drag_last_ts = 0.0
        self._drag_pending = None

        self._layout_size = None
        self._geom = None
        self._items = {}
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

    def _reset_caches(self):
        self._c_spec_hdr_l = None
        self._c_spec_hdr_r = None
        self._c_info_l = None
        self._c_info_r = None
        self._c_spec = [None] * SPEC_BANDS
        self._c_prof_pts = None
        self._c_prof_style = None
        self._c_learn_bar = None
        self._c_det = None
        self._c_thresh = None
        self._c_gr = None
        self._c_gate_txt = None
        self._c_btns = [None, None, None, None]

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
            self.refresh_gui()

    def set_processor(self, processor):
        super().set_processor(processor)
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None

    def on_size(self, event):
        if not super().on_size(event):
            return
        self.widget_canvas.grid(row=0, column=0, sticky="news")
        self._layout_size = None
        self.refresh_gui()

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

    def _build_layout(self, w, h):
        c = self.widget_canvas
        c.delete("all")
        self._items = {}
        self._reset_caches()
        self.hit_rects = {}

        pad = 6
        btn_h = max(32, min(40, int(h * 0.105)))
        info_h = max(22, min(28, int(h * 0.070)))
        gap = 6

        gy0 = pad + 2
        gy1 = max(gy0 + 80, h - pad - btn_h - info_h - 10)

        # Left dB labels sit cleanly outside the spectrum frame (Eka Q-4 style)
        axis_w = 26
        gate_w = max(72, min(96, int((w - 2 * pad) * 0.165)))
        sx0 = pad + axis_w
        gx1 = w - pad
        gx0 = gx1 - gate_w
        sx1 = max(sx0 + 100, gx0 - gap)

        # ---- Spectrum panel ----
        c.create_rectangle(sx0, gy0, sx1, gy1, fill=PANEL_BG, outline=LINE_DIM, width=1)

        px0 = sx0 + 6
        px1 = sx1 - 6
        py0 = gy0 + 22
        py1 = gy1 - 16

        # Horizontal dB grid + external left labels
        for db in (-15, -30, -45, -60, -75):
            t = (db - SPEC_FLOOR_DB) / (SPEC_CEIL_DB - SPEC_FLOOR_DB)
            y = py1 - t * (py1 - py0)
            c.create_line(sx0 + 1, y, sx1 - 1, y, fill=GRID_COL, width=1)
            c.create_text(sx0 - 4, y, anchor="e", text=f"{db}", fill=LABEL_DIM, font=FONT_SM)

        # Vertical frequency grid + bottom inside labels
        freq_labels = ((0.06, "60"), (0.28, "250"), (0.52, "1k"), (0.76, "4k"), (0.94, "12k"))
        for frac, lbl in freq_labels:
            x = px0 + frac * (px1 - px0)
            c.create_line(x, py0, x, py1, fill=GRID_COL, width=1)
            c.create_text(x, gy1 - 3, anchor="s", text=lbl, fill=LABEL_DIM, font=FONT_SM)

        # 16 spectrum bars
        pw = max(16.0, px1 - px0)
        slot = pw / SPEC_BANDS
        bar_gap = max(1.5, slot * 0.18)
        bar_xs = []
        spec_ids = []
        for b in range(SPEC_BANDS):
            bx0 = px0 + b * slot + bar_gap * 0.5
            bx1 = px0 + (b + 1) * slot - bar_gap * 0.5
            bar_xs.append((bx0, bx1, 0.5 * (bx0 + bx1)))
            rid = c.create_rectangle(bx0, py1, bx1, py1, fill=SPEC_FILL, outline="")
            spec_ids.append(rid)
        self._items["spec_bars"] = spec_ids

        # Learned noise profile curve
        init_pts = []
        for _, _, cx in bar_xs:
            init_pts.extend((cx, py1))
        self._items["prof_line"] = c.create_line(
            *init_pts, fill=PROF_LINE, width=2, smooth=False
        )

        # Learning progress bar (thin strip at top of spectrum panel)
        self._items["learn_bar"] = c.create_rectangle(
            sx0 + 1, gy0 + 1, sx0 + 1, gy0 + 4, fill=PROF_LEARN, outline=""
        )

        # In-panel top status badges (never collide)
        self._items["spec_hdr_l"] = c.create_text(
            sx0 + 8, gy0 + 6, anchor="nw", text="", fill=LABEL_HI, font=FONT_SM_B
        )
        self._items["spec_hdr_r"] = c.create_text(
            sx1 - 8, gy0 + 6, anchor="ne", text="", fill=LABEL_HI, font=FONT_SM_B
        )

        # ---- Gate panel (right) ----
        c.create_rectangle(gx0, gy0, gx1, gy1, fill=PANEL_BG, outline=LINE_DIM, width=1)

        gp_pad_x = 8
        m_y0 = gy0 + 22
        m_y1 = gy1 - 18
        inner_gw = max(24, (gx1 - gx0) - 2 * gp_pad_x)
        col_gap = 6
        det_w = max(12, int((inner_gw - col_gap) * 0.54))
        gr_w = max(10, inner_gw - col_gap - det_w)

        dx0 = gx0 + gp_pad_x
        dx1 = dx0 + det_w
        rx0 = dx1 + col_gap
        rx1 = rx0 + gr_w

        # Meter labels cleanly above meters (Press style)
        c.create_text(0.5 * (dx0 + dx1), gy0 + 11, anchor="center", text="DET", fill=LABEL_DIM, font=FONT_XS)
        c.create_text(0.5 * (rx0 + rx1), gy0 + 11, anchor="center", text="GR", fill=GR_FILL, font=FONT_XS)

        # Meter backgrounds
        c.create_rectangle(dx0, m_y0, dx1, m_y1, fill=METER_BG, outline=GRID_COL, width=1)
        c.create_rectangle(rx0, m_y0, rx1, m_y1, fill=METER_BG, outline=GRID_COL, width=1)

        # Hysteresis band + detector bar + threshold line + GR bar
        self._items["hyst_rect"] = c.create_rectangle(dx0 + 1, m_y1, dx1 - 1, m_y1, fill=HYST_FILL, outline="")
        self._items["det_bar"] = c.create_rectangle(dx0 + 1, m_y1, dx1 - 1, m_y1, fill=DET_FILL, outline="")
        self._items["thresh_line"] = c.create_line(dx0 - 3, m_y1, dx1 + 3, m_y1, fill=THRESH_LINE, width=2)
        self._items["gr_bar"] = c.create_rectangle(rx0 + 1, m_y0, rx1 - 1, m_y0, fill=GR_FILL, outline="")

        # Threshold readout cleanly below meters (never overlaps bars)
        self._items["thresh_lbl"] = c.create_text(
            0.5 * (gx0 + gx1), gy1 - 3, anchor="s", text="", fill=THRESH_LINE, font=FONT_SM_B
        )

        self.gate_box = (gx0, m_y0, gx1, m_y1)

        # ---- Middle info strip (Eka Q-4 / Echo style) ----
        iy0 = gy1 + 4
        iy1 = iy0 + info_h
        c.create_rectangle(pad, iy0, w - pad, iy1, fill=PANEL_BG, outline=LINE_DIM, width=1)
        self._items["info_l"] = c.create_text(
            pad + 8, 0.5 * (iy0 + iy1), anchor="w", text="", fill=LABEL_DIM, font=FONT_SM_B
        )
        self._items["info_r"] = c.create_text(
            w - pad - 8, 0.5 * (iy0 + iy1), anchor="e", text="", fill=LABEL_HI, font=FONT_SM_B
        )

        # ---- Footer touch buttons (4 equal buttons, Eka Q-4 / Echo style) ----
        fy0 = iy1 + 4
        fy1 = h - pad
        btn_gap = 5
        total_w = w - 2 * pad
        btn_w = (total_w - 3 * btn_gap) / 4.0
        btn_keys = ("learn", "mode", "listen", "lv2_enabled")
        btn_rects = []
        btn_txts = []
        for i, key in enumerate(btn_keys):
            bx0 = pad + i * (btn_w + btn_gap)
            bx1 = bx0 + btn_w
            rid = c.create_rectangle(bx0, fy0, bx1, fy1, fill=BUTTON_BG, outline=LINE_DIM, width=1.6)
            tid = c.create_text(0.5 * (bx0 + bx1), 0.5 * (fy0 + fy1), anchor="center", text="", fill=LABEL_HI, font=FONT_BTN)
            btn_rects.append(rid)
            btn_txts.append(tid)
            self.hit_rects[key] = (bx0, fy0, bx1, fy1)
        self._items["btn_rects"] = btn_rects
        self._items["btn_txts"] = btn_txts

        self._geom = {
            "sx0": sx0, "sx1": sx1, "gy0": gy0, "gy1": gy1,
            "px0": px0, "px1": px1, "py0": py0, "py1": py1,
            "bar_xs": bar_xs,
            "dx0": dx0, "dx1": dx1, "rx0": rx0, "rx1": rx1,
            "m_y0": m_y0, "m_y1": m_y1,
        }
        self._layout_size = (w, h)

    def _db_to_y(self, db, floor_db, ceil_db, y0, y1):
        t = _clamp((db - floor_db) / (ceil_db - floor_db), 0.0, 1.0)
        return y1 - t * (y1 - y0)

    def refresh_gui(self):
        if not self._is_visible():
            return
        w = self.widget_canvas.winfo_width()
        h = self.widget_canvas.winfo_height()
        if w < 40 or h < 40:
            w = self.width or 480
            h = self.height or 320
        if self._layout_size != (w, h):
            self._build_layout(w, h)

        c = self.widget_canvas
        g = self._geom

        learn_on = self._param("learn", 0.0) >= 0.5
        amount_pct = self._param("amount", 60.0)
        sens_db = self._param("sensitivity", 0.0)
        smooth_pct = self._param("smooth", 40.0)
        mode_adapt = self._param("mode", 0.0) >= 0.5
        listen_noise = self._param("listen", 0.0) >= 0.5
        enabled = self._param("lv2_enabled", 1.0) >= 0.5
        gate_thresh = self._param("gate_thresh", -45.0)
        gate_hyst = self._param("gate_hyst", 4.0)
        gate_range = self._param("gate_range", 30.0)

        dn_gr = self._meter("denoise_gr_db", 0.0) if enabled else 0.0
        gate_gr = self._meter("gate_gr_db", 0.0) if enabled else 0.0
        gate_state = int(round(self._meter("gate_state", 0.0)))
        det_db = self._meter("det_db", GATE_FLOOR_DB)
        prof_ready = _clamp(self._meter("profile_ready", 0.0), 0.0, 1.0)

        # ---- Spectrum in-panel top headers ----
        if not enabled:
            sh_l_txt = "BYPASSED"
            sh_l_col = BYP_TEXT
        elif learn_on:
            pct = int(round(prof_ready * 100.0))
            sh_l_txt = f"LEARNING {pct}%"
            sh_l_col = PROF_LEARN
        elif mode_adapt:
            sh_l_txt = "ADAPTIVE"
            sh_l_col = PROF_ADAPT
        elif prof_ready >= 0.05:
            sh_l_txt = "LEARNED"
            sh_l_col = PROF_LINE
        else:
            sh_l_txt = "NO PROFILE · TAP LEARN"
            sh_l_col = LABEL_DIM

        if (sh_l_txt, sh_l_col) != self._c_spec_hdr_l:
            c.itemconfigure(self._items["spec_hdr_l"], text=sh_l_txt, fill=sh_l_col)
            self._c_spec_hdr_l = (sh_l_txt, sh_l_col)

        if not enabled:
            sh_r_txt = ""
            sh_r_col = BYP_TEXT_DIM
        elif listen_noise:
            sh_r_txt = f"NOISE MON · DN -{dn_gr:.1f} dB"
            sh_r_col = NOISE_ACCENT
        else:
            sh_r_txt = f"DN -{dn_gr:.1f} dB"
            sh_r_col = SPEC_HI if dn_gr >= 0.2 else LABEL_DIM

        if (sh_r_txt, sh_r_col) != self._c_spec_hdr_r:
            c.itemconfigure(self._items["spec_hdr_r"], text=sh_r_txt, fill=sh_r_col)
            self._c_spec_hdr_r = (sh_r_txt, sh_r_col)

        # ---- Middle info strip ----
        info_l_txt = f"RED {amount_pct:.0f}% · SENS {sens_db:+.1f} dB · SM {smooth_pct:.0f}%"
        info_l_col = BYP_TEXT_DIM if not enabled else LABEL_DIM
        if (info_l_txt, info_l_col) != self._c_info_l:
            c.itemconfigure(self._items["info_l"], text=info_l_txt, fill=info_l_col)
            self._c_info_l = (info_l_txt, info_l_col)

        if not enabled:
            info_r_txt = "GATE BYP"
            info_r_col = BYP_TEXT_DIM
        elif gate_range <= 0.05:
            info_r_txt = "GATE OFF"
            info_r_col = LABEL_DIM
        else:
            st_name, st_col = (
                ("OPEN", STATE_OPEN) if gate_state >= 2
                else ("HOLD", STATE_HOLD) if gate_state == 1
                else ("CLOSED", STATE_CLOSED)
            )
            info_r_txt = f"GATE {st_name} · -{gate_gr:.1f} dB"
            info_r_col = st_col

        if (info_r_txt, info_r_col) != self._c_info_r:
            c.itemconfigure(self._items["info_r"], text=info_r_txt, fill=info_r_col)
            self._c_info_r = (info_r_txt, info_r_col)

        # ---- Learning progress bar ----
        lb_key = (learn_on, round(prof_ready, 2), enabled)
        if lb_key != self._c_learn_bar:
            if learn_on and enabled:
                lx1 = g["sx0"] + 1 + (g["sx1"] - g["sx0"] - 2) * prof_ready
                c.coords(self._items["learn_bar"], g["sx0"] + 1, g["gy0"] + 1, lx1, g["gy0"] + 4)
                c.itemconfigure(self._items["learn_bar"], state="normal", fill=PROF_LEARN)
            else:
                c.itemconfigure(self._items["learn_bar"], state="hidden")
            self._c_learn_bar = lb_key

        # ---- 16 spectrum bars + learned profile curve ----
        py0, py1 = g["py0"], g["py1"]
        bar_xs = g["bar_xs"]
        spec_ids = self._items["spec_bars"]
        prof_pts = []
        show_prof = (prof_ready >= 0.05) or learn_on

        for b in range(SPEC_BANDS):
            sdb = round(self._meter(f"spec_{b}", SPEC_FLOOR_DB), 1)
            pdb = round(self._meter(f"prof_{b}", SPEC_FLOOR_DB), 1)
            eff_pdb = _clamp(pdb + sens_db, SPEC_FLOOR_DB, SPEC_CEIL_DB)

            bx0, bx1, cx = bar_xs[b]
            sy = round(self._db_to_y(sdb, SPEC_FLOOR_DB, SPEC_CEIL_DB, py0, py1), 1)
            if not enabled:
                scol = BYP_FILL
            elif show_prof and sdb > eff_pdb:
                scol = SPEC_HI
            else:
                scol = SPEC_FILL

            skey = (sy, scol)
            if skey != self._c_spec[b]:
                c.coords(spec_ids[b], bx0, sy, bx1, py1)
                c.itemconfigure(spec_ids[b], fill=scol)
                self._c_spec[b] = skey

            py = round(self._db_to_y(eff_pdb, SPEC_FLOOR_DB, SPEC_CEIL_DB, py0, py1), 1)
            prof_pts.extend((cx, py))

        prof_tuple = tuple(prof_pts)
        prof_col = BYP_ACCENT if not enabled else (PROF_LEARN if learn_on else (PROF_ADAPT if mode_adapt else PROF_LINE))
        prof_dash = (4, 3) if mode_adapt and not learn_on else ()
        prof_style = (show_prof, prof_col, prof_dash)

        if show_prof and prof_tuple != self._c_prof_pts:
            c.coords(self._items["prof_line"], *prof_pts)
            self._c_prof_pts = prof_tuple
        if prof_style != self._c_prof_style:
            if show_prof:
                c.itemconfigure(self._items["prof_line"], state="normal", fill=prof_col, dash=prof_dash)
            else:
                c.itemconfigure(self._items["prof_line"], state="hidden")
            self._c_prof_style = prof_style

        # ---- Gate detector meter + threshold & hysteresis + GR meter ----
        my0, my1 = g["m_y0"], g["m_y1"]
        dy = round(self._db_to_y(det_db, GATE_FLOOR_DB, GATE_CEIL_DB, my0, my1), 1)
        det_col = BYP_FILL if not enabled else (DET_FILL if gate_state >= 1 else DET_CLOSED)
        if (dy, det_col) != self._c_det:
            c.coords(self._items["det_bar"], g["dx0"] + 1, dy, g["dx1"] - 1, my1)
            c.itemconfigure(self._items["det_bar"], fill=det_col)
            self._c_det = (dy, det_col)

        ty = round(self._db_to_y(gate_thresh, GATE_FLOOR_DB, GATE_CEIL_DB, my0, my1), 1)
        hy = round(self._db_to_y(gate_thresh - gate_hyst, GATE_FLOOR_DB, GATE_CEIL_DB, my0, my1), 1)
        tcol = BYP_ACCENT if not enabled else THRESH_LINE
        hcol = "#242424" if not enabled else HYST_FILL
        if (ty, hy, tcol, hcol) != self._c_thresh:
            c.coords(self._items["hyst_rect"], g["dx0"] + 1, ty, g["dx1"] - 1, hy)
            c.itemconfigure(self._items["hyst_rect"], fill=hcol)
            c.coords(self._items["thresh_line"], g["dx0"] - 3, ty, g["dx1"] + 3, ty)
            c.itemconfigure(self._items["thresh_line"], fill=tcol)
            self._c_thresh = (ty, hy, tcol, hcol)

        gr_frac = _clamp(gate_gr / GATE_GR_MAX_DB, 0.0, 1.0)
        ry = round(my0 + gr_frac * (my1 - my0), 1)
        gr_col = BYP_ACCENT if not enabled else GR_FILL
        if (ry, gr_col) != self._c_gr:
            c.coords(self._items["gr_bar"], g["rx0"] + 1, my0, g["rx1"] - 1, ry)
            c.itemconfigure(self._items["gr_bar"], fill=gr_col)
            self._c_gr = (ry, gr_col)

        tlbl = f"{gate_thresh:.0f} dB"
        if (tlbl, tcol) != self._c_gate_txt:
            c.itemconfigure(self._items["thresh_lbl"], text=tlbl, fill=tcol)
            self._c_gate_txt = (tlbl, tcol)

        # ---- Footer buttons (Eka Q-4 / Echo outlined & filled style) ----
        if enabled:
            btn_specs = (
                (
                    "LEARN",
                    PROF_LEARN if learn_on else BUTTON_BG,
                    PROF_LEARN,
                    DARK_TXT if learn_on else PROF_LEARN,
                ),
                (
                    "ADAPT" if mode_adapt else "MANUAL",
                    PROF_ADAPT if mode_adapt else BUTTON_BG,
                    PROF_ADAPT if mode_adapt else SPEC_HI,
                    DARK_TXT if mode_adapt else SPEC_HI,
                ),
                (
                    "NOISE" if listen_noise else "OUT",
                    NOISE_ACCENT if listen_noise else BUTTON_BG,
                    NOISE_ACCENT,
                    DARK_TXT if listen_noise else NOISE_ACCENT,
                ),
                (
                    "ON",
                    BUTTON_BG,
                    STATE_OPEN,
                    STATE_OPEN,
                ),
            )
        else:
            btn_specs = (
                ("LEARN",  BYP_BTN_ON if learn_on else BUTTON_BG, BYP_ACCENT if learn_on else LINE_DIM, BYP_BTN_TEXT if learn_on else BYP_TEXT_DIM),
                ("ADAPT" if mode_adapt else "MANUAL", BYP_BTN_ON if mode_adapt else BUTTON_BG, BYP_ACCENT if mode_adapt else LINE_DIM, BYP_BTN_TEXT if mode_adapt else BYP_TEXT_DIM),
                ("NOISE" if listen_noise else "OUT",  BYP_BTN_ON if listen_noise else BUTTON_BG, BYP_ACCENT if listen_noise else LINE_DIM, BYP_BTN_TEXT if listen_noise else BYP_TEXT_DIM),
                ("BYPASS", BYP_BTN_ON, BYP_TEXT, BYP_BTN_TEXT),
            )

        btn_rects = self._items["btn_rects"]
        btn_txts = self._items["btn_txts"]
        for i, spec in enumerate(btn_specs):
            if spec != self._c_btns[i]:
                txt, bg, outline, fg = spec
                c.itemconfigure(btn_rects[i], fill=bg, outline=outline)
                c.itemconfigure(btn_txts[i], text=txt, fill=fg)
                self._c_btns[i] = spec

    # ---------- Touch & drag gestures ----------
    def _in_rect(self, x, y, r):
        return r[0] <= x <= r[2] and r[1] <= y <= r[3]

    def _y_to_gate_thresh(self, y):
        _, my0, _, my1 = self.gate_box
        if my1 <= my0:
            return -45.0
        t = _clamp((my1 - y) / (my1 - my0), 0.0, 1.0)
        return round(GATE_FLOOR_DB + t * (GATE_CEIL_DB - GATE_FLOOR_DB), 1)

    def _handle_press(self, event):
        x, y = event.x, event.y
        self.active_drag = None
        self._drag_pending = None

        for key in ("learn", "mode", "listen", "lv2_enabled"):
            r = self.hit_rects.get(key)
            if r and self._in_rect(x, y, r):
                cur = 1 if self._param(key, 1.0 if key == "lv2_enabled" else 0.0) >= 0.5 else 0
                self._write_param(key, 0 if cur else 1)
                self.refresh_gui()
                return

        if self._in_rect(x, y, self.gate_box):
            self.active_drag = "gate_thresh"
            val = self._y_to_gate_thresh(y)
            self._write_param("gate_thresh", val)
            self._drag_last_ts = time.monotonic()
            self.refresh_gui()

    def _handle_motion(self, event):
        if self.active_drag != "gate_thresh":
            return
        val = self._y_to_gate_thresh(event.y)
        now = time.monotonic()
        if (now - self._drag_last_ts) >= DRAG_THROTTLE_SEC:
            self._write_param("gate_thresh", val)
            self._drag_last_ts = now
            self._drag_pending = None
            self.refresh_gui()
        else:
            self._drag_pending = val

    def _handle_release(self, event):
        if self.active_drag == "gate_thresh" and self._drag_pending is not None:
            self._write_param("gate_thresh", self._drag_pending)
            self._drag_pending = None
            self.refresh_gui()
        self.active_drag = None
