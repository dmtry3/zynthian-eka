#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Modls gestures, retained rendering and IPC-throttled update/monitor lifecycle, without Tk or JACK."""
import importlib.util
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "plugins/modls"


class _StubCanvas:
    def __init__(self, *args, **kwargs):
        self.items = {}
        self._next_id = 1
        self.create_count = 0
        self.delete_all_count = 0
        self.coords_count = 0
        self.itemconfig_count = 0

    def reset_counters(self):
        self.create_count = 0
        self.delete_all_count = 0
        self.coords_count = 0
        self.itemconfig_count = 0

    def _add(self, kind, args, kwargs):
        iid = self._next_id
        self._next_id += 1
        tags = kwargs.get("tags", ())
        if isinstance(tags, str):
            tags = (tags,)
        self.items[iid] = {"kind": kind, "coords": list(args), "cfg": dict(kwargs), "tags": set(tags)}
        self.create_count += 1
        return iid

    def grid(self, **kwargs): pass
    def bind(self, *args, **kwargs): pass
    def winfo_width(self): return 640
    def winfo_height(self): return 380

    def delete(self, target):
        if target == "all":
            self.items.clear()
            self.delete_all_count += 1
        elif isinstance(target, int):
            self.items.pop(target, None)
        else:
            drop = [iid for iid, it in self.items.items() if target in it["tags"]]
            for iid in drop:
                self.items.pop(iid, None)

    def coords(self, target, *args):
        self.coords_count += 1
        if isinstance(target, int) and target in self.items:
            self.items[target]["coords"] = list(args)

    def itemconfig(self, target, **kwargs):
        self.itemconfig_count += 1
        if isinstance(target, int) and target in self.items:
            self.items[target]["cfg"].update(kwargs)

    def tag_raise(self, *args): pass
    def tag_lower(self, *args): pass

    def create_rectangle(self, *args, **kwargs): return self._add("r", args, kwargs)
    def create_line(self, *args, **kwargs): return self._add("l", args, kwargs)
    def create_polygon(self, *args, **kwargs): return self._add("p", args, kwargs)
    def create_oval(self, *args, **kwargs): return self._add("o", args, kwargs)
    def create_arc(self, *args, **kwargs): return self._add("a", args, kwargs)
    def create_text(self, *args, **kwargs): return self._add("t", args, kwargs)


class _StubBase:
    def __init__(self, parent):
        self.parent = parent
        self.width = 640
        self.height = 380
        self.processor = None
        self.monitors = {}
        self.ipc_polls = 0
        self.shown = True
    def update(self):
        if self.shown and self.zyngui_control.shown:
            self.get_monitors()
            self.refresh_gui()
    def get_monitors(self):
        self.ipc_polls += 1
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
    "zynthian_widget_eka_modls",
    ROOT / "ui/zynthian_widget_eka_modls.py",
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class _Knob:
    def __init__(self, v, name=""):
        self.value = v
        self.short_name = name
        self.set_calls = 0
    def set_value(self, v):
        self.value = v
        self.set_calls += 1


class _StubZGuiCtrl:
    def __init__(self, zctrl):
        self.zctrl = zctrl
        self.title = zctrl.short_name
    def set_title(self, t):
        self.title = t


class _Host:
    def __init__(self):
        self.controllers_dict = {
            "mode": _Knob(0), "depth": _Knob(45.0), "feedback": _Knob(20.0), "mix": _Knob(50.0),
            "shape": _Knob(0), "rate": _Knob(0.5), "sync": _Knob(1), "stereo": _Knob(90.0),
            "delay_ms": _Knob(8.0), "spread": _Knob(40.0), "diffuse": _Knob(15.0), "overmod": _Knob(0.0),
            "low_cut": _Knob(90.0), "high_cut": _Knob(12000.0), "drive": _Knob(10.0), "env_mod": _Knob(0.0),
            "rate_fx": _Knob(0.0), "warp_fx": _Knob(0.0), "comb_fx": _Knob(0.0), "fx_zero": _Knob(0),
            "width": _Knob(100.0), "lfo_freeze": _Knob(0), "output_db": _Knob(0.0), "bypass": _Knob(0),
        }


class _StubCtrlScreen:
    def __init__(self, proc):
        self.list_data = [
            ("g_engine", 0, "Engine",  proc, 0),
            ("g_lfo",    1, "LFO",     proc, 1),
            ("g_uber",   2, "Uber",    proc, 2),
            ("g_tone",   3, "Tone",    proc, 3),
            ("g_fx",     4, "Live FX", proc, 4),
            ("g_master", 5, "Master",  proc, 5),
        ]
        self.selected_index = 0
        self.shown = True
        self.select_calls = 0
        self.zgui_controllers = [
            _StubZGuiCtrl(proc.controllers_dict["rate"]),
        ]
    def select(self, i):
        self.selected_index = i
        self.select_calls += 1


def _center(rect):
    return types.SimpleNamespace(x=(rect[0] + rect[2]) * 0.5, y=(rect[1] + rect[3]) * 0.5)


def main():
    assert mod.MULTI_INSTANCE is True
    lbl, hz = mod.nearest_rate_division(0.5, 120.0)
    assert lbl == "1 bar" and abs(hz - 0.5) < 0.01

    w = mod.zynthian_widget_eka_modls(None)
    w.processor = _Host()
    w.zyngui_control = _StubCtrlScreen(w.processor)
    w.monitors = {
        "in_peak": -8.0, "out_peak": -7.5, "lfo_l": 0.4, "lfo_r": -0.3,
        "env_lvl": 0.5, "eff_mod": 0.45, "fb_energy": 0.3, "host_bpm": 120.0,
    }
    # Render all 6 modes cleanly and verify no smooth=True polylines exist
    for m in range(len(mod.MODES)):
        w.processor.controllers_dict["mode"].value = m
        w.refresh_gui()
        assert len(w.widget_canvas.items) > 25
        for it in w.widget_canvas.items.values():
            assert not it["cfg"].get("smooth"), f"smooth=True found in mode {m}"

    # Verify retained-mode efficiency: steady ticks do zero delete('all') and zero create_*
    w.processor.controllers_dict["mode"].value = 3  # Phaser (heaviest mode)
    w.refresh_gui()
    w.widget_canvas.reset_counters()
    for step in range(5):
        w.monitors["lfo_l"] = 0.2 * (step - 2)
        w.monitors["lfo_r"] = -0.2 * (step - 2)
        w.refresh_gui()
    assert w.widget_canvas.delete_all_count == 0
    assert w.widget_canvas.create_count == 0
    assert w.widget_canvas.itemconfig_count == 0

    w.processor.controllers_dict["mode"].value = 0
    w.refresh_gui()
    assert w.zyngui_control.zgui_controllers[0].title == "Rate 1 bar"

    # Toggle Sync OFF -> encoder title returns to "Rate"
    w._on_press(_center(w.hit_rects["sync"]))
    assert w.zyngui_control.zgui_controllers[0].title == "Rate"
    w._on_press(_center(w.hit_rects["sync"]))
    assert w.zyngui_control.zgui_controllers[0].title == "Rate 1 bar"

    # Cycle MODE -> switches to g_engine (index 0)
    w._on_press(_center(w.hit_rects["mode"]))
    assert w.processor.controllers_dict["mode"].value == 1
    assert w.zyngui_control.selected_index == 0

    # Cycle SHAPE -> switches to g_lfo (index 1)
    w._on_press(_center(w.hit_rects["shape"]))
    assert w.processor.controllers_dict["shape"].value == 1
    assert w.zyngui_control.selected_index == 1

    # Toggle LFO FREEZE -> switches to g_master (index 5)
    w._on_press(_center(w.hit_rects["freeze"]))
    assert w.processor.controllers_dict["lfo_freeze"].value == 1
    assert w.zyngui_control.selected_index == 5
    w._on_press(_center(w.hit_rects["freeze"]))
    assert w.processor.controllers_dict["lfo_freeze"].value == 0

    # Short tap UBER -> boosts overmod to 45%
    w._on_press(_center(w.hit_rects["uber"]))
    w._on_release(_center(w.hit_rects["uber"]))
    assert w.processor.controllers_dict["overmod"].value == 45.0
    assert w.processor.controllers_dict["bypass"].value == 0

    # Long press UBER -> toggles BYPASS (grayscale)
    w._on_press(_center(w.hit_rects["uber"]))
    w.drag_mode = ("uber", time.monotonic() - 1.0)
    w._on_release(_center(w.hit_rects["uber"]))
    assert w.processor.controllers_dict["bypass"].value == 1
    w.processor.controllers_dict["bypass"].value = 0
    w.refresh_gui()

    # Drag Scope (Rate x Depth) -> selects g_lfo (index 1), motion throttled & flushed on release
    gx0, gy0, gx1, gy1 = w.scope_box
    w._last_scope_tap = 0.0
    trail_before = len(w.trail)
    w.widget_canvas.reset_counters()
    w._on_press(types.SimpleNamespace(x=gx0 + (gx1 - gx0) * 0.50, y=gy0 + (gy1 - gy0) * 0.50))
    w._on_motion(types.SimpleNamespace(x=gx0 + (gx1 - gx0) * 0.75, y=gy0 + (gy1 - gy0) * 0.25))
    w._on_release(types.SimpleNamespace(x=gx0 + (gx1 - gx0) * 0.75, y=gy0 + (gy1 - gy0) * 0.25))
    assert w.zyngui_control.selected_index == 1
    assert w.processor.controllers_dict["rate"].value > 2.0
    assert w.processor.controllers_dict["depth"].value > 65.0
    assert w.widget_canvas.delete_all_count == 0
    assert w.widget_canvas.create_count == 0
    assert len(w.trail) == trail_before  # dragging must not advance telemetry trail

    # Drag Tone bar -> selects g_tone (index 3)
    tx0, ty0, tx1, ty1 = w.tone_box
    w._on_press(types.SimpleNamespace(x=tx0 + (tx1 - tx0) * 0.20, y=(ty0 + ty1) * 0.5))
    w._on_release(types.SimpleNamespace(x=tx0 + (tx1 - tx0) * 0.20, y=(ty0 + ty1) * 0.5))
    assert w.zyngui_control.selected_index == 3

    # Drag OverMod bar -> selects g_uber (index 2)
    ox0, oy0, ox1, oy1 = w.over_box
    w._on_press(types.SimpleNamespace(x=ox0 + (ox1 - ox0) * 0.80, y=(oy0 + oy1) * 0.5))
    w._on_release(types.SimpleNamespace(x=ox0 + (ox1 - ox0) * 0.80, y=(oy0 + oy1) * 0.5))
    assert w.zyngui_control.selected_index == 2
    assert w.processor.controllers_dict["overmod"].value > 70.0

    # Open dedicated Live FX screen -> switches to g_fx (index 4)
    w._on_press(_center(w.hit_rects["fx"]))
    assert w.fx_view is True
    assert w.zyngui_control.selected_index == 4

    # Drag X-Y pad (top-right: +comb_fx, high warp_fx)
    px0, py0, px1, py1 = w.xy_box
    w.widget_canvas.reset_counters()
    w._on_press(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.85, y=py0 + (py1 - py0) * 0.15))
    w._on_release(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.85, y=py0 + (py1 - py0) * 0.15))
    assert w.processor.controllers_dict["comb_fx"].value > 50.0
    assert w.processor.controllers_dict["warp_fx"].value > 75.0
    assert w.widget_canvas.delete_all_count == 0
    assert w.widget_canvas.create_count == 0

    # Drag RATE FX slider, then reset via its "0" button
    sx0, sy0, sx1, sy1, _ = w.fx_sliders["rate_fx"]
    w._on_press(types.SimpleNamespace(x=sx0 + (sx1 - sx0) * 0.85, y=(sy0 + sy1) * 0.5))
    w._on_release(types.SimpleNamespace(x=sx0 + (sx1 - sx0) * 0.85, y=(sy0 + sy1) * 0.5))
    assert w.processor.controllers_dict["rate_fx"].value > 55.0
    w._on_press(_center(w.hit_rects["z_rate_fx"]))
    assert w.processor.controllers_dict["rate_fx"].value == 0.0

    # Enable SNAP 0 (spring return) -> dragging X-Y pad and releasing snaps back to (0, 0)
    w._on_press(_center(w.hit_rects["snap"]))
    assert w.fx_snap is True
    w._on_press(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.20, y=py0 + (py1 - py0) * 0.25))
    assert w.processor.controllers_dict["comb_fx"].value < -40.0
    assert w.processor.controllers_dict["warp_fx"].value > 55.0
    w._on_release(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.20, y=py0 + (py1 - py0) * 0.25))
    assert w.processor.controllers_dict["comb_fx"].value == 0.0
    assert w.processor.controllers_dict["warp_fx"].value == 0.0

    # Monitor IPC is throttled (100 ms idle, 250 ms while turning knobs) so encoders stay smooth.
    w.fx_view = False
    w.ipc_polls = 0
    w.update()
    assert w.ipc_polls == 1
    w.widget_canvas.reset_counters()
    w.processor.controllers_dict["depth"].value = 72.0
    w.update()
    assert w.ipc_polls == 1  # knob move redraws immediately without blocking on monitor IPC
    assert w.widget_canvas.delete_all_count == 0
    assert w.widget_canvas.create_count == 0
    assert w.widget_canvas.coords_count > 0  # puck moved immediately

    print("widget_check: passed")


def performance_check():
    cls = mod.zynthian_widget_eka_modls
    clock = [100.0]
    mod.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    w = cls(None)
    cv = w.widget_canvas
    w.refresh_gui()  # no processor yet
    assert not cv.items
    w.set_processor(_Host())
    w.zyngui_control = _StubCtrlScreen(w.processor)
    w.monitors = None
    ctrls = w.processor.controllers_dict
    def tick(n=1, dt=.032):
        for _ in range(n):
            clock[0] += dt
            w.update()
    def idle_canvas():
        assert cv.create_count == cv.delete_all_count == cv.coords_count == cv.itemconfig_count == 0
    tick(200)  # fill the 40-point trail and settle the meters
    assert len(w.trail) == mod.TRAIL_STEPS
    layers = []
    original_scope = w._update_scope
    def counted_scope(*args, **kwargs):
        layers.append(1)
        return original_scope(*args, **kwargs)
    w._update_scope = counted_scope
    cv.reset_counters()
    tick(300)
    idle_canvas()
    assert not layers, "An unchanged frame must skip layer calculations too"
    # Monitor IPC is throttled to ~10 Hz (REFRESH_SEC=0.10), not 30 Hz
    assert 120 <= w.ipc_polls <= 170, f"Unexpected monitor poll count: {w.ipc_polls}"

    w.monitors = {"lfo_l": .7, "lfo_r": -.5, "in_peak": -9, "out_peak": -8,
                  "eff_mod": .8, "fb_energy": .4, "env_lvl": .7, "host_bpm": 120}
    tick(4)
    assert cv.coords_count and layers and w.trail[-1] == (.7, -.5)
    before_trail, version = tuple(w.trail), w._trail_ver
    for _ in range(20): w.refresh_gui(sample_telemetry=False)
    assert tuple(w.trail) == before_trail and w._trail_ver == version
    # A knob edit must move the puck immediately, without changing history or blocking on monitor IPC.
    cv.reset_counters()
    before_puck = list(cv.items[w._ui["puck_out"]]["coords"])
    polls = w.ipc_polls
    ctrls["depth"].value = 72
    w.update()
    assert w.ipc_polls == polls and w._trail_ver == version
    assert cv.items[w._ui["puck_out"]]["coords"] != before_puck
    assert cv.create_count == cv.delete_all_count == 0
    tick(200)
    cv.reset_counters()
    layers.clear()
    tick(100)
    idle_canvas()
    assert not layers

    # Layout/view/engine changes may construct their scene; steady live ticks reuse it.
    for mode in range(6):
        ctrls["mode"].value = mode
        for view in (False, True):
            w.fx_view = view
            tick()
            ids = set(cv.items)
            cv.reset_counters()
            for i in range(20):
                w.monitors["lfo_l"] = i * .04 - .4
                w.monitors["lfo_r"] = .4 - i * .04
                ctrls["rate_fx"].value = i * 5 - 45
                ctrls["warp_fx"].value = i * 4
                ctrls["comb_fx"].value = i * 5 - 45
                tick(1, .26)
            assert set(cv.items) == ids and cv.create_count == cv.delete_all_count == 0
            # After telemetry settles, each view does no Tk work while idle.
            tick(200)
            cv.reset_counters()
            tick(100)
            idle_canvas()
            for bypass in (1, 0):
                ctrls["bypass"].value = bypass
                w.refresh_gui(sample_telemetry=False)
                assert set(cv.items) == ids
            for key in ("rate_fx", "warp_fx", "comb_fx"): ctrls[key].value = 60
            ctrls["fx_zero"].value = 1
            w.refresh_gui(sample_telemetry=False)
            assert all(ctrls[key].value == 0 for key in ("rate_fx", "warp_fx", "comb_fx", "fx_zero"))
    # Invalidating a scene still rebuilds it even if the display key is unchanged.
    cv.reset_counters()
    w._scene_key = None
    w.refresh_gui(sample_telemetry=False)
    assert cv.delete_all_count == 1 and cv.create_count > 0
    for width, height in ((800, 480), (320, 240), (640, 380)):
        previous = w.scope_box
        w.on_size(types.SimpleNamespace(width=width, height=height))
        assert w.scope_box != previous
    cv.reset_counters()
    w.on_size(types.SimpleNamespace(width=640, height=380))
    idle_canvas()

    # Hidden control changes must not use a private path around the host's visibility guard.
    polls = w.ipc_polls
    trail = tuple(w.trail)
    for widget_shown, screen_shown in ((False, True), (True, False)):
        w.shown, w.zyngui_control.shown = widget_shown, screen_shown
        ctrls["depth"].value += 1
        tick(10)
        idle_canvas()
        assert w.ipc_polls == polls and tuple(w.trail) == trail
    w.shown = w.zyngui_control.shown = True
    clock[0] += .3
    tick()
    assert w.ipc_polls == polls + 1
    print("Modls: idle frame cache, all engines/views, live layers, drag history and host visibility/monitor lifecycle OK")


if __name__ == "__main__":
    main()
    performance_check()
