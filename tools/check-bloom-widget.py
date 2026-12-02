#!/usr/bin/python3
# Runs the Eka widget widget logic without Zynthian and without Tk.
import importlib.util
import os
import sys
import time
import types

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins/bloom")
fails = 0


def check(cond, msg):
    global fails
    if not cond:
        fails += 1
        print("FAIL:", msg)


class Canvas:
    def __init__(self, *a, **k):
        self.items, self.n = {}, 0
        self.calls = []

    def _new(self, kind, coords, k):
        self.n += 1
        self.calls.append("create")
        tags = k.get("tags", ())
        self.items[self.n] = {"kind": kind, "coords": coords, "tags": (tags,) if isinstance(tags, str) else tags, **k}
        return self.n

    def create_rectangle(self, *c, **k): return self._new("rect", c, k)
    def create_line(self, *c, **k): return self._new("line", c, k)
    def create_text(self, *c, **k): return self._new("text", c, k)
    def create_oval(self, *c, **k): return self._new("oval", c, k)

    def _ids(self, tag):
        if isinstance(tag, int):
            return [tag]
        if tag == "all":
            return list(self.items)
        return [i for i, it in self.items.items() if tag in it["tags"]]

    def delete(self, tag):
        self.calls.append("delete")
        for i in self._ids(tag):
            del self.items[i]

    def coords(self, tag, *c):
        if not c:
            return list(self.items[self._ids(tag)[0]]["coords"])
        self.calls.append("coords")
        for i in self._ids(tag):
            self.items[i]["coords"] = c

    def find_withtag(self, tag): return tuple(self._ids(tag))
    def itemcget(self, item, key): return self.items[item].get(key, "")
    def tag_raise(self, *a): self.calls.append("raise")

    def itemconfig(self, tag, **k):
        self.calls.append("configure")
        for i in self._ids(tag):
            self.items[i].update(k)

    itemconfigure = itemconfig
    def create_image(self, *c, **k): return self._new("image", c, k)
    def create_polygon(self, *c, **k): return self._new("polygon", c, k)

    def grid(self, *a, **k): pass
    def bind(self, *a, **k): pass


class Frame:
    def __init__(self, *a, **k):
        self.jobs = {}
        self.job_id = 0
    def after_idle(self, callback):
        self.job_id += 1
        self.jobs[self.job_id] = callback
        return self.job_id
    def after(self, delay, callback): return self.after_idle(callback)
    def after_cancel(self, job): self.jobs.pop(job, None)
    def drain_jobs(self):
        jobs, self.jobs = self.jobs, {}
        for callback in jobs.values(): callback()



tk = types.ModuleType("tkinter")
tk.Canvas, tk.Frame = Canvas, Frame
tk.font = types.ModuleType("tkinter.font")
class Font:
    def __init__(self, *args, font=None, size=12, **kwargs):
        self.size = font[1] if font else size
    def measure(self, text): return len(text) * self.size * 0.6
    def metrics(self, key): return int(self.size * 1.3)
tk.font.Font = Font
class PhotoImage:
    def __init__(self, **options): self.options=options; self.puts=[]
    def put(self, color, **options): self.puts.append((color,options))
tk.PhotoImage=PhotoImage
sys.modules["tkinter"], sys.modules["tkinter.font"] = tk, tk.font

cfg = types.ModuleType("zyngui.zynthian_gui_config")
cfg.color_hl = "#08a2c0"
cfg.font_family, cfg.color_bg, cfg.color_tx, cfg.color_tx_off = "DejaVu Sans", "#000000", "#ffffff", "#707070"


class WidgetBase(Frame):
    def __init__(self, parent):
        super().__init__()
        self.zyngui_control = parent
        self.rows = 4
        self.zyngui = None
        self.width, self.height = 800, 300
        self.processor = None
        self.monitors = None
        self.shown = True
        self.ipc_polls = 0

    def update(self):
        if self.shown and self.zyngui_control.shown:
            self.get_monitors()
            self.refresh_gui()

    def get_monitors(self):
        self.ipc_polls += 1
        self.monitors = self.processor.engine.get_monitors_dict()

    def hide(self): self.shown = False
    def show(self): self.shown = True
    def destroy(self): self.shown = False
    def set_processor(self, processor): self.processor = processor

    def on_size(self, event):
        return True


base = types.ModuleType("zyngui.zynthian_widget_base")
base.zynthian_widget_base = WidgetBase
zyngui = types.ModuleType("zyngui")
zyngui.zynthian_gui_config, zyngui.zynthian_widget_base = cfg, base
sys.modules.update({"zyngui": zyngui, "zyngui.zynthian_gui_config": cfg, "zyngui.zynthian_widget_base": base})

import struct
class Mapping(bytearray):
    def close(self): self.closed=True
class Ctrl:
    def __init__(self, sym, value, lo, hi, ticks=None):
        self.symbol, self.value, self.lo, self.hi, self.ticks = sym, value, lo, hi, ticks
        self.writes = 0

    def set_value(self, v, send=True):
        assert self.ticks is None or v in self.ticks, "%s: %r not a valid tick" % (self.symbol, v)
        assert self.lo <= v <= self.hi, "%s: %r out of range" % (self.symbol, v)
        assert isinstance(v, int), "%s: %r is not int" % (self.symbol, v)
        self.value = v
        self.writes += 1


class FakeViz:
    """Shared memory as the plugin writes it (see Viz in eka_bloom.c), with a toy arpeggio."""
    HDR = struct.Struct("<6Id32s")
    NOTE = struct.Struct("<ddBBB5x")

    def __init__(self):
        self.pid = 900000 + os.getpid() % 90000
        self.path = "fake-viz"
        self.clk, self.held, self.notes, self.seq = 0.0, [], [], 0
        self.rolling = 1
        self.write()

    def write(self, magic=0x4D4F4C42):
        buf = bytearray(self.HDR.size + 512 * self.NOTE.size)
        head = len(self.notes)
        self.HDR.pack_into(buf, 0, magic, self.seq, head, 4, len(self.held), self.rolling, self.clk,
                           bytes(self.held + [0] * (32 - len(self.held))))
        for i, (on, off, note, vel) in enumerate(self.notes[-512:]):
            k = (head - min(head, 512) + i) % 512
            self.NOTE.pack_into(buf, self.HDR.size + k * self.NOTE.size, on, off, note, vel, 0)
        self.data = Mapping(buf)

    def play_to(self, clk, chord=(60, 64, 67), step=240, ratch=None):
        """Up arpeggio (gate 50 %) up to clk; ratch: {step number: hits}."""
        self.held = list(chord)
        t = 0.0 if not self.notes else self.notes[-1][0]
        k = int(round(t / step)) + (1 if self.notes else 0)
        while k * step <= clk:
            hits = (ratch or {}).get(k % 16, 1)
            for j in range(hits):
                on = k * step + j * step / hits
                if on > clk:
                    break
                off = on + step / hits / 2
                self.notes.append((on, off if off <= clk else -1.0, chord[k % len(chord)], 100))
            k += 1
        self.clk = clk
        self.write()

    def remove(self):
        try:
            os.unlink(self.path)
        except OSError:
            pass


class Proc:
    def __init__(self, pid):
        self.pid = pid


class Engine:
    def __init__(self):
        self.viz = FakeViz()
        self.proc = Proc(self.viz.pid)
        self.step_count = 7
        self.dev = {}             # step -> (prob, shift, vel, gate) drift in notches

    def get_monitors_dict(self):
        m = {"step_count": self.step_count}
        for i in range(1, 17):
            p, s, v, g = self.dev.get(i, (0, 0, 0, 0))
            m["dev%d" % i] = float((p + 3) + 7 * (s + 3) + 49 * (v + 3) + 343 * (g + 4))   # as pack_dev()
        return m


class Processor:
    def __init__(self):
        gate_ticks = [0] + list(range(5, 101, 5)) + [101]
        self.engine = Engine()
        self.id = 1
        self.controllers_dict = {k: Ctrl(k, 16, 1, 16) for k in ("len_prob", "len_shift", "len_vel", "len_gate", "len_ratch")}
        self.controllers_dict["key"] = Ctrl("key", 0, 0, 12)
        self.controllers_dict["scale"] = Ctrl("scale", 0, 0, 11)
        self.controllers_dict["gate"] = Ctrl("gate", 50, 5, 100)
        for k, v, lo, hi in (("latch", 0, 0, 1), ("rate", 3, 0, 5), ("order", 0, 0, 6), ("octaves", 1, 1, 4),
                             ("transpose", 0, -2, 2), ("swing", 50, 50, 75), ("mut_steps", 0, 0, 100),
                             ("mut_notes", 0, 0, 100), ("reset", 0, 0, 1)):
            self.controllers_dict[k] = Ctrl(k, v, lo, hi)
        self.controllers_dict["ratch_every"] = Ctrl("ratch_every", 1, 1, 8)
        self.controllers_dict["fx"] = Ctrl("fx", 0, 0, 8)
        self.controllers_dict["density"] = Ctrl("density", 50, 0, 100)
        self.controllers_dict["dynamics"] = Ctrl("dynamics", 50, 0, 100)
        self.controllers_dict["degree"] = Ctrl("degree", 0, 0, 6)
        for i in range(1, 17):
            self.controllers_dict["prob%d" % i] = Ctrl("prob%d" % i, 100, 0, 100)
            self.controllers_dict["shift%d" % i] = Ctrl("shift%d" % i, 0, -24, 24)
            self.controllers_dict["vel%d" % i] = Ctrl("vel%d" % i, 100, 0, 200)
            self.controllers_dict["gate%d" % i] = Ctrl("gate%d" % i, 0, 0, 101, gate_ticks)
            self.controllers_dict["ratch%d" % i] = Ctrl("ratch%d" % i, 1, 1, 4)

    def v(self, sym):
        return self.controllers_dict[sym].value


class Control:
    """Zynthian's control screen: list_data rows (group symbol, index, title, processor, page)."""
    def __init__(self, root):
        self.main_frame = root
        self.layout = {"rows": 4}
        self.wide = True
        self.shown = True
        self.list_data = []
        self.screen_info = None

    def add_pages(self, proc):
        self.list_data = [(None, None, "> Eka Bloom", proc)]
        for j, (g, t) in enumerate((("g_play", "Play"), ("g_arp", "Arp"), ("g_pattern", "Pattern"), ("g_lengths", "Lengths"),
                                    ("g_scale", "Scale"), ("g_mutate", "Mutate"), ("g_groove", "Groove"))):
            self.list_data.append((g, j + 1, t, proc, j))

    def page(self, group):
        self.screen_info = [r for r in self.list_data if r[0] == group][0]



spec=importlib.util.spec_from_file_location("widget",os.path.join(ROOT,"ui/zynthian_widget_eka_bloom.py"))
W=importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)
proc=Processor()
control=Control(None)
control.add_pages(proc)
w=W.zynthian_widget_eka_bloom(control)
w.set_processor(proc)
canvas=w.widget_canvas
ctl=proc.controllers_dict
clock=[1000.0]
W.time=types.SimpleNamespace(monotonic=lambda:clock[0])

def center(box): return types.SimpleNamespace(x=(box[0]+box[2])/2,y=(box[1]+box[3])/2)
def tap(box):
    event=center(box)
    w._on_press(event);w._on_release(event)
    return event

viz=proc.engine.viz
w._open_mm=lambda: True

def tick():
    clock[0]+=.032
    w.mm=viz.data
    w.update()
def open_view(view):
    control.screen_info=None;w.last_group=None;w.view=view;tick()
for width,height in ((800,480),(560,380),(480,240),(800,300)):
 w.width,w.height=width,height
 for view in ("steps","roll","play","scale"):
    open_view(view)
    tick()
    canvas.calls.clear();polls=w.ipc_polls
    for _ in range(10):tick()
    check(not canvas.calls,"Bloom static %s at %dx%d sends no Tk calls: %s" %(view,width,height,canvas.calls[:5]))
    check(w.ipc_polls==polls+10,"Bloom inherits visible host polling")
    for repeat in range(2):
        canvas.calls.clear()
        for i in range(12):
            proc.engine.step_count=i+1
            viz.clk=i*240
            viz.held=[60,64,67]
            viz.notes=[(0,120,60,100),(240,-1,64,100)] if i%2 else []
            viz.write();tick()
        if repeat:check("create" not in canvas.calls and "delete" not in canvas.calls,
            "Bloom moving %s view retains canvas items" % view)
# Step painting, polyrhythm and all lane variants.
w.width,w.height=800,300
open_view("steps")
for lane in range(len(W.LANES)):
    w.lane=lane;tick()
    geo=w.geo
    event=types.SimpleNamespace(x=geo[5]+geo[9]/2,y=geo[7]+(geo[8]-geo[7])*.3)
    w._on_press(event);w._on_release(event)
    check(ctl[W.LANES[lane][0]+"1"].writes>0,"Bloom lane %s accepts painting" % W.LANES[lane][0])
open_view("play")
pads,xy=w._play_geo()
ev=center(pads[0])
w._on_press(ev)
check(ctl["fx"].value==W.PLAY_PADS[0][0],"Bloom pad starts")
w.hide()
check(ctl["fx"].value==0 and w.touch is None,"Bloom hide releases pad")
canvas.calls.clear();polls=w.ipc_polls
tick();w._on_press(ev);w._on_motion(ev);w._on_release(ev)
check(not canvas.calls and w.ipc_polls==polls,"Bloom hidden touch/update makes no Canvas calls")
w.show();w._on_press(ev)
ctl["fx"].value=8
w.hide()
check(ctl["fx"].value==8,"Bloom hide preserves external FX change")
w.show()
ev=center(xy)
w._on_press(ev)
w._on_motion(types.SimpleNamespace(x=xy[2]-2,y=xy[1]+2))
w.hide()
check(ctl["density"].value==50 and ctl["dynamics"].value==50,"Bloom hide recenters owned XY")
w.show()
w.show()
ev=center(xy)
w._on_press(ev)
w._on_motion(types.SimpleNamespace(x=xy[2]-2,y=xy[1]+2))
ctl["density"].value=17
w.hide()
check(ctl["density"].value==17 and ctl["dynamics"].value==50,"Bloom preserves externally changed XY axis")
# Retain the existing zynseq transport heartbeat while hidden until its LV2 migration.
w.hide();viz.rolling=0;viz.write();w.mm=viz.data
w._was_rolling=True;ctl["latch"].value=1
callback=w.jobs.pop(w.zs_job)
callback()
check(ctl["latch"].value==0 and w.zs_job in w.jobs,"Bloom hidden transport still clears Latch and reschedules")
w.show()
w.view="play"
tick()
pads,xy=w._play_geo()
w._on_press(center(pads[0]))
old_mapping=w.mm
w.set_processor(None)
check(ctl["fx"].value==0 and w.mm is None and old_mapping.closed,"Bloom processor switch releases pad and closes old mapping")
w.set_processor(proc)
w.destroy()
check(not w.jobs and w.mm is None and w.mmw is None,"Bloom destroy cancels timer and closes mappings")
w._zs_tick()
check(not w.jobs,"Bloom late transport callback cannot restart timer")

print("%s: bloom widget, %d failed" % ("FAIL" if fails else "OK",fails))
sys.exit(1 if fails else 0)
