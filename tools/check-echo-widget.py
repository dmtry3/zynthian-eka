#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Echo touch gestures, fixed canvas items and host-driven FX returns, without Tk or JACK."""
import importlib.util
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "plugins/echo"


class _StubCanvas:
    def __init__(self, *args, **kwargs):
        self.items = {}
        self.calls = []
        self.next_id = 1
    def grid(self, **kwargs): pass
    def bind(self, *args, **kwargs): pass
    def winfo_width(self): return 640
    def winfo_height(self): return 380
    def delete(self, *args):
        self.calls.append(("delete", args))
        self.items.clear()
    def _create(self, kind, coords, options):
        item = self.next_id
        self.next_id += 1
        self.items[item] = [kind, coords, dict(options)]
        self.calls.append(("create", item))
        return item
    def create_rectangle(self, *args, **kwargs): return self._create("r", args, kwargs)
    def create_line(self, *args, **kwargs): return self._create("l", args, kwargs)
    def create_polygon(self, *args, **kwargs): return self._create("p", args, kwargs)
    def create_oval(self, *args, **kwargs): return self._create("o", args, kwargs)
    def create_text(self, *args, **kwargs): return self._create("t", args, kwargs)
    def coords(self, item, *coords):
        assert self.items[item][1] != coords, "Unchanged coordinates sent to Tk"
        self.items[item][1] = coords
        self.calls.append(("coords", item))
    def itemconfigure(self, item, **kwargs):
        assert all(self.items[item][2].get(k) != v for k, v in kwargs.items())
        self.items[item][2].update(kwargs)
        self.calls.append(("configure", item))


class _StubBase:
    def __init__(self, parent):
        self.parent = parent
        self.width = 640
        self.height = 380
        self.processor = None
        self.monitors = {}
        self.shown = True
        self.monitor_requests = 0
    def update(self):
        if self.shown and self.zyngui_control.shown:
            self.get_monitors()
            self.refresh_gui()
    def get_monitors(self):
        self.monitor_requests += 1
    def hide(self):
        self.shown = False
    def set_processor(self, processor):
        self.processor = processor
    def on_size(self, event):
        changed = (event.width, event.height) != (self.width, self.height)
        self.width, self.height = event.width, event.height
        return changed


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
    "zynthian_widget_eka_echo",
    ROOT / "ui/zynthian_widget_eka_echo.py",
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class _Knob:
    def __init__(self, v, name=""):
        self.value = v
        self.short_name = name
    def set_value(self, v):
        self.value = v


class _StubZGuiCtrl:
    def __init__(self, zctrl):
        self.zctrl = zctrl
        self.title = zctrl.short_name
    def set_title(self, t):
        self.title = t


class _Host:
    def __init__(self):
        self.controllers_dict = {
            "time_l": _Knob(375.0), "time_r": _Knob(500.0), "feedback": _Knob(42.0), "mix": _Knob(35.0),
            "mode": _Knob(1), "routing": _Knob(0), "sync": _Knob(1), "width": _Knob(100.0),
            "hpf_hz": _Knob(80.0), "lpf_hz": _Knob(8500.0), "drive_pct": _Knob(15.0), "diffuse_pct": _Knob(0.0),
            "mod_rate": _Knob(0.6), "mod_depth": _Knob(18.0), "duck_pct": _Knob(0.0), "duck_rel": _Knob(220.0),
            "freeze": _Knob(0), "trails": _Knob(0), "output_db": _Knob(0.0), "bypass": _Knob(0),
            "time_fx": _Knob(0.0), "time_link": _Knob(1), "filter_fx": _Knob(0.0), "wash_fx": _Knob(0.0), "fx_zero": _Knob(0),
            "time_smooth": _Knob(50.0),
        }


class _StubCtrlScreen:
    def __init__(self, proc):
        self.list_data = [
            ("g_time", 0, "Time", proc, 0),
            ("g_fx", 1, "Effects", proc, 1),
            ("g_mode", 2, "Mode & Sync", proc, 2),
            ("g_tone", 3, "Tone", proc, 3),
            ("g_motion", 4, "Motion", proc, 4),
            ("g_perf", 5, "Perform", proc, 5),
        ]
        self.selected_index = 0
        self.shown = True
        self.zgui_controllers = [
            _StubZGuiCtrl(proc.controllers_dict["time_l"]),
            _StubZGuiCtrl(proc.controllers_dict["time_r"]),
        ]
    def select(self, i):
        self.selected_index = i


def _center(rect):
    return types.SimpleNamespace(x=(rect[0] + rect[2]) * 0.5, y=(rect[1] + rect[3]) * 0.5)


def main():
    assert mod.MULTI_INSTANCE is True
    lbl, ms = mod.nearest_division(380.0, 120.0)
    assert lbl == "1/8." and abs(ms - 375.0) < 0.5

    w = mod.zynthian_widget_eka_echo(None)
    w.processor = _Host()
    w.zyngui_control = _StubCtrlScreen(w.processor)
    w.monitors = {
        "in_peak": -10.0, "out_peak": -8.0, "wet_l_db": -14.0, "wet_r_db": -16.0,
        "duck_db": 4.0, "actual_ms_l": 375.0, "actual_ms_r": 500.0, "host_bpm": 120.0,
    }
    w.refresh_gui()
    assert len(w.widget_canvas.items) > 25
    # Bottom button order on main screen: FX | ROUTE | SYNC | MODE | TRAILS | FREEZE
    main_order = sorted(w.hit_rects.keys(), key=lambda k: w.hit_rects[k][0])
    assert main_order == ["fx", "route", "sync", "mode", "trails", "freeze"], main_order
    # With Sync ON at 120 BPM (375ms=1/8., 500ms=1/4), encoder titles show note divisions
    assert w.zyngui_control.zgui_controllers[0].title == "Time L 1/8."
    assert w.zyngui_control.zgui_controllers[1].title == "Time R 1/4"

    # Changing host BPM (120 -> 60) keeps the same note divisions on encoder titles
    w.monitors = dict(w.monitors, host_bpm=60.0, actual_ms_l=750.0, actual_ms_r=1000.0)
    w._next_sample = 0.0
    w.refresh_gui()
    assert w.zyngui_control.zgui_controllers[0].title == "Time L 1/8."
    assert w.zyngui_control.zgui_controllers[1].title == "Time R 1/4"

    # Synced Tap Map drag at 60 BPM writes 120-BPM reference ms to time_l/time_r
    gx0, gy0, gx1, gy1 = w.tap_box
    x_quarter_at_60 = w._ms_to_x(1000.0, gx0, gx1)
    w._on_press(types.SimpleNamespace(x=x_quarter_at_60, y=gy0 + (gy1 - gy0) * 0.2))
    w._on_release(types.SimpleNamespace(x=x_quarter_at_60, y=gy0 + (gy1 - gy0) * 0.2))
    assert abs(w.processor.controllers_dict["time_l"].value - 500.0) < 0.5
    assert w.zyngui_control.zgui_controllers[0].title == "Time L 1/4"

    # Restore 120 BPM state for remaining checks
    w.processor.controllers_dict["time_l"].value = 375.0
    w.processor.controllers_dict["time_r"].value = 500.0
    w.monitors = dict(w.monitors, host_bpm=120.0, actual_ms_l=375.0, actual_ms_r=500.0)
    w._next_sample = 0.0
    w.refresh_gui()
    assert w.zyngui_control.zgui_controllers[0].title == "Time L 1/8."
    assert w.zyngui_control.zgui_controllers[1].title == "Time R 1/4"

    # Toggle Sync OFF -> encoder titles return to plain "Time L" / "Time R"
    w._on_press(_center(w.hit_rects["sync"]))
    assert w.zyngui_control.zgui_controllers[0].title == "Time L"
    assert w.zyngui_control.zgui_controllers[1].title == "Time R"
    # Toggle Sync back ON
    w._on_press(_center(w.hit_rects["sync"]))
    assert w.zyngui_control.zgui_controllers[0].title == "Time L 1/8."

    # Cycle MODE -> switches to g_mode (index 2)
    w._on_press(_center(w.hit_rects["mode"]))
    assert w.processor.controllers_dict["mode"].value == 2
    assert w.zyngui_control.selected_index == 2

    # Cycle ROUTE
    w._on_press(_center(w.hit_rects["route"]))
    assert w.processor.controllers_dict["routing"].value == 1

    # Toggle FREEZE -> switches to g_perf (index 5)
    w._on_press(_center(w.hit_rects["freeze"]))
    assert w.processor.controllers_dict["freeze"].value == 1
    assert w.zyngui_control.selected_index == 5

    # Short tap TRAILS -> toggles Mute In (not bypass)
    w._on_press(_center(w.hit_rects["trails"]))
    w._on_release(_center(w.hit_rects["trails"]))
    assert w.processor.controllers_dict["trails"].value == 1
    assert w.processor.controllers_dict["bypass"].value == 0

    # Long press TRAILS -> toggles BYPASS (grayscale)
    w._on_press(_center(w.hit_rects["trails"]))
    w.drag_mode = ("trails", time.monotonic() - 1.0)
    w._on_release(_center(w.hit_rects["trails"]))
    assert w.processor.controllers_dict["bypass"].value == 1

    # Drag L handle on Tap Map (with time_link=1) to max edge and back -> preserves L/R ratio
    w.processor.controllers_dict["sync"].value = 0
    w.processor.controllers_dict["time_l"].value = 300.0
    w.processor.controllers_dict["time_r"].value = 600.0
    gx0, gy0, gx1, gy1 = w.tap_box
    w._on_press(types.SimpleNamespace(x=gx1, y=gy0 + (gy1 - gy0) * 0.2))
    assert w.processor.controllers_dict["time_r"].value == 2500.0
    w._on_motion(types.SimpleNamespace(x=gx0 + (gx1 - gx0) * 0.4, y=gy0 + (gy1 - gy0) * 0.2))
    w._on_release(types.SimpleNamespace(x=gx0 + (gx1 - gx0) * 0.4, y=gy0 + (gy1 - gy0) * 0.2))
    assert w.zyngui_control.selected_index == 0
    tl_after = w.processor.controllers_dict["time_l"].value
    tr_after = w.processor.controllers_dict["time_r"].value
    assert abs((tr_after / tl_after) - 2.0) < 0.05
    w.processor.controllers_dict["sync"].value = 1

    # Open dedicated FX screen -> switches to g_fx (index 1)
    w._on_press(_center(w.hit_rects["fx"]))
    assert w.fx_view is True
    assert w.zyngui_control.selected_index == 1
    # Bottom button order on FX screen: MAIN (fx) | LINK | SNAP | ZERO | TRAILS | FREEZE
    fx_bottom = sorted([k for k in w.hit_rects if not k.startswith("z_")], key=lambda k: w.hit_rects[k][0])
    assert fx_bottom == ["fx", "link", "snap", "zero", "trails", "freeze"], fx_bottom

    # Drag X-Y pad (top-right: +time_fx, +filter_fx HPF), verify base time_l/time_r untouched
    base_l = w.processor.controllers_dict["time_l"].value
    base_r = w.processor.controllers_dict["time_r"].value
    px0, py0, px1, py1 = w.xy_box
    w._on_press(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.85, y=py0 + (py1 - py0) * 0.15))
    w._on_release(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.85, y=py0 + (py1 - py0) * 0.15))
    assert w.processor.controllers_dict["time_fx"].value > 50.0
    assert w.processor.controllers_dict["filter_fx"].value > 50.0
    assert w.processor.controllers_dict["time_l"].value == base_l
    assert w.processor.controllers_dict["time_r"].value == base_r

    # Drag bottom WASH FX slider, then elastic reset via its "0" button (and instant on 2nd tap)
    sx0, sy0, sx1, sy1, _ = w.fx_sliders["wash_fx"]
    w._on_press(types.SimpleNamespace(x=sx0 + (sx1 - sx0) * 0.75, y=(sy0 + sy1) * 0.5))
    w._on_release(types.SimpleNamespace(x=sx0 + (sx1 - sx0) * 0.75, y=(sy0 + sy1) * 0.5))
    wash_start = w.processor.controllers_dict["wash_fx"].value
    assert wash_start > 60.0
    w._on_press(_center(w.hit_rects["z_wash_fx"]))
    assert "wash_fx" in w._spring
    w._step_spring(0.05)
    assert 0.0 < w.processor.controllers_dict["wash_fx"].value < wash_start
    # Second tap on "0" snaps immediately to 0.0
    w._on_press(_center(w.hit_rects["z_wash_fx"]))
    assert w.processor.controllers_dict["wash_fx"].value == 0.0

    # Drag bottom SMOOTH slider (time_smooth) and verify SNAP 0 / ZERO 0 never reset it
    smx0, smy0, smx1, smy1, _ = w.fx_sliders["time_smooth"]
    w._on_press(types.SimpleNamespace(x=smx0 + (smx1 - smx0) * 0.8, y=(smy0 + smy1) * 0.5))
    w._on_release(types.SimpleNamespace(x=smx0 + (smx1 - smx0) * 0.8, y=(smy0 + smy1) * 0.5))
    smooth_val = w.processor.controllers_dict["time_smooth"].value
    assert smooth_val > 70.0

    # Reset all FX via ZERO 0 -> starts soft elastic return, settles to 0.0
    w._on_press(_center(w.hit_rects["zero"]))
    assert "time_fx" in w._spring and "filter_fx" in w._spring
    for _ in range(45):
        w._step_spring(0.033)
    assert w.processor.controllers_dict["time_fx"].value == 0.0
    assert w.processor.controllers_dict["filter_fx"].value == 0.0
    assert w.processor.controllers_dict["time_smooth"].value == smooth_val

    # MIDI-mappable fx_zero port resets all FX and self-clears to 0
    w.processor.controllers_dict["time_fx"].value = 50.0
    w.processor.controllers_dict["filter_fx"].value = -40.0
    w.processor.controllers_dict["wash_fx"].value = 70.0
    w.processor.controllers_dict["fx_zero"].value = 1
    w.refresh_gui()
    assert w.processor.controllers_dict["time_fx"].value == 0.0
    assert w.processor.controllers_dict["filter_fx"].value == 0.0
    assert w.processor.controllers_dict["wash_fx"].value == 0.0
    assert w.processor.controllers_dict["fx_zero"].value == 0

    # Enable SNAP 0 (elastic spring return) -> releasing X-Y glides softly & elastically back to (0, 0)
    w._on_press(_center(w.hit_rects["snap"]))
    assert w.fx_snap is True
    w._on_press(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.15, y=py0 + (py1 - py0) * 0.85))
    assert w.processor.controllers_dict["time_fx"].value < -50.0
    assert w.processor.controllers_dict["filter_fx"].value < -50.0
    w._on_release(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.15, y=py0 + (py1 - py0) * 0.85))
    assert "time_fx" in w._spring and "filter_fx" in w._spring
    # Not an abrupt instant jump: still mid-flight after 66 ms
    w._step_spring(0.033)
    w._step_spring(0.033)
    assert w.processor.controllers_dict["time_fx"].value < -20.0
    # Elastic overshoot > 0 briefly before settling cleanly to exact (0, 0)
    saw_overshoot = False
    for _ in range(45):
        w._step_spring(0.033)
        if w.processor.controllers_dict["time_fx"].value > 0.5:
            saw_overshoot = True
    assert saw_overshoot
    assert w.processor.controllers_dict["time_fx"].value == 0.0
    assert w.processor.controllers_dict["filter_fx"].value == 0.0
    assert not w._spring
    # Dragging SMOOTH slider with SNAP 0 ON does not spring back to 0
    w._on_press(types.SimpleNamespace(x=smx0 + (smx1 - smx0) * 0.65, y=(smy0 + smy1) * 0.5))
    w._on_release(types.SimpleNamespace(x=smx0 + (smx1 - smx0) * 0.65, y=(smy0 + smy1) * 0.5))
    assert "time_smooth" not in w._spring
    assert w.processor.controllers_dict["time_smooth"].value > 55.0

    # Toggle LINK off on FX screen, return to MAIN, verify dragging L no longer moves R
    w._on_press(_center(w.hit_rects["link"]))
    assert w.processor.controllers_dict["time_link"].value == 0
    w._on_press(_center(w.hit_rects["fx"]))
    assert w.fx_view is False
    r_before = w.processor.controllers_dict["time_r"].value
    w._on_press(types.SimpleNamespace(x=gx0 + (gx1 - gx0) * 0.35, y=gy0 + (gy1 - gy0) * 0.2))
    w._on_release(types.SimpleNamespace(x=gx0 + (gx1 - gx0) * 0.35, y=gy0 + (gy1 - gy0) * 0.2))
    assert w.processor.controllers_dict["time_r"].value == r_before

    # Drag Tone bar -> switches to g_tone (index 3)
    tx0, ty0, tx1, ty1 = w.tone_box
    w._on_press(types.SimpleNamespace(x=tx0 + (tx1 - tx0) * 0.15, y=(ty0 + ty1) * 0.5))
    w._on_release(types.SimpleNamespace(x=tx0 + (tx1 - tx0) * 0.15, y=(ty0 + ty1) * 0.5))
    assert w.zyngui_control.selected_index == 3

    print("widget_check: passed")


def performance_check():
    cls = mod.zynthian_widget_eka_echo
    assert "_schedule_spring" not in cls.__dict__
    clock = [100.0]
    mod.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    w = cls(None)
    cv = w.widget_canvas
    ids = set(cv.items)
    assert ids and all(item[2]["state"] == "hidden" for item in cv.items.values())
    cv.calls.clear()
    w.refresh_gui()  # no processor yet
    assert not cv.calls
    w.set_processor(_Host())
    w.zyngui_control = _StubCtrlScreen(w.processor)
    w.monitors = None  # the host's first asynchronous reply has not arrived
    ctrls = w.processor.controllers_dict
    def tick(n=1, dt=.032):
        for _ in range(n):
            clock[0] += dt
            w.update()
    def fixed_items():
        assert set(cv.items) == ids
        assert all(kind in {"coords", "configure"} for kind, _ in cv.calls)
        visible = {key for key, (item, _, _) in w._items.items()
                   if cv.items[item][2]["state"] == "normal"}
        assert visible == w._visible
    tick()
    cv.calls.clear()
    tick(300)
    assert not cv.calls, "Idle display must leave Tk alone"
    # Monitor IPC is throttled to ~10 Hz (REFRESH_SEC=0.10), not 30 Hz
    assert 70 <= w.monitor_requests <= 110, f"Unexpected monitor poll count: {w.monitor_requests}"

    w.monitors = {"in_peak": -12.3, "out_peak": -10.7, "duck_db": 3.5,
                  "wet_l_db": -9.1, "wet_r_db": -18.3}
    tick(4)
    assert cv.calls and w.wet_l_ring[-1] == -9.1
    fixed_items()
    tick(220)  # let the scrolling history fill with a constant signal
    cv.calls.clear()
    tick(100)
    assert not cv.calls, "A constant history must stop redrawing"

    # Knob turn redraws immediately without triggering immediate monitor IPC or advancing history
    history = w.wet_l_ring.copy(), w.wet_r_ring.copy()
    polls = w.monitor_requests
    ctrls["feedback"].value = 65.0
    w.update()
    assert w.monitor_requests == polls, "Knob move should not trigger immediate monitor IPC"
    assert cv.calls, "Knob move should redraw immediately"
    assert history == (w.wet_l_ring, w.wet_r_ring), "Knob redraw must not advance history"
    for _ in range(20): w.refresh_gui()
    assert history == (w.wet_l_ring, w.wet_r_ring), "Touch redraws must not advance history"
    w.monitors = {}
    tick(220)
    assert w.hold_in == w.hold_out == mod.FLOOR_DB and w.hold_duck == 0
    cv.calls.clear()
    tick(100)
    assert not cv.calls, "Telemetry must settle after a transient"

    # Exercise every drawing branch and maximum tap counts without any allocations.
    for routing in range(3):
        ctrls["routing"].value = routing
        for sync in (0, 1):
            ctrls["sync"].value = sync
            ctrls["time_l"].value = ctrls["time_r"].value = 5
            ctrls["feedback"].value = 110
            w.monitors = {"actual_ms_l": 5, "actual_ms_r": 5, "host_bpm": 400,
                          "wet_l_db": -10, "wet_r_db": -20, "duck_db": 6}
            for mode in range(4):
                ctrls["mode"].value = mode
                for bypass in (0, 1):
                    ctrls["bypass"].value = bypass
                    ctrls["freeze"].value = mode % 2
                    ctrls["time_fx"].value = mode * 30
                    ctrls["filter_fx"].value = -mode * 30
                    ctrls["wash_fx"].value = mode * 30
                    for view in (False, True):
                        w.fx_view = view
                        w.fx_snap = not view
                        tick(1, .26)
                        fixed_items()
                        if not view:
                            prefix, count = ("pp_dot_", 18) if routing == 1 else ("tap_dot_", 32)
                            assert sum(key.startswith(prefix) for key in w._visible) == count
                        if view:
                            assert "fx_bg" in w._visible and "main_bg" not in w._visible
                        else:
                            assert "main_bg" in w._visible and "fx_bg" not in w._visible
    for width, height in ((800, 480), (320, 240), (640, 380)):
        previous_box = w.xy_box
        w.on_size(types.SimpleNamespace(width=width, height=height))
        fixed_items()
        assert w.xy_box != previous_box

    # Springs advance only on host refreshes, keep the elastic overshoot and settle.
    ctrls["time_smooth"].value = 73
    for key, value in (("time_fx", -70), ("filter_fx", 50), ("wash_fx", 80)):
        ctrls[key].value = value
    w._start_spring(("time_fx", "filter_fx", "wash_fx"))
    start = ctrls["time_fx"].value
    w.refresh_gui()
    assert ctrls["time_fx"].value == start, "No independent timer or extra spring step"
    overshoot = False
    for _ in range(150):
        tick()
        overshoot |= ctrls["time_fx"].value > .5
        fixed_items()
    assert overshoot and not w._spring
    assert all(ctrls[key].value == 0 for key in ("time_fx", "filter_fx", "wash_fx"))
    assert ctrls["time_smooth"].value == 73

    # An external edit takes ownership from the spring and survives hide().
    ctrls["time_fx"].value = 60
    w._start_spring(("time_fx",))
    ctrls["time_fx"].value = -35
    tick()
    assert ctrls["time_fx"].value == -35 and not w._spring
    w.hide()
    assert ctrls["time_fx"].value == -35
    w.shown = True
    ctrls["time_fx"].value = 60
    w._start_spring(("time_fx",))
    ctrls["time_fx"].value = -25
    w.hide()
    assert ctrls["time_fx"].value == -25 and not w._spring

    # Active returns finish when hidden, while HOLD and SMOOTH keep their values.
    w.shown = True
    ctrls["wash_fx"].value = 75
    w._start_spring(("wash_fx",))
    w.hide()
    assert ctrls["wash_fx"].value == 0 and not w._spring
    assert ctrls["time_fx"].value == -25 and ctrls["time_smooth"].value == 73
    cv.calls.clear()
    requests = w.monitor_requests
    tick(10)
    assert not cv.calls and w.monitor_requests == requests
    w.shown = True
    w.zyngui_control.shown = False
    tick(10)
    assert not cv.calls and w.monitor_requests == requests
    w.zyngui_control.shown = True
    tick()
    assert w.monitor_requests == requests + 1
    w.fx_snap = True
    w.drag_mode = ("xy",)
    ctrls["time_fx"].value = 50
    ctrls["filter_fx"].value = -50
    w.hide()
    assert ctrls["time_fx"].value == ctrls["filter_fx"].value == 0
    ctrls["wash_fx"].value = 80
    w._start_spring(("wash_fx",))
    w._on_destroy()
    assert ctrls["wash_fx"].value == 0 and not w._spring
    print(f"Echo retained canvas: {len(ids)} fixed items; idle, history, modes, resize and host-driven springs OK")


if __name__ == "__main__":
    main()
    performance_check()
