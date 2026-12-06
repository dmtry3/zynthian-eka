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

class Ctrl:
    def send_value(self, send=True):
        if send: self.writes += 1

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
    def __init__(self):
        self.clk=0.0;self.held=[];self.notes=[];self.epoch=1
    def write(self): pass

ROLL_KEYS=["roll_a","roll_clock","roll_head","roll_meta"]+["roll_held%d" %(i+1) for i in range(10)]
for i in range(16): ROLL_KEYS += ["roll_on%d" %(i+1),"roll_note%d" %(i+1)]
ROLL_KEYS += ["roll_b"]
class Engine:
    def __init__(self):
        self.viz=FakeViz();self.step_count=7;self.dev={}
        self.snapshot=[];self.snapshot_serial=None;self.serial=0
        self.controllers={};self.latch_stopped=False;self.latch_input=0
    def get_monitors_dict(self):
        v=self.viz
        control=self.controllers.get("roll_cursor")
        cursor=int(control.value) if control else -1
        serial=control.writes if control else 0
        latch=int(self.controllers["latch"].value) if self.controllers else 0
        if latch!=self.latch_input:self.latch_stopped=False
        self.latch_input=latch
        if cursor==-2 and serial!=self.snapshot_serial:
            self.snapshot=list(v.notes);self.snapshot_serial=serial
        mode=2 if cursor==-2 else 0 if cursor==-1 else 1
        source=self.snapshot if mode else v.notes
        head=len(source)
        first=max(0,head-16) if mode==0 else max(0,head-512) if mode==2 else min(head,max(head-512,cursor))
        count=min(16,head-first)
        self.serial+=1
        token=((self.serial&255)<<16)|(first&65535)
        held=v.held[:32];nh=len(held)
        meta=3|(nh<<4)|((held[30] if nh>30 else 0)<<10)|((held[31] if nh>31 else 0)<<17)
        word=(head&65535)|(mode<<16)|(v.epoch<<18)|(int(self.latch_stopped)<<22)|(int(latch and not self.latch_stopped)<<23)
        data=[0.0]*47;data[0]=data[46]=float(token)
        data[1]=v.clk%(15360*64);data[2]=float(word);data[3]=float(meta)
        for i in range(10):data[4+i]=float(sum(held[i*3+j]<<(j*7) for j in range(3) if i*3+j<nh))
        for i in range(count):
            index=first+i
            on,off,note,vel=(v.notes[index] if index<len(v.notes) else source[index])
            on=max(v.clk-15360,min(v.clk,on));duration=1023 if off<0 else round(max(0,min(1,(off-on)/15360))*1022)
            data[14+i*2]=(on-v.clk)/15360
            data[15+i*2]=float(note|(vel<<7)|(duration<<14))
        m=dict(zip(ROLL_KEYS,data));m["step_count"]=self.step_count
        for i in range(1,17):
            pr,sh,vel,gate=self.dev.get(i,(0,0,0,0))
            m["dev%d"%i]=float((pr+3)+7*(sh+3)+49*(vel+3)+343*(gate+4))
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

        self.controllers_dict["roll_cursor"]=Ctrl("roll_cursor",-1,-2,65535)
        self.engine.controllers=self.controllers_dict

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

def tick():
    clock[0]+=.032
    w.update()
def poll_tick():
    clock[0]+=.11
    w.update()
def open_view(view):
    control.screen_info=None;w.last_group=None;w.view=view;poll_tick()
for width,height in ((800,480),(560,380),(480,240),(800,300)):
 w.width,w.height=width,height
 for view in ("steps","roll","play","scale"):
    open_view(view)
    for _ in range(70):poll_tick()
    canvas.calls.clear();polls=w.ipc_polls
    for _ in range(10):tick()
    check(not canvas.calls,"Bloom static %s at %dx%d sends no Tk calls: %s" %(view,width,height,canvas.calls[:5]))
    check(2<=w.ipc_polls-polls<=4,"Bloom throttles visible monitor polling to ~10 Hz (got %d)" % (w.ipc_polls-polls))
    for repeat in range(2):
        canvas.calls.clear()
        for i in range(12):
            proc.engine.step_count=i+1
            viz.clk=4000+i*240
            viz.held=[60,64,67]
            viz.notes=[(k*240,k*240+120,60+k%4,100) for k in range(16)]
            viz.write();poll_tick()
        if repeat:check("create" not in canvas.calls and "delete" not in canvas.calls,
            "Bloom moving %s view retains canvas items" % view)
# Monitor IPC backoff during active knob turns and screen visibility guard.
open_view("steps")
for _ in range(5):poll_tick()
polls=w.ipc_polls;canvas.calls.clear()
ctl["prob1"].value=42
tick()
check(w.ipc_polls==polls,"Bloom knob move redraws without immediate monitor IPC")
check(canvas.calls,"Bloom knob move redraws immediately during backoff")
clock[0]+=0.12;w.update()
check(w.ipc_polls==polls,"Bloom holds monitor IPC backoff (<250ms) while knob is active")
clock[0]+=0.15;w.update()
check(w.ipc_polls==polls+1,"Bloom resumes monitor IPC at ~4 Hz (250ms) during active knob turns")
ctl["prob1"].value=100
clock[0]+=0.35;w.update()
polls=w.ipc_polls;canvas.calls.clear()
control.shown=False
clock[0]+=0.2;w.update()
check(w.ipc_polls==polls and not canvas.calls,"Bloom hidden control screen skips monitor IPC and redraws")
control.shown=True
# Clock/history traffic must not rebuild unrelated views.
for view in ("steps","play","scale"):
    open_view(view)
    for _ in range(70):poll_tick()
    renders=[0]
    begin=w._begin_layer
    def counted_begin(tag):
        renders[0]+=1
        begin(tag)
    w._begin_layer=counted_begin
    for _ in range(10):
        viz.clk+=20
        poll_tick()
    w._begin_layer=begin
    check(renders[0]==0,"Bloom ignores unrelated roll-clock updates in %s" % view)
open_view("scale")
ctl["key"].value=12;ctl["scale"].value=1
viz.held=[48,60,67]
viz.notes=[(0,-1,73,100)];viz.clk=1000
for _ in range(3):
    clock[0]+=.3;w.update()
check(w._scale_data==([48,60,67],1),"Bloom Scale follows held keys and live sounding pitch")
check(ctl["roll_cursor"].value==-1,"Bloom Scale uses the live tail without history backfill")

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
# No timer or mapping exists; actual transport/Latch comes from output monitors.
w.show();poll_tick()
ctl["latch"].value=1
clock[0]+=.3;w.update()
proc.engine.latch_stopped=True
viz.epoch=viz.epoch%15+1
clock[0]+=.3;w.update()
check(ctl["latch"].value==0,"Bloom reflects DSP Latch release on a host tick")
ctl["latch"].value=1
# The old stop packet can remain in the asynchronous dictionary for one tick.
w.refresh_gui()
check(ctl["latch"].value==1,"Bloom stale stop packet cannot undo a new Latch gesture")
check(not w.jobs,"Bloom creates no background timer")
w._on_press(center(w._play_geo()[0][0]))
w.set_processor(None)
check(ctl["fx"].value==0,"Bloom processor switch releases pad")
w.set_processor(proc)
w.destroy()
check(not w.jobs and not w.shown,"Bloom destroy leaves no callbacks")

# Complete 512-note backfill, 32 held keys, torn replies and generation changes.
w=W.zynthian_widget_eka_bloom(control)
w.set_processor(proc)
w.view="roll"
viz.clk=7000;viz.held=list(range(32));viz.notes=[(i*10,i*10+5,40+i%32,100) for i in range(600)]
for _ in range(75):poll_tick()
check(w._roll_data is not None and len(w._roll_data[3])==512,"Bloom backfills all 512 history entries")
check(w._roll_data[2]==list(range(32)),"Bloom retains all 32 held notes")
check(not w.jobs,"Bloom backfill runs only on host refreshes")
last=w._roll_data
bad=proc.engine.get_monitors_dict();bad["roll_b"]+=1
w.monitors=bad
check(w._read_viz()==last,"Bloom keeps last complete frame on a torn reply")
w.monitors.update(roll_a=-1.0,roll_b=-1.0)
check(w._read_viz()==last,"Bloom rejects busy publication guards")
viz.epoch=viz.epoch%15+1;viz.notes=[(0,100,72,80)];viz.clk=500
for _ in range(5):poll_tick()
check(len(w._roll_data[3])==1 and w._roll_data[3][0][2]==72,"Bloom timeline reset discards old history")
import ast
tree=ast.parse(open(os.path.join(ROOT,"ui/zynthian_widget_eka_bloom.py")).read())
check(not any(isinstance(n,ast.Import) and any(x.name in ("mmap","ctypes","glob") for x in n.names) for n in ast.walk(tree)),
      "Bloom widget has no private transport imports")
check(not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=="after" for n in ast.walk(tree)),
      "Bloom widget has no own polling loop")

# A cached stop reply received while hidden must not cancel a later MIDI edit.
p2=Processor();c2=Control(None);c2.add_pages(p2)
w2=W.zynthian_widget_eka_bloom(c2);w2.set_processor(p2)
w2.update();w2.update()
p2.controllers_dict["latch"].value=1
p2.engine.get_monitors_dict()
p2.engine.latch_stopped=True;p2.engine.viz.epoch=2
w2.monitors=p2.engine.get_monitors_dict()
w2.hide()
p2.controllers_dict["latch"].value=0;p2.engine.get_monitors_dict()
p2.controllers_dict["latch"].value=1;p2.engine.get_monitors_dict()
w2.show();w2.refresh_gui()
check(p2.controllers_dict["latch"].value==1,"Bloom ignores a cached stop reply on show")
w2.update()
check(p2.controllers_dict["latch"].value==1,"Bloom fresh transport state preserves hidden MIDI Latch edit")
w2.set_processor(proc)
check(w2.monitors is None,"Bloom processor switch discards the previous monitor dictionary")
w2.destroy()

# Optional real C publisher -> real widget decoder integration (the launcher builds it).
if os.environ.get("EKA_BLOOM_NATIVE_SERVER"):
    import subprocess
    server=subprocess.Popen([os.environ["EKA_BLOOM_NATIVE_SERVER"],"--serve"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    def command(text):
        server.stdin.write(text+"\n");server.stdin.flush()
        return server.stdout.readline().strip()
    def native_reply():
        values=list(map(float,command(str(int(ctl["roll_cursor"].value))).split()))
        check(len(values)==47,"native Bloom publishes exactly 47 fields")
        return dict(zip(ROLL_KEYS,values))
    try:
        proc.engine.get_monitors_dict=native_reply
        w=W.zynthian_widget_eka_bloom(control);w.set_processor(proc);w.view="roll"
        for _ in range(75):poll_tick()
        check(w._roll_data[2]==list(range(32)) and len(w._roll_data[3])==512,"native C snapshot decodes all held/history data")
        notes=w._roll_data[3]
        check(all(abs(note[0]-(88+i)*10)<.01 and note[2]==40+(88+i)%32 for i,note in enumerate(notes)),
              "native C timestamps/pitches survive paging exactly")
        command("wrap0");poll_tick();before=w._roll_data[0]
        command("wrap1");poll_tick()
        check(abs(w._roll_data[0]-before-25)<.01,"native clock wrapping stays continuous")
        command("reset")
        for _ in range(5):poll_tick()
        check(len(w._roll_data[3])==8,"native restart clears old history")
        command("meter16")
        for _ in range(5):poll_tick()
        check(w._roll_data[1]==16 and all(abs(n[0]-i*10)<.05 for i,n in enumerate(w._roll_data[3])),
              "native jalv-format floats preserve note starts in 16-beat meter")
        command("empty")
        for _ in range(5):poll_tick()
        check(w._roll_data[2]==[] and w._roll_data[3]==[],"native empty history creates no phantom notes")
    finally:
        server.stdin.close();server.wait(timeout=10);server.stdout.close()
        check(server.returncode==0,"native publisher exits cleanly")

print("%s: bloom widget, %d failed" % ("FAIL" if fails else "OK",fails))
sys.exit(1 if fails else 0)
