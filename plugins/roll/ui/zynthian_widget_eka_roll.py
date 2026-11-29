#!/usr/bin/python3
# -*- coding: utf-8 -*-
import bisect
import ctypes
import glob
import logging
import mmap
import os
import struct
import time
import tkinter
from datetime import datetime

from zyngui import zynthian_gui_config
from zyngui import zynthian_widget_base

MULTI_INSTANCE = True

STATES = ["EMPTY", "ARM REC", "REC", "STOPPING", "PLAY", "OVERDUB", "STOP", "ARM PLAY"]
COLORS = ["#808080", "#ff3030", "#ff3030", "#ff3030", "#30d030", "#ffb000", "#c0c0c0", "#30d030"]
LAYER_COLORS = ["#ff6b6b", "#ffa94d", "#ffe066", "#69db7c", "#38d9a9", "#4dabf7", "#9775fa", "#f783ac"]
MSGS = {1: "Saved", 2: "Loaded", 3: "Slot deleted", 4: "Slot empty", 5: "Save failed",
        6: "No loop", 7: "Quantized", 8: "Loop /2", 9: "Loop x2", 10: "Not possible",
        11: "Edit undone", 12: "Tap a slot first", 13: "Load pending...",
        14: "Grid is OFF", 15: "Busy", 16: "Layer transposed",
        17: "No layers selected", 18: "Nothing to apply", 19: "Exporting...",
        20: "Undo: overdub", 21: "Layer shifted", 22: "Layer shifted + transposed", 23: "Note deleted",
        24: "Cleared", 25: "Nothing to undo", 26: "Nothing to redo", 27: "Max 8 layers",
        28: "CC cleared", 29: "Note added", 69: "Layer reversed",
        70: "Undo: Note add", 71: "Undo: Reverse", 80: "Redo: Note add", 81: "Redo: Reverse"}
for _i, _e in enumerate(("Quantize", "Half", "Double", "Transpose", "CC", "Shift", "Note delete",
                         "Layer delete", "Clear", "Clear CC")):
    MSGS[30 + _i] = "Undo: " + _e
    MSGS[40 + _i] = "Redo: " + _e
for _n in range(1, 9):
    MSGS[50 + _n] = "Undo: layer %d" % _n
    MSGS[60 + _n] = "Redo: layer %d" % _n
CONFIRMS = {1: "Press again: CLEAR", 2: "Press again: DELETE LAYER", 3: "Press again: DELETE SLOT",
            4: "Press again: DELETE CC"}

HDR = struct.Struct("<8I8I8i2I8B")    # magic,seq,ver,loop_len,nlayers,bpb,state,mute ; n[8] ; transp[8] ; ncc,pad ; vel[8]
EV = struct.Struct("<IIBBBB")
CCENT = struct.Struct("<IBBBB")                        # seq, ch, cc, val, used
VIZ_CC_OFF = HDR.size + (8 * 4000 + 16384) * EV.size   # table of CC played by the loop
# Values the widget writes for the engine (UiIn in eka_roll.c): magic, seq, qmask, zbeat, redo, ccm[8],
# shift (ticks), ndel_layer, ndel_tick, ndel_pitch, ndel (counter), lmute_layer, lmute (counter), cc_sel, qswing,
# nadd_layer, nadd_tick, nadd_dur, nadd_pitch, nadd (counter), lrev_layer, lrev (counter).
# Zynthian's jalv ignores commands for notOnGUI ports, so these can't go through the controllers.
UIIN = struct.Struct("<IIiiI8IiIIIIIIIi7I")
UIIN_OFF = VIZ_CC_OFF + 4 + 32 * CCENT.size
UIIN_MAGIC = 0x55494E31
MAGIC = 0x4D4C5A31
PPQN = 960
try:
    from zynlibs.zynseq import zynseq as zynseq_mod
except Exception:
    zynseq_mod = None
EXPORT_STEPS_PER_BEAT = 4          # steps per beat in the exported pattern
EXPORT_USE_OFFSET = True           # keep exact note timing via an offset inside the step
CC_LANE = 0.74                      # fraction of the height kept for notes (the rest is the CC lane)
QGRID_TICKS = (0, 960, 480, 240, 120, 320, 160)   # Off, 1/4, 1/8, 1/16, 1/32, 1/8T, 1/16T
QGRID_NAMES = ("", "1/4", "1/8", "1/16", "1/32", "1/8T", "1/16T")
GRID_COLOR = "#3a8fd8"
# Edit page, Shift: each step of the knob moves the layer by the step picked on the slider
SHIFT_STEPS = ((960, "1/4"), (480, "1/8"), (240, "1/16"), (120, "1/32"), (60, "1/64"))
SHIFT_DEFAULT = 2                     # 1/16
SLOT_SEL = "#a8f0a8"                  # the selected slot: light green

# Undo/Redo on one knob: tap = Undo, bold press = Redo, long press = Zynthian controller options / MIDI learn.
# Open Roll widgets by processor id: the touch hook below is shared by all instances.
ROLL_WIDGETS = {}

DEBUG = False                                 # True: diagnostics in the Zynthian log (grep EKA-ROLL)


def dbg(msg, *args):
    if DEBUG:
        logging.warning("EKA-ROLL " + msg, *args)


def _flip(proc, sym):
    try:
        z = proc.controllers_dict[sym]
        old = z.value
        z.set_value(0 if float(z.value) >= 0.5 else 1)
        dbg("flip %s: %r -> %r", sym, old, z.value)
        return True
    except Exception as e:
        dbg("flip %s failed: %r", sym, e)
        return False


def _roll_undo_zctrl(zc):
    """The controller shows the Undo/Redo control of an Eka Roll instance -> its widget, else None."""
    z = getattr(zc, "zctrl", None)
    if z is None or getattr(z, "symbol", None) != "undo":
        return None
    return ROLL_WIDGETS.get(getattr(getattr(z, "processor", None), "id", None))


def _hook_control_cuia(ctl):
    """Knob pushes (encoder, and touch on newer Zynthian) go to the control screen's cuia_v5_zynpot_switch,
    which would open the controller options. Ask the Roll widget first when the knob is Undo/Redo."""
    if getattr(ctl.__dict__.get("cuia_v5_zynpot_switch"), "_eka_roll", False):
        return
    orig = getattr(ctl, "cuia_v5_zynpot_switch", None)

    def cuia_v5_zynpot_switch(params, ctl=ctl, orig=orig):
        try:
            zc = ctl.zgui_controllers[int(params[0])]
            dbg("knob push %r on %r", params, getattr(getattr(zc, "zctrl", None), "symbol", None))
            wdg = _roll_undo_zctrl(zc)
            if wdg is not None and wdg.cuia_v5_zynpot_switch(params):
                return True
        except Exception as e:
            logging.debug("Eka Roll knob hook: %s", e)
        return orig(params) if callable(orig) else False

    cuia_v5_zynpot_switch._eka_roll = True
    ctl.cuia_v5_zynpot_switch = cuia_v5_zynpot_switch
    par = getattr(ctl, "parent", None)
    if DEBUG and par is not None and callable(getattr(par, "cuia_v5_zynpot_switch", None)):
        porig = par.cuia_v5_zynpot_switch

        def parent_push(params, par=par, porig=porig):
            dbg("parent push %r, chain_shown %r", params, getattr(par, "chain_shown", None))
            return porig(params)
        par.cuia_v5_zynpot_switch = parent_push
    try:
        zg = zynthian_gui_config.zyngui
        dbg("hook on %s (orig %r); current screen %r -> %s", type(ctl).__name__, orig,
            getattr(zg, "current_screen", None), type(zg.get_current_screen_obj()).__name__)
    except Exception as e:
        dbg("hook info: %r", e)


def _hook_touch_release(zc):
    """Touch on the Undo/Redo knob. Zynthian toggles the knob on a short tap, which would leave it turned and
    so become a Redo after 0.5 s: make a short tap a quick turn-and-back (= Undo) instead.
    A bold touch: older Zynthian (oram) decides it here (= Redo), leaving a long touch (>= zynswitch_long_seconds)
    to Zynthian's controller options / MIDI learn; newer ones send bold/long through cuia_v5_zynpot_switch."""
    if getattr(zc, "_eka_roll_hook", False):
        return
    orig = getattr(zc, "cb_canvas_release", None)
    if not callable(orig):
        return

    def release(event, zc=zc, orig=orig):
        wdg = _roll_undo_zctrl(zc)
        try:
            if (wdg is not None and getattr(zc, "active_motion_axis", 0) == 0 and getattr(zc, "enabled", True)
                    and not wdg.zyngui_control.midi_learning):
                dts = None
                if getattr(zc, "canvas_push_ts", None):                      # oram
                    if zynthian_gui_config.enable_touch_controller_switches:
                        dts = (datetime.now() - zc.canvas_push_ts).total_seconds()
                elif getattr(zc, "canvas_push_event", None) is not None and getattr(zc, "press_id", None):
                    dts = (event.time - zc.canvas_push_event.time) / 1000.0   # vangelis
                if dts is not None and dts < zynthian_gui_config.zynswitch_bold_seconds:
                    if getattr(zc, "press_id", None):
                        zc.after_cancel(zc.press_id)
                        zc.press_id = None
                    zc.canvas_push_ts = None
                    zc.canvas_push_event = None
                    dbg("touch tap on Undo/Redo -> Undo")
                    wdg.undo()
                    return
                if (dts is not None and hasattr(zc, "canvas_push_ts")
                        and dts < getattr(zynthian_gui_config, "zynswitch_long_seconds", 2.0)):  # oram: bold touch
                    zc.canvas_push_ts = None
                    wdg.redo()
                    return
        except Exception as e:
            dbg("touch hook: %r", e)
        return orig(event)

    zc.bind("<ButtonRelease-1>", release)
    zc._eka_roll_release = release
    zc._eka_roll_hook = True


def dim(col, f):
    r, g, b = int(col[1:3], 16), int(col[3:5], 16), int(col[5:7], 16)
    return "#%02x%02x%02x" % (int(r * f), int(g * f), int(b * f))


def cc_value(st, d1, d2):
    typ = st & 0xF0
    if typ == 0xE0:
        return ((d2 << 7) | d1) / 16383.0
    if typ == 0xD0:
        return d1 / 127.0
    return d2 / 127.0


class zynthian_widget_eka_roll(zynthian_widget_base.zynthian_widget_base):

    def __init__(self, parent):
        super().__init__(parent)
        base = self.rows
        self.rows_normal = max(2, base // 2)
        self.rows_edit = min(max(base - 1, 2), self.rows_normal + 1)
        self.rows = self.rows_normal
        self.widget_canvas = tkinter.Canvas(
            self, highlightthickness=0, relief='flat',
            bg=zynthian_gui_config.color_bg)
        self.widget_canvas.grid(sticky='news')
        self.widget_canvas.bind("<ButtonPress-1>", self._on_click)
        self.widget_canvas.bind("<B1-Motion>", self._on_drag)
        self.widget_canvas.bind("<ButtonRelease-1>", self._on_release)
        self.last_msg = None
        self.toast = ""
        self.toast_until = 0.0
        self.mm = None
        self.mm_path = None
        self.cache_ver = -1
        self.data = None
        self.roll_key = None
        self.hits = []
        self.last_click = 0.0
        self.cc_seq = 0
        self._sync_n = 0
        self._roll = False
        self._rng = None
        self._geo = None
        self.qgrid_t = 0.0
        self.qgrid_last = None
        self._undo_since = None
        self.mmw = None
        self.mmw_path = None
        self._zb = None
        self._ccm = None
        self.mode = None
        self.edit_sel = 0
        self._last_layer = None
        self._last_elayer = None
        self.cc_sel = False
        self._last_lvel = None
        self._lvel_ver = -1
        self.shift_i = SHIFT_DEFAULT      # slider: step of one Shift knob click
        self.shift_ticks = 0              # pending shift of the Edit layer (sent to the engine, applied by Apply)
        self.shift_last = None            # last Shift knob value seen
        self.shift_show = False           # the slider is shown from the first turn until Apply
        self.ndel = None                  # note delete counter (UiIn)
        self.shift_geo = None             # slider: (x of the first step, spacing, y top, y bottom)
        self.shift_drag = False           # a finger is sliding on the slider
        self.qswing = 50                  # Quantize swing 50..75 %
        self.swing_geo = None             # slider on Quantize page: (xa, xb, ya, yb)
        self.swing_drag = False
        self.swing_tap_t = 0.0
        self.after(300, self._follow_tick)

    def set_processor(self, processor):
        super().set_processor(processor)
        ROLL_WIDGETS[getattr(processor, "id", None)] = self

    # ---------- Undo/Redo knob ----------
    UNDO_RETURN = 0.7          # s: the knob left turned (a Redo) is turned back to 0 by the widget

    def undo(self):
        """A quick turn-and-back of the Undo/Redo knob = Undo for the plugin."""
        if self._zset("undo", 1):
            dbg("undo pulse")
            self.after(80, lambda: self._zset("undo", 0))

    def _undo_return(self):
        v = self._zval("undo", 0)
        now = time.monotonic()
        if v < 0.5:
            self._undo_since = None
        elif self._undo_since is None:
            self._undo_since = now
        elif now - self._undo_since > self.UNDO_RETURN:
            self._undo_since = None
            dbg("undo knob back to 0")
            self._zset("undo", 0)

    def redo(self):
        self._ui_put(redo=True) or _flip(self.processor, "redo")     # the engine posts what was redone

    # ---------- values for the engine (shared memory) ----------
    def _open_mmw(self):
        """Writable view of the shared memory (only the UiIn block is written)."""
        if not self._open_mm():
            return None
        if self.mmw is not None and self.mmw_path == self.mm_path:
            return self.mmw
        try:
            if self.mmw is not None:
                self.mmw.close()
            with open(self.mm_path, "r+b") as f:
                mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_WRITE)
            if len(mm) < UIIN_OFF + UIIN.size:          # an older engine without the block
                mm.close()
                return None
            self.mmw, self.mmw_path = mm, self.mm_path
            return mm
        except Exception as e:
            dbg("shared memory for writing: %r", e)
            self.mmw = None
            return None

    def _ui_put(self, redo=False, ndel=None, lmute=None, nadd=None, lrev=None):
        """Write qmask / zbeat / ccm / shift (and +1 redo, note del/add, layer mute/reverse) for the engine.
        False if the block isn't there."""
        mm = self._open_mmw()
        if mm is None:
            return False
        try:
            cur = UIIN.unpack_from(mm, UIIN_OFF)
            if cur[0] != UIIN_MAGIC:
                cur = (UIIN_MAGIC, 0, 255, -1, 0) + (0,) * 8 + (0,) * 8 + (50,) + (0,) * 7
            qmask = int(round(self._zval("qmask", 255)))
            zb = self._zb if self._zb is not None else -1
            ccm = self._ccm if self._ccm is not None else list(cur[5:13])
            rcount = (cur[4] + 1) & 0xFFFFFFFF if redo else cur[4]
            nl, nt, np_, nc = cur[14:18]
            if ndel is not None:
                nl, nt, np_ = ndel
                nc = (nc + 1) & 0xFFFFFFFF
            ml, mc = cur[18:20]
            if lmute is not None:
                ml = int(lmute)
                mc = (mc + 1) & 0xFFFFFFFF
            al, at, ad, ap, ac = cur[22:27]
            if nadd is not None:
                al, at, ad, ap = nadd
                ac = (ac + 1) & 0xFFFFFFFF
            rl, rc = cur[27:29]
            if lrev is not None:
                rl = int(lrev)
                rc = (rc + 1) & 0xFFFFFFFF
            UIIN.pack_into(mm, UIIN_OFF, UIIN_MAGIC, (cur[1] + 1) & 0xFFFFFFFF, qmask, zb, rcount, *ccm,
                           int(self.shift_ticks), nl, nt, np_, nc, ml, mc, 1 if self.cc_sel else 0, int(self.qswing),
                           al, at, ad, ap, ac, rl, rc)
            return True
        except Exception as e:
            dbg("ui put: %r", e)
            return False

    def _dbg_watch(self):
        """Log every change of the command ports and the roll's run flag (who pressed what, when)."""
        vals = {}
        vals["zbeat"] = self._zb
        for sym in ("undo", "redo", "qapply", "qmask", "qgrid"):
            vals[sym] = self._zval(sym, None)
        vals["run"] = (self.monitors or {}).get("run")
        try:
            if self._open_mm():
                pad = HDR.unpack_from(self.mm, 0)[25]
                zb = ((pad >> 8) & 0xFF) - 16
                vals["engine"] = "qmask=%d zbeat=%s rolling=%d zs_stopped=%d stop_pending=%d" % (
                    pad & 0xFF, "beat" if zb > 0 else ("stop" if zb in (0, -2) else str(zb)), (pad >> 16) & 1, (pad >> 17) & 1, (pad >> 18) & 1)
        except Exception:
            pass
        vals["state"] = (self.monitors or {}).get("state")
        old = getattr(self, "_dbg_vals", None)
        if old is not None:
            ch = {k: (old.get(k), v) for k, v in vals.items() if old.get(k) != v}
            if ch:
                dbg("changed %r", ch)
        self._dbg_vals = vals

    def _dbg_bind(self):
        try:
            for zc in self.zyngui_control.zgui_controllers:
                if getattr(zc, "_eka_roll_dbg", False):
                    continue
                zc._eka_roll_dbg = True

                def press(ev, zc=zc):
                    zc._eka_t = time.monotonic()
                    dbg("touch press knob %d (%r)", zc.index, getattr(getattr(zc, "zctrl", None), "symbol", None))

                def release(ev, zc=zc):
                    dbg("touch release knob %d after %.2f s", zc.index, time.monotonic() - getattr(zc, "_eka_t", 0))
                zc.bind("<Button-1>", press, add="+")
                zc.bind("<ButtonRelease-1>", release, add="+")
        except Exception as e:
            dbg("dbg bind: %r", e)

    def _hook_controllers(self):
        if DEBUG:
            self._dbg_bind()
        try:
            _hook_control_cuia(self.zyngui_control)
            for zc in self.zyngui_control.zgui_controllers:
                _hook_touch_release(zc)
        except Exception:
            pass

    def switch(self, swi, t):
        """Classic layouts: the knob pushes are the 4 standard switches (zynpot2switch maps knob -> switch)."""
        try:
            z2s = list(getattr(zynthian_gui_config, "zynpot2switch", None) or [0, 1, 2, 3])
            dbg("switch %r %r (zynpot2switch %r)", swi, t, z2s)
            if swi not in z2s:
                return False
            return self.cuia_v5_zynpot_switch((z2s.index(swi), t))
        except Exception as e:
            dbg("switch failed: %r", e)
            return False

    def cuia_v5_zynpot_switch(self, params):
        """Encoder push on the Undo/Redo knob: short = Undo, bold = Redo, long = Zynthian options / MIDI learn."""
        try:
            i, t = int(params[0]), str(params[1]).upper()
            ctl = self.zyngui_control
            if ctl.midi_learning or ctl.mode != "control":
                dbg("widget push %r skipped: midi_learning=%r mode=%r", params, ctl.midi_learning, ctl.mode)
                return False
            if _roll_undo_zctrl(ctl.zgui_controllers[i]) is not self:
                return False
            if t == "S":
                self.undo()
                return True
            if t == "B":
                self.redo()
                return True
            return False
        except Exception:
            return False

    def on_size(self, event):
        if not super().on_size(event):
            return
        self.widget_canvas.grid(row=0, column=0, sticky='news')
        self.roll_key = None

    # ---------- helpers ----------
    def _font(self, h, div, mn):
        if self._roll:        # the Edit page is taller: scale back to the normal widget size
            h = int(h * self.rows_normal / float(max(1, self.rows_edit)))
        return (zynthian_gui_config.font_family, max(mn, h // div))

    def _page_symbols(self):
        try:
            return {z.symbol for z in self.zyngui_control.zcontrollers if z is not None}
        except Exception:
            return set()

    def _zval(self, sym, default):
        try:
            return float(self.processor.controllers_dict[sym].value)
        except Exception:
            return default

    def _zset(self, sym, value):
        try:
            self.processor.controllers_dict[sym].set_value(value)
            return True
        except Exception:
            return False

    def _set_rows(self, n):
        if n == self.rows:
            return
        self.rows = n
        try:
            name = "eka_roll#%s" % self.processor.id
            self.zyngui.after_idle(self.zyngui_control.display_widget, name)
        except Exception:
            pass

    def _shift_pick(self, x):
        xa, sp, _, _ = self.shift_geo
        self.shift_i = max(0, min(len(SHIFT_STEPS) - 1, int(round((x - xa) / sp))))

    def _swing_pick(self, x):
        xa, xb, _, _ = self.swing_geo
        f = max(0.0, min(1.0, (x - xa) / float(max(1, xb - xa))))
        self.qswing = 50 + int(round(f * 25))
        self._ui_put()

    def _on_click(self, event):
        g = self.shift_geo if self.shift_show and self.mode == "roll" else None
        if g and g[2] <= event.y <= g[3] and g[0] - g[1] / 2 <= event.x <= g[0] + g[1] * (len(SHIFT_STEPS) - 0.5):
            self.shift_drag = True               # the slider: the step follows the finger
            self._shift_pick(event.x)
            self.refresh_gui()
            return
        sg = self.swing_geo if self.mode == "quant" else None
        if sg and sg[2] <= event.y <= sg[3] and sg[0] - 12 <= event.x <= sg[1] + 12:
            now = time.monotonic()
            if now - self.swing_tap_t < 0.35:
                self.qswing = 50
                self._ui_put()
                self.swing_tap_t = 0.0
            else:
                self.swing_tap_t = now
                self.swing_drag = True
                self._swing_pick(event.x)
            self.refresh_gui()
            return
        now = time.monotonic()
        if now - self.last_click < 0.25:
            return
        for (x0, y0, x1, y1, kind, i) in self.hits:
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                self.last_click = now
                if kind == "q":
                    mask = int(self._zval("qmask", 255))
                    ok = self._zset("qmask", mask ^ (1 << i))
                    dbg("qmask tap layer %d: %d -> %d (set %r, now %r)", i + 1, mask, mask ^ (1 << i), ok,
                        self._zval("qmask", None))
                elif kind == "s":
                    self._zset("sslot", i + 1)
                elif kind == "rev":
                    self._ui_put(lrev=self.edit_sel)
                elif kind == "cc":
                    if self.cc_sel:
                        self._ui_put(lmute=8)
                    else:
                        self.cc_sel = True
                        self._ui_put()
                elif kind == "l":
                    cur_sel = int(round(self._zval("elayer" if self.mode == "roll" else "layer", 1))) - 1
                    nl = int((self.monitors or {}).get("layers", 0))
                    if nl > 0:
                        cur_sel = min(cur_sel, nl - 1)
                    if self.cc_sel:
                        self.cc_sel = False
                        self._zset("layer", i + 1)
                        self._zset("elayer", i + 1)
                        self._last_layer = i + 1
                        self._last_elayer = i + 1
                        self._sync_lvel_for(i)
                        self._ui_put()
                    elif i == cur_sel:
                        self._ui_put(lmute=i)
                    else:
                        self._zset("layer", i + 1)
                        self._zset("elayer", i + 1)
                        self._last_layer = i + 1
                        self._last_elayer = i + 1
                        self._sync_lvel_for(i)
                        if self.shift_ticks or self.shift_show:
                            self._shift_reset()
                        if self._zval("transp", 0) != 0:
                            self._zset("transp", 0)
                return
        if self.mode == "roll":
            note = self._note_at(event.x, event.y)
            if note is not None:
                self.last_click = now
                self._ui_put(ndel=note)
            else:
                cell = self._cell_at(event.x, event.y)
                if cell is not None:
                    self.last_click = now
                    self._ui_put(nadd=cell)

    def _on_drag(self, event):
        if self.shift_drag and self.shift_geo:
            i = self.shift_i
            self._shift_pick(event.x)
            if i != self.shift_i:
                self.refresh_gui()
        elif self.swing_drag and self.swing_geo:
            old = self.qswing
            self._swing_pick(event.x)
            if old != self.qswing:
                self.refresh_gui()

    def _on_release(self, event):
        self.shift_drag = False
        self.swing_drag = False

    def _note_at(self, x, y, tol=14):
        """Edit page: the note of the selected layer nearest to a tap (layer, tick, pitch), or None."""
        d, geo, sel = self.data, self._geo, self.edit_sel
        if not d or not geo or not (0 <= sel < len(d["layers"])):
            return None
        x0, y0, ny1, w, L, lo, hi, rh = geo
        if not (x0 - tol <= x <= x0 + w + tol and y0 - tol <= y <= ny1 + tol):
            return None
        best, best_d = None, tol + 1
        tr = d["transp"][sel]
        for (t, du, p) in d["layers"][sel]:
            q = p + tr
            if not lo <= q <= hi:
                continue
            ya = ny1 - (q - lo + 1) * rh
            yb = ya + max(2.0, rh - 1)
            parts = [(t, min(du, L - t))]
            if t + du > L:
                parts.append((0, t + du - L))
            for (a, ln) in parts:
                xa = x0 + w * a / L
                xb = max(x0 + w * (a + ln) / L, xa + 2)
                dx = max(xa - x, 0, x - xb)
                dy = max(ya - y, 0, y - yb)
                dist = max(dx, dy)
                if dist < best_d:
                    best, best_d = (sel, t, p), dist
        return best

    def _cell_at(self, x, y):
        """Edit page: tap on an empty piano roll cell -> (layer, tick, dur, pitch) quantized to Grid (or 1/16)."""
        d, geo, sel = self.data, self._geo, self.edit_sel
        if not d or not geo or d.get("loop_len", 0) <= 0 or not (0 <= sel < len(d["layers"])):
            return None
        x0, y0, ny1, w, L, lo, hi, rh = geo
        if not (x0 <= x <= x0 + w and y0 <= y <= ny1):
            return None
        g = max(0, min(len(QGRID_TICKS) - 1, int(round(self._zval("qgrid", 0)))))
        step = QGRID_TICKS[g] if g > 0 else 240
        raw_t = (x - x0) * L / float(max(1, w))
        tick = (int(raw_t // step) * step) % L
        dur = min(step, max(1, L - 1))
        q = lo + int((ny1 - y) / max(0.5, rh))
        pitch = max(0, min(127, q - d["transp"][sel]))
        return (sel, int(tick), int(dur), int(pitch))

    # ---------- Shift (Edit page) ----------
    def _shift_follow(self):
        """Every click of the Shift knob adds one slider step to the pending shift."""
        v = int(round(self._zval("shift", 0)))
        if self.shift_last is None:
            self.shift_last = v
        elif v != self.shift_last:
            self.shift_ticks += (v - self.shift_last) * SHIFT_STEPS[self.shift_i][0]
            self.shift_last = v
            self.shift_show = True
            self._ui_put()

    def _shift_reset(self):
        self.shift_ticks = 0
        self.shift_show = False
        self.shift_last = 0
        self._zset("shift", 0)
        self._ui_put()

    @staticmethod
    def _shift_text(ticks):
        """Pending shift as a note value: +3/16, -1/4, 0"""
        n = int(round(ticks / 60.0))              # in 1/64
        if n == 0:
            return "0"
        num, den = abs(n), 64
        while den > 4 and num % 2 == 0:
            num, den = num // 2, den // 2
        return "%s%d/%d" % ("+" if n > 0 else "-", num, den)

    def _draw_shift(self, w, h, fh):
        """Slider under the layer label: the step of one Shift knob click (1/4 ... 1/64); slide a finger on it."""
        c = self.widget_canvas
        n = len(SHIFT_STEPS)
        xa, xb = int(w * 0.24), int(w * 0.76)
        yl, yc = int(h * 0.135), int(h * 0.205)
        sp = (xb - xa) / float(n - 1)
        r = max(4, int(h * 0.028))
        col = LAYER_COLORS[max(self.edit_sel, 0) % 8]
        c.create_line(xa, yc, xb, yc, fill="#707070", width=2, tags="dyn")
        small = self._font(h, 22, 7)
        for i, (_, name) in enumerate(SHIFT_STEPS):
            x = xa + sp * i
            on = i == self.shift_i
            c.create_text(x, yl, text=name, anchor="n", tags="dyn", font=small,
                          fill=("#ffffff" if on else "#9a9a9a"))
            if on:
                c.create_oval(x - r, yc - r, x + r, yc + r, fill=col, outline="#ffffff", tags="dyn")
            else:
                c.create_line(x, yc - r // 2, x, yc + r // 2, fill="#9a9a9a", tags="dyn")
        self.shift_geo = (xa, sp, int(h * 0.10), int(h * 0.245))
        c.create_text(8, yc, anchor="w", text="Shift", fill="#9a9a9a", tags="dyn", font=small)
        c.create_text(w - 8, yc, anchor="e", text=self._shift_text(self.shift_ticks), fill="#ffffff",
                      tags="dyn", font=fh)

    def _open_mm(self):
        path = None
        try:
            pid = self.processor.engine.proc.pid
            path = "/dev/shm/eka_roll_%d" % pid
        except Exception:
            files = glob.glob("/dev/shm/eka_roll_*")
            if len(files) == 1:
                path = files[0]
        if not path or not os.path.exists(path):
            return False
        if path == self.mm_path and self.mm:
            return True
        try:
            if self.mm:
                self.mm.close()
            with open(path, "rb") as f:
                self.mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            self.mm_path = path
            self.cache_ver = -1
            return True
        except Exception:
            self.mm = None
            return False

    def _read(self):
        if not self._open_mm():
            return False
        mm = self.mm
        for _ in range(3):
            h = HDR.unpack_from(mm, 0)
            if h[0] != MAGIC or (h[1] & 1):
                continue
            seq, ver = h[1], h[2]
            if ver == self.cache_ver and self.data is not None:
                return True
            nl = min(h[4], 8)
            ns = list(h[8:16])
            ncc = min(h[24], 16384)
            total = sum(ns[:nl])
            raw = mm[HDR.size:HDR.size + (total + ncc) * EV.size]
            if HDR.unpack_from(mm, 0)[1] != seq:
                continue
            layers, ccs, fnotes, opens, off = [], [], [], [], 0
            for i in range(nl):
                chunk = raw[off * EV.size:(off + ns[i]) * EV.size]
                notes, fl = [], []
                for (t, d, st, p, v, _) in EV.iter_unpack(chunk):
                    typ = st & 0xF0
                    if typ == 0x90 and d > 0:
                        notes.append((t, d, p))
                        fl.append((t, d, st, p, v))
                    elif typ == 0x90 and v > 0:                       # still sounding (being recorded)
                        opens.append((i, t, p))
                    elif typ in (0xB0, 0xA0, 0xD0, 0xE0):          # old layers could contain CC
                        ccs.append((t, st, p, v))
                layers.append(notes)
                fnotes.append(fl)
                off += ns[i]
            chunk = raw[total * EV.size:(total + ncc) * EV.size]
            for (t, d, st, p, v, _) in EV.iter_unpack(chunk):
                ccs.append((t, st, p, v))
            if DEBUG:
                # per layer: note count, a checksum of all (start, length, pitch), the first notes as start+length
                dbg("loop data v%d: %s", ver, " | ".join(
                    "L%d n%d #%04x %s" % (i + 1, len(lay), hash(tuple(lay)) & 0xFFFF,
                                          ["%d+%d" % (t, du) for (t, du, p) in lay[:4]])
                    for i, lay in enumerate(layers)))
            self.data = {"loop_len": h[3], "bpb": h[5] or 4, "mute": h[7],
                         "transp": list(h[16:24]), "vel": [v if 25 <= v <= 200 else 100 for v in h[26:34]],
                         "layers": layers, "ccs": ccs, "fnotes": fnotes,
                         "opens": opens}
            self.cache_ver = ver
            return True
        return False

    # ---------- piano roll + CC ----------
    def _draw_swing(self, w, h, fh):
        """Swing slider at the bottom of the Quantize page (50..75 %, double-tap = 50 %)."""
        c = self.widget_canvas
        xa, xb = int(w * 0.22), int(w * 0.78)
        yc = int(h * 0.90)
        r = max(4, int(h * 0.028))
        small = self._font(h, 20, 7)
        c.create_line(xa, yc, xb, yc, fill="#707070", width=2, tags="dyn")
        x = xa + (xb - xa) * (self.qswing - 50) / 25.0
        col = GRID_COLOR if self.qswing > 50 else "#9a9a9a"
        c.create_line(xa, yc, x, yc, fill=col, width=3, tags="dyn")
        c.create_oval(x - r, yc - r, x + r, yc + r, fill=col, outline="#ffffff", tags="dyn")
        self.swing_geo = (xa, xb, int(h * 0.84), int(h * 0.96))
        c.create_text(8, yc, anchor="w", text="Swing", fill="#9a9a9a", tags="dyn", font=small)
        c.create_text(w - 8, yc, anchor="e", text="%d%%" % self.qswing,
                      fill=("#ffffff" if self.qswing > 50 else "#9a9a9a"), tags="dyn", font=fh)

    def _draw_roll(self, x0, y0, x1, y1, sel, pend, h, L, recording, hl=None, grid=0, grid_hot=False, psh=0, swing=50):
        """hl: bit mask of the layers drawn bright (default: the selected one); grid: Quantize grid in ticks"""
        c = self.widget_canvas
        c.delete("roll")
        self._geo = None
        d = self.data or {"bpb": 4, "layers": [], "ccs": [], "transp": [0] * 8, "mute": 0, "opens": []}
        fam = zynthian_gui_config.font_family
        if L <= 0:
            return
        bar = d["bpb"] * PPQN
        w = x1 - x0
        has_cc = bool(d["ccs"])
        ny1 = y0 + int((y1 - y0) * CC_LANE) if has_cc else y1       # bottom of the notes area
        cy0, cy1 = ny1 + 4, y1                                        # CC lane

        pitches = []
        for i, notes in enumerate(d["layers"]):
            cur = d["transp"][i]
            for (t, du, p) in notes:
                pitches.append(p + cur)
                if i == sel and pend:
                    pitches.append(p + cur + pend)
        for (i, t, p) in d.get("opens", []):
            pitches.append(p + d["transp"][i])
        if pitches:
            lo, hi = max(0, min(pitches) - 1), min(127, max(pitches) + 1)
        else:
            lo, hi = 55, 67
        if hi - lo < 11:
            mid = (hi + lo) // 2
            lo, hi = mid - 6, mid + 6
        if recording and self._rng:              # while recording the range only grows (no jumps)
            lo, hi = min(lo, self._rng[0]), max(hi, self._rng[1])
        self._rng = (lo, hi) if recording else None
        span = hi - lo + 1
        rh = (ny1 - y0) / float(span)

        tick = 0
        bar_no = 1
        while tick < L:
            x = x0 + w * tick / L
            major = (tick % bar == 0)
            c.create_line(x, y0, x, y1, fill=("#6a6a6a" if major else "#2a2a2a"), tags="roll")
            if major and w / max(1, L / bar) > 18:
                c.create_text(x + 2, y0, anchor="nw", text=str(bar_no), fill="#9a9a9a", tags="roll",
                              font=(fam, 7))
                bar_no += 1
            tick += PPQN
        if grid and w * grid / float(L) >= 3:                       # Quantize grid (with swing on odd steps)
            gcol = GRID_COLOR if grid_hot else dim(GRID_COLOR, 0.6)
            sw_off = ((swing - 50) / 50.0) * grid
            idx = 0
            while idx * grid < L:
                tk = idx * grid + (sw_off if (idx & 1) else 0.0)
                if 0 < tk < L and (tk % PPQN or (idx & 1 and sw_off)):
                    x = x0 + w * tk / L
                    c.create_line(x, y0, x, ny1, fill=gcol, tags="roll")
                idx += 1
            tick = 0
            while tick < L:                                            # beats on the grid also get its colour
                x = x0 + w * tick / L
                if tick % bar:
                    c.create_line(x, y0, x, ny1, fill=gcol, width=(2 if grid_hot else 1), tags="roll")
                tick += PPQN
        c.create_rectangle(x0, y0, x1, ny1, outline="#555555", tags="roll")
        self._geo = (x0, y0, ny1, w, L, lo, hi, rh)
        if has_cc:
            c.create_rectangle(x0, cy0, x1, cy1, outline="#555555", tags="roll")
            c.create_text(x0 + 3, cy0 + 1, anchor="nw", text="CC", fill="#808080", tags="roll", font=(fam, 7))

        def rect(t, du, p, color, outline=False):
            y = ny1 - (p - lo + 1) * rh
            hgt = max(2.0, rh - 1)
            parts = [(t, min(du, L - t))]
            if t + du > L:
                parts.append((0, t + du - L))
            for (a, ln) in parts:
                xa = x0 + w * a / L
                xb = x0 + w * (a + ln) / L
                if outline:
                    c.create_rectangle(xa, y, max(xb, xa + 2), y + hgt, outline=color, tags="roll")
                else:
                    c.create_rectangle(xa, y, max(xb, xa + 2), y + hgt, fill=color, width=0, tags="roll")

        # CC: each controller in its own colour (step line + semi-transparent hatching)
        if has_cc:
            cc_muted = bool((d["mute"] >> 8) & 1)
            curves = {}
            for (t, st, p, v) in d["ccs"]:
                typ = st & 0xF0
                key = (st, p if typ in (0xB0, 0xA0) else 0)
                curves.setdefault(key, []).append((min(t, L), cc_value(st, p, v)))
            for idx, key in enumerate(sorted(curves)):
                ev = sorted(curves[key])
                if len(ev) > 600:
                    ev = ev[::len(ev) // 600 + 1]
                col = "#505050" if cc_muted else LAYER_COLORS[idx % 8]
                pts = [x0, cy1 - ev[-1][1] * (cy1 - cy0)]
                for (t, v) in ev:
                    x = x0 + w * t / L
                    yv = cy1 - v * (cy1 - cy0)
                    pts += [x, pts[-1], x, yv]
                pts += [x1, pts[-1]]
                c.create_polygon(*(pts + [x1, cy1, x0, cy1]), fill=col, stipple="gray25",
                                 outline="", tags="roll")
                c.create_line(*pts, fill=col, width=1, tags="roll")

        # notes
        total = sum(len(n) for n in d["layers"])
        step = max(1, total // 1500)
        if hl is None:
            hl = (1 << sel) if sel >= 0 else 0
        order = [i for i in range(len(d["layers"])) if not (hl >> i) & 1] + \
                [i for i in range(len(d["layers"])) if (hl >> i) & 1]
        for i in order:
            muted = (d["mute"] >> i) & 1
            base = LAYER_COLORS[i % 8]
            if muted:
                col = "#505050"
            elif (hl >> i) & 1:
                col = base
            else:
                col = dim(base, 0.55)
            cur = d["transp"][i]
            notes = d["layers"][i]
            for k in range(0, len(notes), step):
                t, du, p = notes[k]
                q = p + cur
                if lo <= q <= hi:
                    rect(t, du, q, col)
                if i == sel and (pend or psh):
                    g = q + pend
                    if lo <= g <= hi:
                        rect((t + psh) % L, du, g, "#ffffff", outline=True)

    # ---------- export: .mid + sequencer pattern ----------
    def _toast(self, text, secs=3.0):
        self.toast = text
        self.toast_until = time.monotonic() + secs

    @staticmethod
    def _vlq(n):
        out = [n & 0x7F]
        n >>= 7
        while n:
            out.append((n & 0x7F) | 0x80)
            n >>= 7
        return bytes(reversed(out))

    def _write_smf(self, notes, ccs, L, bpm, bpb):
        ev = []
        for (t, du, ch, p, v) in notes:
            t = int(t) % L if L > 0 else max(0, int(t))
            end = min(t + max(1, int(du)), L)
            if end <= t:
                end = min(t + 1, L)
            ev.append((t, 1, bytes([0x90 | ch, p, v])))
            ev.append((end, 0, bytes([0x80 | ch, p, 0])))
        for (t, st, d1, d2) in ccs:
            t = int(t) % L if L > 0 else max(0, int(t))
            if (st & 0xF0) in (0xC0, 0xD0):
                ev.append((t, 1, bytes([st, d1])))
            else:
                ev.append((t, 1, bytes([st, d1, d2])))
        ev.sort(key=lambda e: (e[0], e[1]))
        tr = bytearray()
        tempo = int(60000000.0 / max(20.0, bpm))
        tr += b"\x00\xff\x51\x03" + tempo.to_bytes(3, "big")
        tr += b"\x00\xff\x58\x04" + bytes([max(1, min(bpb, 16)), 2, 24, 8])
        name = b"Eka Roll"
        tr += b"\x00\xff\x03" + bytes([len(name)]) + name
        last = 0
        for (t, _, data) in ev:
            tr += self._vlq(t - last) + data
            last = t
        tr += self._vlq(max(0, L - last)) + b"\xff\x2f\x00"
        base = os.environ.get("ZYNTHIAN_MY_DATA_DIR", "/zynthian/zynthian-my-data")
        d = os.path.join(base, "capture")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, time.strftime("eka_roll_%Y%m%d_%H%M%S.mid"))
        with open(path, "wb") as f:
            f.write(b"MThd" + struct.pack(">IHHH", 6, 0, 1, PPQN))
            f.write(b"MTrk" + struct.pack(">I", len(tr)) + bytes(tr))
        return path

    @staticmethod
    def _is_playing(state):
        names = []
        if zynseq_mod:
            for n in ("SEQ_PLAYING", "SEQ_STARTING", "SEQ_STOPPING", "SEQ_RESTARTING"):
                v = getattr(zynseq_mod, n, None)
                if v is not None:
                    names.append(v)
        if names:
            return state in names
        stopped = getattr(zynseq_mod, "SEQ_STOPPED", 0) if zynseq_mod else 0
        return state != stopped

    def _write_pattern(self, notes, ccs, L, bpb, chan):
        zs = self.zyngui.state_manager.zynseq
        lib = zs.libseq
        scene, phrase = zs.scene, zs.phrase
        # 1. what is currently in this chain's cell (phrase x channel)
        try:
            cell_pat = int(lib.getPattern(scene, phrase, chan, 0, 0))
        except Exception:
            cell_pat = -1
        try:
            playing = self._is_playing(lib.getPlayState(scene, phrase, chan))
        except Exception:
            playing = False
        assign = False
        if playing and cell_pat >= 1:
            target = cell_pat                       # overwrite the playing pattern
        else:
            target = None
            for n in range(1, 1000):                # first empty pattern
                try:
                    empty = zs.is_pattern_empty(n)
                except Exception:
                    empty = lib.isPatternEmpty(n)
                if empty:
                    target = n
                    break
            if target is None:
                raise RuntimeError("no free pattern")
            assign = not (cell_pat >= 1)           # a free cell gets the new pattern
        # 2. fill the pattern
        lib.selectPattern(target)
        lib.clearPattern(target)
        spb = EXPORT_STEPS_PER_BEAT
        lib.setStepsPerBeat(spb)
        beats = max(1, int(round(L / float(PPQN))))
        lib.setBeatsInPattern(target, beats)
        step_ticks = PPQN / float(spb)
        nsteps = beats * spb
        for (t, du, ch, p, v) in notes:
            pos = t / step_ticks
            if EXPORT_USE_OFFSET:
                step = int(pos)
                off = pos - step
                if off < 0.03:
                    off = 0.0
                elif off > 0.97:
                    step += 1
                    off = 0.0
            else:
                step = int(round(pos))
                off = 0.0
            lib.addNote(step % nsteps, p, max(1, min(127, v)), max(0.1, du / step_ticks), off)
        # CC: turn the knob movement into smooth per-step segments
        streams = {}
        for (t, st, d1, d2) in ccs:
            if (st & 0xF0) == 0xB0:
                streams.setdefault(d1, []).append((t, d2))
        for cc, evs in streams.items():
            evs.sort()
            segs, seg = [], [evs[0]]
            for e in evs[1:]:
                if e[0] - seg[-1][0] > step_ticks * 2.5:      # pause: a new knob movement
                    segs.append(seg)
                    seg = [e]
                else:
                    seg.append(e)
            segs.append(seg)
            for seg in segs:
                times = [e[0] for e in seg]

                def val_at(tk, seg=seg, times=times):
                    if tk <= times[0]:
                        return seg[0][1]
                    if tk >= times[-1]:
                        return seg[-1][1]
                    i = bisect.bisect_left(times, tk)
                    t0, v0 = seg[i - 1]
                    t1, v1 = seg[i]
                    return v0 if t1 == t0 else v0 + (v1 - v0) * (tk - t0) / float(t1 - t0)

                s0 = int(times[0] // step_ticks)
                s1 = int(times[-1] // step_ticks)
                for sidx in range(s0, s1 + 1):
                    va = int(round(val_at(sidx * step_ticks)))
                    vb = int(round(val_at((sidx + 1) * step_ticks)))
                    lib.addControl(sidx % nsteps, cc, max(0, min(127, va)), max(0, min(127, vb)), 1, 0)
        # 3. assign to the cell if it was free
        if assign:
            try:
                lib.setChannel(scene, phrase, chan, 0, chan)
            except Exception:
                pass
            lib.addPattern(scene, phrase, chan, 0, 0, target)
        return target

    def _export(self, m):
        self.cache_ver = -1
        ok = self._read()
        d = self.data
        if not ok or not d or d["loop_len"] <= 0:
            self._toast("Export: no loop data")
            return
        L, bpb = d["loop_len"], d["bpb"]
        notes = []
        vels = d.get("vel") or [100] * 8
        for i, lay in enumerate(d["fnotes"]):
            if (d["mute"] >> i) & 1:
                continue
            tr = d["transp"][i]
            lv = vels[i] if i < len(vels) else 100
            for (t, du, st, p, v) in lay:
                nv = max(1, min(127, (v * lv + 50) // 100))
                notes.append((t, du, st & 0x0F, max(0, min(127, p + tr)), nv))
        ccs = [] if ((d["mute"] >> 8) & 1) else sorted(d["ccs"])
        try:
            chan = int(self.processor.midi_chan)
        except Exception:
            chan = notes[0][2] if notes else 0
        mid_ok, pat = False, None
        try:
            path = self._write_smf(notes, ccs, L, float(m.get("bpm", 120.0)), bpb)
            logging.info("Eka Roll: exported %s", path)
            mid_ok = True
        except Exception as e:
            logging.error("Eka Roll: MID export failed => %s", e)
        try:
            pat = self._write_pattern(notes, ccs, L, bpb, chan)
        except Exception as e:
            logging.error("Eka Roll: pattern export failed => %s", e)
        if mid_ok and pat is not None:
            self._toast("Exported: MID + pattern %s" % pat)
        elif mid_ok:
            self._toast("MID saved, pattern failed (see log)")
        elif pat is not None:
            self._toast("Pattern %s written, MID failed" % pat)
        else:
            self._toast("Export failed (see log)")

    # ---------- main loop ----------
    # ---------- CC follower: play the loop's CC into Zynthian's MIDI-learn bindings ----------
    @staticmethod
    def _chain_id_of(proc):
        cid = getattr(proc, "chain_id", None)
        if cid is None:
            try:
                cid = proc.chain.chain_id
            except Exception:
                cid = None
        return cid

    def _own_bound_ccs(self):
        """CC numbers bound (MIDI-learn) to this looper's own controls."""
        cm = self.zyngui.state_manager.chain_manager
        cid = self._chain_id_of(self.processor)
        pid = getattr(self.processor, "id", None)
        ccs = set()
        if cid is None:
            return ccs
        for k, zl in cm.chain_midi_cc_binding.items():
            if (k >> 16) == cid:
                for z in zl:
                    if getattr(z.processor, "id", None) == pid:
                        ccs.add(k & 0xFF)
        for k, zl in cm.absolute_midi_cc_binding.items():
            for z in zl:
                if getattr(z.processor, "id", None) == pid:
                    ccs.add(k & 0xFF)
        return ccs

    def _sync_cc_ignore(self):
        masks = [0] * 8
        for cc in self._own_bound_ccs():
            masks[(cc >> 4) & 7] |= 1 << (cc & 15)
        self._ccm = masks

    def _inject_cc(self, ch, cc, val):
        cm = self.zyngui.state_manager.chain_manager
        cid = self._chain_id_of(self.processor)
        if cid is None:
            return
        key_low = (ch << 8) | cc
        zctrls = []
        for k in ((cid << 16) | key_low, (cid << 16) | (0xFF << 8) | cc):
            zctrls += list(cm.chain_midi_cc_binding.get(k, []))
        for k, zl in cm.absolute_midi_cc_binding.items():
            if (k & 0xFFFF) == key_low:
                for z in zl:
                    if self._chain_id_of(z.processor) == cid:
                        zctrls.append(z)
        seen = set()
        for z in zctrls:
            if id(z) in seen:
                continue
            seen.add(id(z))
            try:
                if z.processor.id == self.processor.id:
                    continue                      # never drive the looper's own controls from recorded CC
            except Exception:
                pass
            z.midi_control_change(val)

    def _follow_cc(self):
        if not self._open_mm():
            return
        mm = self.mm
        gseq = struct.unpack_from("<I", mm, VIZ_CC_OFF)[0]
        if gseq < self.cc_seq:
            self.cc_seq = 0
        if gseq == self.cc_seq:
            return
        ents = []
        for i in range(32):
            seq, ch, cc, val, used = CCENT.unpack_from(mm, VIZ_CC_OFF + 4 + i * CCENT.size)
            if used and seq > self.cc_seq:
                ents.append((seq, ch, cc, val))
        self.cc_seq = gseq
        for (seq, ch, cc, val) in sorted(ents):
            self._inject_cc(ch, cc, val)

    def _sync_zynseq(self):
        """zynseq beat / state -> the zbeat port (0 = zynseq stopped, 1..16 = current beat).
        Zynseq may stop or restart scenes while the JACK transport keeps rolling; the plugin can't see that."""
        try:
            lib = self.zyngui.state_manager.zynseq.libseq
            st = self._zs_state(lib)
            beat = int(lib.getBeat())
        except Exception as e:
            if not getattr(self, "_dbg_zs_err", False):
                self._dbg_zs_err = True
                dbg("zynseq read failed: %r", e)
            return
        if st != getattr(self, "_dbg_zs_st", None):
            self._dbg_zs_st = st
            dbg("zynseq state %d beat %d, zbeat %r, roll run %r", st, beat, self._zb,
                (self.monitors or {}).get("run"))
        if st == 1 and 1 <= beat <= 16:          # PLAYING
            z = beat
        elif st in (0, 3, 5):                    # STOPPED, STOPPING (zynseq is already silent):
            z = 0 if int(time.monotonic() * 2) % 2 == 0 else -2      # 0 / -2 alternating = "still stopped"
        else:                                    # STARTING: wait for the first beat
            return
        self._zb = z

    _zs_fn = None

    @classmethod
    def _zs_state(cls, lib):
        """zynseq's local transport state (0 stopped, 1 playing, 2 starting, 3 stopping). getTransportState is
        exported without extern "C" in some builds (vangelis-2610), so try the C++ name, then the global."""
        if cls._zs_fn is None:
            for name in ("getTransportState", "_Z17getTransportStatev"):
                try:
                    f = lib[name]
                    f.restype = ctypes.c_uint8
                    f.argtypes = []
                    cls._zs_fn = f
                    break
                except Exception:
                    pass
            if cls._zs_fn is None:
                var = ctypes.c_uint8.in_dll(lib, "g_nTransportState")
                cls._zs_fn = lambda: var.value
        return int(cls._zs_fn())

    def _follow_tick(self):
        try:
            if DEBUG:
                self._dbg_watch()
            self._sync_zynseq()
            self._ui_put()
            self._undo_return()
            self._follow_cc()
            self._sync_n += 1
            if self._sync_n >= 15:
                self._sync_n = 0
                self._sync_cc_ignore()
        except Exception as e:
            logging.debug("Eka Roll CC follower: %s", e)
        self.after(33, self._follow_tick)

    def _sync_lvel_for(self, idx):
        d = self.data
        if d and 0 <= idx < len(d.get("vel", [])):
            v = d["vel"][idx]
            if int(round(self._zval("lvel", 100))) != v:
                self._zset("lvel", v)
            self._last_lvel = v

    def _draw_strip(self, w, h, nl, mask, sel, quant=False, qmask=255):
        c = self.widget_canvas
        has_cc = bool((self.data or {}).get("ccs"))
        ncols = 8 if quant else 9
        lw = (w - 16 - (ncols - 1) * 4) // ncols
        ya, yb = int(h * 0.14), int(h * 0.21)
        for i in range(8):
            x = 8 + i * (lw + 4)
            lc = LAYER_COLORS[i]
            if i < nl:
                filled = bool((qmask >> i) & 1) if quant else not ((mask >> i) & 1)
                is_sel = (i == sel) and not self.cc_sel and not quant
                c.create_rectangle(x, ya, x + lw, yb, tags="dyn",
                                   outline=("#ffffff" if is_sel else lc),
                                   width=(3 if is_sel else 1),
                                   fill=(lc if filled else ""))
                if lw >= 18 and yb - ya >= 10:
                    c.create_text(x + lw // 2, (ya + yb) // 2, text=str(i + 1), tags="dyn",
                                  fill=("#000000" if filled else lc), font=self._font(h, 22, 7))
                self.hits.append((x, ya - 6, x + lw, yb + 6, "q" if quant else "l", i))
            else:
                c.create_rectangle(x, ya, x + lw, yb, outline="#303030", tags="dyn")
        if not quant:
            x = 8 + 8 * (lw + 4)
            cc_col = "#22b8cf"
            if has_cc:
                filled = not bool((mask >> 8) & 1)
                c.create_rectangle(x, ya, x + lw, yb, tags="dyn",
                                   outline=("#ffffff" if self.cc_sel else cc_col),
                                   width=(3 if self.cc_sel else 1),
                                   fill=(cc_col if filled else ""))
                if lw >= 18 and yb - ya >= 10:
                    c.create_text(x + lw // 2, (ya + yb) // 2, text="CC", tags="dyn",
                                  fill=("#000000" if filled else cc_col), font=self._font(h, 22, 7))
                self.hits.append((x, ya - 6, x + lw, yb + 6, "cc", 0))
            else:
                c.create_rectangle(x, ya, x + lw, yb, outline="#303030", tags="dyn")
                if lw >= 18 and yb - ya >= 10:
                    c.create_text(x + lw // 2, (ya + yb) // 2, text="CC", tags="dyn",
                                  fill="#505050", font=self._font(h, 22, 7))

    def refresh_gui(self):
        m = self.monitors or {}
        c = self.widget_canvas
        c.delete("dyn")
        w, h = max(self.width, 40), max(self.height, 40)
        fam = zynthian_gui_config.font_family
        now = time.monotonic()

        st = int(m.get("state", 0))
        if st < 0 or st > 7:
            st = 0
        run = int(m.get("run", 0))
        bars = m.get("bars", 0.0)
        pos = min(max(m.get("pos", 0.0), 0.0), 1.0)
        nl = int(m.get("layers", 0))
        mask = int(m.get("mute", 0))
        conf = int(m.get("confirm", 0))
        bpm = m.get("bpm", 0.0)
        beat = m.get("beat", 0.0)
        slots = int(m.get("slots", 0))
        msg = int(m.get("msg", 0))

        if self.last_msg is None:
            self.last_msg = msg
        elif msg != self.last_msg:
            self.last_msg = msg
            code = msg % 100
            if code in MSGS:
                self.toast = MSGS[code]
                self.toast_until = now + 2.0
            if code in (16, 22):
                self._zset("transp", 0)
            if code in (16, 18, 21, 22):                      # Apply done: the slider goes away
                self._shift_reset()
            if code == 19:
                self._export(m)

        blink = int(now * 4) % 2 == 0
        col = COLORS[st]
        if st in (1, 3, 7) and not blink:
            col = "#4a4a4a"
        if not run and st != 0:
            col = "#707070"

        syms = self._page_symbols()
        if "eapply" in syms:
            mode = "roll"
        elif "qapply" in syms:
            mode = "quant"
        elif "lmute" in syms:
            mode = "layers"
        elif "sdel" in syms:
            mode = "slots"
        else:
            mode = "main"

        big = mode != "slots"                  # every page but Slots shows the piano roll
        self._roll = True                      # all pages use the taller widget (fonts scaled back)
        self._set_rows(self.rows_edit)
        self._hook_controllers()

        info = f"{bars:.1f} bars" if st in (2, 3) else (f"{bars:g} bars" if bars > 0 else "")
        self.hits = []
        self.mode = mode
        # Keep layer (Layers page) and elayer (Edit page) in sync; reset pending Edit on layer switch
        cur_l = int(round(self._zval("layer", 1)))
        cur_el = int(round(self._zval("elayer", 1)))
        layer_switched = False
        if self._last_layer is not None:
            if cur_l != self._last_layer and cur_el == self._last_elayer:
                self._zset("elayer", cur_l)
                cur_el = cur_l
                layer_switched = True
            elif cur_el != self._last_elayer and cur_l == self._last_layer:
                self._zset("layer", cur_el)
                cur_l = cur_el
                layer_switched = True
            elif cur_l != self._last_layer or cur_el != self._last_elayer:
                layer_switched = True
            if layer_switched:
                if self.cc_sel:
                    self.cc_sel = False
                    self._ui_put()
                if self.shift_ticks or self.shift_show:
                    self._shift_reset()
                if self._zval("transp", 0) != 0:
                    self._zset("transp", 0)
        self._last_layer, self._last_elayer = cur_l, cur_el
        self._shift_follow()
        if nl == 0 and (self.shift_ticks or self.shift_show):   # no loop any more: nothing to shift
            self._shift_reset()

        if big:
            ok = self._read()
            if self.cc_sel and not (self.data or {}).get("ccs"):
                self.cc_sel = False
                self._ui_put()
            cur_lv = int(round(self._zval("lvel", 100)))
            if layer_switched:
                self._sync_lvel_for(max(0, min(cur_l - 1, max(nl - 1, 0))))
            elif self.cache_ver != self._lvel_ver and self._last_lvel == cur_lv:
                self._sync_lvel_for(max(0, min(cur_l - 1, max(nl - 1, 0))))
                self._lvel_ver = self.cache_ver
            else:
                self._last_lvel = cur_lv
                self._lvel_ver = self.cache_ver
            bpb = (self.data or {}).get("bpb", 4) or 4
            fh = self._font(h, 11, 9)
            qg_idx = max(0, min(len(QGRID_TICKS) - 1, int(round(self._zval("qgrid", 0)))))
            st_text = STATES[st]
            if qg_idx > 0 and mode != "quant":
                st_text = "%s  Q:%s" % (STATES[st], QGRID_NAMES[qg_idx])
            c.create_text(8, 2, anchor="nw", tags="dyn", fill=col, text=st_text, font=fh)
            psh = 0
            if mode == "roll":
                sel = int(self._zval("elayer", 1)) - 1
                if nl > 0:
                    sel = min(sel, nl - 1)
                self.edit_sel = sel
                pend = int(round(self._zval("transp", 0)))
                c.create_text(w // 2, 2, anchor="n", tags="dyn", fill=LAYER_COLORS[max(sel, 0) % 8],
                              text="Layer %d" % (sel + 1), font=fh)
                if nl > 0:
                    rx0, ry0, rx1, ry1 = int(w * 0.67), 2, int(w * 0.79), int(h * 0.12)
                    c.create_rectangle(rx0, ry0, rx1, ry1, outline="#9a9a9a", fill="#252525", tags="dyn")
                    c.create_text((rx0 + rx1) // 2, (ry0 + ry1) // 2, text="Rev", fill="#ffffff",
                                  tags="dyn", font=self._font(h, 20, 7))
                    self.hits.append((rx0 - 4, ry0, rx1 + 4, ry1 + 4, "rev", 0))
                c.create_text(w - 8, 3, anchor="ne", tags="dyn", fill=zynthian_gui_config.color_tx,
                              text=info, font=self._font(h, 15, 8))
                if self.shift_show:
                    self._draw_shift(w, h, self._font(h, 15, 8))
                    psh = self.shift_ticks
                else:
                    self._draw_strip(w, h, nl, mask, sel, quant=False)
                y0 = int(h * 0.25)
            else:
                quant = mode == "quant"
                qmask = int(self._zval("qmask", 255))
                sel = -1 if quant else int(self._zval("layer", 1)) - 1
                pend = 0
                if quant:
                    hl = qmask & ((1 << nl) - 1)
                    g = qg_idx
                    if self.qgrid_last is not None and g != self.qgrid_last:
                        self.qgrid_t = now + 1.5                       # grid just changed: brighter for a moment
                    self.qgrid_last = g
                    grid = QGRID_TICKS[g]
                    grid_hot = now < self.qgrid_t
                c.create_text(w - 8, 3, anchor="ne", tags="dyn", fill=zynthian_gui_config.color_tx,
                              text=f"{info}   {bpm:.0f} BPM", font=self._font(h, 15, 8))
                # metronome: one box per beat of the bar, the downbeat is brighter
                nb = max(1, min(int(bpb), 8))
                gap = 5
                mw = max(8, min(int(w * 0.075), int((w * 0.42 - (nb - 1) * gap) / nb)))
                mx = w // 2 - (nb * mw + (nb - 1) * gap) // 2
                ma, mb = int(h * 0.01), int(h * 0.125)
                for i in range(nb):
                    x = mx + i * (mw + gap)
                    on = run and (int(beat) % nb == i)
                    c.create_rectangle(x, ma, x + mw, mb, tags="dyn",
                                       outline=zynthian_gui_config.color_tx_off,
                                       fill=("#e0e0e0" if on and i == 0 else ("#808080" if on else "")))
                self._draw_strip(w, h, nl, mask, sel, quant=quant, qmask=qmask)
                y0 = int(h * 0.25)
            x0, x1, y1 = 8, w - 8, int(h * (0.90 if mode == "roll" else (0.84 if mode == "quant" else 0.95)))
            if mode == "quant":
                self._draw_swing(w, h, self._font(h, 15, 8))
            d = self.data
            bar_t = int(bpb) * PPQN
            recording = st in (2, 3, 5)
            Ld = d["loop_len"] if d else 0
            now_t = None                                  # current tick inside the shown length
            if d and st in (2, 3) and Ld <= 0:
                # first recording: the length is not known yet
                el = bars * bar_t
                fixed = (0, 1, 2, 4, 8, 16)[max(0, min(5, int(self._zval("length", 0))))]
                if fixed:
                    nb_ = fixed
                else:
                    nb_ = 1
                    while nb_ * bar_t < el:
                        nb_ *= 2
                Ld = nb_ * bar_t
                now_t = min(el, Ld)
                pos = now_t / float(Ld)
            elif Ld > 0:
                now_t = pos * Ld
            else:
                # nothing recorded yet: the frame of what will be recorded (Length, 1 bar for Free)
                Ld = (1, 1, 2, 4, 8, 16)[max(0, min(5, int(self._zval("length", 0))))] * bar_t
            if mode != "quant":
                hl, grid, grid_hot = None, 0, False
            if Ld > 0:
                psh %= Ld
            sw = self.qswing if mode == "quant" else 50
            key = (mode, self.cache_ver, sel, pend, w, h, ok, Ld, recording, hl, grid, grid_hot, psh, sw)
            if key != self.roll_key:
                self.roll_key = key
                self._draw_roll(x0, y0, x1, y1, sel, pend, h, Ld, recording, hl, grid, grid_hot, psh, sw)
            if self._geo and recording and now_t is not None and d.get("opens"):
                # notes still held: grow up to the playhead
                gx0, gy0, gny1, gw, gL, glo, ghi, grh = self._geo
                for (i, t, p) in d["opens"]:
                    q = p + d["transp"][i]
                    if not (glo <= q <= ghi):
                        continue
                    yq = gny1 - (q - glo + 1) * grh
                    parts = [(t, now_t)] if now_t >= t else [(t, gL), (0, now_t)]
                    for (a, b) in parts:
                        xa, xb = gx0 + gw * a / gL, gx0 + gw * b / gL
                        c.create_rectangle(xa, yq, max(xb, xa + 2), yq + max(2.0, grh - 1),
                                           fill=LAYER_COLORS[i % 8], width=0, tags="dyn")
            if mode != "roll" and run and d and Ld > 0:
                # metronome on the grid: soft band over the current beat
                nbeats = max(1, int(round(Ld / float(PPQN))))
                bi = min(int(pos * nbeats), nbeats - 1)
                if nl == 0 and st not in (2, 3):                 # nothing recorded yet: the beat in the bar
                    bi = int(beat) % max(1, min(int(bpb), nbeats))
                bw = (x1 - x0) / float(nbeats)
                xb = x0 + bw * bi
                c.create_rectangle(xb, y0, xb + bw, y1, outline="", tags=("dyn", "band"),
                                   fill=("#9a9a9a" if bi % int(bpb) == 0 else "#5a5a5a"),
                                   stipple="gray12")
                c.tag_lower("band", "roll")
            c.create_line(x0 + (x1 - x0) * pos, y0, x0 + (x1 - x0) * pos, y1,
                          fill="#ffffff", width=2, tags="dyn")
        else:
            if self.roll_key is not None:
                c.delete("roll")
                self.roll_key = None
            c.create_text(8, 2, anchor="nw", text=STATES[st], fill=col, tags="dyn",
                          font=self._font(h, 11, 9))
            c.create_text(w - 8, 3, anchor="ne", tags="dyn", fill=zynthian_gui_config.color_tx,
                          text=f"{info}   {bpm:.0f} BPM", font=self._font(h, 15, 8))
            y0, y1 = int(h * 0.18), int(h * 0.24)
            c.create_rectangle(8, y0, w - 8, y1, outline=zynthian_gui_config.color_tx_off, tags="dyn")
            c.create_rectangle(8, y0, 8 + int((w - 16) * pos), y1, fill=col, width=0, tags="dyn")

            # slots
            cur = int(round(self._zval("sslot", 0)))     # tapped slot (0 = none yet)
            sw = (w - 16 - 7 * 4) // 8
            for i in range(16):
                r, k = divmod(i, 8)
                x = 8 + k * (sw + 4)
                ya = int(h * (0.32 + 0.33 * r))
                yb = ya + int(h * 0.28)
                used = (slots >> i) & 1
                selected = (cur == i + 1)
                if selected:                       # light green fill (an empty slot: grey number)
                    fill, out, tc = SLOT_SEL, SLOT_SEL, ("#000000" if used else "#5a7a5a")
                else:
                    fill = zynthian_gui_config.color_hl if used else ""
                    out, tc = zynthian_gui_config.color_tx_off, ("#000000" if used else "#c0c0c0")
                c.create_rectangle(x, ya, x + sw, yb, tags="dyn", outline=out, width=1, fill=fill)
                c.create_text(x + sw // 2, (ya + yb) // 2, text=str(i + 1), tags="dyn",
                              fill=tc, font=self._font(h, 10, 8))
                self.hits.append((x, ya, x + sw, yb, "s", i))

        text, tcol = None, "#ff9000"
        if conf in CONFIRMS:
            text = CONFIRMS[conf]
        elif now < self.toast_until:
            text, tcol = self.toast, "#ffffff"
        elif not run:
            text = "waiting for zynseq (press Play)"
        elif mode == "roll" and nl > 0:
            c.create_text(w // 2, int(h * 0.99), anchor="s", tags="dyn", fill="#808080",
                          text="Tap empty to add, tap note to delete (layer %d)" % (self.edit_sel + 1),
                          font=self._font(h, 22, 7))
        if text:
            c.create_text(w // 2, int(h * 0.99), anchor="s", text=text, fill=tcol, tags="dyn",
                          font=self._font(h, 15, 8))
