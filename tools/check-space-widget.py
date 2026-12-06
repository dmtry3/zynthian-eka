#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Space touch gestures and retained stage/FX rendering, without Tk or JACK."""
import importlib.util
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "plugins/space"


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
    def create_arc(self, *args, **kwargs): return self._create("a", args, kwargs)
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
    "zynthian_widget_eka_space",
    ROOT / "ui/zynthian_widget_eka_space.py",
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
            "pan": _Knob(0.0), "width": _Knob(100.0), "depth": _Knob(0.0), "tilt": _Knob(0.0),
            "mode": _Knob(1), "widen": _Knob(30.0), "spread_ms": _Knob(14.0), "room_pct": _Knob(15.0),
            "mod_shape": _Knob(0), "mod_rate": _Knob(0.5), "mod_depth": _Knob(25.0), "sync": _Knob(1),
            "mono_low": _Knob(120.0), "side_hpf": _Knob(90.0), "side_air": _Knob(1.5), "env_width": _Knob(0.0),
            "pan_fx": _Knob(0.0), "width_fx": _Knob(0.0), "spin_fx": _Knob(0.0), "fx_zero": _Knob(0),
            "audition": _Knob(0), "safe_phase": _Knob(0), "mix": _Knob(100.0), "output_db": _Knob(0.0), "bypass": _Knob(0),
        }


class _StubCtrlScreen:
    def __init__(self, proc):
        self.list_data = [
            ("g_stage",  0, "Stage",      proc, 0),
            ("g_widen",  1, "Widener",    proc, 1),
            ("g_motion", 2, "Motion",     proc, 2),
            ("g_focus",  3, "Bass & Air", proc, 3),
            ("g_fx",     4, "Live FX",    proc, 4),
            ("g_master", 5, "Master",     proc, 5),
        ]
        self.selected_index = 0
        self.shown = True
        self.zgui_controllers = [
            _StubZGuiCtrl(proc.controllers_dict["mod_rate"]),
        ]
    def select(self, i):
        self.selected_index = i


def _center(rect):
    return types.SimpleNamespace(x=(rect[0] + rect[2]) * 0.5, y=(rect[1] + rect[3]) * 0.5)


def main():
    assert mod.MULTI_INSTANCE is True
    lbl, hz = mod.nearest_rate_division(0.5, 120.0)
    assert lbl == "1 bar" and abs(hz - 0.5) < 0.01

    w = mod.zynthian_widget_eka_space(None)
    w.processor = _Host()
    w.zyngui_control = _StubCtrlScreen(w.processor)
    w.monitors = {
        "in_peak": -9.0, "out_peak": -8.0, "mid_db": -10.0, "side_db": -14.0,
        "corr": 0.82, "balance": 0.0, "eff_pan": 0.0, "eff_width": 100.0,
        "eff_depth": 0.0, "host_bpm": 120.0,
    }
    w.refresh_gui()
    assert len(w.widget_canvas.items) > 25
    assert w.zyngui_control.zgui_controllers[0].title == "Mod Rate 1 bar"

    # Toggle Sync OFF -> encoder title returns to plain "Mod Rate"
    w._on_press(_center(w.hit_rects["sync"]))
    assert w.zyngui_control.zgui_controllers[0].title == "Mod Rate"
    w._on_press(_center(w.hit_rects["sync"]))
    assert w.zyngui_control.zgui_controllers[0].title == "Mod Rate 1 bar"

    # Cycle MODE -> switches to g_widen (index 1)
    w._on_press(_center(w.hit_rects["mode"]))
    assert w.processor.controllers_dict["mode"].value == 2
    assert w.zyngui_control.selected_index == 1

    # Cycle SHAPE -> switches to g_motion (index 2)
    w._on_press(_center(w.hit_rects["shape"]))
    assert w.processor.controllers_dict["mod_shape"].value == 1
    assert w.zyngui_control.selected_index == 2

    # Cycle AUDITION -> switches to g_master (index 5)
    w._on_press(_center(w.hit_rects["aud"]))
    assert w.processor.controllers_dict["audition"].value == 1
    assert w.zyngui_control.selected_index == 5
    w.processor.controllers_dict["audition"].value = 0

    # Short tap SAFE -> toggles safe_phase
    w._on_press(_center(w.hit_rects["safe"]))
    w._on_release(_center(w.hit_rects["safe"]))
    assert w.processor.controllers_dict["safe_phase"].value == 1
    assert w.processor.controllers_dict["bypass"].value == 0

    # Long press SAFE -> toggles BYPASS (grayscale)
    w._on_press(_center(w.hit_rects["safe"]))
    w.drag_mode = ("safe", time.monotonic() - 1.0)
    w._on_release(_center(w.hit_rects["safe"]))
    assert w.processor.controllers_dict["bypass"].value == 1
    w.processor.controllers_dict["bypass"].value = 0

    # Drag Stage Radar -> moves Pan & Depth and selects g_stage (index 0)
    gx0, gy0, gx1, gy1 = w.stage_box
    w._last_stage_tap = 0.0
    w._on_press(types.SimpleNamespace(x=gx0 + (gx1 - gx0) * 0.78, y=gy0 + (gy1 - gy0) * 0.35))
    w._on_release(types.SimpleNamespace(x=gx0 + (gx1 - gx0) * 0.78, y=gy0 + (gy1 - gy0) * 0.35))
    assert w.zyngui_control.selected_index == 0
    assert w.processor.controllers_dict["pan"].value > 35.0
    assert w.processor.controllers_dict["depth"].value > 40.0

    # Drag Focus bar -> selects g_focus (index 3)
    fx0, fy0, fx1, fy1 = w.focus_box
    w._on_press(types.SimpleNamespace(x=fx0 + (fx1 - fx0) * 0.25, y=(fy0 + fy1) * 0.5))
    w._on_release(types.SimpleNamespace(x=fx0 + (fx1 - fx0) * 0.25, y=(fy0 + fy1) * 0.5))
    assert w.zyngui_control.selected_index == 3

    # Open dedicated FX screen -> switches to g_fx (index 4)
    w._on_press(_center(w.hit_rects["fx"]))
    assert w.fx_view is True
    assert w.zyngui_control.selected_index == 4

    # Drag X-Y pad (top-right: +pan_fx, +width_fx)
    px0, py0, px1, py1 = w.xy_box
    w._on_press(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.85, y=py0 + (py1 - py0) * 0.15))
    w._on_release(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.85, y=py0 + (py1 - py0) * 0.15))
    assert w.processor.controllers_dict["pan_fx"].value > 50.0
    assert w.processor.controllers_dict["width_fx"].value > 50.0

    # Drag SPIN FX slider, then reset via its "0" button
    sx0, sy0, sx1, sy1, _ = w.fx_sliders["spin_fx"]
    w._on_press(types.SimpleNamespace(x=sx0 + (sx1 - sx0) * 0.80, y=(sy0 + sy1) * 0.5))
    w._on_release(types.SimpleNamespace(x=sx0 + (sx1 - sx0) * 0.80, y=(sy0 + sy1) * 0.5))
    assert w.processor.controllers_dict["spin_fx"].value > 65.0
    w._on_press(_center(w.hit_rects["z_spin_fx"]))
    assert w.processor.controllers_dict["spin_fx"].value == 0.0

    # Enable SNAP 0 (spring return) -> dragging X-Y pad and releasing snaps back to (0, 0)
    w._on_press(_center(w.hit_rects["snap"]))
    assert w.fx_snap is True
    w._on_press(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.15, y=py0 + (py1 - py0) * 0.85))
    assert w.processor.controllers_dict["pan_fx"].value < -50.0
    w._on_release(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.15, y=py0 + (py1 - py0) * 0.85))
    assert w.processor.controllers_dict["pan_fx"].value == 0.0
    assert w.processor.controllers_dict["width_fx"].value == 0.0

    print("widget_check: passed")


def performance_check():
    cls = mod.zynthian_widget_eka_space
    clock = [100.0]
    mod.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    w = cls(None)
    cv = w.widget_canvas
    ids = set(cv.items)
    assert len(ids) == 95
    assert all(item[2]["state"] == "hidden" for item in cv.items.values())
    cv.calls.clear()
    w.refresh_gui()  # no processor yet
    assert not cv.calls
    w.set_processor(_Host())
    w.zyngui_control = _StubCtrlScreen(w.processor)
    w.monitors = None  # the first asynchronous monitor reply has not arrived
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
        cv.calls.clear()
    tick(125)  # fill the 28-position trail
    assert len(w.trail) == mod.TRAIL_STEPS
    fixed_items()
    tick(300)
    assert not cv.calls, "An unchanged stage must leave Tk alone"
    # Monitor IPC is throttled to ~10 Hz (REFRESH_SEC=0.10), not 30 Hz
    assert 90 <= w.monitor_requests <= 130, f"Unexpected monitor poll count: {w.monitor_requests}"

    # Knob turn redraws immediately without blocking monitor IPC or adding trail history.
    polls = w.monitor_requests
    trail_before = list(w.trail)
    ctrls["pan"].value = 35.0
    w.update()
    assert w.monitor_requests == polls, "Knob move should not trigger immediate monitor IPC"
    assert cv.calls, "Knob move must still redraw immediately"
    assert w.trail == trail_before, "Knob redraw must not append trail history"
    fixed_items()
    ctrls["pan"].value = 0.0
    clock[0] += 0.35  # let knob-active backoff expire

    w.monitors = {"in_peak": -12.3, "out_peak": -10.7, "mid_db": -14.1,
                  "side_db": -18.3, "eff_pan": 45, "eff_depth": 60,
                  "eff_width": 200, "corr": -.5}
    tick(4)
    assert cv.calls and w.trail[-1] == (45, 200, 60)
    assert "satellite" in w._visible and "cloud" in w._visible
    fixed_items()
    trail = list(w.trail)
    for _ in range(20): w.refresh_gui()
    assert w.trail == trail, "Touch redraws must not add movement history"
    assert not cv.calls
    tick(120)
    fixed_items()
    tick(100)
    assert not cv.calls, "A constant full trail must stop redrawing"
    w.monitors = {}
    tick(200)
    assert w.hold_in == w.hold_out == w.hold_mid == w.hold_side == mod.FLOOR_DB
    fixed_items()
    tick(100)
    assert not cv.calls, "Peak holds and history must settle after a transient"

    # Every mode, shape, audition, sync/bypass state and view uses the same items.
    for mode in range(5):
        ctrls["mode"].value = mode
        for shape in range(5):
            ctrls["mod_shape"].value = shape
            ctrls["pan_fx"].value = mode * 25
            ctrls["width_fx"].value = shape * 25
            ctrls["mod_depth"].value = 0 if shape == 0 else 50
            ctrls["side_air"].value = 0 if shape == 0 else -6
            w.fx_snap = bool(shape % 2)
            for sync in (0, 1):
                ctrls["sync"].value = sync
                for bypass in (0, 1):
                    ctrls["bypass"].value = bypass
                    for audition in range(4):
                        ctrls["audition"].value = audition
                        ctrls["spin_fx"].value = 0 if audition == 0 else 80
                        w.monitors = {"eff_width": 0 if audition == 0 else 300,
                                      "eff_pan": 0 if audition == 0 else -70,
                                      "eff_depth": 30, "corr": (audition - 1.5) / 1.5}
                        for view in (False, True):
                            w.fx_view = view
                            tick(1, .26)
                            fixed_items()
                            if view:
                                assert "fx_bg" in w._visible and "stage_bg" not in w._visible
                            else:
                                assert "stage_bg" in w._visible and "fx_bg" not in w._visible
                                assert ("cloud" in w._visible) == (audition != 0)
                                assert ("focus_air" in w._visible) == (shape != 0)
                                assert ("trail" in w._visible) == (shape != 0 or audition != 0)
    for view in (False, True):
        w.fx_view = view
        for width, height in ((800, 480), (320, 240), (640, 380)):
            previous_box = w.stage_box
            w.on_size(types.SimpleNamespace(width=width, height=height))
            fixed_items()
            assert w.stage_box != previous_box

    # Width dragging, stage double-tap and the focus controls keep their gestures.
    w.fx_view = False
    ctrls["pan"].value, ctrls["depth"].value, ctrls["width"].value = 0, 50, 100
    tick()
    x, y = w.handle_pos["wing_l"]
    w._last_stage_tap = 0
    w._on_press(types.SimpleNamespace(x=x, y=y))
    assert w.drag_mode == ("stage", "width")
    w._on_motion(types.SimpleNamespace(x=x - 20, y=y))
    w._on_release(types.SimpleNamespace(x=x - 20, y=y))
    assert ctrls["width"].value > 100
    w._last_stage_tap = clock[0]
    x, y = w.handle_pos["pos"]
    w._on_press(types.SimpleNamespace(x=x, y=y))
    assert [ctrls[key].value for key in ("pan", "width", "depth")] == [0, 100, 0]
    x0, y0, x1, y1 = w.focus_box
    w._apply_focus_drag("mono", x1, y0)
    w._apply_focus_drag("hpf", x0, y0)
    w._apply_focus_drag("air", x1, y0)
    assert ctrls["mono_low"].value == 500 and ctrls["side_hpf"].value == 20
    assert ctrls["side_air"].value == 12

    w.fx_view = True
    tick()
    for key in ("pan_fx", "width_fx", "spin_fx"): ctrls[key].value = 60
    w._on_press(_center(w.hit_rects["zero"]))
    assert all(ctrls[key].value == 0 for key in ("pan_fx", "width_fx", "spin_fx"))
    for key in ("pan_fx", "width_fx", "spin_fx"): ctrls[key].value = -40 if key != "spin_fx" else 80
    ctrls["fx_zero"].value = 1
    w.refresh_gui()
    assert all(ctrls[key].value == 0 for key in ("pan_fx", "width_fx", "spin_fx", "fx_zero"))
    w.fx_snap = True
    x0, y0, x1, y1, _ = w.fx_sliders["spin_fx"]
    event = types.SimpleNamespace(x=x1 - 2, y=(y0 + y1) / 2)
    w._on_press(event)
    assert ctrls["spin_fx"].value > 80
    w._on_release(event)
    assert ctrls["spin_fx"].value == 0
    fixed_items()

    # Only the host's visible update lifecycle may request monitors or draw.
    requests = w.monitor_requests
    w.shown = False
    tick(10)
    assert not cv.calls and w.monitor_requests == requests
    w.shown = True
    w.zyngui_control.shown = False
    tick(10)
    assert not cv.calls and w.monitor_requests == requests
    w.zyngui_control.shown = True
    clock[0] += .3
    tick()
    assert w.monitor_requests == requests + 1
    fixed_items()
    print(f"Space retained canvas: {len(ids)} fixed items; idle, trail, all modes, resize and host lifecycle OK")


if __name__ == "__main__":
    main()
    performance_check()
