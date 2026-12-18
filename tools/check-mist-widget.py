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
    def send_value(self, send=True):
        if send: self.writes += 1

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
    control.screen_info=None;w.last_group=None;w.tab=tab;w._clear();clock[0]+=.3;tick()

check("update" in W.zynthian_widget_eka_mist.__dict__,"Mist owns update() for Jalv monitor IPC backoff")
for width,height in ((800,480),(560,380),(480,240),(800,300)):
 w.width,w.height=width,height
 w.wave_size=None
 for tab in range(6):
    open_tab(tab)
    clock[0]+=.1
    tick()
    canvas.calls.clear()
    polls=w.ipc_polls
    for _ in range(10):tick()
    check(not canvas.calls,"Mist static tab %d at %dx%d sends no Tk calls: %s" %(tab,width,height,canvas.calls[:5]))
    check(2<=w.ipc_polls-polls<=4,"Mist throttles idle monitor IPC to ~10 Hz (got %d)" %(w.ipc_polls-polls))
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
polls=w.ipc_polls
ctl["gain"].value=120
tick()
check(w.ipc_polls==polls,"Mist knob change redraws immediately without blocking on monitor IPC")
check(canvas.find_withtag("wave")==wave_ids,
      "Mist gain replaces the image on its retained canvas item")
# While a knob was recently turned, monitor IPC backs off to ~4 Hz (250 ms)
clock[0]+=.12
tick()
check(w.ipc_polls==polls,"Mist backs off monitor IPC during active knob turn")
clock[0]+=.15
tick()
check(w.ipc_polls==polls+1,"Mist resumes monitor IPC after KNOB_MONITOR_SEC")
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
clock[0]+=.1
tick()
ctl["ftype"].value=5
clock[0]+=.26
tick()
proc.engine.filter_fc=-1
clock[0]+=.26
tick()
check(all(canvas.itemcget(i,"state")=="hidden" for i in canvas.find_withtag("flive")),"Mist hides stale live cutoff after Filter rebuild")
w.drag=("gain",0,100,-600,600,1)
w.hide()
canvas.calls.clear();polls=w.ipc_polls
ev=types.SimpleNamespace(x=100,y=100)
w._on_press(ev);w._on_motion(ev);w._on_release(ev)
clock[0]+=.3
tick()
check(w.drag is None and not canvas.calls and w.ipc_polls==polls,"Mist hidden touches and monitor updates do nothing")
w.show()
control.shown=False
polls=w.ipc_polls
clock[0]+=.3
tick()
check(w.ipc_polls==polls,"Mist skips monitor IPC when control screen is hidden")
control.shown=True
w.drag=("gain",0,100,-600,600,1)
w.set_processor(None)
check(w.drag is None,"Mist processor switch cancels drag")
w.set_processor(proc)
w.destroy()
check(not w.shown,"Mist destroy hides widget")

# Real host-driven paged waveform reception. No Tk thread or sample file is used.
import ast
source_path=os.path.join(ROOT,"ui/zynthian_widget_eka_mist.py")
tree=ast.parse(open(source_path).read())
check(not any(isinstance(n,ast.Import) and any(x.name in ("threading","soundfile","wave") for x in n.names)
              for n in ast.walk(tree)),"Mist widget has no waveform reader/thread imports")
allowed_open_fns={"_freesound_load_key","_freesound_save_key","_freesound_load_recent","_freesound_save_recent","_fs_poll_jobs"}
bad_opens=[]
for node in ast.walk(tree):
    if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name not in allowed_open_fns:
        for child in ast.walk(node):
            if isinstance(child,ast.Call) and isinstance(child.func,ast.Name) and child.func.id=="open":
                bad_opens.append(node.name)
check(not bad_opens,"Mist widget only opens files in Freesound helpers: %s" % bad_opens)
ctl["wave_page"]=NumCtrl("wave_page",34)
ctl["sample"].value="monitor-only.wav"
control.shown=True
w=W.zynthian_widget_eka_mist(control)
w.set_processor(proc)
w._clear()
w.tab=0
proc.engine.status=W.ST_LOADED
base_monitors=proc.engine.get_monitors_dict
state={"generation":1,"page":None,"scale":2.0,"bad":False,"status":W.ST_LOADED,"offset":0.0}
def waveform_reply():
    m=base_monitors()
    page=state["page"] if state["page"] is not None else int(ctl["wave_page"].value)
    token=(state["generation"]<<6)|page
    m.update(status=state["status"],wave_a=float(token),wave_b=float(token+(1 if state["bad"] else 0)),wave_scale=state["scale"])
    for i in range(30):
        bin=min(page*30+i,1023)
        low=-bin/1023+state["offset"]
        high=1-bin/1023+state["offset"]
        lo=round(low*2047)+2047;hi=round(high*2047)+2047
        m["wave%d" %(i+1)]=float(lo|(hi<<12))
    return m
proc.engine.get_monitors_dict=waveform_reply
state["page"]=34
tick()
check(ctl["wave_page"].value==0 and not w._wave_parts,"Mist requests page zero before accepting stale last-page data")
state["page"]=None
state["bad"]=True
tick()
check(not w._wave_parts,"Mist rejects an incomplete asynchronous monitor reply")
w.monitors=waveform_reply();w.monitors.update(wave_a=-1.0,wave_b=-1.0)
w._sync_waveform(ctl["sample"].value)
check(not w._wave_parts,"Mist rejects busy publication guards")
state["bad"]=False
for _ in range(35):tick()
check(w._wave_ready and len(w.peaks)==1024,"Mist assembles all 1024 columns on host ticks")
check(abs(w.peaks[0][0])<.001 and abs(w.peaks[0][1]-2)<.001 and abs(w.peaks[-1][0]+2)<.001,
      "Mist decodes signed extrema and float-file scale")
writes=ctl["wave_page"].writes
image=w.wave_img
for _ in range(10):tick()
check(ctl["wave_page"].writes==writes and w.wave_img is image,"Mist complete waveform stops requesting/rebuilding")
w.hide();polls=w.ipc_polls
tick()
check(w.ipc_polls==polls,"Mist hidden waveform transfer does not poll")
w.show()
state["generation"]=2
state["page"]=1
tick()
check(not w._wave_ready and not w.peaks and ctl["wave_page"].value==0,"Mist same-path reload starts a fresh generation")
state["page"]=None
tick()
check(0 in w._wave_parts and ctl["wave_page"].value==1,"Mist new generation accepts page zero")
state["generation"]=3
state["scale"]=1.0
tick()
check(not w._wave_parts and ctl["wave_page"].value==0,"Mist mid-transfer reload discards prior chunks")
state["page"]=0
tick()
request=ctl["wave_page"].value
tick()
check(ctl["wave_page"].value==request and len(w._wave_parts)==1,"Mist duplicate old pages do not advance transfer")
writes=ctl["wave_page"].writes
for _ in range(8):tick()
check(ctl["wave_page"].writes>writes and ctl["wave_page"].value==request,"Mist retries an unacknowledged request through host ticks")
state["page"]=None
for _ in range(34):tick()
check(w._wave_ready and abs(w.peaks[0][1]-1)<.001,"Mist new sample never mixes old scaled chunks")
state["status"]=W.ST_ERROR
clock[0]+=.1
tick()
check(not w.peaks and not w._wave_ready,"Mist failed load clears old waveform")
state["status"]=W.ST_LOADED
state["generation"]=262143
clock[0]+=.1
for _ in range(36):tick()
check(w._wave_ready,"Mist accepts the largest exact-float generation")
state["generation"]=1
clock[0]+=.1
tick()
check(not w._wave_ready and ctl["wave_page"].value==0,"Mist generation wrap starts a new transfer")
# A missing field or invalid float cannot publish a partially decoded page.
state["page"]=0
w.monitors=waveform_reply();w.monitors["wave1"]=float("nan")
w._sync_waveform(ctl["sample"].value)
check(not w._wave_parts,"Mist rejects invalid column values")
w.monitors=waveform_reply();del w.monitors["wave2"]
w._sync_waveform(ctl["sample"].value)
check(not w._wave_parts,"Mist rejects a missing column")
old_frame=waveform_reply()
w.monitors=old_frame
other_proc=Processor()
w.set_processor(other_proc)
check(w.monitors is None and not w.peaks and not w._wave_parts,"Mist processor changes cannot reuse another instance's waveform reply")

# Freesound browser tests (isolated temp dir)
import tempfile, shutil
fs_tmp=tempfile.mkdtemp(prefix="eka_mist_fs_test_")
old_my_data=os.environ.get("ZYNTHIAN_MY_DATA_DIR")
old_fs_key=os.environ.get("FREESOUND_API_KEY")
try:
    os.environ["ZYNTHIAN_MY_DATA_DIR"]=fs_tmp
    os.environ.pop("FREESOUND_API_KEY",None)
    w.set_processor(proc)
    w.width,w.height=800,480
    w.shown=True;control.shown=True
    open_tab(0)
    check("fs" in w.wave_boxes,"Wave tab has FS button")
    orig_sample="/tmp/orig_mist.wav"
    ctl["sample"].value=orig_sample
    tap(w.wave_boxes["fs"])
    check(w.fs_popup,"Tapping FS opens Freesound popup")
    check(w.fs_orig_sample==orig_sample,"Freesound stores original sample for Revert")
    # Zero idle Tk calls while Freesound popup is static
    canvas.calls.clear()
    for _ in range(5): tick()
    check(not canvas.calls,"Freesound popup sends no idle Tk calls: %s" % canvas.calls[:5])
    # Key save/load
    W._freesound_save_key("test_token_123")
    check(W._freesound_load_key()=="test_token_123","Freesound API key persists in shared folder")
    # Typo fix and URL builder
    fixed_q,changed=W._freesound_fix_typos("ambinet pianoo")
    check(changed and fixed_q=="ambient piano","Freesound typo fixer corrects audio terms")
    url=W._freesound_build_url("warm pad",["ambient"],15.0,1,"tok",sort_key="rating_desc")
    check("duration%3A%5B0+TO+15%5D" in url and "rating_desc" in url,"Freesound URL encodes filter and sort")
    # Offline Saved mode & selection & Revert
    fdir=W._freesound_dir()
    os.makedirs(fdir,exist_ok=True)
    saved1=os.path.join(fdir,"101_ethereal_pad.ogg")
    saved2=os.path.join(fdir,"202_glass_drone.ogg")
    with open(saved1,"wb") as f: f.write(b"OggS1234")
    with open(saved2,"wb") as f: f.write(b"OggS5678")
    w._fs_load_saved(1)
    check(w.fs_mode=="saved" and len(w.fs_results)==2,"Saved mode lists offline Freesound files")
    w._fs_download_and_load(w.fs_results[0])
    check(ctl["sample"].value in (saved1,saved2),"Picking a saved Freesound item loads sample controller")
    # Hardware arrow_down and back_action hooks
    check(control.arrow_down(),"Hooked arrow_down returns True while Freesound popup is open")
    tick()
    check(w.fs_sel==1,"arrow_down advances Freesound selection")
    w._fs_revert()
    check(ctl["sample"].value==orig_sample,"Revert restores original sample")
    # Session file auto-cleanup
    temp_aud=os.path.join(fdir,"303_unused.ogg")
    with open(temp_aud,"wb") as f: f.write(b"OggS9999")
    w.fs_session_files.add(temp_aud)
    check(control.back_action(),"Hooked back_action closes Freesound popup")
    tick()
    check(not w.fs_popup,"Freesound popup closed via back_action")
    check(not os.path.exists(temp_aud),"Closing Freesound popup cleans up unused session audition files")
    check(os.path.exists(saved1),"Saved files not downloaded in session are preserved")
finally:
    if old_my_data is None: os.environ.pop("ZYNTHIAN_MY_DATA_DIR",None)
    else: os.environ["ZYNTHIAN_MY_DATA_DIR"]=old_my_data
    if old_fs_key is not None: os.environ["FREESOUND_API_KEY"]=old_fs_key
    shutil.rmtree(fs_tmp,ignore_errors=True)

w.destroy()

print("%s: mist widget, %d failed" % ("FAIL" if fails else "OK",fails))
sys.exit(1 if fails else 0)
