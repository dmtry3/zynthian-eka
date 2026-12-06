#!/usr/bin/env python3
"""Headless verification of Eka Pads widget: retained canvas, zero idle cost, LV2 paging, lifecycle."""
import importlib.util
import os
import struct
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIDGET = os.path.join(ROOT, "plugins", "pads", "ui", "zynthian_widget_eka_pads.py")


class _TrackedCanvas:
    def __init__(self, *a, **kw):
        self._nid = 0
        self.items = {}
        self.reset_counts()

    def reset_counts(self):
        self.creates = 0
        self.deletes = 0
        self.coords_calls = 0
        self.config_calls = 0
        self.delete_all_calls = 0

    def total_calls(self):
        return self.creates + self.deletes + self.coords_calls + self.config_calls

    def _create(self, kind, *a, **kw):
        self._nid += 1
        self.creates += 1
        self.items[self._nid] = (kind, a, kw)
        return self._nid

    def grid(self, *a, **kw): pass
    def bind(self, *a, **kw): pass
    def tag_raise(self, *a, **kw): pass
    def tag_lower(self, *a, **kw): pass
    def create_rectangle(self, *a, **kw): return self._create("rectangle", *a, **kw)
    def create_text(self, *a, **kw): return self._create("text", *a, **kw)
    def create_line(self, *a, **kw): return self._create("line", *a, **kw)
    def create_oval(self, *a, **kw): return self._create("oval", *a, **kw)
    def create_polygon(self, *a, **kw): return self._create("polygon", *a, **kw)
    def create_arc(self, *a, **kw): return self._create("arc", *a, **kw)
    def create_image(self, *a, **kw): return self._create("image", *a, **kw)

    def coords(self, iid, *a):
        self.coords_calls += 1

    def itemconfigure(self, iid, **kw):
        self.config_calls += 1

    def delete(self, iid):
        if iid == "all":
            self.delete_all_calls += 1
            self.items.clear()
        else:
            self.deletes += 1
            self.items.pop(iid, None)


class _FakeZCtrl:
    def __init__(self, val=0):
        self.value = val
        self.writes = 0

    def set_value(self, v):
        self.value = v
        self.writes += 1

    def nudge(self, v):
        pass


def main():
    with open(WIDGET, "r", encoding="utf-8") as f:
        src = f.read()
    for forbidden in ("import mmap", "import threading", "/dev/shm", "def read_peaks(", "_aux_bg_tick", 'delete("all")'):
        assert forbidden not in src, f"Forbidden token still present in Pads widget: {forbidden}"

    zyngui_mod = types.ModuleType("zyngui")
    cfg_mod = types.ModuleType("zyngui.zynthian_gui_config")
    cfg_mod.color_bg = "#000000"
    cfg_mod.font_family = "Sans"
    base_mod = types.ModuleType("zyngui.zynthian_widget_base")

    class _FakeBase:
        def __init__(self, parent=None):
            self.width = 800
            self.height = 480
            self.shown = True
            self.processor = types.SimpleNamespace(controllers_dict={}, engine=None, midi_chan=0)
            self.monitors = {}
            self.zyngui_control = types.SimpleNamespace(list_data=[], screen_info=None, select=lambda i: None, shown=True)
            self._after_seq = 0
            self._after_live = {}
            self.super_update_calls = 0
        def update(self):
            self.super_update_calls += 1
            self.refresh_gui()
        def on_size(self, ev): return True
        def after(self, ms, fn):
            self._after_seq += 1
            self._after_live[self._after_seq] = fn
            return self._after_seq
        def after_cancel(self, aid):
            self._after_live.pop(aid, None)

    base_mod.zynthian_widget_base = _FakeBase
    zyngui_mod.zynthian_gui_config = cfg_mod
    zyngui_mod.zynthian_widget_base = base_mod
    sys.modules["zyngui"] = zyngui_mod
    sys.modules["zyngui.zynthian_gui_config"] = cfg_mod
    sys.modules["zyngui.zynthian_widget_base"] = base_mod
    tk_mod = types.ModuleType("tkinter")
    tk_mod.Canvas = _TrackedCanvas
    tk_mod.font = types.ModuleType("tkinter.font")
    sys.modules["tkinter"] = tk_mod
    sys.modules["tkinter.font"] = tk_mod.font

    spec = importlib.util.spec_from_file_location("eka_pads_widget_chk", WIDGET)
    wmod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wmod)

    # Custom update() provides Jalv monitor IPC backoff without background timers
    assert "update" in wmod.zynthian_widget_eka_pads.__dict__, "Widget must define update() for monitor IPC backoff"

    w = wmod.zynthian_widget_eka_pads(None)
    assert len(w._after_live) == 0, "Widget must not schedule background timers on init"

    ctrls = {f"sample{i}": _FakeZCtrl("") for i in range(1, 17)}
    for sym in (
        "sel_pad", "follow", "learn", "mute_mask", "solo_mask", "pad_end",
        "seq_bpm", "seq_cmd", "seq_mode", "seq_scene", "bus_glue",
        "perf_filter", "perf_reso", "perf_stutter", "perf_throw",
        "choke_mute1", "choke_mute2", "choke_mute3", "choke_mute4",
        "perf_tape", "perf_break", "perf_repeat", "perf_16lvl", "view_page",
    ):
        ctrls[sym] = _FakeZCtrl(0)
    w.processor.controllers_dict = ctrls
    w.shm_hdr = tuple(w._default_hdr_list())
    w.pads_data = [w._default_pad_tuple(i) for i in range(16)]
    w.scenes_data = bytes(w._scenes_buf)

    # 1. All 5 tabs & 6 popups at 4 sizes: idle second frame sends 0 Tk calls, never delete("all")
    for (rw, rh) in ((320, 240), (480, 320), (800, 480), (1024, 600)):
        w.width, w.height = rw, rh
        for tab in range(5):
            w.tab = tab
            w.refresh_gui()
            w.widget_canvas.reset_counts()
            w.refresh_gui()
            assert w.widget_canvas.total_calls() == 0, f"Idle redraw on tab {tab} at {rw}x{rh}: {w.widget_canvas.total_calls()}"
            assert w.widget_canvas.delete_all_calls == 0

    w.width, w.height = 800, 480
    popups = [
        lambda: (setattr(w, "tab", 1), setattr(w, "sample_popup", 0), setattr(w, "sample_popup_tab", 0)),
        lambda: (setattr(w, "tab", 1), setattr(w, "sample_popup", 0), setattr(w, "sample_popup_tab", 1)),
        lambda: (setattr(w, "sample_popup", None), setattr(w, "tab", 2), setattr(w, "lfo_popup", 0)),
        lambda: (setattr(w, "lfo_popup", None), setattr(w, "tab", 3), setattr(w, "step_popup", (0, 0, 0)), setattr(w, "step_popup_vals", [100, 100, 0, 0, 0, 0])),
        lambda: (setattr(w, "step_popup", None), setattr(w, "seq_tools_popup", True)),
        lambda: (setattr(w, "seq_tools_popup", False), setattr(w, "tab", 4), setattr(w, "notes_popup", True)),
        lambda: (setattr(w, "notes_popup", False), setattr(w, "folder_list", [("/tmp/a", "kit", 4)]), setattr(w, "folder_popup", True)),
    ]
    for setup in popups:
        setup()
        w.refresh_gui()
        w.widget_canvas.reset_counts()
        w.refresh_gui()
        assert w.widget_canvas.total_calls() == 0, "Idle popup emitted canvas calls"
    w.folder_popup = False

    # 2. Meter update on Pads tab reuses existing canvas items (0 creates, 0 deletes)
    w.tab = 1
    w.monitors = {"out_pad_lvl1": 0.0}
    w.refresh_gui()
    w.widget_canvas.reset_counts()
    w.monitors = {"out_pad_lvl1": 0.75}
    w.refresh_gui()
    assert w.widget_canvas.creates == 0 and w.widget_canvas.deletes == 0

    # 3. Busy / torn monitor packets are rejected
    w._hdr_pages.clear()
    w.monitors = {"out_view_a": -1.0, "out_view_b": 5.0, "out_view_req": 0.0, "out_view_meta": 3.0}
    assert not w._consume_view_packet()
    w.monitors = {"out_view_a": 4.0, "out_view_b": 5.0, "out_view_req": 0.0, "out_view_meta": 3.0}
    assert not w._consume_view_packet()

    # 4. Lifecycle: hide(), set_processor(), destroy() cancel holds, release momentary FX, clear pending export
    w._choke_hold_after = w.after(350, lambda: None)
    w._wave_hold_after = w.after(380, lambda: None)
    w._step_hold_after = w.after(380, lambda: None)
    w.perf_fx_local = 2
    w.perf_break_local = True
    w.perf_throw_local = True
    w._pending_export_scene = 1
    w.hide()
    assert len(w._after_live) == 0
    assert w.perf_fx_local == 0 and not w.perf_break_local and not w.perf_throw_local
    assert w._pending_export_scene is None
    assert ctrls["perf_stutter"].value == 0 and ctrls["perf_break"].value == 0 and ctrls["perf_throw"].value == 0

    # set_processor resets view caches and monitor backoff timestamps
    w.pad_peaks[0] = [(-0.5, 0.5)] * 256
    w._last_monitor_ts = 123.0
    w._last_param_ts = 120.0
    w._last_update_params = (("perf_filter", 0),)
    w.set_processor(types.SimpleNamespace(controllers_dict=ctrls, engine=None, midi_chan=0))
    assert w.pad_peaks[0] is None and w._live_data_seq == 0
    assert w._last_monitor_ts == 0.0 and w._last_param_ts == 0.0 and w._last_update_params is None

    # 5. update() visibility guards, 10 Hz idle throttle, 4 Hz knob backoff, and fast paging (0.025 s)
    clock = [100.0]
    orig_time = wmod.time
    wmod.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    try:
        w.shown = True
        w.zyngui_control.shown = True
        w.tab = 0
        w.monitors = {}
        w.super_update_calls = 0

        # Initial sync polls immediately
        w.update()
        assert w.super_update_calls == 1

        # Idle synced polling is throttled to ~10 Hz (0.10 s), not 30 Hz
        polls_before = w.super_update_calls
        for _ in range(300):
            clock[0] += 1.0 / 30.0
            w.update()
        idle_polls = w.super_update_calls - polls_before
        assert 70 <= idle_polls <= 110, f"Expected ~75-100 idle polls over 10s, got {idle_polls}"

        # Knob move during backoff redraws immediately without triggering immediate monitor IPC
        clock[0] += 0.01
        polls_before = w.super_update_calls
        w.widget_canvas.reset_counts()
        ctrls["perf_filter"].value = -40.0
        w.update()
        assert w.super_update_calls == polls_before, "Knob move should not trigger immediate monitor IPC"

        # While turning knobs continuously, monitor IPC backs off to ~4 Hz (0.25 s)
        polls_before = w.super_update_calls
        for i in range(60):
            clock[0] += 1.0 / 30.0
            ctrls["perf_filter"].value = float(-40 + (i % 20))
            w.update()
        knob_polls = w.super_update_calls - polls_before
        assert 6 <= knob_polls <= 10, f"Expected ~8 knob-active polls over 2s, got {knob_polls}"

        # After knob hold expires (0.30 s), active paged view loading polls fast (0.025 s)
        clock[0] += 0.35
        w._live_data_seq = 5
        w._hdr_synced_seq = 4
        polls_before = w.super_update_calls
        for _ in range(10):
            clock[0] += 0.03
            w.update()
        paging_polls = w.super_update_calls - polls_before
        assert paging_polls == 10, f"Expected fast polling every tick while paging, got {paging_polls}"

        # Visibility guards block monitor IPC and redraws when hidden
        w.shown = False
        polls_before = w.super_update_calls
        clock[0] += 1.0
        w.update()
        assert w.super_update_calls == polls_before
        w.shown = True
        w.zyngui_control.shown = False
        clock[0] += 1.0
        w.update()
        assert w.super_update_calls == polls_before
        w.zyngui_control.shown = True
    finally:
        wmod.time = orig_time

    w.destroy()
    assert len(w._after_live) == 0
    print("OK: Pads widget, 0 failed")


if __name__ == "__main__":
    main()
