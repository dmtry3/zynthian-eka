#!/usr/bin/python3
# Runs the Eka widget widget logic without Zynthian and without Tk.
import importlib.util
import os
import sys
import time
import types

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins/mist")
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

    def bbox(self, item):
        data=self.items[item];coords=data["coords"]
        if data["kind"]!="text": return coords[:4]
        x,y=coords;size=data.get("font",("",12))[1]
        width=len(data.get("text",""))*size*.6;height=size*1.3
        anchor=data.get("anchor","center")
        left=x if "w" in anchor else x-width if "e" in anchor else x-width/2
        top=y if "n" in anchor else y-height if "s" in anchor else y-height/2
        return left,top,left+width,top+height

    def find_withtag(self, tag): return tuple(self._ids(tag))
    def itemcget(self, item, key): return self.items[item].get(key, "")
    def tag_lower(self, *a): self.calls.append("lower")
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

class PathCtrl:
    """A path controller: nudge() opens the file selector in Zynthian, here it calls on_select."""
    def __init__(self, sym):
        self.symbol, self.value, self.is_path = sym, "", True
        self.nudges = 0
        self.on_select = None

    def nudge(self, val, send=True, fine=False):
        self.nudges += 1
        if self.on_select:
            self.on_select(self)
        return True

    def set_value(self, v, send=True):
        self.value = str(v)


class NumCtrl:
    def __init__(self, sym, value):
        self.symbol, self.value = sym, value
        self.writes = 0

    def set_value(self, v, send=True):
        self.value = v
        self.writes += 1


class Engine:
    def __init__(self):
        self.status = 0
        self.seconds = 0.0
        self.playhead = -1.0
        self.grains = []
        self.notes = []
        self.detected = -1.0
        self.peak = -100.0
        self.last_pitch = -1.0
        self.filter_fc = -1.0

    def get_monitors_dict(self):
        m = {"status": float(self.status), "seconds": float(self.seconds), "playhead": float(self.playhead),
             "detected": float(self.detected), "peak": float(self.peak),
             "last_pitch": float(self.last_pitch), "filter_fc": float(self.filter_fc)}
        for i in range(16):
            m["grain%d" % (i + 1)] = float(self.grains[i]) if i < len(self.grains) else -1.0
        for i in range(8):
            m["note%d" % (i + 1)] = float(self.notes[i]) if i < len(self.notes) else -1.0
        return m


class Processor:
    def __init__(self):
        self.engine = Engine()
        self.id = 1
        self.controllers_dict = {"sample": PathCtrl("sample"),
                                 "position": NumCtrl("position", 0.0), "window": NumCtrl("window", 100.0),
                                 "shape": NumCtrl("shape", 67.0), "size": NumCtrl("size", 100.0),
                                 "density": NumCtrl("density", 20.0),
                                 "voices": NumCtrl("voices", 8), "glide": NumCtrl("glide", 0),
                                 "bend_range": NumCtrl("bend_range", 2),
                                 "root": NumCtrl("root", 60), "tune": NumCtrl("tune", 0),
                                 "gain": NumCtrl("gain", 0),
                                 "mark_start": NumCtrl("mark_start", 0), "mark_end": NumCtrl("mark_end", 10000),
                                 "scale": NumCtrl("scale", 0), "key": NumCtrl("key", 0),
                                 "quantize": NumCtrl("quantize", 0.0), "pitch": NumCtrl("pitch", 0.0),
                                 "pitch_spray": NumCtrl("pitch_spray", 0.0),
                                 "cutoff": NumCtrl("cutoff", 100.0), "resonance": NumCtrl("resonance", 0.0),
                                 "ftype": NumCtrl("ftype", 0), "keytrack": NumCtrl("keytrack", 0.0)}
        for sym, v in (("lfo1_shape", 0), ("lfo2_shape", 1), ("lfo1_sync", 0), ("lfo2_sync", 0),
                       ("lfo1_rate", 61), ("lfo2_rate", 42), ("lfo1_uni", 0), ("lfo2_uni", 0),
                       ("env1_shape", 10), ("env2_shape", 50), ("mod_depth", 100), ("filter_mix", 100), ("vowel_lows", 25), ("vowel_highs", 50),
                       ("filter_slope", 0)):
            self.controllers_dict[sym] = NumCtrl(sym, v)
        for a in ("lfo1", "lfo2", "env1", "env2", "vel", "wheel", "rnd"):
            for b in ("position", "scan", "spray", "size", "density", "pitch", "pan", "level", "cutoff"):
                self.controllers_dict["m_%s_%s" % (a, b)] = NumCtrl("m_%s_%s" % (a, b), 0)
            for b in ("lfo1_rate", "lfo2_rate", "lfo1_amt", "lfo2_amt", "env1_time", "env2_time"):
                self.controllers_dict["x_%s_%s" % (a, b)] = NumCtrl("x_%s_%s" % (a, b), 0)

    def v(self, sym):
        return self.controllers_dict[sym].value


class Control:
    """Zynthian's control screen: list_data rows (group symbol, index, title, processor, page)."""
    def __init__(self, root):
        self.main_frame = root
        self.layout = {"rows": 4}
        self.screen_title = "Voice"
        self.list_data = []
        self.screen_info = None
        self.selected = []
        self.wide = True
        self.shown = True

    def add_pages(self, proc):
        self.list_data = [(None, None, "> Eka Mist", proc)]
        for j, (g, t) in enumerate((("g_position", "Position"), ("g_grain", "Grain"), ("g_pitch", "Pitch"),
                                    ("g_voice", "Voice"), ("g_filter", "Filter"), ("g_mod", "Mod"))):
            self.list_data.append((g, j + 1, t, proc, j))

    def select(self, index=None, set_zctrl=True):
        self.selected.append(index)
        self.screen_info = self.list_data[index]
        self.screen_title = self.screen_info[2]



spec=importlib.util.spec_from_file_location("widget",os.path.join(ROOT,"ui/zynthian_widget_eka_mist.py"))
W=importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)
proc=Processor()
control=Control(None)
control.add_pages(proc)
w=W.zynthian_widget_eka_mist(control)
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

# Supply a finished waveform; these display tests never launch a file reader.
w.peaks=[(-0.4,0.6)]*256
w.peaks_path=ctl["sample"].value

def tick():
    clock[0]+=.032
    w.update()
def open_tab(tab):
    control.screen_info=None;w.last_group=None;w.tab=tab;w._clear();tick()

check("update" not in W.zynthian_widget_eka_mist.__dict__,"Mist inherits host monitor polling")
for width,height in ((800,480),(560,380),(480,240),(800,300)):
 w.width,w.height=width,height
 w.wave_size=None
 for tab in range(6):
    open_tab(tab)
    tick()
    canvas.calls.clear()
    polls=w.ipc_polls
    for _ in range(10):tick()
    check(not canvas.calls,"Mist static tab %d at %dx%d sends no Tk calls: %s" %(tab,width,height,canvas.calls[:5]))
    check(w.ipc_polls==polls+10,"Mist polls every visible host tick")
    for repeat in range(2):
        canvas.calls.clear()
        for i in range(12):
            proc.engine.playhead=i/12 if i%2 else -1
            proc.engine.grains=[i/12,.75] if i%2 else []
            proc.engine.notes=[60+i,64] if i%2 else []
            proc.engine.last_pitch=60+i if i%2 else -1
            proc.engine.filter_fc=100+i*100 if i%2 else -1
            clock[0]+=.2
            tick()
        if repeat:check("create" not in canvas.calls and "delete" not in canvas.calls,
            "Mist tab %d retains moving/silent items at %dx%d" %(tab,width,height))
    proc.engine.playhead=proc.engine.last_pitch=proc.engine.filter_fc=-1
    proc.engine.grains=[];proc.engine.notes=[]

# Preserve current page/tab following, range and modulation controls.
w.width,w.height=800,300
open_tab(0)
wave_ids=canvas.find_withtag("wave")
canvas.calls.clear()
ctl["gain"].value=120
clock[0]+=.2
tick()
check(canvas.find_withtag("wave")==wave_ids,
      "Mist gain replaces the image on its retained canvas item")
open_tab(1)
check(w.buttons,"Mist Grain buttons built")
button=w.buttons[0]
tap(button)
check(ctl[button[4]].value==button[5],"Mist Grain button writes its controller")
open_tab(4)
check(w.mod_items,"Mist mod matrix built")
# Grid cell gesture and reset use the existing controller symbols.
box=w._mod_layout()
# Individual press tests below also verify hiding does not apply queued gestures.
ctl["m_lfo1_position"].value=37
tick()
check(any(it.get("text")=="+37" for it in canvas.items.values()),"Mist matrix displays current depth")
open_tab(3)
proc.engine.filter_fc=1000
tick()
ctl["ftype"].value=5
clock[0]+=.2
tick()
proc.engine.filter_fc=-1
clock[0]+=.2
tick()
check(all(canvas.itemcget(i,"state")=="hidden" for i in canvas.find_withtag("flive")),"Mist hides stale live cutoff after Filter rebuild")
w.drag=("gain",0,100,-600,600,1)
w.hide()
canvas.calls.clear();polls=w.ipc_polls
ev=types.SimpleNamespace(x=100,y=100)
w._on_press(ev);w._on_motion(ev);w._on_release(ev)
tick()
check(w.drag is None and not canvas.calls and w.ipc_polls==polls,"Mist hidden touches and monitor updates do nothing")
w.show()
w.drag=("gain",0,100,-600,600,1)
w.set_processor(None)
check(w.drag is None,"Mist processor switch cancels drag")
w.set_processor(proc)
w.destroy()
check(not w.shown,"Mist destroy hides widget")

print("%s: mist widget, %d failed" % ("FAIL" if fails else "OK",fails))
sys.exit(1 if fails else 0)
