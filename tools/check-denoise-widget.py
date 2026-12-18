#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless contract test for zynthian_widget_eka_denoise (no display required)."""
import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIDGET_PATH = ROOT / "plugins/denoise/ui/zynthian_widget_eka_denoise.py"


class FakeCanvas:
    def __init__(self, master=None, **kw):
        self.w = 480
        self.h = 320
        self._next_id = 1
        self.items = {}
        self.bindings = {}
        self.ops = 0

    def grid(self, **kw):
        pass

    def bind(self, ev, fn):
        self.bindings[ev] = fn

    def winfo_width(self):
        return self.w

    def winfo_height(self):
        return self.h

    def delete(self, tag):
        if tag == "all":
            self.items.clear()

    def _new(self, kind, coords, kw):
        iid = self._next_id
        self._next_id += 1
        self.items[iid] = {"kind": kind, "coords": list(coords), "cfg": dict(kw)}
        return iid

    def create_rectangle(self, *coords, **kw):
        return self._new("rect", coords, kw)

    def create_line(self, *coords, **kw):
        return self._new("line", coords, kw)

    def create_text(self, *coords, **kw):
        return self._new("text", coords, kw)

    def coords(self, iid, *coords):
        self.ops += 1
        self.items[iid]["coords"] = list(coords)

    def itemconfigure(self, iid, **kw):
        self.ops += 1
        self.items[iid]["cfg"].update(kw)


class FakeCtrl:
    def __init__(self, value):
        self.value = value

    def set_value(self, v):
        self.value = v


class FakeProcessor:
    def __init__(self):
        self.controllers_dict = {
            "learn": FakeCtrl(0.0),
            "amount": FakeCtrl(60.0),
            "sensitivity": FakeCtrl(0.0),
            "smooth": FakeCtrl(40.0),
            "gate_thresh": FakeCtrl(-45.0),
            "gate_range": FakeCtrl(30.0),
            "gate_attack": FakeCtrl(2.0),
            "gate_release": FakeCtrl(120.0),
            "gate_hold": FakeCtrl(40.0),
            "gate_hyst": FakeCtrl(4.0),
            "sc_hpf": FakeCtrl(80.0),
            "mode": FakeCtrl(0.0),
            "listen": FakeCtrl(0.0),
            "mix": FakeCtrl(100.0),
            "out_gain": FakeCtrl(0.0),
            "lv2_enabled": FakeCtrl(1.0),
        }


class FakeWidgetBase:
    def __init__(self, parent):
        self.parent = parent
        self.processor = None
        self.monitors = {}
        self.shown = True
        self.zyngui_control = types.SimpleNamespace(shown=True)
        self.width = 480
        self.height = 320
        self.super_updates = 0

    def set_processor(self, processor):
        self.processor = processor

    def update(self):
        self.super_updates += 1
        self.refresh_gui()

    def on_size(self, event):
        self.width = event.width
        self.height = event.height
        return True


def load_widget_module():
    tk_mod = types.ModuleType("tkinter")
    tk_mod.Canvas = FakeCanvas
    sys.modules["tkinter"] = tk_mod

    zyngui_pkg = types.ModuleType("zyngui")
    cfg = types.ModuleType("zyngui.zynthian_gui_config")
    cfg.color_bg = "#000000"
    cfg.font_family = "Audiowide"
    base = types.ModuleType("zyngui.zynthian_widget_base")
    base.zynthian_widget_base = FakeWidgetBase
    zyngui_pkg.zynthian_gui_config = cfg
    zyngui_pkg.zynthian_widget_base = base
    sys.modules["zyngui"] = zyngui_pkg
    sys.modules["zyngui.zynthian_gui_config"] = cfg
    sys.modules["zyngui.zynthian_widget_base"] = base

    spec = importlib.util.spec_from_file_location("zynthian_widget_eka_denoise", WIDGET_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    mod = load_widget_module()
    w = mod.zynthian_widget_eka_denoise(None)
    proc = FakeProcessor()
    w.set_processor(proc)
    w.monitors = {
        "denoise_gr_db": 8.5,
        "gate_gr_db": 12.0,
        "gate_state": 0.0,
        "det_db": -52.0,
        "profile_ready": 1.0,
    }
    for b in range(16):
        w.monitors[f"spec_{b}"] = -40.0 + b
        w.monitors[f"prof_{b}"] = -55.0

    # 1. First render builds layout & populates items
    w.refresh_gui()
    assert w._layout_size == (480, 320)
    assert len(w.widget_canvas.items) > 20

    # 2. Zero idle redraws when nothing changes
    w.widget_canvas.ops = 0
    w.refresh_gui()
    assert w.widget_canvas.ops == 0, f"Expected 0 idle canvas ops, got {w.widget_canvas.ops}"

    # 3. Monitor update triggers minimal redraw
    w.monitors["denoise_gr_db"] = 14.0
    w.refresh_gui()
    assert w.widget_canvas.ops > 0

    # 4. Footer button taps toggle learn, mode, listen, lv2_enabled
    for key, expected in (("learn", 1), ("mode", 1), ("listen", 1), ("lv2_enabled", 0)):
        x0, y0, x1, y1 = w.hit_rects[key]
        ev = types.SimpleNamespace(x=0.5 * (x0 + x1), y=0.5 * (y0 + y1))
        w._handle_press(ev)
        w._handle_release(ev)
        assert proc.controllers_dict[key].value == expected, f"Toggle {key} failed"

    # Re-enable
    x0, y0, x1, y1 = w.hit_rects["lv2_enabled"]
    ev = types.SimpleNamespace(x=0.5 * (x0 + x1), y=0.5 * (y0 + y1))
    w._handle_press(ev)
    assert proc.controllers_dict["lv2_enabled"].value == 1

    # 5. Drag on gate panel adjusts gate_thresh and preserves pending value on release
    gx0, my0, gx1, my1 = w.gate_box
    cx = 0.5 * (gx0 + gx1)
    w._handle_press(types.SimpleNamespace(x=cx, y=my0 + 0.25 * (my1 - my0)))
    t1 = proc.controllers_dict["gate_thresh"].value
    assert -25.0 <= t1 <= -15.0, f"Unexpected thresh after press: {t1}"
    w._handle_motion(types.SimpleNamespace(x=cx, y=my0 + 0.75 * (my1 - my0)))
    w._handle_release(types.SimpleNamespace(x=cx, y=my0 + 0.75 * (my1 - my0)))
    t2 = proc.controllers_dict["gate_thresh"].value
    assert -65.0 <= t2 <= -55.0, f"Unexpected thresh after release: {t2}"

    # 6. Resize rebuilds cleanly
    w.widget_canvas.w = 800
    w.widget_canvas.h = 480
    w.on_size(types.SimpleNamespace(width=800, height=480))
    assert w._layout_size == (800, 480)
    w.widget_canvas.ops = 0
    w.refresh_gui()
    assert w.widget_canvas.ops == 0

    # 7. Hidden widget skips update() and refresh_gui()
    w.shown = False
    before = w.super_updates
    w.monitors["denoise_gr_db"] = 22.0
    w.widget_canvas.ops = 0
    w.update()
    w.refresh_gui()
    assert w.super_updates == before
    assert w.widget_canvas.ops == 0

    print("[PASS] zynthian_widget_eka_denoise headless checks")


if __name__ == "__main__":
    main()
