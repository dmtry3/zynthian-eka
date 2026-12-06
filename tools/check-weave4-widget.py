#!/usr/bin/python3
# Runs the Eka widget widget logic without Zynthian and without Tk.
import importlib.util
import os
import sys
import time
import types

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins/weave4")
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

    def winfo_rgb(self, color):
        return tuple(int(color[i:i+2],16)*257 for i in (1,3,5))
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


import re
class Controller:
    def __init__(self, engine, symbol, options):
        self.engine, self.symbol = engine, symbol
        self.value = options.get("value", 0)
        self.readonly = False
        self.value_min, self.value_max = 0, 1
        self.set_options(options)
    def set_options(self, options):
        for key, value in options.items(): setattr(self, key, value)
    def set_value(self, value, send=True):
        if self.readonly: return
        self.value = value
        if send: self.engine.send_controller_value(self)

controller_module=types.ModuleType("zyngine.zynthian_controller")
controller_module.zynthian_controller=Controller
sys.modules["zyngine"]=types.ModuleType("zyngine")
sys.modules["zyngine.zynthian_controller"]=controller_module
spec=importlib.util.spec_from_file_location("weave_widget", os.path.join(ROOT,"ui/zynthian_widget_eka_weave4.py"))
W=importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)
class Engine:
    def __init__(self): self.values={}; self.writes=[]
    def send_controller_value(self, controller): self.writes.append((controller.symbol,controller.value))
    def get_monitors_dict(self): return dict(self.values)
class Processor:
    def __init__(self):
        self.engine=Engine()
        self.controllers_dict={}
        self.ctrl_screens_dict={}
        self.current_screen_index=0
        text=open(os.path.join(ROOT,"lv2/eka_weave4.ttl")).read()
        for part in re.split(r"(?=\[ a lv2:(?:Input|Output)Port)",text):
            symbol=re.search(r'lv2:symbol "([^"]+)"',part)
            if not symbol or "lv2:ControlPort" not in part: continue
            symbol=symbol.group(1)
            default=re.search(r"lv2:default (-?[0-9.]+)",part)
            value=float(default.group(1)) if default else 0
            if part.startswith("[ a lv2:InputPort"):
                self.controllers_dict[symbol]=Controller(self.engine,symbol,{"value":value,"group_symbol":"base"})
            else: self.engine.values[symbol]=value
class Control:
    def __init__(self,proc):
        self.processor=proc; self.shown=True; self.list_data=[]
        self.screen_info=None; self.screen_title=""; self.widget=None
        self.selected=[]
    def get_current_processor(self): return self.processor
    def fill_list(self):
        self.list_data=[(controllers[0].group_symbol,index,title,self.processor,index)
            for index,(title,controllers) in enumerate(self.processor.ctrl_screens_dict.items())]
    def select(self,index):
        self.selected.append(index)
        self.screen_info=self.list_data[index]
        self.screen_title=self.screen_info[2]
        if self.widget: self.widget.set_processor(self.processor)

clock = [100.0]
W.time = types.SimpleNamespace(monotonic=lambda: clock[0])
proc=Processor()
control=Control(proc)
w=W.zynthian_widget_eka_weave4(control)
control.widget=w
w.set_processor(proc)
w.drain_jobs()
canvas=w.widget_canvas
ctl=proc.controllers_dict
mon=proc.engine.values
mon.update(bpm=120,sample_rate=48000,available_mask=15,active_mask=15)
def tick(dt=0.033):
    clock[0] += dt
    w.update()
def page(name):
    w._page(name)
    w.drain_jobs()
    tick(0.0)
def tap(key):
    box=w.boxes[key]
    event=types.SimpleNamespace(x=(box[0]+box[2])/2,y=(box[1]+box[3])/2)
    w._on_press(event); w._on_release(event)
    return event

check(getattr(W,"zynthian_widget_eka_weave-4") is W.zynthian_widget_eka_weave4,"Weave-4 name alias preserved")
check(proc.engine.writes==[],"page binding does not write audio controls")
check(list(proc.ctrl_screens_dict)==["Harmony","Voice","Time","Character","Tone","Output","Scenes"],"all controller pages bound")
for width,height in ((800,480),(560,380),(480,240),(800,300)):
    w.width,w.height=width,height
    for view_page in ("Harmony","Voice","Time","Character","Tone","Output","Scenes"):
        page(view_page)
        tick(0.35)
        canvas.calls.clear()
        polls=w.ipc_polls
        for _ in range(10): tick(0.033)
        check(not canvas.calls,"Weave-4 static %s at %dx%d sends no Tk calls: %s" %(view_page,width,height,canvas.calls[:5]))
        check(2 <= w.ipc_polls - polls <= 4,
              "Weave-4 throttles idle monitor IPC to ~10 Hz (%s %dx%d: %d)" % (view_page, width, height, w.ipc_polls - polls))
        # Meter, pan/interval/target and delay-tail updates preserve existing objects.
        canvas.calls.clear()
        ids=set(canvas.items)
        for i in range(10):
            mon.update(peak1=i/12,limiter_gr=i/30,interval1=i,delay_ms1=100+i)
            tick(0.11)
        check(set(canvas.items)==ids and "create" not in canvas.calls and "delete" not in canvas.calls,
              "Weave-4 telemetry retains %s items" % view_page)

# Monitor IPC backs off to ~4 Hz during knob turns while redrawing params immediately.
w.width,w.height=800,300
page("Harmony")
tick(0.35)
polls=w.ipc_polls
canvas.calls.clear()
ctl["wet"].value = -3
tick(0.033)
check(w.ipc_polls == polls, "Knob turn redraws immediately without blocking monitor IPC")
check(bool(canvas.calls) and "create" not in canvas.calls and "delete" not in canvas.calls,
      "Knob turn updates canvas incrementally")
tick(0.12)
check(w.ipc_polls == polls, "Monitor IPC stays backed off (< 250 ms) while knob active")
tick(0.15)
check(w.ipc_polls == polls + 1, "Monitor IPC resumes at ~4 Hz (>= 250 ms) during knob turns")
ctl["wet"].value = -6

w.width,w.height=800,300
ctl["voices"].value=4
page("Voice")
tap("card1")
check(w._selected()==1,"voice card selects voice 2")
check(proc.ctrl_screens_dict["Voice"][1] is ctl["level2"],"selected voice encoder binding")
tap("on")
check(ctl["enable2"].value==0,"On button mutes selected voice")
tap("solo")
check(ctl["solo"].value==2,"Solo button selects voice 2")
page("Tone")
old=ctl["hpf_slope2"].value
tap("hpf_slope")
check(ctl["hpf_slope2"].value!=old,"tone slope toggles selected voice")
# Scene storage uses the source state captured when Store was armed.
page("Scenes")
ctl["pitch"].value=7
ctl["wet"].value=-9
tap("store")
ctl["pitch"].value=3  # Store uses the armed snapshot, not this later edit.
tap("scene1")
check(ctl["scene"].value==1 and ctl["scene_b_ready"].value==1,"Store arms and selects Scene B")
check(ctl["scene_b_pitch"].value==7 and ctl["scene_b_wet"].value==-9,"Store copies the armed source snapshot")
check(ctl["pitch"].value==3,"Store preserves the source bank")
w.select_scene(2)
check(w._scene()==1,"empty Scene C cannot be recalled")
w.prev_scene()
check(w._scene()==0,"previous scene skips empty scenes")
w.next_scene()
check(w._scene()==1,"next scene recalls ready scene")
page("Harmony")
ctl["scene_b_mode"].value=2
tick()
event=tap("input_profile")
check(ctl["tracking_profile"].value==1,"tracking input profile touch")

# Cancel the deferred page callback on hide and retry it once on show.
w._bind_pages("Time")
job=w.page_job
callback=w.jobs[job]
w.hide()
check(not w.jobs and w.page_job is None,"hide cancels deferred page binding")
selected=len(control.selected)
callback()
check(len(control.selected)==selected,"queued hidden page callback cannot select a page")
canvas.calls.clear()
polls=w.ipc_polls
for _ in range(5): tick()
w._on_press(event);w._on_release(event)
check(not canvas.calls and w.ipc_polls==polls and w.press is None,"hidden touch/update does nothing")
w.show()
w.drain_jobs()
check(control.screen_title=="Time","show completes deferred page binding")
# The widget can be shown before its control screen becomes visible.
page("Harmony")
w._bind_pages("Tone")
w.hide()
control.shown=False
w.show()
w.drain_jobs()
check(w.pages_queued and w.page_job is None,"page binding waits for its control screen")
control.shown=True
tick()
w.drain_jobs()
check(control.screen_title=="Tone","first visible tick retries page binding")
control.shown=False
polls=w.ipc_polls
tick(0.35)
check(w.ipc_polls==polls,"hidden control screen skips monitors")
control.shown=True
w._bind_pages("Tone")
w.destroy()
check(not w.jobs and w.press is None and not w.shown,"destroy cancels pending page work")
w._on_press(event);w._on_release(event)
print("%s: Weave-4 widget, %d failed" % ("FAIL" if fails else "OK",fails))
sys.exit(1 if fails else 0)
