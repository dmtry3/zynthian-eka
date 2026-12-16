#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Press gestures, frame/history cache and host update lifecycle, without Tk or JACK."""
import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "plugins/press"


class _StubCanvas:
    def __init__(self, *args, **kwargs):
        self.items = []
        self._by_id = {}
        self._next_id = 1
        self.delete_calls = 0
        self.create_calls = 0
        self.coords_calls = 0
        self.config_calls = 0

    def reset_stats(self):
        self.delete_calls = 0
        self.create_calls = 0
        self.coords_calls = 0
        self.config_calls = 0

    def _add(self, kind, args, kwargs):
        iid = self._next_id
        self._next_id += 1
        rec = [kind, list(args), dict(kwargs)]
        self._by_id[iid] = rec
        self.items.append(rec)
        self.create_calls += 1
        return iid

    def grid(self, **kwargs): pass
    def bind(self, *args, **kwargs): pass
    def winfo_width(self): return 640
    def winfo_height(self): return 380

    def delete(self, *args):
        self.delete_calls += 1
        self.items.clear()
        self._by_id.clear()

    def create_rectangle(self, *args, **kwargs): return self._add("r", args, kwargs)
    def create_line(self, *args, **kwargs): return self._add("l", args, kwargs)
    def create_polygon(self, *args, **kwargs): return self._add("p", args, kwargs)
    def create_oval(self, *args, **kwargs): return self._add("o", args, kwargs)
    def create_text(self, *args, **kwargs): return self._add("t", args, kwargs)

    def coords(self, iid, *args):
        self.coords_calls += 1
        self._by_id[iid][1] = list(args)

    def itemconfigure(self, iid, **kwargs):
        self.config_calls += 1
        self._by_id[iid][2].update(kwargs)

    itemconfig = itemconfigure


class _StubBase:
    def __init__(self, parent):
        self.parent = parent
        self.width = 640
        self.height = 380
        self.processor = None
        self.monitors = {}
        self.zyngui = types.SimpleNamespace(current_screen="chain_control")
        self.super_update_calls = 0
        self.shown = True
        self.zyngui_control = types.SimpleNamespace(shown=True)
        self._timers = {}
        self._next_tid = 1

    def update(self):
        if self.shown and self.zyngui_control.shown:
            self.get_monitors()
            self.refresh_gui()

    def get_monitors(self):
        self.super_update_calls += 1

    def set_processor(self, processor):
        self.processor = processor

    def hide(self):
        self.shown = False

    def on_size(self, event):
        changed = (event.width, event.height) != (self.width, self.height)
        self.width, self.height = event.width, event.height
        return changed

    def after(self, ms, cb):
        tid = self._next_tid
        self._next_tid += 1
        self._timers[tid] = (ms, cb)
        return tid

    def after_cancel(self, tid):
        self._timers.pop(tid, None)

    def fire_timers(self):
        for tid in list(self._timers.keys()):
            _, cb = self._timers.pop(tid)
            cb()


tk_m = types.ModuleType("tkinter")
tk_m.Canvas = _StubCanvas
sys.modules["tkinter"] = tk_m

zyn_pkg = types.ModuleType("zyngui")
cfg_m = types.ModuleType("zyngui.zynthian_gui_config")
cfg_m.color_bg = "#101216"
base_m = types.ModuleType("zyngui.zynthian_widget_base")
base_m.zynthian_widget_base = _StubBase
zyn_pkg.zynthian_gui_config = cfg_m
zyn_pkg.zynthian_widget_base = base_m
sys.modules["zyngui"] = zyn_pkg
sys.modules["zyngui.zynthian_gui_config"] = cfg_m
sys.modules["zyngui.zynthian_widget_base"] = base_m

spec = importlib.util.spec_from_file_location(
    "zynthian_widget_eka_press",
    ROOT / "ui/zynthian_widget_eka_press.py",
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class _Knob:
    def __init__(self, v):
        self.value = v
    def set_value(self, v):
        self.value = v


class _Host:
    def __init__(self):
        self.controllers_dict = {
            "threshold": _Knob(-18.0),
            "ratio": _Knob(4.0),
            "makeup": _Knob(0.0),
            "mix": _Knob(100.0),
            "attack": _Knob(10.0),
            "release": _Knob(150.0),
            "knee": _Knob(6.0),
            "mode": _Knob(0),
            "sc_hpf": _Knob(80.0),
            "sc_lpf": _Knob(20000.0),
            "sc_gain": _Knob(0.0),
            "stereo_link": _Knob(100.0),
            "auto_release": _Knob(0),
            "sc_listen": _Knob(0),
            "sc_source": _Knob(0),
            "drive": _Knob(15.0),
            "auto_makeup": _Knob(0),
            "soft_clip": _Knob(1),
            "output": _Knob(0.0),
            "bypass": _Knob(0),
        }


def _is_neutral_grey(color):
    if not color or not isinstance(color, str) or not color.startswith("#") or len(color) != 7:
        return True
    r = int(color[1:3], 16)
    g = int(color[3:5], 16)
    b = int(color[5:7], 16)
    return max(r, g, b) - min(r, g, b) <= 20


def main():
    assert mod.MULTI_INSTANCE is True
    assert abs(mod.static_reduction_db(-6.0, -18.0, 4.0, 0.0) - 9.0) < 0.05

    w = mod.zynthian_widget_eka_press(None)
    w.processor = _Host()
    w.monitors = {"in_peak": -8.0, "out_peak": -12.0, "sc_peak": -9.0, "gr_db": 6.5}
    w.refresh_gui(sample_telemetry=False)
    assert len(w.widget_canvas.items) > 20
    assert "mode_cycle" in w.hit_rects and "sw_auto_release" in w.hit_rects

    # Retained canvas check: repeated refresh with unchanged state does zero Tk work
    cv = w.widget_canvas
    cv.reset_stats()
    for _ in range(5):
        w.refresh_gui(sample_telemetry=False)
    assert cv.delete_calls == 0
    assert cv.create_calls == 0
    assert cv.coords_calls == 0
    assert cv.config_calls == 0

    # Turning a single knob does incremental update only (no delete/create, no ring shift)
    ring_before = list(w.in_ring)
    w.processor.controllers_dict["threshold"].set_value(-24.0)
    cv.reset_stats()
    w.refresh_gui(sample_telemetry=False)
    assert cv.delete_calls == 0
    assert cv.create_calls == 0
    assert cv.coords_calls <= 4
    assert cv.config_calls <= 2
    assert w.in_ring == ring_before

    # Monitor IPC is throttled (100 ms idle, 250 ms while turning knobs) so encoders stay smooth
    w.update()  # initial monitor sync
    assert w.super_update_calls == 1, "update() must run on Zynthian's chain_control screen"
    assert w.in_ring[-1] == -8.0 and w.gr_ring[-1] == 6.5
    assert cv._by_id[w._items["p2_in_poly"]][2].get("state") == "normal"
    assert cv._by_id[w._items["p2_gr_poly"]][2].get("state") == "normal"
    assert cv._by_id[w._items["m_bars"][0]][2].get("state") == "normal"
    assert cv._by_id[w._items["m_bars"][1]][2].get("state") == "normal"
    ipc_before = w.super_update_calls
    w.processor.controllers_dict["attack"].set_value(25.0)
    cv.reset_stats()
    w.update()
    assert w.super_update_calls == ipc_before, "Knob move should not trigger immediate monitor IPC"
    assert cv.delete_calls == 0 and cv.create_calls == 0
    assert cv.config_calls == 1, f"Expected only status text update, got {cv.config_calls}"

    # Short tap mode cycle button (0 -> 1 -> 2 -> 3 -> 0)
    r = w.hit_rects["mode_cycle"]
    ev_m = types.SimpleNamespace(x=(r[0] + r[2]) * 0.5, y=(r[1] + r[3]) * 0.5)
    for expected in (1, 2, 3, 0):
        w._handle_press(ev_m)
        w._handle_release(ev_m)
        assert w.processor.controllers_dict["mode"].value == expected
        assert w.processor.controllers_dict["bypass"].value == 0

    # Long tap mode button toggles bypass ON and turns everything grey
    w._handle_press(ev_m)
    w.fire_timers()
    w._handle_release(ev_m)
    assert w.processor.controllers_dict["bypass"].value == 1
    assert w.processor.controllers_dict["mode"].value == 0  # mode preserved
    texts = [kw.get("text", "") for kind, _, kw in w.widget_canvas.items if kind == "t"]
    assert "BYPASS" in texts
    for _, _, kw in w.widget_canvas.items:
        for key in ("fill", "outline"):
            c = kw.get(key)
            assert _is_neutral_grey(c), f"Non-grey color {c!r} in bypass mode"

    # Second long tap toggles bypass OFF
    w._handle_press(ev_m)
    w.fire_timers()
    w._handle_release(ev_m)
    assert w.processor.controllers_dict["bypass"].value == 0
    assert w.processor.controllers_dict["mode"].value == 0

    # Toggle AUTO REL and EXT SC
    s = w.hit_rects["sw_auto_release"]
    w._handle_press(types.SimpleNamespace(x=(s[0] + s[2]) * 0.5, y=(s[1] + s[3]) * 0.5))
    assert w.processor.controllers_dict["auto_release"].value == 1

    e = w.hit_rects["sw_sc_source"]
    w._handle_press(types.SimpleNamespace(x=(e[0] + e[2]) * 0.5, y=(e[1] + e[3]) * 0.5))
    assert w.processor.controllers_dict["sc_source"].value == 1
    assert cv._by_id[w._items["p2_sc_txt"]][2].get("text") == "EXT SC"
    assert cv._by_id[w._items["p2_sc_txt"]][2].get("state") == "normal"
    w._handle_press(types.SimpleNamespace(x=(e[0] + e[2]) * 0.5, y=(e[1] + e[3]) * 0.5))
    assert w.processor.controllers_dict["sc_source"].value == 0

    # Drag on transfer curve + release flush
    gx0, gy0, gx1, gy1 = w.graph_box
    w._handle_press(types.SimpleNamespace(x=gx0 + (gx1 - gx0) * 0.5, y=gy0 + (gy1 - gy0) * 0.5))
    assert -35.0 <= w.processor.controllers_dict["threshold"].value <= -25.0
    assert 3.0 <= w.processor.controllers_dict["ratio"].value <= 6.0
    w._handle_motion(types.SimpleNamespace(x=gx0 + (gx1 - gx0) * 0.25, y=gy0 + (gy1 - gy0) * 0.25))
    w._handle_release(None)
    assert -48.0 <= w.processor.controllers_dict["threshold"].value <= -42.0

    # Switch to Sidechain tab (zero delete/create), test KICK preset, graph drag, and return to MAIN
    assert abs(mod.sc_filter_response_db(1000.0, 20.0, 20000.0, 6.0) - 6.0) < 0.05
    assert mod.sc_filter_response_db(2000.0, 30.0, 200.0, 0.0) < -20.0
    cv.reset_stats()
    vt = w.hit_rects["view_toggle"]
    w._handle_press(types.SimpleNamespace(x=(vt[0] + vt[2]) * 0.5, y=(vt[1] + vt[3]) * 0.5))
    assert w._view == "sc"
    assert cv.delete_calls == 0 and cv.create_calls == 0

    kb = w.hit_rects["sc_btn_kick"]
    w._handle_press(types.SimpleNamespace(x=(kb[0] + kb[2]) * 0.5, y=(kb[1] + kb[3]) * 0.5))
    assert w.processor.controllers_dict["sc_hpf"].value == 30.0
    assert w.processor.controllers_dict["sc_lpf"].value == 200.0
    assert w.processor.controllers_dict["sc_gain"].value == 0.0

    fx0, fy0, fx1, fy1 = w.sc_graph_box
    w._handle_press(types.SimpleNamespace(x=fx0 + (fx1 - fx0) * 0.75, y=fy0 + (fy1 - fy0) * 0.25))
    w._handle_release(None)
    assert w.processor.controllers_dict["sc_lpf"].value > 1000.0
    assert w.processor.controllers_dict["sc_gain"].value > 5.0

    bb = w.hit_rects["sc_btn_back"]
    cv.reset_stats()
    w._handle_press(types.SimpleNamespace(x=(bb[0] + bb[2]) * 0.5, y=(bb[1] + bb[3]) * 0.5))
    assert w._view == "main"
    assert cv.delete_calls == 0 and cv.create_calls == 0

    # Resize rebuilds cleanly
    cv.reset_stats()
    w.on_size(types.SimpleNamespace(width=480, height=300))
    assert cv.delete_calls == 1
    assert cv.create_calls > 20

    print("widget_check: passed")


def performance_check():
    cls = mod.zynthian_widget_eka_press
    clock = [100.0]
    mod.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    w = cls(None)
    cv = w.widget_canvas
    w.refresh_gui()
    assert not cv.items
    w.set_processor(_Host())
    w.monitors = None
    ctrls = w.processor.controllers_dict
    def tick(n=1, dt=.032):
        for _ in range(n):
            clock[0] += dt
            w.update()
    def idle_canvas():
        assert cv.create_calls == cv.delete_calls == cv.coords_calls == cv.config_calls == 0
    tick()
    cv.reset_stats()
    tick(300)
    idle_canvas()
    # Monitor IPC is throttled to ~10 Hz (REFRESH_SEC=0.10), not 30 Hz
    assert 70 <= w.super_update_calls <= 110, f"Unexpected monitor poll count: {w.super_update_calls}"

    # Constant non-zero history must settle just as silence does.
    w.monitors = {"in_peak": -9, "out_peak": -15, "sc_peak": -8, "gr_db": 6.5}
    tick(200)
    assert w.in_ring == [-9] * mod.TRACE_STEPS and w.gr_ring == [6.5] * mod.TRACE_STEPS
    cv.reset_stats()
    tick(100)
    idle_canvas()
    before = tuple(w.in_ring), tuple(w.out_ring), tuple(w.gr_ring)
    clock[0] += .2
    for _ in range(20): w.refresh_gui(sample_telemetry=False)
    assert before == (tuple(w.in_ring), tuple(w.out_ring), tuple(w.gr_ring))
    idle_canvas()
    tick()
    polls = w.super_update_calls
    before_curve = list(cv._by_id[w._items["p1_curve"]][1])
    ctrls["threshold"].value = -30
    w.update()  # same time, knob turn redraws immediately without blocking monitor IPC
    assert w.super_update_calls == polls
    assert cv._by_id[w._items["p1_curve"]][1] != before_curve
    assert before == (tuple(w.in_ring), tuple(w.out_ring), tuple(w.gr_ring))
    assert cv.create_calls == cv.delete_calls == 0

    # Bypass on a due sample tick immediately clears historical GR and its hold.
    clock[0] += .3
    ctrls["bypass"].value = 1
    w.update()
    assert w.gr_ring == [0] * mod.TRACE_STEPS and w.hold_gr == 0
    assert cv._by_id[w._items["p2_gr_poly"]][2]["state"] == "hidden"
    ctrls["bypass"].value = 0
    tick(10)
    assert w.gr_ring[-1] == 6.5

    # All mode/toggle/bypass combinations and live levels reuse the layout's items.
    ids = set(cv._by_id)
    cv.reset_stats()
    for mode in range(4):
        ctrls["mode"].value = mode
        for flags in range(1 << len(mod.SWITCH_BUTTONS)):
            for i, (sym, _, _) in enumerate(mod.SWITCH_BUTTONS): ctrls[sym].value = (flags >> i) & 1
            for bypass in (0, 1):
                ctrls["bypass"].value = bypass
                w.monitors = {"in_peak": -5 - mode, "out_peak": -9 - mode,
                              "sc_peak": -7, "gr_db": 2 + flags}
                tick(1, .26)
                assert set(cv._by_id) == ids and cv.create_calls == cv.delete_calls == 0
    ctrls["bypass"].value = 0
    w.monitors = {}
    tick(200)
    assert w.hold_in == w.hold_out == mod.FLOOR_DB and w.hold_gr == 0
    cv.reset_stats()
    tick(100)
    idle_canvas()

    # Pointer motion leaving the button cancels its one-shot hold timer.
    def mode_event():
        x0, y0, x1, y1 = w.hit_rects["mode_cycle"]
        return types.SimpleNamespace(x=(x0+x1)/2, y=(y0+y1)/2)
    event = mode_event()
    mode, bypass = ctrls["mode"].value, ctrls["bypass"].value
    w._handle_press(event)
    assert len(w._timers) == 1
    w._handle_motion(types.SimpleNamespace(x=0, y=0))
    w.fire_timers()
    w._handle_release(event)
    assert not w._timers and ctrls["mode"].value == mode and ctrls["bypass"].value == bypass

    # Hiding/destroying mid-hold cannot toggle bypass or cycle the mode later.
    w._handle_press(event)
    w.hide()
    w.fire_timers()
    w._on_mode_long_press()  # a callback already queued before cancellation
    w._handle_release(event)
    assert not w._timers and not w._mode_pressed
    assert ctrls["mode"].value == mode and ctrls["bypass"].value == bypass
    w.shown = True
    w._handle_press(event)
    w._handle_destroy()
    w.fire_timers()
    assert not w._timers and ctrls["bypass"].value == bypass
    w._handle_press(event)
    w.zyngui_control.shown = False
    w.fire_timers()
    assert not w._mode_pressed and ctrls["bypass"].value == bypass
    w.zyngui_control.shown = True
    w._handle_press(event)
    w.zyngui_control.shown = False
    clock[0] += .6
    w._handle_release(event)  # queued release before a hold callback was delivered
    assert not w._timers and ctrls["bypass"].value == bypass
    assert ctrls["mode"].value == mode
    w.zyngui_control.shown = True
    # The release fallback still works if no timer callback was delivered.
    w._handle_press(event)
    clock[0] += .6
    w._handle_release(event)
    assert ctrls["bypass"].value == 1 - bypass and not w._timers

    # Hidden updates cannot request monitors, redraw or append history.
    w.hide()
    cv.reset_stats()
    polls = w.super_update_calls
    rings = tuple(w.in_ring), tuple(w.out_ring), tuple(w.gr_ring)
    ctrls["threshold"].value = -42
    tick(10)
    idle_canvas()
    assert w.super_update_calls == polls and rings == (tuple(w.in_ring), tuple(w.out_ring), tuple(w.gr_ring))
    w.shown = True
    w.zyngui_control.shown = False
    tick(10)
    idle_canvas()
    assert w.super_update_calls == polls
    w.zyngui_control.shown = True
    clock[0] += .3
    tick()
    assert w.super_update_calls == polls + 1
    # Rebuild invalidation must still populate the whole frame even at the same size.
    cv.reset_stats()
    w._layout_size = None
    w.refresh_gui(sample_telemetry=False)
    assert cv.create_calls > 20 and cv.delete_calls == 1
    for width, height in ((800,480), (320,240), (640,380)):
        previous = w.graph_box
        w.on_size(types.SimpleNamespace(width=width, height=height))
        assert w.graph_box != previous
    cv.reset_stats()
    w.on_size(types.SimpleNamespace(width=640, height=380))
    idle_canvas()
    print("Press: constant/silent history, all modes/toggles, host lifecycle, bypass GR reset and safe hold timers OK")


if __name__ == "__main__":
    main()
    performance_check()
