#!/usr/bin/python3
# Runs the Eka widget widget logic without Zynthian and without Tk.
import importlib.util
import os
import sys
import time
import types

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins/tape")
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
    def create_arc(self, *c, **k): return self._new("arc", c, k)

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
        self.size = abs(font[1] if font else size)
    def measure(self, text): return len(text) * self.size * 0.6
    def metrics(self, key): return int(self.size * 1.3)
tk.font.Font = Font
tk.font.families = lambda *a: ("DejaVu Sans",)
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

class Ctrl:
    def __init__(self,value=0): self.value=value; self.writes=[]
    def set_value(self,v,*args): self.value=v; self.writes.append(v)
    def send_value(self,*args): self.writes.append(self.value)
class Controls(dict):
    def __missing__(self,k):
        self[k]=Ctrl(W.SETTING_DEFAULTS.get(k,0)); return self[k]
class Processor:
    def __init__(self): self.controllers_dict=Controls(); self.engine=types.SimpleNamespace(get_monitors_dict=lambda: monitor[0])

spec=importlib.util.spec_from_file_location('widget',os.path.join(ROOT,'widget/zynthian_widget_eka_tape.py'))
W=importlib.util.module_from_spec(spec);spec.loader.exec_module(W)
clock=[1000.0];W.time=types.SimpleNamespace(monotonic=lambda:clock[0])
control=types.SimpleNamespace(shown=True)
w=W.zynthian_widget_eka_tape(control);proc=Processor();w.set_processor(proc)
monitor=[{}]
# Host-only update; six retained views, multiple grids/sizes and changed layout.
for width,height in ((800,300),(480,240),(320,180),(1024,500)):
    w.width,w.height=width,height
    for n in (2,4,6):
        for view in ('loop','mixer','settings','speed','filter','trim'):
            w.settings_open=view=='settings';w.speed_slot=0 if view=='speed' else None
            w.filter_slot=0 if view=='filter' else None;w.trim_slot=0 if view=='trim' else None
            m={'o_grid':n,'o_widget':int(view=='mixer'),'o_st1':3,'o_len1':8,'o_bpm':120,'o_bpb':4,'o_part':0}
            w.last_widget=m['o_widget'];monitor[0]=m;clock[0]+=0.15;w.update()
            ids=tuple(w.widget_canvas.items)
            w.widget_canvas.calls.clear();clock[0]+=0.15;w.update()
            check(not w.widget_canvas.calls,'Tape idle %s/%s/%s makes no Tk calls'%(width,n,view))
            check(tuple(w.widget_canvas.items)==ids,'Tape retains item IDs')
w.settings_open=False;w.speed_slot=w.filter_slot=w.trim_slot=None
w.last_widget=0;monitor[0]={'o_grid':4,'o_widget':0};clock[0]+=0.15;w.update()
check(not w.jobs,'Tape has no polling jobs')
# Jalv monitor IPC backoff: ~10 Hz idle, ~4 Hz during knob turns with immediate redraw, fast during rec/peak-paging.
clock[0]+=0.5;w.update()
polls0=w.ipc_polls
for _ in range(30):
    clock[0]+=0.033;w.update()
idle_polls=w.ipc_polls-polls0
check(7<=idle_polls<=11,'idle 30 Hz host ticks poll monitors at ~10 Hz (got %d)'%idle_polls)
polls0=w.ipc_polls
proc.controllers_dict['mst_db'].value=-3.0
w.update()
check(w.ipc_polls==polls0,'knob turn redraws immediately without blocking monitor IPC')
for _ in range(10):
    clock[0]+=0.033;proc.controllers_dict['mst_db'].value-=0.5;w.update()
knob_polls=w.ipc_polls-polls0
check(1<=knob_polls<=2,'active knob turns back off monitor IPC to ~4 Hz (got %d)'%knob_polls)
clock[0]+=0.4;monitor[0]={'o_grid':4,'o_widget':0,'o_st1':2,'o_len1':1.0};w.update()
polls0=w.ipc_polls
for _ in range(10):
    clock[0]+=0.033;w.update()
check(w.ipc_polls-polls0==10,'recording keeps fast monitor polling on every host tick')
monitor[0]={'o_grid':4,'o_widget':0};clock[0]+=0.15;w.update()
polls0=w.ipc_polls;control.shown=False;clock[0]+=0.5;w.update()
check(w.ipc_polls==polls0,'hidden zyngui_control skips monitor IPC')
control.shown=True
# Pulse ownership: finish ours, preserve later external values and cancel pre-rise on hide.
w._zpulse('rec');check(proc.controllers_dict['rec'].value==1,'record pulse starts')
w.hide();check(proc.controllers_dict['rec'].value==0,'hide ends owned pulse')
w.show();proc.controllers_dict['rec'].value=1;w._zpulse('rec');w.hide();clock[0]+=.2
w.show();w.update();check(proc.controllers_dict['rec'].value==0,'hidden pre-rise cannot start recording later')
w._zpulse('rec');proc.controllers_dict['rec'].value=2;w.hide()
check(proc.controllers_dict['rec'].value==2,'cleanup preserves external edit')
w.show();proc.controllers_dict['rec'].value=0
w._zpulse('rec');clock[0]+=.1;w.update();check(proc.controllers_dict['rec'].value==0,'host tick finishes pulse')
# Cancel a delayed long press before it can open Trim on another processor.
w.track_hold={'slot':0,'fired':False,'after_id':w.after(500,w._on_track_hold)}
w.hide();check(not w.jobs and w.track_hold is None,'hide cancels touch timeout')
w.show()
# True native publisher -> Python decoder; all extrema/layer colours preserved.
server_path=os.environ.get('EKA_TAPE_NATIVE_SERVER')
if server_path:
    import subprocess
    server=subprocess.Popen([server_path,'--serve'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        def reply(request):
            server.stdin.write(str(request)+'\n');server.stdin.flush()
            values=list(map(float,server.stdout.readline().split()))
            check(len(values)==64,'native packet size')
            return dict(zip(W.PEAK_KEYS,values))
        w._reset_peaks();w.last_widget=0
        m=reply(0);monitor[0]=m
        for i in range(1200):
            request=int(proc.controllers_dict['peak_page'].value)
            monitor[0]=reply(request)
            clock[0]+=0.03
            w.update()
            if w._peak_pending is None and len(w._peak_waves)==44: break
        check(len(w._peak_waves)==44,'all four tracks and all 11 waves acquired')
        for tr in range(4):
            for wave in range(11):
                d=w._peak_waves.get((tr,wave))
                check(d is not None,'wave exists')
                if d:
                    check(d[1]==tuple(-((j+wave+tr)%128) for j in range(512)),'exact native minimum')
                    check(d[2]==tuple((j*3+wave+tr)%128 for j in range(512)),'exact native maximum')
                    if wave>=3:check(d[3]==1024+wave-3,'layer number survives float packing')
        writes=len(proc.controllers_dict['peak_page'].writes)
        for i in range(20): clock[0]+=0.03;w.update()
        check(len(proc.controllers_dict['peak_page'].writes)==writes,'completed unchanged waves stop requesting')
        before=w.peaks[0]
        bad=dict(monitor[0]);bad['peak_a']=-1;bad['peak_b']=-1;w.monitors=bad;w._receive_peaks()
        check(w.peaks[0] is before,'busy guards cannot overwrite cache')
        bad=dict(monitor[0]);bad['peak_b']+=1;w.monitors=bad;check(w._peak_packet() is None,'torn reply rejected')
        bad=dict(monitor[0]);bad['peak_data1']=float('nan');w.monitors=bad;check(w._peak_packet() is None,'NaN rejected')
        w.monitors=reply(-1);w._receive_peaks();check(w._peak_pending is not None,'source revision schedules changed wave')
        old_polls=w.ipc_polls;w.hide();w.update();check(w.ipc_polls==old_polls,'hidden host update does nothing')
        w.set_processor(Processor());check(w.monitors is None and not w._peak_waves and all(x is None for x in w.peaks),'new instance discards old peaks/monitors')
    finally:
        server.stdin.close();server.wait(timeout=10)
# Invalid/missing/fractional packets never start an acquisition from guessed values.
w.show();w.set_processor(proc)
for packet in ({}, {'peak_a':0,'peak_b':0}):
    w.monitors=packet;check(w._peak_packet() is None,'incomplete packet rejected')
w._peak_pending=3;w._peak_wait=0
before=len(proc.controllers_dict['peak_page'].writes)
for _ in range(8): w._receive_peaks()
check(len(proc.controllers_dict['peak_page'].writes)==before+1,'host ticks retry one unanswered request')
old={'slot':0,'fired':False,'after_id':None};new=dict(old)
w.track_hold=new;w._on_track_hold(old)
check(not new['fired'],'late touch timeout cannot fire a different gesture')
w.track_hold=None
import ast
source=open(os.path.join(ROOT,'widget/zynthian_widget_eka_tape.py')).read();tree=ast.parse(source)
imports=[x.names[0].name for x in ast.walk(tree) if isinstance(x,ast.Import)]
check(not set(imports)&{'mmap','glob','threading','os','struct'},'no private transport imports')
check('/dev/shm' not in source and 'def _tick(' not in source,'no private files or polling loop')
check('get_monitors' not in W.zynthian_widget_eka_tape.__dict__,'host owns monitor transport')
w.destroy();check(not w.jobs,'destroy cancels all touch callbacks')
print('OK: Tape widget, %d failed'%fails)
sys.exit(bool(fails))
