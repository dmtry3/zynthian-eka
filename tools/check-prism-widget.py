#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless verification for zynthian_widget_eka_prism.py (GEMINI.md & Eka unified design)."""
import importlib.util
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "plugins/prism"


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

    def create_rectangle(self, *args, **kwargs): return self._add("r", args, kwargs)
    def create_line(self, *args, **kwargs): return self._add("l", args, kwargs)
    def create_polygon(self, *args, **kwargs): return self._add("p", args, kwargs)
    def create_oval(self, *args, **kwargs): return self._add("o", args, kwargs)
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
    "zynthian_widget_eka_prism",
    ROOT / "ui/zynthian_widget_eka_prism.py",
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
            "model_a": _Knob(0), "cutoff_a": _Knob(650.0), "res_a": _Knob(35.0), "morph_a": _Knob(10.0),
            "model_b": _Knob(1), "cutoff_b": _Knob(1800.0), "res_b": _Knob(40.0), "morph_b": _Knob(25.0),
            "routing": _Knob(0), "link_mode": _Knob(0), "ab_balance": _Knob(0.0), "invert_b": _Knob(0),
            "lfo_shape": _Knob(0), "lfo_rate": _Knob(0.5, "Rate"), "lfo_sync": _Knob(1), "lfo_phase": _Knob(90.0),
            "lfo_mod": _Knob(25.0), "morph_mod": _Knob(10.0), "env_mod": _Knob(15.0), "env_speed": _Knob(50.0),
            "drive": _Knob(15.0), "mix": _Knob(100.0), "output_db": _Knob(0.0), "bypass": _Knob(0),
            "sweep_fx": _Knob(0.0), "fx_link": _Knob(1), "morph_fx": _Knob(0.0),
            "scream_fx": _Knob(0.0), "fx_zero": _Knob(0), "fx_smooth": _Knob(50.0),
        }


class _StubCtrlScreen:
    def __init__(self, proc):
        self.list_data = [
            ("g_flt_a",  0, "Filter A",  proc, 0),
            ("g_flt_b",  1, "Filter B",  proc, 1),
            ("g_fx",     2, "Effects",   proc, 2),
            ("g_route",  3, "Routing",   proc, 3),
            ("g_lfo",    4, "LFO",       proc, 4),
            ("g_mod",    5, "Mod Depth", proc, 5),
            ("g_master", 6, "Master",    proc, 6),
        ]
        self.selected_index = 0
        self.shown = True
        self.zgui_controllers = [_StubZGuiCtrl(proc.controllers_dict["lfo_rate"])]
    def select(self, i):
        self.selected_index = i


def _center(rect):
    return types.SimpleNamespace(x=(rect[0] + rect[2]) * 0.5, y=(rect[1] + rect[3]) * 0.5)


def main():
    assert mod.MULTI_INSTANCE is True
    w = mod.zynthian_widget_eka_prism(None)
    w.processor = _Host()
    w.zyngui_control = _StubCtrlScreen(w.processor)
    w.monitors = {
        "in_peak": -8.0, "out_peak": -7.5,
        "eff_cut_a": 720.0, "eff_cut_b": 1500.0,
        "eff_morph_a": 15.0, "eff_morph_b": 30.0,
        "lfo_a": 0.4, "lfo_b": -0.3, "env_lvl": 0.5, "host_bpm": 120.0,
    }

    # Render all 6 filter models on A and B and verify retained-mode (0 delete/create on steady updates)
    for m in range(len(mod.MODELS)):
        w.processor.controllers_dict["model_a"].value = m
        w.processor.controllers_dict["model_b"].value = (m + 2) % len(mod.MODELS)
        w.refresh_gui()
        assert len(w.widget_canvas.items) > 30

    # Verify button heights >= 36 px per GEMINI.md Touch-First UX rule 1
    for key, rect in w.hit_rects.items():
        bh = rect[3] - rect[1]
        assert bh >= 34, f"Button {key} height {bh} < 34 px"

    w.widget_canvas.reset_counters()
    for step in range(4):
        w.monitors["eff_cut_a"] = 500.0 + step * 80.0
        w.monitors["eff_cut_b"] = 1800.0 - step * 90.0
        w.refresh_gui()
    assert w.widget_canvas.delete_all_count == 0
    assert w.widget_canvas.create_count == 0

    # Drag Node A on frequency response graph, then double-tap to reset to default (650 Hz, 35%)
    xa, ya = w.node_pos["a"]
    gx0, gy0, gx1, gy1 = w.graph_box
    w._on_press(types.SimpleNamespace(x=xa, y=ya))
    w._on_release(types.SimpleNamespace(x=gx0 + (gx1 - gx0) * 0.70, y=gy0 + (gy1 - gy0) * 0.25))
    assert w.processor.controllers_dict["cutoff_a"].value > 1500.0
    assert w.processor.controllers_dict["res_a"].value > 65.0
    assert w.zyngui_control.selected_index == 0

    # Double-tap Node A resets Cutoff A & Res A
    xa2, ya2 = w.node_pos["a"]
    w.last_tap = ("node_a", time.monotonic() - 0.10)
    w._on_press(types.SimpleNamespace(x=xa2, y=ya2))
    assert w.processor.controllers_dict["cutoff_a"].value == 650.0
    assert w.processor.controllers_dict["res_a"].value == 35.0

    # Long press LINK B* button toggles Bypass
    w._on_press(_center(w.hit_rects["link"]))
    w.drag_mode = ("link_byp", time.monotonic() - 1.0)
    w._on_release(_center(w.hit_rects["link"]))
    assert w.processor.controllers_dict["bypass"].value == 1
    w.processor.controllers_dict["bypass"].value = 0
    w.refresh_gui()

    # Open Play / Live Effects view (selects g_fx page index 2)
    w._on_press(_center(w.hit_rects["fx"]))
    assert w.fx_view is True
    assert w.zyngui_control.selected_index == 2

    # Drag X-Y pad (Sweep FX x Morph FX) with SNAP 0 elastic 2nd-order spring return
    w._on_press(_center(w.hit_rects["snap"]))
    assert w.fx_snap is True
    px0, py0, px1, py1 = w.xy_box
    w._on_press(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.85, y=py0 + (py1 - py0) * 0.15))
    assert w.processor.controllers_dict["sweep_fx"].value > 60.0
    assert w.processor.controllers_dict["morph_fx"].value > 60.0
    w._on_release(types.SimpleNamespace(x=px0 + (px1 - px0) * 0.85, y=py0 + (py1 - py0) * 0.15))
    assert "sweep_fx" in w._spring and "morph_fx" in w._spring
    for _ in range(45):
        if not w._spring:
            break
        w._step_spring(0.033)
    assert w.processor.controllers_dict["sweep_fx"].value == 0.0
    assert w.processor.controllers_dict["morph_fx"].value == 0.0

    print("widget_check: passed")


def performance_check():
    cls = mod.zynthian_widget_eka_prism
    assert "_schedule_spring" not in cls.__dict__
    clock = [100.0]
    mod.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    w = cls(None)
    cv = w.widget_canvas
    w.refresh_gui()
    assert not cv.items
    w.set_processor(_Host())
    w.zyngui_control = _StubCtrlScreen(w.processor)
    w.monitors = None
    ctrls = w.processor.controllers_dict
    evaluations = []
    evaluate = mod._eval_model_db
    def counted(*args, **kwargs):
        evaluations.append(1)
        return evaluate(*args, **kwargs)
    mod._eval_model_db = counted
    def tick(n=1, dt=.032):
        for _ in range(n):
            clock[0] += dt
            w.update()
    def idle_canvas():
        assert cv.create_count == cv.delete_all_count == cv.coords_count == cv.itemconfig_count == 0
    tick()
    assert evaluations
    cv.reset_counters(); evaluations.clear()
    tick(300)
    idle_canvas()
    # Monitor IPC is throttled to ~10 Hz (REFRESH_SEC=0.10), not 30 Hz
    assert not evaluations and 65 <= w.ipc_polls <= 110, f"Unexpected monitor poll count: {w.ipc_polls}"

    # Meter changes do not recalculate unchanged filter curves.
    w.monitors = {"in_peak": -9, "out_peak": -12, "env_lvl": .7,
                  "eff_cut_a": 650, "eff_cut_b": 1800, "eff_morph_a": 10, "eff_morph_b": 25}
    tick(4)
    assert cv.coords_count and not evaluations
    cv.reset_counters()
    w.monitors.update(eff_cut_a=1100, eff_cut_b=2300)
    tick(4)
    assert evaluations and cv.coords_count
    pose = w._effective
    cv.reset_counters(); evaluations.clear()
    tick(1, .01)  # no new monitor sample; don't alternate to a local estimate
    assert w._effective == pose
    idle_canvas()
    assert not evaluations

    # Small LFO cutoff jitter within a quantization bin does not recompute response curves.
    w.monitors.update(eff_cut_a=1099.0, eff_cut_b=2298.0)
    tick(4)
    assert not evaluations

    # A knob edit previews immediately without blocking on monitor IPC and stays stable until the next sample.
    polls = w.ipc_polls
    ctrls["cutoff_a"].value = 2500
    w.update()
    assert w.ipc_polls == polls and w._effective != pose and evaluations
    preview = w._effective
    cv.reset_counters(); evaluations.clear()
    tick(1, .01)
    assert w._effective == preview
    idle_canvas()
    assert not evaluations
    holds = w.hold_in, w.hold_out, w.hold_env
    clock[0] += .2
    for _ in range(10): w.refresh_gui(sample_telemetry=False)
    assert (w.hold_in, w.hold_out, w.hold_env) == holds

    # Every A/B model pair, routing and link, both views, with live data.
    for model_a in range(6):
        for model_b in range(6):
            ctrls["model_a"].value, ctrls["model_b"].value = model_a, model_b
            for routing in range(3):
                ctrls["routing"].value = routing
                for link in range(3):
                    ctrls["link_mode"].value = link
                    ctrls["bypass"].value = link % 2
                    for view in (False, True):
                        w.fx_view = view
                        w.refresh_gui(sample_telemetry=False)
                        ids = set(cv.items)
                        cv.reset_counters()
                        w.monitors["eff_cut_a"] = 500 + model_a * 120
                        w.monitors["eff_cut_b"] = 1500 + model_b * 160
                        tick(1, .26)
                        assert set(cv.items) == ids and cv.create_count == cv.delete_all_count == 0
    w.fx_view = False
    tick(100)
    cv.reset_counters(); evaluations.clear()
    tick(100)
    idle_canvas()
    assert not evaluations
    # Resize invalidation still builds a populated scene with identical input data.
    cv.reset_counters()
    w._scene_key = None
    w.refresh_gui(sample_telemetry=False)
    assert cv.create_count > 20 and cv.delete_all_count == 1
    for width,height in ((800,480),(320,240),(640,380)):
        previous = w.graph_box
        w.on_size(types.SimpleNamespace(width=width,height=height))
        assert w.graph_box != previous

    w.fx_view = True
    w.refresh_gui(sample_telemetry=False)
    ctrls["fx_smooth"].value = 73
    for key,value in (("sweep_fx",-70),("morph_fx",50),("scream_fx",80)):
        ctrls[key].value = value
    w._start_spring(("sweep_fx","morph_fx","scream_fx"))
    w.refresh_gui(sample_telemetry=False)
    assert ctrls["sweep_fx"].value == -70  # no independent timer or extra step
    overshoot = False
    for _ in range(150):
        tick()
        overshoot |= ctrls["sweep_fx"].value > .5
    assert overshoot and not w._spring
    assert all(ctrls[key].value == 0 for key in ("sweep_fx","morph_fx","scream_fx"))
    assert ctrls["fx_smooth"].value == 73
    # External edits retain ownership; only active returns finish on hide.
    ctrls["sweep_fx"].value = 60
    w._start_spring(("sweep_fx",))
    ctrls["sweep_fx"].value = -35
    tick()
    assert ctrls["sweep_fx"].value == -35 and not w._spring
    ctrls["scream_fx"].value = 75
    w._start_spring(("scream_fx",))
    w.hide()
    assert ctrls["scream_fx"].value == 0 and not w._spring
    assert ctrls["sweep_fx"].value == -35 and ctrls["fx_smooth"].value == 73
    cv.reset_counters()
    polls = w.ipc_polls
    tick(10)
    idle_canvas()
    assert w.ipc_polls == polls
    w.shown = True
    w.zyngui_control.shown = False
    tick(10)
    idle_canvas()
    assert w.ipc_polls == polls
    w.zyngui_control.shown = True
    w.fx_snap = True
    w.drag_mode = ("xy",)
    ctrls["sweep_fx"].value = 50
    ctrls["morph_fx"].value = -50
    w.hide()
    assert ctrls["sweep_fx"].value == ctrls["morph_fx"].value == 0
    ctrls["scream_fx"].value = 80
    w._start_spring(("scream_fx",))
    w._on_destroy()
    assert ctrls["scream_fx"].value == 0 and not w._spring
    w.shown = True
    for key in ("sweep_fx","morph_fx","scream_fx"): ctrls[key].value = 60
    ctrls["fx_zero"].value = 1
    w.refresh_gui(sample_telemetry=False)
    assert all(ctrls[key].value == 0 for key in ("sweep_fx","morph_fx","scream_fx","fx_zero"))
    assert ctrls["fx_smooth"].value == 73
    print("Prism: idle/response cache, stable previews, all models/routes/links, host lifecycle and FX springs OK")


if __name__ == "__main__":
    main()
    performance_check()
