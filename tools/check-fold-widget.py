#!/usr/bin/python3
# Runs the Eka widget widget logic without Zynthian and without Tk.
import importlib.util
import os
import sys
import time
import types

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins/fold")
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
sys.modules["tkinter"], sys.modules["tkinter.font"] = tk, tk.font

cfg = types.ModuleType("zyngui.zynthian_gui_config")
cfg.color_hl = "#08a2c0"
cfg.font_family, cfg.color_bg, cfg.color_tx, cfg.color_tx_off = "DejaVu Sans", "#000000", "#ffffff", "#707070"


class WidgetBase(Frame):
    def __init__(self, parent):
        super().__init__()
        self.zyngui_control = parent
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

class NumCtrl:
    def __init__(self, sym, value):
        self.symbol, self.value = sym, value

    def set_value(self, v, send=True):
        self.value = v


class Engine:
    def __init__(self):
        self.notes = []
        self.peak = -100.0
        self.mod_phase = -1.0
        self.gate_level = -1.0
        self.fg = [-1.0, -1.0]
        self.delay_level = -1.0

    def get_monitors_dict(self):
        m = {"out_peak": float(self.peak), "mod_phase": float(self.mod_phase), "gate_level": float(self.gate_level),
             "fg1": float(self.fg[0]), "fg2": float(self.fg[1]), "delay_level": float(self.delay_level)}
        for i in range(8):
            m["note%d" % (i + 1)] = float(self.notes[i]) if i < len(self.notes) else -1.0
        return m


class Processor:
    def __init__(self):
        self.engine = Engine()
        self.id = 1
        self.controllers_dict = {s: NumCtrl(s, v) for s, v in (("pitch", 0), ("fine", 0.0),
                                 ("source", 0), ("harmonics", 50.0), ("color", 50.0), ("morph", 50.0),
                                 ("gate_mode", 2), ("gate_decay", 30.0), ("gate_res", 0.0), ("level", 80.0),
                                 ("fg1_rise", 5.0), ("fg1_fall", 300.0), ("fg2_rise", 300.0), ("fg2_fall", 800.0),
                                 ("fg1_mode", 1), ("fg2_mode", 1), ("m_fg2_timbre", 0),
                                 ("mod_freq", 30.0), ("mod_index", 0.0), ("mod_shape", 1), ("mod_mode", 2),
                                 ("route_fm", 1), ("route_am", 0), ("route_sync", 0), ("route_timbre", 0),
                                 ("timbre", 0.0), ("order", 0.0), ("symmetry", 0.0), ("drive", 0.0),
                                 ("delay_mode", 0), ("delay_time", 50.0), ("delay_fb", 50.0), ("delay_mix", 30.0),
                                 ("delay_shaper", 30), ("delay_eq_freq", 50), ("delay_eq_gain", 0),
                                 ("res_structure", 25), ("res_brightness", 50), ("res_position", 0),
                                 ("play_mode", 0), ("voices", 8), ("glide", 0.0), ("bend_range", 2))}
        for src in ("fg1", "fg2", "mod", "rnd", "vel", "key", "wheel", "at"):     # the mod matrix
            for dst in ("pitch", "harmonics", "color", "morph", "index", "order", "symmetry", "timbre", "lpg", "dtime",
                        "dfb"):
                sym = "m_%s_%s" % (src, dst)
                self.controllers_dict.setdefault(sym, NumCtrl(sym, 0))


class Control:
    """Zynthian's control screen: list_data rows (group symbol, index, title, processor, page)."""
    def __init__(self, root):
        self.main_frame = root
        self.layout = {"rows": 4}
        self.screen_title = "Osc"
        self.list_data = []
        self.screen_info = None
        self.selected = []
        self.wide = True
        self.shown = True

    def add_pages(self, proc):
        self.list_data = [(None, None, "> Eka Fold", proc)]
        for j, (g, t) in enumerate((("g_osc", "Osc"), ("g_mod", "Mod"), ("g_timbre", "Timbre"),
                                    ("g_gate", "Gate"), ("g_env", "Env"), ("g_delay", "Delay"),
                                    ("g_play", "Play"))):
            self.list_data.append((g, j + 1, t, proc, j))

    def select(self, index=None, set_zctrl=True):
        self.selected.append(index)
        self.screen_info = self.list_data[index]
        self.screen_title = self.screen_info[2]



spec = importlib.util.spec_from_file_location("fold_widget", os.path.join(ROOT, "ui/zynthian_widget_eka_fold.py"))
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)
clock = [1000.0]
W.time = types.SimpleNamespace(monotonic=lambda: clock[0])
proc = Processor()
control = Control(None)
control.add_pages(proc)
w = W.zynthian_widget_eka_fold(control)
w.set_processor(proc)
canvas = w.widget_canvas

def tick():
    clock[0] += 0.032
    w.update()

def open_tab(tab):
    control.screen_info = None
    w.last_group = None
    w.tab = tab
    w._clear()
    tick()

def center(box): return types.SimpleNamespace(x=(box[0]+box[2])/2, y=(box[1]+box[3])/2)

def tap(box):
    event = center(box)
    w._on_press(event)
    w._on_release(event)

for width, height in ((800,480), (560,380), (480,240), (800,300)):
    w.width, w.height = width, height
    for tab in range(8):
        open_tab(tab)
        clock[0] += 0.35
        tick()
        canvas.calls.clear()
        polls = w.ipc_polls
        for _ in range(10): tick()
        check(not canvas.calls, "Fold static tab %d at %dx%d sends no Tk calls: %s" % (tab,width,height,canvas.calls[:5]))
        check(1 <= w.ipc_polls - polls <= 4, "Fold throttles monitor IPC to ~10 Hz on static tab %d: %d" % (tab, w.ipc_polls - polls))
        # Warm the visible/silent forms, then repeat without creating/deleting.
        proc.controllers_dict["mod_mode"].value = 0
        proc.controllers_dict["mod_freq"].value = 10
        for round_index in range(2):
            canvas.calls.clear()
            for i in range(12):
                proc.engine.notes = [60+i, 64] if i % 2 else []
                proc.engine.peak = -3-i if i % 2 else -100
                proc.engine.mod_phase = i/12 if i % 2 else -1
                proc.engine.gate_level = i/12 if i % 2 else -1
                proc.engine.fg = [i/6 if i % 2 else -1, 2+i/12 if i % 2 else -1]
                proc.engine.delay_level = i/12 if i % 2 else -1
                clock[0] += 0.25
                tick()
            if round_index:
                check("create" not in canvas.calls and "delete" not in canvas.calls,
                      "Fold moving/silent tab %d retains items at %dx%d" % (tab,width,height))
        proc.engine.notes=[]
        proc.engine.peak=-100
        proc.engine.mod_phase=proc.engine.gate_level=proc.engine.delay_level=-1
        proc.engine.fg=[-1,-1]

# Jalv monitor IPC throttling and encoder backoff.
w.width, w.height = 800, 300
open_tab(0)
clock[0] += 0.35
tick()
canvas.calls.clear()
polls = w.ipc_polls
for _ in range(300):
    tick()
check(not canvas.calls, "Fold idle 300 ticks make no Tk calls")
check(70 <= w.ipc_polls - polls <= 110, "Fold idle monitor IPC ~10 Hz (got %d)" % (w.ipc_polls - polls))
# Knob change redraws immediately without blocking on Jalv monitor IPC, and backs off polling to ~4 Hz.
polls = w.ipc_polls
canvas.calls.clear()
proc.controllers_dict["pitch"].value = 7
w.update()
check(w.ipc_polls == polls, "Fold knob move does not trigger immediate monitor IPC")
check(bool(canvas.calls), "Fold knob move redraws immediately without waiting for monitor IPC")
for _ in range(6):                                      # 6 * 32 ms = 192 ms < KNOB_MONITOR_SEC (250 ms)
    tick()
check(w.ipc_polls == polls, "Fold holds off monitor IPC during knob backoff (got +%d)" % (w.ipc_polls - polls))
clock[0] += 0.10
tick()
check(w.ipc_polls == polls + 1, "Fold resumes monitor IPC after KNOB_MONITOR_SEC")
proc.controllers_dict["pitch"].value = 0
clock[0] += 0.35
tick()

# Tab/page links and the existing edit gestures.
w.width,w.height=800,300
open_tab(0)
tap(w.tile_boxes[4])
check(proc.controllers_dict["source"].value == 4, "Fold source tile selects Harm")
box=w.value_boxes[0]
ev=center(box)
w._on_press(ev)
w._on_motion(types.SimpleNamespace(x=ev.x, y=ev.y-30))
w._on_release(ev)
check(proc.controllers_dict["pitch"].value == 5, "Fold vertical pitch drag")
open_tab(1)
tap(w.route_boxes[0])
check(proc.controllers_dict["route_fm"].value == 0, "Fold FM route toggle")
open_tab(3)
tap(w.gate_buttons[1])
check(proc.controllers_dict["gate_mode"].value == 1, "Fold gate mode button")
# A phase marker must hide when switching away from a slow Mod OSC.
open_tab(1)
proc.engine.mod_phase=.3
clock[0]+=.35
tick()
proc.controllers_dict["mod_mode"].value=2
clock[0]+=.2
tick()
check(canvas.itemcget(w.mark_item,"state") == "hidden", "Fold hides Mod mark when mode changes")
open_tab(4)
proc.engine.fg=[.5,.7]
clock[0]+=.35
tick()
proc.engine.fg=[-1,-1]
proc.controllers_dict["fg1_mode"].value=2
clock[0]+=.35
tick()
check(all(canvas.itemcget(item,"state")=="hidden" for item in canvas.find_withtag("envpt")),
      "Fold hides finished FG points during curve rebuild")
tap(w.env_buttons[0])
check(proc.controllers_dict["fg1_mode"].value==0, "Fold FG mode button")
open_tab(5)
tap(w.dl_buttons[2])
check(proc.controllers_dict["delay_mode"].value==2, "Fold delay mode button")
# Warm every delay topology, then check item/cache count stays bounded.
for repeat in range(2):
    for mode in range(5):
        proc.controllers_dict["delay_mode"].value=mode
        clock[0]+=.2
        tick()
    if repeat==0: count=len(canvas.items)
check(len(canvas.items)==count, "Fold repeated delay-mode cycling keeps item count bounded")
open_tab(6)
tap(w.slot_boxes[3])
check(proc.controllers_dict["voices"].value==4, "Fold voice-count slot")
open_tab(7)
gx0,gy0,_,_,cw,ch,*_=w._mx_layout()
ev=types.SimpleNamespace(x=gx0+cw/2,y=gy0+ch/2)
w._on_press(ev)
w._on_motion(types.SimpleNamespace(x=ev.x,y=ev.y-30))
w._on_release(ev)
check(proc.controllers_dict["m_fg1_pitch"].value==20,"Fold matrix depth drag")
w.drag=("pitch",0,100,-48,48,6)
w.hide()
canvas.calls.clear()
polls=w.ipc_polls
for _ in range(5): tick()
w._on_press(ev)
w._on_motion(ev)
w._on_release(ev)
check(w.drag is None and not canvas.calls and w.ipc_polls==polls, "Fold hide cancels drag and ignores queued touch/update")
w.show()
control.shown=False
polls=w.ipc_polls
tick()
check(w.ipc_polls==polls,"Fold hidden screen skips monitor request")
control.shown=True
w.show()
w.drag=("pitch",0,100,-48,48,6)
w.set_processor(None)
check(w.drag is None,"Fold processor replacement cancels drag")
w.set_processor(proc)
polls=w.ipc_polls
w.update()
check(w.ipc_polls==polls+1,"Fold set_processor resets monitor backoff so next update polls immediately")
w.destroy()
polls=w.ipc_polls
canvas.calls.clear()
w._on_press(ev)
w._on_motion(ev)
w._on_release(ev)
tick()
check(not canvas.calls and w.ipc_polls==polls,"Fold destroyed widget ignores callbacks")
print("%s: Fold widget, %d failed" % ("FAIL" if fails else "OK", fails))
sys.exit(1 if fails else 0)
