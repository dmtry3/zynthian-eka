#!/usr/bin/env python3
"""Compile and run native Eka Pads LV2 transport check + live C->Python widget pipe test."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PADS = os.path.join(ROOT, "plugins", "pads")
WIDGET = os.path.join(PADS, "ui", "zynthian_widget_eka_pads.py")
WAV = os.path.join(PADS, "samples", "01_kick.wav")


def build_native(out_bin):
    cflags = subprocess.check_output(["pkg-config", "--cflags", "lv2", "sndfile"], text=True).split()
    libs = subprocess.check_output(["pkg-config", "--libs", "sndfile"], text=True).split()
    cmd = [
        "cc", "-O2", "-Wall", "-Wextra",
        os.path.join(ROOT, "tools", "check-pads-transport.c"),
        os.path.join(PADS, "src", "eka_pads.c"),
        os.path.join(PADS, "src", "pads_core.c"),
        os.path.join(PADS, "src", "sample.c"),
        os.path.join(PADS, "src", "aux_jack.c"),
        *cflags, *libs, "-lm", "-lpthread", "-ldl",
        "-o", out_bin,
    ]
    if os.environ.get("SAN") == "1":
        cmd.insert(1, "-fsanitize=address,undefined")
        cmd.insert(2, "-fno-omit-frame-pointer")
    else:
        cmd.extend(["-DWRAP_RT_ALLOC", "-Wl,--wrap=malloc,--wrap=calloc,--wrap=realloc,--wrap=free"])
    subprocess.check_call(cmd, cwd=ROOT)


def run_pipe_widget_check(bin_path):
    class _FakeCanvas:
        def __init__(self, *a, **kw): self._nid = 0
        def _next(self): self._nid += 1; return self._nid
        def grid(self, *a, **kw): pass
        def bind(self, *a, **kw): pass
        def delete(self, *a, **kw): pass
        def coords(self, *a, **kw): pass
        def itemconfigure(self, *a, **kw): pass
        def tag_raise(self, *a, **kw): pass
        def tag_lower(self, *a, **kw): pass
        def create_rectangle(self, *a, **kw): return self._next()
        def create_text(self, *a, **kw): return self._next()
        def create_line(self, *a, **kw): return self._next()
        def create_oval(self, *a, **kw): return self._next()
        def create_polygon(self, *a, **kw): return self._next()
        def create_arc(self, *a, **kw): return self._next()

    class _FakeZCtrl:
        def __init__(self, val=0): self.value = val
        def set_value(self, v): self.value = v
        def nudge(self, v): pass

    zyngui_mod = types.ModuleType("zyngui")
    cfg_mod = types.ModuleType("zyngui.zynthian_gui_config")
    cfg_mod.color_bg = "#000000"
    cfg_mod.font_family = "Sans"
    base_mod = types.ModuleType("zyngui.zynthian_widget_base")

    class _FakeBase:
        def __init__(self, parent=None):
            self.width = 800
            self.height = 480
            self.processor = types.SimpleNamespace(controllers_dict={}, engine=None)
            self.monitors = {}
            self.zyngui_control = types.SimpleNamespace(list_data=[], screen_info=None, select=lambda i: None)
        def update(self): pass
        def on_size(self, ev): return True
        def after(self, ms, fn): return 1
        def after_cancel(self, i): pass

    base_mod.zynthian_widget_base = _FakeBase
    zyngui_mod.zynthian_gui_config = cfg_mod
    zyngui_mod.zynthian_widget_base = base_mod
    sys.modules["zyngui"] = zyngui_mod
    sys.modules["zyngui.zynthian_gui_config"] = cfg_mod
    sys.modules["zyngui.zynthian_widget_base"] = base_mod
    tk_mod = types.ModuleType("tkinter")
    tk_mod.Canvas = _FakeCanvas
    tk_mod.font = types.ModuleType("tkinter.font")
    sys.modules["tkinter"] = tk_mod
    sys.modules["tkinter.font"] = tk_mod.font

    spec = importlib.util.spec_from_file_location("eka_pads_widget_pipe", WIDGET)
    wmod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wmod)

    w = wmod.zynthian_widget_eka_pads(None)
    w.processor.controllers_dict = {f"sample{i}": _FakeZCtrl("") for i in range(1, 17)}
    w.processor.controllers_dict["sample1"].value = WAV
    w.processor.controllers_dict["view_page"] = _FakeZCtrl(0)
    w.tab = 1

    proc = subprocess.Popen(
        [bin_path, WAV, "--pipe"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=ROOT,
    )
    try:
        for _ in range(80):
            line = proc.stdout.readline()
            assert line, "C publisher exited early"
            mon = {}
            for tok in line.strip().split():
                k, v = tok.split("=", 1)
                mon[k] = float(v)
            w.monitors = mon
            w.refresh_gui()
            if (w.pads_data is not None and w.scenes_data is not None
                    and w.pad_peaks[0] is not None and len(w.pad_peaks[0]) == 256
                    and w._scene_synced_seq[0] == w._live_data_seq):
                break
            req = int(w.processor.controllers_dict["view_page"].value)
            proc.stdin.write(f"{req}\n")
            proc.stdin.flush()
        proc.stdin.write("q\n")
        proc.stdin.flush()
    finally:
        proc.wait(timeout=5)

    assert proc.returncode == 0
    assert w.pads_data is not None and abs(w.pads_data[0][0] - 5.0) < 1e-4, f"Pitch mismatch: {w.pads_data[0][0]}"
    assert w._step_get(0, 0, 2)[0] == 111, f"Scene step vel mismatch: {w._step_get(0, 0, 2)}"
    assert w.pad_peaks[0] is not None and len(w.pad_peaks[0]) == 256
    assert max(abs(mx) for _, mx in w.pad_peaks[0]) > 0.2, "Worker peaks look silent"
    # Transient Auto-Slice uses LV2 worker peaks without touching filesystem
    slices = w._compute_slices("/nonexistent/file.wav", 3, 60, pad_idx=0)
    assert len(slices) >= 2
    print("OK: Pads C->Python LV2 %f pipe (pad params, scene steps, 256 worker peaks, transient slice)")


def main():
    with tempfile.TemporaryDirectory() as td:
        bin_path = os.path.join(td, "check_pads_transport")
        build_native(bin_path)
        subprocess.check_call([bin_path, WAV], cwd=ROOT)
        run_pipe_widget_check(bin_path)


if __name__ == "__main__":
    main()
