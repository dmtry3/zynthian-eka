#!/usr/bin/python3
# -*- coding: utf-8 -*-
import bisect
import logging
import math
import struct
import time
import tkinter
from tkinter import font as tkfont
from datetime import datetime

from zyngui import zynthian_gui_config
from zyngui import zynthian_widget_base

MULTI_INSTANCE = True

REFRESH_SEC = 0.10
KNOB_ACTIVE_HOLD_SEC = 0.30
KNOB_MONITOR_SEC = 0.25
DRAG_INTERVAL = 0.033
TRANSFER_MONITOR_SEC = 0.025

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
        28: "CC cleared", 29: "Note added", 68: "Loop trimmed", 69: "Layer reversed",
        70: "Undo: Note add", 71: "Undo: Reverse", 72: "Undo: Trim",
        80: "Redo: Note add", 81: "Redo: Reverse", 82: "Redo: Trim"}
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
HDR2 = struct.Struct("<3IBBH")        # compact v2: magic,ver,loop_len,nlayers,bpb,mute
EV = struct.Struct("<IIBBBB")
THUMB_COLS = 24
THUMB_PAGE_BASE = 4990
THUMB_PAGES = 3
THUMB_HDR = struct.Struct("<IH2B16B")
THUMB_SIZE = THUMB_HDR.size + 16 * THUMB_COLS
TABS = ("Loop", "Timing", "Layers", "Quant", "Edit", "Slots")
TAB_GROUPS = ("g_loop", "g_timing", "g_layers", "g_quant", "g_edit", "g_slots")
TAB_COLOR = "#4dabf7"
SETTINGS = [
    ("TRANSPORT", [
        ("sync", "SYNC", ("JACK", "FREE")),
    ]),
    ("GRID & RECORDING", [
        ("grid", "GRID", ("BARS", "FREE")),
        ("rec_trig", "REC START", ("BUTTON", "1ST NOTE")),
        ("launch", "LAUNCH", ("FREE", "BEAT", "BAR", "LOOP")),
    ]),
]
SETTING_DEFAULTS = {"sync": 0, "grid": 0, "rec_trig": 0, "launch": 2}
VIEW_KEYS = (["view_a", "view_request", "view_capture", "view_version", "view_size"]
             + ["view_data%d" % (i + 1) for i in range(47)] + ["view_b"])
MAGIC = 0x4D4C5A31
MAGIC2 = 0x4D4C5A32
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
    widget = ROLL_WIDGETS.get(getattr(getattr(z, "processor", None), "id", None))
    return widget if widget is not None and widget.shown else None


def _hook_control_cuia(ctl):
    """Knob pushes (encoder, and touch on newer Zynthian) go to the control screen's cuia_v5_zynpot_switch,
    which would open the controller options. Ask the Roll widget first when the knob is Undo/Redo."""
    current = ctl.__dict__.get("cuia_v5_zynpot_switch")
    if getattr(current, "_eka_roll", False):
        if getattr(current, "_eka_roll_registry", None) is ROLL_WIDGETS: return
        ctl.cuia_v5_zynpot_switch = getattr(current, "_eka_roll_orig", current)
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
    cuia_v5_zynpot_switch._eka_roll_registry = ROLL_WIDGETS
    cuia_v5_zynpot_switch._eka_roll_orig = orig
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
    previous = getattr(zc, "_eka_roll_release", None)
    if getattr(previous, "_eka_roll_registry", None) is ROLL_WIDGETS: return
    orig = getattr(previous, "_eka_roll_orig", None) or getattr(zc, "cb_canvas_release", None)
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

    release._eka_roll_registry = ROLL_WIDGETS
    release._eka_roll_orig = orig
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


class _RetainedCanvas:
    """Replay a changed drawing group into stable Tk items; unchanged frames cost no Tk calls."""
    def __init__(self, canvas):
        self.canvas = canvas
        self.groups = {}
        self.pending = {}
        self.stacks = []
        self._last_stacks = []

    def __getattr__(self, name):
        if name.startswith("create_"):
            return lambda *coords, **options: self._create(name[7:], coords, options)
        return getattr(self.canvas, name)

    def _create(self, kind, coords, options):
        tags = options.get("tags", ())
        if isinstance(tags, str): tags = (tags,)
        group = "roll" if "roll" in tags else "dyn"
        self.pending.setdefault(group, []).append((kind, coords, options))
        return len(self.pending[group])

    def delete(self, tag):
        if tag in ("roll", "dyn"):
            self.pending[tag] = []
        elif tag == "all":
            self.pending.update(roll=[], dyn=[])
        else:
            self.canvas.delete(tag)

    def tag_lower(self, *args):
        self.stacks.append(("tag_lower", args))

    def tag_raise(self, *args):
        self.stacks.append(("tag_raise", args))

    def commit(self):
        roll_changed = False
        dyn_changed = False
        for group in ("roll", "dyn"):
            if group not in self.pending: continue
            old = self.groups.get(group, [])
            fresh = []
            group_changed = False
            for i, (kind, coords, options) in enumerate(self.pending[group]):
                prev = old[i] if i < len(old) else None
                if prev and prev[1] == kind and not (set(prev[3]) - set(options)):
                    iid = prev[0]
                    if prev[2] != coords: self.canvas.coords(iid, *coords)
                    delta = {k: v for k, v in options.items() if prev[3].get(k) != v}
                    if delta: self.canvas.itemconfigure(iid, **delta)
                    if prev[3].get("tags") != options.get("tags"): group_changed = True
                else:
                    if prev: self.canvas.delete(prev[0])
                    iid = getattr(self.canvas, "create_" + kind)(*coords, **options)
                    group_changed = True
                fresh.append((iid, kind, coords, options))
            for prev in old[len(fresh):]:
                self.canvas.delete(prev[0]); group_changed = True
            self.groups[group] = fresh
            if group == "roll" and group_changed: roll_changed = True
            elif group == "dyn" and group_changed: dyn_changed = True
        if roll_changed:
            for iid, _, _, _ in self.groups.get("roll", ()):
                self.canvas.tag_raise(iid)
            for iid, _, _, _ in self.groups.get("dyn", ()):
                self.canvas.tag_raise(iid)
        elif dyn_changed:
            for iid, _, _, _ in self.groups.get("dyn", ()):
                self.canvas.tag_raise(iid)
        if roll_changed or dyn_changed or self.stacks != self._last_stacks:
            for method, args in self.stacks:
                getattr(self.canvas, method)(*args)
            self._last_stacks = list(self.stacks)
        self.pending.clear(); self.stacks.clear()


class zynthian_widget_eka_roll(zynthian_widget_base.zynthian_widget_base):

    def __init__(self, parent):
        super().__init__(parent)
        base = self.rows
        self.rows_normal = base
        self.rows_edit = base
        self.rows = base
        self.widget_canvas = tkinter.Canvas(
            self, highlightthickness=0, relief='flat',
            bg=zynthian_gui_config.color_bg)
        self.widget_canvas = _RetainedCanvas(self.widget_canvas)
        self.widget_canvas.grid(sticky='news')
        self.widget_canvas.bind("<ButtonPress-1>", self._on_click)
        self.widget_canvas.bind("<B1-Motion>", self._on_drag)
        self.widget_canvas.bind("<ButtonRelease-1>", self._on_release)
        self.widget_canvas.bind("<Unmap>", self._on_unmap)
        self._last_drag_ts = 0.0
        self._pending_drag_x = None
        self.last_msg = None
        self.toast = ""
        self.toast_until = 0.0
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
        self._view_pending = None
        self._view_wait = 0
        self._snapshot_next = None
        self._snapshot_buffer = bytearray()
        self._snapshot_identity = None
        self._snapshot_source = None
        self._source_version = None
        self._capture_nonce = 0
        self._snapshot_ticks = 0
        self._cc_sequence = None
        self._export_sequence = None
        self._export_pending = False
        self._export_status = 0
        self._pattern_number = None
        self._data_revision = 0
        self._frame_key = None
        self._undo_pulse_until = None
        self._layout_job = None
        self.settings_open = False
        self.trim_mode = False
        self.trim_a = 0.0
        self.trim_b = 1.0
        self.trim_drag = None
        self.trim_geo = None
        self._snapshot_started = 0.0
        self._thumb_ver = 0
        self._thumb_target_ver = 0
        self._thumb_next = None
        self._thumb_capture = None
        self._thumb_buf = bytearray()
        self.slot_thumbs = [None] * 16
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None

    def _clear_transfer(self):
        self._view_pending = None
        self._snapshot_next = None
        self._snapshot_buffer = bytearray()
        self._snapshot_identity = None
        self._thumb_next = None
        self._thumb_capture = None
        self._thumb_buf = bytearray()
        self._view_wait = 0

    def set_processor(self, processor):
        if processor is not self.processor:
            self._cancel_gestures()
            self._clear_transfer()
            self.monitors = None
            self.data = None
            self._snapshot_source = self._source_version = None
            self._cc_sequence = self._export_sequence = None
            self._export_pending = False
            self._ccm = None
            self.cache_ver = -1
            self.roll_key = self._frame_key = None
            self.settings_open = False
            self.trim_mode = False
            self.trim_a, self.trim_b = 0.0, 1.0
            self.trim_drag = None
            self._thumb_ver = 0
            self._thumb_target_ver = 0
            self.slot_thumbs = [None] * 16
        super().set_processor(processor)
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None
        if self.shown: ROLL_WIDGETS[getattr(processor, "id", None)] = self

    def show(self):
        super().show()
        self._clear_transfer()
        self._cc_sequence = self._export_sequence = None
        self._frame_key = None
        self._last_monitor_ts = 0.0
        ROLL_WIDGETS[getattr(self.processor, "id", None)] = self

    def hide(self):
        self._cancel_gestures()
        self._clear_transfer()
        self._export_pending = False
        self.settings_open = False
        self.trim_mode = False
        self.trim_drag = None
        super().hide()

    def destroy(self):
        self.hide()
        super().destroy()

    def _cancel_gestures(self):
        if self._layout_job is not None:
            try: self.zyngui.after_cancel(self._layout_job)
            except Exception: pass
            self._layout_job = None
        pid = getattr(self.processor, "id", None)
        if ROLL_WIDGETS.get(pid) is self: ROLL_WIDGETS.pop(pid, None)
        if self._undo_pulse_until is not None and self._zval("undo", 0) == 1:
            self._zset("undo", 0)
        self._undo_pulse_until = None
        self.shift_drag = self.swing_drag = False
        self.trim_drag = None
        self.last_click = 0

    # ---------- Undo/Redo knob ----------
    UNDO_RETURN = 0.7          # s: the knob left turned (a Redo) is turned back to 0 by the widget

    def undo(self):
        """A quick turn-and-back of the Undo/Redo knob = Undo for the plugin."""
        if self.shown and self._zset("undo", 1):
            self._undo_pulse_until = time.monotonic() + .08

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
        if not self.shown: return
        self._ui_put(redo=True) or _flip(self.processor, "redo")     # the engine posts what was redone

    # ---------- transient LV2 commands ----------
    def _set_ui(self, name, value, force=False):
        try:
            z = self.processor.controllers_dict["ui_" + name]
            if float(z.value) != value:
                z.set_value(value)
            elif force:
                z.send_value()
            return True
        except Exception:
            return False

    def _trigger_ui(self, name):
        # Return the controller to zero synchronously: snapshots cannot save an armed action.
        try:
            z = self.processor.controllers_dict["ui_" + name]
            z.set_value(1); z.set_value(0)
            return True
        except Exception:
            return False

    def _ui_put(self, redo=False, ndel=None, lmute=None, nadd=None, lrev=None, trim=None):
        if not self.shown: return False
        self._set_ui("qmask", int(round(self._zval("qmask", 255))))
        if self._ccm is not None:
            for i, value in enumerate(self._ccm): self._set_ui("ccm%d" % (i + 1), value)
        self._set_ui("cc_sel", int(self.cc_sel))
        self._set_ui("qswing", int(self.qswing))
        self._set_ui("shift_step", SHIFT_STEPS[self.shift_i][0])
        if redo: return self._trigger_ui("redo")
        if (ndel is not None or nadd is not None or trim is not None) and self._snapshot_source != self._source_version:
            self._toast("Loop updating; try again")
            return False
        self._set_ui("version", self._snapshot_source or 0)
        action = None
        if ndel is not None:
            for key, value in zip(("ndel_layer", "ndel_tick", "ndel_pitch"), ndel): self._set_ui(key, value)
            action = "ndel"
        elif nadd is not None:
            for key, value in zip(("nadd_layer", "nadd_tick", "nadd_dur", "nadd_pitch"), nadd): self._set_ui(key, value)
            action = "nadd"
        elif lmute is not None:
            self._set_ui("lmute_layer", lmute); action = "lmute"
        elif lrev is not None:
            self._set_ui("lrev_layer", lrev); action = "lrev"
        elif trim is not None:
            self._set_ui("trim_a", int(trim[0])); self._set_ui("trim_b", int(trim[1])); action = "trim"
        if action:
            ok = self._trigger_ui(action)
            if ok:
                self._snapshot_source = None
                self._clear_transfer()
            return ok
        return True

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
        return (zynthian_gui_config.font_family, max(mn, int(h * 0.56) // div))

    def _text_w(self, text, font):
        if not text:
            return 0
        try:
            cache = getattr(self, "_font_cache", None)
            if cache is None:
                cache = self._font_cache = {}
            fobj = cache.get(font)
            if fobj is None:
                fobj = cache[font] = tkfont.Font(font=font)
            return int(fobj.measure(text))
        except Exception:
            return int(len(text) * font[1] * 0.85)

    def _page_symbols(self):
        try:
            return {z.symbol for z in self.zyngui_control.zcontrollers if z is not None}
        except Exception:
            return set()

    def _current_group(self):
        try:
            info = self.zyngui_control.screen_info
            if info and len(info) >= 5 and info[3] is self.processor:
                return info[0]
        except Exception:
            pass
        return None

    def _active_tab(self, syms):
        grp = self._current_group()
        if grp in TAB_GROUPS:
            return TAB_GROUPS.index(grp)
        if "eapply" in syms:
            return 4
        if "qapply" in syms:
            return 3
        if "lmute" in syms:
            return 2
        if "sdel" in syms:
            return 5
        if "launch" in syms or "length" in syms:
            return 1
        return 0

    def _select_page(self, tab):
        try:
            rows = self.zyngui_control.list_data
        except Exception:
            return
        target = TAB_GROUPS[tab]
        for i, row in enumerate(rows):
            if len(row) >= 5 and row[0] == target and row[3] is self.processor:
                try:
                    self.zyngui_control.select(i)
                except Exception:
                    pass
                return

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
        if n == self.rows: return
        self.rows = n
        processor = self.processor
        def layout():
            self._layout_job = None
            if self.shown and self.processor is processor:
                self.zyngui_control.display_widget("eka_roll#%s" % processor.id)
        try:
            if self._layout_job is not None: self.zyngui.after_cancel(self._layout_job)
            self._layout_job = self.zyngui.after_idle(layout)
        except Exception:
            self._layout_job = None

    def _shift_pick(self, x):
        xa, sp, _, _ = self.shift_geo
        self.shift_i = max(0, min(len(SHIFT_STEPS) - 1, int(round((x - xa) / sp))))

    def _swing_pick(self, x):
        xa, xb, _, _ = self.swing_geo
        f = max(0.0, min(1.0, (x - xa) / float(max(1, xb - xa))))
        self.qswing = 50 + int(round(f * 25))
        self._ui_put()

    def _trim_pick(self, which, x):
        if not self.trim_geo:
            return
        x0, x1, _, _, L = self.trim_geo
        f = max(0.0, min(1.0, (x - x0) / float(max(1, x1 - x0))))
        if int(round(self._zval("grid", 0))) == 0 and L >= 240:
            step = 240.0 / float(L)
            f = max(0.0, min(1.0, round(f / step) * step))
        min_gap = max(0.02, 60.0 / float(max(60, L)))
        if which == "a":
            self.trim_a = max(0.0, min(self.trim_b - min_gap, f))
        else:
            self.trim_b = min(1.0, max(self.trim_a + min_gap, f))

    def _on_click(self, event):
        if not self.shown: return
        if not self.settings_open:
            if self.trim_mode and self.mode == "roll" and self.trim_geo:
                tx0, tx1, ty0, ty1, _ = self.trim_geo
                if ty0 - 6 <= event.y <= ty1 + 6 and tx0 - 16 <= event.x <= tx1 + 16:
                    xa = tx0 + (tx1 - tx0) * self.trim_a
                    xb = tx0 + (tx1 - tx0) * self.trim_b
                    da, db = abs(event.x - xa), abs(event.x - xb)
                    self.trim_drag = "a" if da <= db else "b"
                    self._trim_pick(self.trim_drag, event.x)
                    self._render()
                    return
            g = self.shift_geo if self.shift_show and self.mode == "roll" else None
            if g and g[2] <= event.y <= g[3] and g[0] - g[1] / 2 <= event.x <= g[0] + g[1] * (len(SHIFT_STEPS) - 0.5):
                self.shift_drag = True               # the slider: the step follows the finger
                self._shift_pick(event.x)
                self._render()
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
                self._render()
                return
        now = time.monotonic()
        if now - self.last_click < 0.25:
            return
        for (x0, y0, x1, y1, kind, i) in self.hits:
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                self.last_click = now
                if kind == "tab":
                    self.settings_open = False
                    self.trim_mode = False
                    self.trim_drag = None
                    self._select_page(i)
                    self._frame_key = None
                    self._render()
                elif kind == "gear":
                    self.settings_open = not self.settings_open
                    self.trim_mode = False
                    self.trim_drag = None
                    self._frame_key = None
                    self._render()
                elif kind == "sseg":
                    sym, val = i
                    self._zset(sym, val)
                    self._frame_key = None
                    self._render()
                elif kind == "sdef":
                    self._zset(i, SETTING_DEFAULTS.get(i, 0))
                    self._frame_key = None
                    self._render()
                elif kind == "trim_toggle":
                    self.trim_mode = not self.trim_mode
                    if self.trim_mode:
                        self.trim_a, self.trim_b = 0.0, 1.0
                        self.shift_show = False
                    self.trim_drag = None
                    self._frame_key = None
                    self._render()
                elif kind == "trim_reset":
                    self.trim_a, self.trim_b = 0.0, 1.0
                    self._frame_key = None
                    self._render()
                elif kind == "trim_crop":
                    d = self.data
                    L = d["loop_len"] if d else 0
                    if L > 0 and (self.trim_a > 0.001 or self.trim_b < 0.999):
                        ta = int(round(self.trim_a * L))
                        tb = int(round(self.trim_b * L))
                        if tb - ta >= 60:
                            self._ui_put(trim=(ta, tb))
                            self.trim_mode = False
                            self.trim_a, self.trim_b = 0.0, 1.0
                            self._frame_key = None
                            self._render()
                elif kind == "q":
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
        if not self.settings_open and not self.trim_mode and self.mode == "roll":
            note = self._note_at(event.x, event.y)
            if note is not None:
                self.last_click = now
                self._ui_put(ndel=note)
            else:
                cell = self._cell_at(event.x, event.y)
                if cell is not None:
                    self.last_click = now
                    self._ui_put(nadd=cell)

    def _apply_drag_x(self, x):
        if self.trim_drag and self.trim_geo:
            old = (self.trim_a, self.trim_b)
            self._trim_pick(self.trim_drag, x)
            if (self.trim_a, self.trim_b) != old:
                self._render()
        elif self.shift_drag and self.shift_geo:
            i = self.shift_i
            self._shift_pick(x)
            if i != self.shift_i:
                self._render()
        elif self.swing_drag and self.swing_geo:
            old = self.qswing
            self._swing_pick(x)
            if old != self.qswing:
                self._render()

    def _on_drag(self, event):
        if not self.shown: return
        zc = getattr(self, "zyngui_control", None)
        if zc is not None and not getattr(zc, "shown", True): return
        if not (self.trim_drag or self.shift_drag or self.swing_drag): return
        now = time.monotonic()
        if (now - self._last_drag_ts) < DRAG_INTERVAL:
            self._pending_drag_x = event.x
            return
        self._last_drag_ts = now
        self._last_param_ts = now
        self._pending_drag_x = None
        self._apply_drag_x(event.x)

    def _on_unmap(self, event=None):
        self._pending_drag_x = None
        self.trim_drag = None
        self.shift_drag = False
        self.swing_drag = False

    def _on_release(self, event):
        if not self.shown: return
        if self._pending_drag_x is not None:
            px = self._pending_drag_x
            self._pending_drag_x = None
            self._apply_drag_x(px)
        self.trim_drag = None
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
        """The native plugin computes pending Shift; the widget only previews it."""
        v = int(round(self._zval("shift", 0)))
        if self.shift_last is not None and v != self.shift_last:
            self.shift_show = True
        self.shift_last = v

    def _shift_reset(self):
        self.shift_ticks = 0
        self.shift_show = False
        self.shift_last = 0
        self._zset("shift", 0)
        self._set_ui("shift", 0, force=True)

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

    def _draw_shift(self, w, h, fh, ya, yb):
        """Slider under the layer label: the step of one Shift knob click (1/4 ... 1/64); slide a finger on it."""
        c = self.widget_canvas
        n = len(SHIFT_STEPS)
        xa, xb = int(w * 0.24), int(w * 0.76)
        yl, yc = ya, int((ya + yb) * 0.5 + (yb - ya) * 0.22)
        sp = (xb - xa) / float(n - 1)
        r = max(4, int(h * 0.022))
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
        self.shift_geo = (xa, sp, ya - 4, yb + 6)
        c.create_text(8, yc, anchor="w", text="Shift", fill="#9a9a9a", tags="dyn", font=small)
        c.create_text(w - 8, yc, anchor="e", text=self._shift_text(self.shift_ticks), fill="#ffffff",
                      tags="dyn", font=fh)

    @staticmethod
    def _uvarint(buf, pos):
        v, shift = 0, 0
        while True:
            b = buf[pos]; pos += 1
            v |= (b & 0x7F) << shift
            if b < 0x80: return v, pos
            shift += 7
            if shift > 35: raise ValueError("varint")

    @classmethod
    def _svarint(cls, buf, pos):
        zz, pos = cls._uvarint(buf, pos)
        return (zz >> 1) ^ -(zz & 1), pos

    def _accept_snapshot(self, raw):
        try:
            if len(raw) < 4: return False
            magic = struct.unpack_from("<I", raw)[0]
            if magic == MAGIC2:
                if len(raw) < HDR2.size + 2: return False
                _, ver, loop_len, nl, bpb, mute = HDR2.unpack_from(raw)
                if nl > 8 or bpb < 1 or bpb > 16: return False
                pos = HDR2.size
                transp, vel, ns = [0] * 8, [100] * 8, [0] * 8
                for i in range(nl):
                    tr = raw[pos]; transp[i] = tr - 256 if tr >= 128 else tr; pos += 1
                    lv = raw[pos]; vel[i] = lv if 25 <= lv <= 200 else 100; pos += 1
                    n, pos = self._uvarint(raw, pos)
                    if n > 4000: return False
                    ns[i] = n
                layers, ccs, fnotes, opens = [], [], [], []
                for i in range(nl):
                    notes, full, prev = [], [], 0
                    for _ in range(ns[i]):
                        dt, pos = self._svarint(raw, pos)
                        t = (prev + dt) & 0xFFFFFFFF; prev = t
                        dur, pos = self._uvarint(raw, pos)
                        st, pitch, velocity = raw[pos], raw[pos + 1], raw[pos + 2]; pos += 3
                        if pitch > 127 or velocity > 127: return False
                        typ = st & 0xF0
                        if typ == 0x90 and dur:
                            notes.append((t, dur, pitch)); full.append((t, dur, st, pitch, velocity))
                        elif typ == 0x90 and velocity: opens.append((i, t, pitch))
                        elif typ in (0xB0, 0xA0, 0xD0, 0xE0): ccs.append((t, st, pitch, velocity))
                    layers.append(notes); fnotes.append(full)
                ncc = struct.unpack_from("<H", raw, pos)[0]; pos += 2
                if ncc > 16384: return False
                prev = 0
                for _ in range(ncc):
                    dt, pos = self._svarint(raw, pos)
                    t = (prev + dt) & 0xFFFFFFFF; prev = t
                    st, d1, d2 = raw[pos], raw[pos + 1], raw[pos + 2]; pos += 3
                    if d1 > 127 or d2 > 127: return False
                    ccs.append((t, st, d1, d2))
                if pos != len(raw): return False
                data = {"loop_len": loop_len, "bpb": bpb, "mute": mute, "transp": transp, "vel": vel,
                        "layers": layers, "ccs": ccs, "fnotes": fnotes, "opens": opens}
                if self.data != data:
                    self.data = data
                    self._data_revision += 1
                    self.cache_ver = self._data_revision
                self._snapshot_source = ver
                return True
            if len(raw) < HDR.size or magic != MAGIC: return False
            h = HDR.unpack_from(raw)
            if h[4] > 8 or h[5] < 1 or h[5] > 16: return False
            ns = list(h[8:16]); nl = h[4]; ncc = h[24]
            if any(n > 4000 for n in ns) or ncc > 16384: return False
            total = sum(ns[:nl])
            if len(raw) != HDR.size + (total + ncc) * EV.size: return False
            events = raw[HDR.size:]
            layers, ccs, fnotes, opens, off = [], [], [], [], 0
            for i in range(nl):
                notes, full = [], []
                for t, dur, st, pitch, velocity, _ in EV.iter_unpack(events[off * EV.size:(off + ns[i]) * EV.size]):
                    if pitch > 127 or velocity > 127: return False
                    typ = st & 0xF0
                    if typ == 0x90 and dur:
                        notes.append((t, dur, pitch)); full.append((t, dur, st, pitch, velocity))
                    elif typ == 0x90 and velocity: opens.append((i, t, pitch))
                    elif typ in (0xB0, 0xA0, 0xD0, 0xE0): ccs.append((t, st, pitch, velocity))
                layers.append(notes); fnotes.append(full); off += ns[i]
            for t, dur, st, d1, d2, _ in EV.iter_unpack(events[total * EV.size:]):
                if d1 > 127 or d2 > 127: return False
                ccs.append((t, st, d1, d2))
            data = {"loop_len": h[3], "bpb": h[5], "mute": h[7], "transp": list(h[16:24]),
                    "vel": [v if 25 <= v <= 200 else 100 for v in h[26:34]],
                    "layers": layers, "ccs": ccs, "fnotes": fnotes, "opens": opens}
            if self.data != data:
                self.data = data
                self._data_revision += 1
                self.cache_ver = self._data_revision
            self._snapshot_source = h[2]
            return True
        except (ValueError, TypeError, IndexError, struct.error):
            return False

    def _read(self):
        return self.data is not None

    def _view_packet(self):
        try:
            monitor = dict(self.monitors or {})
            v = [float(monitor[key]) for key in VIEW_KEYS]
            if not all(math.isfinite(x) and x == int(x) for x in v): return None
            if v[0] < 0 or v[0] != v[-1] or v[0] > 16777215: return None
            if not -65538 <= v[1] <= 5000 or any(not 0 <= x <= 16777215 for x in v[2:]): return None
            out = tuple(map(int, v))
            h = 2166136261
            for x in out[1:52]:
                h = ((h ^ (x & 0xFFFFFFFF)) * 16777619) & 0xFFFFFFFF
            if out[0] != (((h >> 16) ^ h) & 65535): return None
            return out
        except (KeyError, ValueError, TypeError, OverflowError):
            return None

    def _send_view(self, request):
        try:
            z = self.processor.controllers_dict["view_page"]
            if int(z.value) == request: z.send_value()
            else: z.set_value(request)
            self._view_pending = request; self._view_wait = 0
            return True
        except Exception:
            return False

    def _new_capture(self, export=False):
        self._snapshot_buffer = bytearray(); self._snapshot_identity = None
        self._snapshot_started = time.monotonic()
        if export:
            self._snapshot_next = -1
        else:
            self._capture_nonce = (self._capture_nonce + 1) & 65535
            self._snapshot_next = -3 - self._capture_nonce

    def _accept_thumbs(self, raw):
        if len(raw) < THUMB_SIZE:
            return False
        try:
            ver, mask = THUMB_HDR.unpack_from(raw)[:2]
            beats = THUMB_HDR.unpack_from(raw)[4:]
            off = THUMB_HDR.size
            thumbs = []
            for i in range(16):
                cells = raw[off + i * THUMB_COLS:off + (i + 1) * THUMB_COLS]
                thumbs.append((beats[i], cells) if ((mask >> i) & 1) else None)
            self.slot_thumbs = thumbs
            self._thumb_ver = ver
            return True
        except (ValueError, TypeError, struct.error):
            return False

    def _receive_view(self):
        v = self._view_packet()
        if v is None or v[1] != self._view_pending:
            self._view_wait += 1
            if self._view_pending is not None and self._view_wait >= 8:
                self._send_view(self._view_pending)
            elif self._view_pending is None:
                self._send_view(-2)
            return
        self._view_pending = None
        request, capture, source, size = v[1:5]
        self._source_version = source
        if request == -2:
            self._follow_cc(v)
            sequence, status = v[39], v[40]
            if self._export_sequence is not None and sequence != self._export_sequence:
                self._export_pending = True; self._pattern_number = None
                self._new_capture(export=True)
            self._export_sequence = sequence
            if status != self._export_status:
                self._export_status = status
                if status == 2: self._toast("MID export failed; see capture folder")
                elif status == 1 and self._pattern_number is not None:
                    self._toast("Exported: MID + pattern %s" % self._pattern_number)
            self.shift_ticks = v[41] - 8388607
            if self.shift_ticks: self.shift_show = True
            self._thumb_target_ver = v[42]
            v0, v1, v2 = v[43], v[44], v[45]
            if v0:
                vels = [v0 & 255, (v0 >> 8) & 255, (v0 >> 16) & 255,
                        v1 & 255, (v1 >> 8) & 255, (v1 >> 16) & 255,
                        v2 & 255, (v2 >> 8) & 255]
                vels = [x if 25 <= x <= 200 else 100 for x in vels]
                if self.data is not None and self.data.get("vel") != vels:
                    self.data["vel"] = vels
                    self._data_revision += 1
                    self.cache_ver = self._data_revision
        elif THUMB_PAGE_BASE <= request < THUMB_PAGE_BASE + THUMB_PAGES:
            page = request - THUMB_PAGE_BASE
            if page == 0:
                self._thumb_capture = capture
                self._thumb_buf = bytearray()
            if not capture or size != THUMB_SIZE or self._thumb_capture != capture or len(self._thumb_buf) != page * 141:
                self._thumb_next = None
                self._thumb_buf = bytearray()
            else:
                for word in v[5:52]:
                    self._thumb_buf.extend(word.to_bytes(3, "little"))
                if page + 1 >= THUMB_PAGES:
                    self._accept_thumbs(bytes(self._thumb_buf[:THUMB_SIZE]))
                    self._thumb_next = None
                    self._thumb_buf = bytearray()
                else:
                    self._thumb_next = request + 1
        else:
            if not capture or not HDR2.size <= size <= HDR.size + (8 * 4000 + 16384) * EV.size:
                self._snapshot_next = None
                return
            if request < 0:
                self._snapshot_identity = (capture, size)
                self._snapshot_buffer = bytearray()
            page = 0 if request < 0 else request
            if self._snapshot_identity != (capture, size) or len(self._snapshot_buffer) != page * 141:
                self._new_capture(export=self._export_pending)
            else:
                for word in v[5:52]: self._snapshot_buffer.extend(word.to_bytes(3, "little"))
                if len(self._snapshot_buffer) >= size:
                    if self._accept_snapshot(bytes(self._snapshot_buffer[:size])):
                        if self._export_pending:
                            self._export_pending = False
                            self._export(self.monitors or {})
                    else: self._snapshot_source = None
                    self._snapshot_next = None
                    self._snapshot_buffer = bytearray(); self._snapshot_identity = None
                else:
                    self._snapshot_next = page + 1
        self._snapshot_ticks += 1
        if self._snapshot_next is not None and self._snapshot_ticks % 16:
            self._send_view(self._snapshot_next)
        elif self._thumb_next is not None and self._snapshot_ticks % 16:
            self._send_view(self._thumb_next)
        elif self._snapshot_next is None and (self.data is None or self._snapshot_source != self._source_version):
            self._new_capture()
            self._send_view(self._snapshot_next)
        elif self._snapshot_next is None and self._thumb_next is None and self._thumb_target_ver and self._thumb_ver != self._thumb_target_ver:
            self._thumb_next = THUMB_PAGE_BASE
            self._send_view(self._thumb_next)
        elif request != -2 or self._snapshot_next is not None or self._thumb_next is not None:
            self._send_view(-2)
        else:
            # Keep CC mode without resending the same controller every tick.
            self._view_pending = -2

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

    def _draw_roll(self, x0, y0, x1, y1, sel, pend, h, L, recording, hl=None, grid=0, grid_hot=False, psh=0, swing=50, show_grid=True):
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

        if show_grid:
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
        live_mute = int((self.monitors or {}).get("mute", d["mute"]))
        if has_cc:
            cc_muted = bool((live_mute >> 8) & 1)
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
            muted = (live_mute >> i) & 1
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
        try:
            pat = self._write_pattern(notes, ccs, L, bpb, chan)
            self._pattern_number = pat
            self._toast("Exported: MID + pattern %s" % pat if self._export_status == 1
                        else "Pattern %s written; MID saving" % pat)
        except Exception as e:
            logging.error("Eka Roll: pattern export failed => %s", e)
            self._toast("Pattern failed; MID export is separate")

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

    def _follow_cc(self, packet):
        sequence = packet[2]
        previous = self._cc_sequence
        self._cc_sequence = sequence
        if previous is None: return
        delta = (sequence - previous) & 16777215
        if not delta: return
        used = packet[5] | (packet[6] << 16)
        for i in range(32):
            if (used >> i) & 1:
                word = packet[7 + i]
                age = word >> 18
                if delta > 63 or age < delta:
                    self._inject_cc(word & 15, (word >> 4) & 127, (word >> 11) & 127)

    def _read_param_snapshot(self):
        proc = self.processor
        if proc is None:
            return None
        ctrls = getattr(proc, "controllers_dict", None)
        if not ctrls:
            return None
        return tuple(sorted(
            (k, z.value) for k, z in list(ctrls.items())
            if not k.startswith("ui_") and k != "view_page"
        ))

    def _transfer_in_flight(self):
        return (
            self._snapshot_next is not None
            or self._thumb_next is not None
            or (self._view_pending is not None and self._view_pending != -2)
        )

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
        if self._last_update_params is None:
            self._last_update_params = snap
            params_changed = False
        else:
            params_changed = (snap != self._last_update_params)
            if params_changed:
                self._last_update_params = snap
                self._last_param_ts = now

        if self._transfer_in_flight():
            interval = TRANSFER_MONITOR_SEC
        else:
            knob_active = (now - self._last_param_ts) < KNOB_ACTIVE_HOLD_SEC
            interval = KNOB_MONITOR_SEC if knob_active else REFRESH_SEC

        if self._last_monitor_ts <= 0.0 or (now - self._last_monitor_ts) >= interval:
            self._last_monitor_ts = now
            super().update()
            self._last_update_params = self._read_param_snapshot()
        elif params_changed or (self._undo_pulse_until is not None and now >= self._undo_pulse_until):
            # Fast incremental redraw without blocking on Jalv monitor IPC
            self.refresh_gui(poll_view=False)
            self._last_update_params = self._read_param_snapshot()

    def refresh_gui(self, poll_view=True):
        if not self.shown: return
        now = time.monotonic()
        if self._undo_pulse_until is not None and now >= self._undo_pulse_until:
            if self._zval("undo", 0) == 1: self._zset("undo", 0)
            self._undo_pulse_until = None
        self._undo_return()
        self._sync_n += 1
        if self._sync_n >= 15 or self._ccm is None:
            self._sync_n = 0
            try: self._sync_cc_ignore()
            except Exception: pass
        self._ui_put()
        if poll_view:
            self._receive_view()
        self._render()

    def _render_key(self):
        m = self.monitors or {}; now = time.monotonic()
        controls = tuple(sorted((k, str(z.value)) for k, z in list(self.processor.controllers_dict.items())
                                if not k.startswith("ui_") and k != "view_page")) if self.processor else ()
        state = int(m.get("state", 0))
        syms = self._page_symbols()
        load_delay = 0.35 if self.data is None else 0.9
        show_load = (self._snapshot_next is not None and self._snapshot_identity and state not in (2, 3, 5)
                     and (now - self._snapshot_started > load_delay))
        return (self.width, self.height, tuple(m.get(k) for k in ("state","pos","bars","layers","mute","confirm","bpm","beat","run","slots","msg")),
                controls, tuple(sorted(syms)), self._active_tab(syms), self.cache_ver,
                self.shift_i, self.shift_ticks, self.shift_show, self.cc_sel, self.qswing,
                self.settings_open, self.trim_mode, round(self.trim_a, 4), round(self.trim_b, 4),
                self._thumb_ver, self.toast, now < self.toast_until, now < self.qgrid_t,
                (len(self._snapshot_buffer) * 100 // self._snapshot_identity[1]) if show_load else None,
                int(now * 4) % 2 if state in (1, 3, 7) else None)

    def _render(self):
        if not self.shown: return
        key = self._render_key()
        if key == self._frame_key: return
        self._paint()
        self.widget_canvas.commit()
        self._frame_key = key

    def _sync_lvel_for(self, idx):
        d = self.data
        if d and 0 <= idx < len(d.get("vel", [])):
            v = d["vel"][idx]
            if int(round(self._zval("lvel", 100))) != v:
                self._zset("lvel", v)
            self._last_lvel = v

    def _draw_strip(self, w, h, nl, mask, sel, ya, yb, quant=False, qmask=255):
        c = self.widget_canvas
        has_cc = bool((self.data or {}).get("ccs"))
        ncols = 8 if quant else 9
        lw = (w - 16 - (ncols - 1) * 4) // ncols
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

    def _draw_gear(self, cx, cy, r, col):
        """Top-right settings gear icon (Eka Tape style)."""
        c = self.widget_canvas
        r_out = r * 1.15
        r_mid = r * 0.78
        r_in = r * 0.36
        pts = []
        for k in range(16):
            a = k * math.pi / 8.0
            rr = r_out if (k % 2 == 0) else r_mid
            pts.extend((cx + rr * math.cos(a), cy + rr * math.sin(a)))
        c.create_polygon(*pts, fill=col, outline="", tags="dyn")
        c.create_oval(cx - r_in, cy - r_in, cx + r_in, cy + r_in,
                      fill=zynthian_gui_config.color_bg, outline="", tags="dyn")

    def _draw_tabs(self, w, h, active_tab, tab_h, gear_w):
        """Top Eka-style tab bar (Loop, Timing, Layers, Quant, Edit, Slots) + Settings gear."""
        c = self.widget_canvas
        pad = 4
        gap = 3
        tx1 = w - gear_w - pad - 2
        tw = (tx1 - pad - gap * (len(TABS) - 1)) / float(len(TABS))
        tf = self._font(h, 17, 7)
        ty0, ty1 = 2, tab_h - 2
        for i, name in enumerate(TABS):
            xa = pad + i * (tw + gap)
            xb = xa + tw
            on = (i == active_tab) and not self.settings_open
            fill = TAB_COLOR if on else "#1e1e1e"
            edge = TAB_COLOR if on else "#343434"
            tcol = "#000000" if on else "#a8a8a8"
            c.create_rectangle(xa, ty0, xb, ty1, fill=fill, outline=edge, width=1, tags="dyn")
            c.create_text((xa + xb) / 2, (ty0 + ty1) / 2, text=name, fill=tcol, tags="dyn", font=tf)
            self.hits.append((xa, 0, xb, tab_h + 2, "tab", i))
        self._draw_gear(w - gear_w // 2 - 2, tab_h // 2, min(tab_h * 0.34, gear_w * 0.34),
                        "#30d030" if self.settings_open else "#9a9a9a")
        self.hits.append((w - gear_w - 4, 0, w, tab_h + 4, "gear", None))

    def _draw_settings(self, w, h, active_tab, gear_w, top_h):
        """Settings overlay (Eka Tape style): segmented LV2 parameters + CLOSE bar."""
        c = self.widget_canvas
        if self.roll_key is not None:
            c.delete("roll")
            self.roll_key = None
        self._draw_tabs(w, h, active_tab, top_h, gear_w)

        grid_free = int(round(self._zval("grid", 0))) == 1
        tab_h = max(24, int(h * 0.105))
        y = top_h + max(6, int(h * 0.02))
        y_end = h - tab_h - 4
        avail = max(40, y_end - y)
        pad = max(8, int(w * 0.025))
        cx0 = pad + int(w * 0.30)
        cx1 = w - pad
        n_hdr = len(SETTINGS)
        n_rows = sum(len(items) for _, items in SETTINGS)
        rh = min(52, max(24, int(avail / max(1.0, n_rows + n_hdr * 0.62))))
        hdr = max(16, int(rh * 0.60))
        small = self._font(h, 18, 7)
        seg_f = self._font(h, 16, 8)
        for title, items in SETTINGS:
            ty = y + hdr // 2
            c.create_text(pad, ty, anchor="w", text=title, fill="#8a8a8a", tags="dyn", font=small)
            c.create_line(pad + len(title) * 7 + 8, ty, cx1, ty, fill="#2e2e2e", tags="dyn")
            y += hdr
            for sym, label, names in items:
                ry0, ry1 = y, y + rh
                y += rh
                cy = (ry0 + ry1) // 2
                ih = max(16, int(rh * 0.70))
                disabled = (sym == "launch" and grid_free)
                cur = int(round(self._zval(sym, SETTING_DEFAULTS.get(sym, 0))))
                if not disabled and cur != SETTING_DEFAULTS.get(sym, cur):
                    r = max(2, int(rh * 0.08))
                    c.create_oval(pad - r, cy - r, pad + r, cy + r, fill="#30d030", outline="", tags="dyn")
                c.create_text(pad + 8, cy, anchor="w", text=label,
                              fill=("#505050" if disabled else "#d8d8d8"), tags="dyn", font=seg_f)
                if not disabled:
                    self.hits.append((0, ry0, cx0, ry1, "sdef", sym))
                n = len(names)
                sg = 4
                sw = (cx1 - cx0 - sg * (n - 1)) / float(n)
                for k, name in enumerate(names):
                    sx = cx0 + k * (sw + sg)
                    on = (cur == k)
                    if disabled:
                        fill = "#181818" if on else "#111111"
                        edge = "#2a2a2a" if on else "#1f1f1f"
                        tcol = "#5a5a5a" if on else "#3a3a3a"
                    else:
                        fill = "#185818" if on else "#1a1a1a"
                        edge = "#30d030" if on else "#343434"
                        tcol = "#ffffff" if on else "#8a8a8a"
                    c.create_rectangle(sx, cy - ih // 2, sx + sw, cy + ih // 2,
                                       fill=fill, outline=edge, width=1, tags="dyn")
                    c.create_text(sx + sw / 2, cy, text=name, fill=tcol, tags="dyn", font=seg_f)
                    if not disabled:
                        self.hits.append((sx, ry0, sx + sw, ry1, "sseg", (sym, k)))

        by0 = h - tab_h
        gap = 4
        tw = (w - 2 * pad - 2 * gap) / 3.0
        for k, (txt, tcol) in enumerate((("SETTINGS", "#ffffff"), ("TAP TO CHANGE", "#808080"), ("CLOSE", "#30d030"))):
            tx0 = pad + k * (tw + gap)
            c.create_rectangle(tx0, by0, tx0 + tw, h - 2, fill="#242424", outline="", tags="dyn")
            c.create_text(tx0 + tw / 2, (by0 + h - 2) / 2, text=txt, fill=tcol, tags="dyn", font=seg_f)
        self.hits.append((pad + 2 * (tw + gap), by0, w - pad, h, "gear", None))

    def _draw_trim_bar(self, w, h, ya, yb, Ld, bpb, bpm, grid_free):
        """Edit Trim action bar: trimmed duration, Reset and Crop buttons."""
        c = self.widget_canvas
        cy = (ya + yb) // 2
        f = self._font(h, 17, 7)
        span_t = max(0.0, (self.trim_b - self.trim_a) * Ld)
        if grid_free:
            dur_txt = "%.2f s" % (span_t * 60.0 / (PPQN * max(20.0, bpm or 120.0)))
        else:
            dur_txt = "%.2f bars" % (span_t / float(max(1, bpb * PPQN)))
        c.create_text(10, cy, anchor="w", text="Trim: %s" % dur_txt, fill="#ffffff", tags="dyn", font=f)
        changed = self.trim_a > 0.001 or self.trim_b < 0.999
        bw = max(54, int(w * 0.14))
        gap = 6
        cx1 = w - 8
        cx0 = cx1 - bw
        rx1 = cx0 - gap
        rx0 = rx1 - bw
        c.create_rectangle(rx0, ya, rx1, yb, fill="#242424", outline=("#808080" if changed else "#3a3a3a"), tags="dyn")
        c.create_text((rx0 + rx1) / 2, cy, text="Reset", fill=("#ffffff" if changed else "#606060"), tags="dyn", font=f)
        if changed:
            self.hits.append((rx0 - 2, ya - 4, rx1 + 2, yb + 4, "trim_reset", 0))
        c.create_rectangle(cx0, ya, cx1, yb, fill=("#804800" if changed else "#1c1c1c"),
                           outline=("#ffb000" if changed else "#3a3a3a"), tags="dyn")
        c.create_text((cx0 + cx1) / 2, cy, text="Crop", fill=("#ffffff" if changed else "#606060"), tags="dyn", font=f)
        if changed:
            self.hits.append((cx0 - 2, ya - 4, cx1 + 2, yb + 4, "trim_crop", 0))

    def _draw_trim_overlay(self, x0, y0, x1, y1, Ld, h):
        """Draggable S (green) / E (red) handles + shaded cut-off regions over piano roll."""
        c = self.widget_canvas
        self.trim_geo = (x0, x1, y0, y1, Ld)
        xa = x0 + (x1 - x0) * self.trim_a
        xb = x0 + (x1 - x0) * self.trim_b
        if xa > x0 + 1:
            c.create_rectangle(x0, y0, xa, y1, fill="#000000", stipple="gray50", outline="", tags="dyn")
        if xb < x1 - 1:
            c.create_rectangle(xb, y0, x1, y1, fill="#000000", stipple="gray50", outline="", tags="dyn")
        fw = max(16, int((x1 - x0) * 0.04))
        fh = max(14, int((y1 - y0) * 0.11))
        tf = self._font(h, 20, 7)
        c.create_line(xa, y0, xa, y1, fill="#30d030", width=3, tags="dyn")
        sx1 = min(x1, xa + fw); sx0 = sx1 - fw
        c.create_rectangle(sx0, y0, sx1, y0 + fh, fill="#30d030", outline="", tags="dyn")
        c.create_text((sx0 + sx1) / 2, y0 + fh / 2, text="S", fill="#000000", tags="dyn", font=tf)
        c.create_line(xb, y0, xb, y1, fill="#ff3b30", width=3, tags="dyn")
        ex0 = max(x0, xb - fw); ex1 = ex0 + fw
        c.create_rectangle(ex0, y1 - fh, ex1, y1, fill="#ff3b30", outline="", tags="dyn")
        c.create_text((ex0 + ex1) / 2, y1 - fh / 2, text="E", fill="#ffffff", tags="dyn", font=tf)

    def _draw_slot_thumb(self, x0, y0, x1, y1, thumb, col):
        """Draw 24x8 mini piano-roll thumbnail inside a recorded slot box."""
        if not thumb or x1 - x0 < 12 or y1 - y0 < 8:
            return
        _, cells = thumb
        c = self.widget_canvas
        cw = (x1 - x0) / float(THUMB_COLS)
        rh = (y1 - y0) / 8.0
        nh = max(1.5, rh - 1.0)
        for row in range(8):
            bit = 1 << row
            ry = y1 - (row + 1) * rh
            run_start = None
            for col_i in range(THUMB_COLS + 1):
                on = (col_i < THUMB_COLS) and bool(cells[col_i] & bit)
                if on and run_start is None:
                    run_start = col_i
                elif not on and run_start is not None:
                    xa = x0 + run_start * cw
                    xb = max(xa + 1.5, x0 + col_i * cw)
                    c.create_rectangle(xa, ry, xb, ry + nh, fill=col, width=0, tags="dyn")
                    run_start = None

    def _paint(self):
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
        self._roll = True
        self._hook_controllers()

        sync_free = int(round(self._zval("sync", 0))) == 1
        grid_free = int(round(self._zval("grid", 0))) == 1
        rec_note = int(round(self._zval("rec_trig", 0))) == 1
        active_tab = self._active_tab(syms)
        top_h = max(24, int(h * 0.105))
        gear_w = max(24, int(top_h * 1.15))

        if grid_free:
            secs = bars * (int((self.data or {}).get("bpb", 4) or 4)) * 60.0 / max(20.0, bpm or 120.0)
            info = f"{secs:.1f} s" if (st in (2, 3) or bars > 0) else ""
        else:
            if st in (2, 3):
                info = f"{bars:.1f} bars"
            elif bars > 0:
                info = f"{int(round(bars))} bars" if abs(bars - round(bars)) < 0.02 else f"{bars:.2f} bars"
            else:
                info = ""
        self.hits = []
        self.mode = mode
        if mode != "roll" or nl == 0:
            self.trim_mode = False
            self.trim_drag = None
            self.trim_geo = None

        if self.settings_open:
            self._draw_settings(w, h, active_tab, gear_w, top_h)
            return

        self._draw_tabs(w, h, active_tab, top_h, gear_w)
        row1_y0 = top_h + 2
        row1_y1 = top_h + max(22, int(h * 0.10))
        row1_cy = (row1_y0 + row1_y1) // 2
        row2_y0 = row1_y1 + 3
        row2_y1 = row2_y0 + max(18, int(h * 0.08))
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
            fh = self._font(h, 16, 8)
            qg_idx = max(0, min(len(QGRID_TICKS) - 1, int(round(self._zval("qgrid", 0)))))
            st_text = "WAIT NOTE" if (st == 1 and rec_note) else STATES[st]
            if sync_free:
                st_text = "%s  FREE" % st_text
            if qg_idx > 0 and mode != "quant":
                st_text = "%s  Q:%s" % (st_text, QGRID_NAMES[qg_idx])
            c.create_text(8, row1_cy, anchor="w", tags="dyn", fill=col, text=st_text, font=fh)
            psh = 0
            if mode == "roll":
                sel = int(self._zval("elayer", 1)) - 1
                if nl > 0:
                    sel = min(sel, nl - 1)
                self.edit_sel = sel
                pend = int(round(self._zval("transp", 0)))
                if nl > 0:
                    btn_w = max(40, int(w * 0.115))
                    rx0 = w // 2 - btn_w - 3
                    rx1 = rx0 + btn_w
                    c.create_rectangle(rx0, row1_y0, rx1, row1_y1, outline="#9a9a9a", fill="#252525", tags="dyn")
                    c.create_text((rx0 + rx1) // 2, row1_cy, text="Rev", fill="#ffffff",
                                  tags="dyn", font=self._font(h, 19, 7))
                    self.hits.append((rx0 - 3, row1_y0, rx1 + 3, row1_y1 + 2, "rev", 0))
                    tx0, tx1 = rx1 + 6, rx1 + 6 + btn_w
                    c.create_rectangle(tx0, row1_y0, tx1, row1_y1,
                                       outline=("#30d030" if self.trim_mode else "#9a9a9a"),
                                       fill=("#185818" if self.trim_mode else "#252525"), tags="dyn")
                    c.create_text((tx0 + tx1) // 2, row1_cy, text="Trim", fill="#ffffff",
                                  tags="dyn", font=self._font(h, 19, 7))
                    self.hits.append((tx0 - 3, row1_y0, tx1 + 3, row1_y1 + 2, "trim_toggle", 0))
                c.create_text(w - 8, row1_cy, anchor="e", tags="dyn", fill=zynthian_gui_config.color_tx,
                              text=info, font=self._font(h, 15, 8))
                if self.trim_mode:
                    Ld_bar = (self.data or {}).get("loop_len", 0) or 0
                    self._draw_trim_bar(w, h, row2_y0, row2_y1, Ld_bar, bpb, bpm, grid_free)
                elif self.shift_show:
                    self._draw_shift(w, h, self._font(h, 15, 8), row2_y0, row2_y1)
                    psh = self.shift_ticks
                else:
                    self._draw_strip(w, h, nl, mask, sel, row2_y0, row2_y1, quant=False)
                y0 = row2_y1 + max(5, int(h * 0.015))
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
                rt_text = f"{info}  {bpm:.0f} BPM" if info else f"{bpm:.0f} BPM"
                c.create_text(w - 8, row1_cy, anchor="e", tags="dyn", fill=zynthian_gui_config.color_tx,
                              text=rt_text, font=fh)
                if not grid_free:
                    # metronome: one box per beat of the bar, the downbeat is brighter; never overlap status/info text
                    nb = max(1, min(int(bpb), 8))
                    pad = max(8, int(w * 0.02))
                    ax0 = 8 + self._text_w(st_text, fh) + pad
                    ax1 = w - 8 - self._text_w(rt_text, fh) - pad
                    aw = ax1 - ax0
                    if aw >= nb * 5 + (nb - 1) * 2:
                        gap = max(2, min(5, aw // max(1, nb * 5)))
                        mw = min(max(8, int(w * 0.05)), (aw - (nb - 1) * gap) // nb)
                        if mw >= 4:
                            mtot = nb * mw + (nb - 1) * gap
                            mx = max(ax0, min(ax1 - mtot, w // 2 - mtot // 2))
                            for i in range(nb):
                                x = mx + i * (mw + gap)
                                on = run and (int(beat) % nb == i)
                                c.create_rectangle(x, row1_y0 + 1, x + mw, row1_y1 - 1, tags="dyn",
                                                   outline=zynthian_gui_config.color_tx_off,
                                                   fill=("#e0e0e0" if on and i == 0 else ("#808080" if on else "")))
                self._draw_strip(w, h, nl, mask, sel, row2_y0, row2_y1, quant=quant, qmask=qmask)
                y0 = row2_y1 + max(5, int(h * 0.015))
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
            key = (mode, self.cache_ver, sel, pend, w, h, ok, Ld, recording, hl, grid, grid_hot, psh, sw, not grid_free, mask)
            if key != self.roll_key:
                self.roll_key = key
                self._draw_roll(x0, y0, x1, y1, sel, pend, h, Ld, recording, hl, grid, grid_hot, psh, sw,
                                show_grid=not grid_free)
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
            if mode != "roll" and not grid_free and run and d and Ld > 0:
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
            if mode == "roll" and self.trim_mode and Ld > 0:
                self._draw_trim_overlay(x0, y0, x1, y1, Ld, h)
            else:
                self.trim_geo = None
        else:
            if self.roll_key is not None:
                c.delete("roll")
                self.roll_key = None
            st_text = "WAIT NOTE" if (st == 1 and rec_note) else STATES[st]
            if sync_free:
                st_text = "%s  FREE" % st_text
            c.create_text(8, row1_cy, anchor="w", text=st_text, fill=col, tags="dyn",
                          font=self._font(h, 16, 8))
            c.create_text(w - 8, row1_cy, anchor="e", tags="dyn", fill=zynthian_gui_config.color_tx,
                          text=f"{info}   {bpm:.0f} BPM", font=self._font(h, 15, 8))
            y0, y1 = row1_y1 + 2, row1_y1 + max(10, int(h * 0.04))
            c.create_rectangle(8, y0, w - 8, y1, outline=zynthian_gui_config.color_tx_off, tags="dyn")
            c.create_rectangle(8, y0, 8 + int((w - 16) * pos), y1, fill=col, width=0, tags="dyn")

            # slots (with mini piano-roll note thumbnails in recorded slots)
            cur = int(round(self._zval("sslot", 0)))     # tapped slot (0 = none yet)
            sw = (w - 16 - 7 * 4) // 8
            num_f = self._font(h, 18, 8)
            slots_y0 = y1 + max(6, int(h * 0.02))
            slots_h = max(40, h - slots_y0 - max(18, int(h * 0.06)))
            row_gap = max(6, int(slots_h * 0.06))
            sh = (slots_h - row_gap) // 2
            for i in range(16):
                r, k = divmod(i, 8)
                x = 8 + k * (sw + 4)
                ya = slots_y0 + r * (sh + row_gap)
                yb = ya + sh
                used = (slots >> i) & 1
                selected = (cur == i + 1)
                if selected:                       # light green fill (an empty slot: grey number)
                    fill, out, tc = SLOT_SEL, SLOT_SEL, ("#000000" if used else "#5a7a5a")
                else:
                    fill = zynthian_gui_config.color_hl if used else ""
                    out, tc = zynthian_gui_config.color_tx_off, ("#000000" if used else "#c0c0c0")
                c.create_rectangle(x, ya, x + sw, yb, tags="dyn", outline=out, width=1, fill=fill)
                thumb = self.slot_thumbs[i] if used and i < len(self.slot_thumbs) else None
                if used and thumb and any(thumb[1]):
                    c.create_text(x + 4, ya + 2, anchor="nw", text=str(i + 1), fill=tc, tags="dyn", font=num_f)
                    th_top = ya + max(14, int((yb - ya) * 0.24))
                    tcol = "#143814" if selected else "#141414"
                    self._draw_slot_thumb(x + 3, th_top, x + sw - 3, yb - 3, thumb, tcol)
                else:
                    c.create_text(x + sw // 2, (ya + yb) // 2, text=str(i + 1), tags="dyn",
                                  fill=tc, font=self._font(h, 10, 8))
                self.hits.append((x, ya, x + sw, yb, "s", i))

        text, tcol = None, "#ff9000"
        load_delay = 0.35 if self.data is None else 0.9
        show_load = (self._snapshot_next is not None and self._snapshot_identity and st not in (2, 3, 5)
                     and (now - self._snapshot_started > load_delay))
        if conf in CONFIRMS:
            text = CONFIRMS[conf]
        elif now < self.toast_until:
            text, tcol = self.toast, "#ffffff"
        elif show_load:
            text = "Loading loop %d%%" % min(99, len(self._snapshot_buffer) * 100 // self._snapshot_identity[1])
        elif not run and not sync_free:
            text = "waiting for JACK transport (press Play)"
        elif mode == "roll" and nl > 0:
            hint = ("Drag S / E handles to trim, then tap Crop" if self.trim_mode
                    else "Tap empty to add, tap note to delete (layer %d)" % (self.edit_sel + 1))
            c.create_text(w // 2, int(h * 0.99), anchor="s", tags="dyn", fill="#808080",
                          text=hint, font=self._font(h, 22, 7))
        if text:
            c.create_text(w // 2, int(h * 0.99), anchor="s", text=text, fill=tcol, tags="dyn",
                          font=self._font(h, 15, 8))
