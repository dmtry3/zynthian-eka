#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Q-4 touch gestures and retained-canvas regressions, without Tk or a running Zynthian."""
import importlib.util
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "plugins/q4"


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
    "zynthian_widget_eka_q4",
    ROOT / "ui/zynthian_widget_eka_q4.py",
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
            "b1_freq": _Knob(100.0), "b1_gain": _Knob(0.0), "b1_q": _Knob(0.71), "b1_type": _Knob(0),
            "b2_freq": _Knob(400.0), "b2_gain": _Knob(0.0), "b2_q": _Knob(1.0),  "b2_type": _Knob(0),
            "b3_freq": _Knob(2200.0), "b3_gain": _Knob(0.0), "b3_q": _Knob(1.0), "b3_type": _Knob(0),
            "b4_freq": _Knob(8000.0), "b4_gain": _Knob(0.0), "b4_q": _Knob(0.71), "b4_type": _Knob(0),
            "hpf_freq": _Knob(20.0), "lpf_freq": _Knob(20000.0), "tilt_db": _Knob(0.0), "slope": _Knob(0),
            "scale_pct": _Knob(100.0), "solo_band": _Knob(0), "auto_gain": _Knob(0), "output_db": _Knob(0.0),
            "bypass": _Knob(0),
        }


def _center(rect):
    return types.SimpleNamespace(x=(rect[0] + rect[2]) * 0.5, y=(rect[1] + rect[3]) * 0.5)


class _StubCtrlScreen:
    def __init__(self, proc):
        self.list_data = [
            ("g_b1", 0, "Band 1", proc, 0),
            ("g_b2", 1, "Band 2", proc, 1),
            ("g_b3", 2, "Band 3", proc, 2),
            ("g_b4", 3, "Band 4", proc, 3),
            ("g_cuts", 4, "Cuts & Tilt", proc, 4),
            ("g_master", 5, "Master", proc, 5),
        ]
        self.screen_info = self.list_data[0]
        self.selected_index = 0
        self.shown = True

    def select(self, i):
        self.selected_index = i
        self.screen_info = self.list_data[i]


def main():
    assert mod.MULTI_INSTANCE is True
    assert getattr(mod, "zynthian_widget_eka_q-4") is mod.zynthian_widget_eka_q4

    w = mod.zynthian_widget_eka_q4(None)
    w.processor = _Host()
    w.zyngui_control = _StubCtrlScreen(w.processor)
    w.monitors = {"in_peak": -9.0, "out_peak": -8.5}
    for i in range(24):
        w.monitors[f"spec_{i}"] = -30.0 + i * 0.5
    w.refresh_gui()
    assert len(w.widget_canvas.items) > 30
    assert "band_0" in w.hit_rects and "solo_toggle" in w.hit_rects and "auto_toggle" in w.hit_rects

    # Select band 2 (index 1) via bottom button -> switches encoder page to g_b2 (index 1)
    w._on_press(_center(w.hit_rects["band_1"]))
    w._on_release(_center(w.hit_rects["band_1"]))
    assert w.selected_band == 1
    assert w.zyngui_control.selected_index == 1

    # Tap band 3 node on graph -> switches encoder page to g_b3 (index 2)
    b3x, b3y = w.node_pos["b2"]
    w._on_press(types.SimpleNamespace(x=b3x, y=b3y))
    w._on_release(types.SimpleNamespace(x=b3x, y=b3y))
    assert w.selected_band == 2
    assert w.zyngui_control.selected_index == 2

    # Tap HPF node -> switches encoder page to g_cuts (index 4)
    hx, hy = w.node_pos["hpf"]
    w._on_press(types.SimpleNamespace(x=hx, y=hy))
    w._on_release(types.SimpleNamespace(x=hx, y=hy))
    assert w.zyngui_control.selected_index == 4

    # Back to band 2 for remaining checks
    w._on_press(_center(w.hit_rects["band_1"]))
    w._on_release(_center(w.hit_rects["band_1"]))
    assert w.selected_band == 1
    assert w.zyngui_control.selected_index == 1

    # Cycle band 2 type: Bell (0) -> Notch (1) -> Off (2) -> Bell (0)
    for exp in (1, 2, 0):
        w._on_press(_center(w.hit_rects["type_cycle"]))
        assert w.processor.controllers_dict["b2_type"].value == exp

    # Toggle SOLO for band 2 -> solo_band == 2, then off -> 0
    w._on_press(_center(w.hit_rects["solo_toggle"]))
    assert w.processor.controllers_dict["solo_band"].value == 2
    w._on_press(_center(w.hit_rects["solo_toggle"]))
    assert w.processor.controllers_dict["solo_band"].value == 0

    # Short tap on AUTO toggles AUTO GAIN (not bypass)
    w._on_press(_center(w.hit_rects["auto_toggle"]))
    w._on_release(_center(w.hit_rects["auto_toggle"]))
    assert w.processor.controllers_dict["auto_gain"].value == 1
    assert w.processor.controllers_dict["bypass"].value == 0

    # Long press on AUTO toggles BYPASS and renders in grayscale
    w._on_press(_center(w.hit_rects["auto_toggle"]))
    w.drag_mode = ("auto", time.monotonic() - 1.0)
    w._on_release(_center(w.hit_rects["auto_toggle"]))
    assert w.processor.controllers_dict["bypass"].value == 1
    assert w.processor.controllers_dict["auto_gain"].value == 1
    # Long press again disables BYPASS
    w._on_press(_center(w.hit_rects["auto_toggle"]))
    w.drag_mode = ("auto", time.monotonic() - 1.0)
    w._on_release(_center(w.hit_rects["auto_toggle"]))
    assert w.processor.controllers_dict["bypass"].value == 0

    # Drag band 2 node up/right
    nx, ny = w.node_pos["b1"]
    w._on_press(types.SimpleNamespace(x=nx, y=ny))
    w._on_motion(types.SimpleNamespace(x=nx + 40, y=ny - 50))
    w._on_release(types.SimpleNamespace(x=nx + 40, y=ny - 50))
    assert w.processor.controllers_dict["b2_freq"].value > 400.0
    assert w.processor.controllers_dict["b2_gain"].value > 2.0

    # Double-tap band 2 resets gain to 0 dB
    nx, ny = w.node_pos["b1"]
    w.last_tap = ("b1", time.monotonic())
    w._on_press(types.SimpleNamespace(x=nx, y=ny))
    assert w.processor.controllers_dict["b2_gain"].value == 0.0

    # Drag Q bar
    qx0, qy0, qx1, qy1 = w.q_bar_box
    w._on_press(types.SimpleNamespace(x=qx0 + (qx1 - qx0) * 0.85, y=(qy0 + qy1) * 0.5))
    w._on_release(types.SimpleNamespace(x=qx0 + (qx1 - qx0) * 0.85, y=(qy0 + qy1) * 0.5))
    assert w.processor.controllers_dict["b2_q"].value > 5.0

    print("widget_check: passed")


def performance_check():
    cls = mod.zynthian_widget_eka_q4
    clock = [100.0]
    mod.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    w = cls(None)
    w.refresh_gui()  # no processor yet
    assert not w.widget_canvas.items
    w.set_processor(_Host())
    w.zyngui_control = _StubCtrlScreen(w.processor)
    w.monitors = None  # the first asynchronous monitor reply has not arrived yet
    cv = w.widget_canvas
    evaluations = []
    evaluate = mod.eval_stages_db
    def counted(*args, **kwargs):
        evaluations.append(1)
        return evaluate(*args, **kwargs)
    mod.eval_stages_db = counted
    def tick(n=1, dt=.096):
        for _ in range(n):
            clock[0] += dt
            w.update()
    tick()
    ids = set(cv.items)
    assert len(ids) > 60 and evaluations
    cv.calls.clear()
    evaluations.clear()
    tick(300, dt=.033)
    assert not cv.calls and not evaluations, "Idle widget must leave Tk and EQ curves alone"
    # Monitor IPC is throttled to ~10 Hz (MONITOR_REFRESH_SEC=0.10), not 30 Hz
    assert 70 <= w.monitor_requests <= 110, f"Unexpected monitor poll count: {w.monitor_requests}"

    w.monitors = {"in_peak": -12.3, "out_peak": -10.7, "spec_0": -21.1}
    tick(1, dt=.11)
    assert cv.calls and not evaluations, "Live telemetry must not recalculate EQ"
    assert {kind for kind, _ in cv.calls} <= {"coords", "configure"}
    w.monitors = {"in_peak": -33.7, "out_peak": -37.9, "spec_0": -35.3}
    tick(60, dt=.11)
    assert w.spec_smooth[0] == -35.3
    assert w.hold_in == -33.7 and w.hold_out == -37.9
    cv.calls.clear()
    tick(100, dt=.11)
    assert not cv.calls and not evaluations, "Decay must settle, without oscillating"

    # Knob turn redraws immediately without triggering blocking monitor IPC.
    polls = w.monitor_requests
    cv.calls.clear()
    evaluations.clear()
    w.processor.controllers_dict["b1_gain"].value = 4.5
    w.update()  # same timestamp: immediate redraw, no monitor IPC
    assert w.monitor_requests == polls, "Knob move should not trigger immediate monitor IPC"
    assert cv.calls and evaluations, "Knob move must immediately redraw EQ response"
    assert all(kind not in {"create", "delete"} for kind, _ in cv.calls)
    w.processor.controllers_dict["b1_gain"].value = 0.0
    clock[0] += .31
    w.update()
    assert w.monitor_requests == polls + 1

    # Every mode, conditional highlight and resize reuses the initial items.
    for band, spec in enumerate(mod.BAND_SPECS):
        w.zyngui_control.select(band)
        for kind in range(len(spec[6])):
            w.processor.controllers_dict[f"b{band + 1}_type"].value = kind
            w.processor.controllers_dict[f"b{band + 1}_gain"].value = 6
            w.processor.controllers_dict["solo_band"].value = band + 1
            for bypass in (0, 1):
                w.processor.controllers_dict["bypass"].value = bypass
                tick()
                assert set(cv.items) == ids
                assert w.selected_band == band
                selected = cv.items[w._items["selected_curve"][0]][2]
                assert selected["state"] == ("hidden" if kind == spec[7] else "normal")
                ring = cv.items[w._items[f"solo_ring_{band}"][0]][2]
                assert ring["state"] == ("hidden" if bypass else "normal")
    assert evaluations, "Controls must still update the response"
    for width, height in ((800, 480), (320, 240), (640, 380)):
        previous_node = w.node_pos["b0"]
        w.on_size(types.SimpleNamespace(width=width, height=height))
        assert set(cv.items) == ids and w.node_pos["b0"] != previous_node
    assert all(kind not in {"create", "delete"} for kind, _ in cv.calls)
    cv.calls.clear()
    evaluations.clear()
    requests = w.monitor_requests
    w.shown = False
    tick(10)
    assert not cv.calls and not evaluations and w.monitor_requests == requests
    w.shown = True
    w.zyngui_control.shown = False
    tick(10)
    assert not cv.calls and w.monitor_requests == requests
    w.zyngui_control.shown = True
    clock[0] += .3
    tick()
    assert w.monitor_requests == requests + 1
    print(f"Q-4 retained canvas: {len(ids)} fixed items; idle, telemetry, modes, resize and host lifecycle OK")


if __name__ == "__main__":
    main()
    performance_check()
