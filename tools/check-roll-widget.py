#!/usr/bin/python3
# Runs the Eka widget widget logic without Zynthian and without Tk.
import importlib.util
import os
import sys
import time
import types

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins/roll")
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
    def __init__(self,symbol,value=0): self.symbol=symbol;self.value=value;self.writes=[]
    def set_value(self,v,*args):
        if self.value!=v:self.value=v;self.writes.append(v)
    def send_value(self,*args): self.writes.append(self.value)
class Controls(dict):
    def __missing__(self,k):
        defaults={'qmask':255,'layer':1,'elayer':1,'qstr':100,'qtarget':2,'launch':2,'lvel':100,'ui_qswing':50,'ui_shift_step':240}
        self[k]=Ctrl(k,defaults.get(k,0));return self[k]
class Processor:
    def __init__(self):
        self.id=42;self.chain_id=7;self.midi_chan=2
        self.controllers_dict=Controls();self.engine=types.SimpleNamespace(get_monitors_dict=lambda:monitor[0])
forbid_jobs=[]
spec=importlib.util.spec_from_file_location('widget',os.path.join(ROOT,'ui/zynthian_widget_eka_roll.py'))
W=importlib.util.module_from_spec(spec);spec.loader.exec_module(W)
clock=[1000.0];W.time=types.SimpleNamespace(monotonic=lambda:clock[0])
proc=Processor();control=types.SimpleNamespace(shown=True,zcontrollers=[],zgui_controllers=[],midi_learning=False,mode='control')
w=W.zynthian_widget_eka_roll(control);w.set_processor(proc)
cm=types.SimpleNamespace(chain_midi_cc_binding={},absolute_midi_cc_binding={})
w.zyngui=types.SimpleNamespace(state_manager=types.SimpleNamespace(chain_manager=cm))
monitor=[{}]
# Every view, changed/moving frames, four sizes; retained Tk IDs and zero idle calls.
for width,height in ((800,300),(480,240),(320,180),(1024,500)):
    w.width,w.height=width,height
    for view,syms in (('main',[]),('layers',['lmute']),('quant',['qapply']),('roll',['eapply']),('slots',['sdel'])):
        control.zcontrollers=[Ctrl(sym) for sym in syms]
        for state in (0,4,5):
            monitor[0]={'state':state,'run':1,'layers':2,'pos':.25,'bars':1,'bpm':120,'beat':1,'mute':0,'confirm':0,'slots':5,'msg':0}
            clock[0]+=.12;w.update();canvas=w.widget_canvas.canvas;ids=tuple(canvas.items)
            canvas.calls.clear();clock[0]+=.12;w.update()
            check(not canvas.calls,'Roll idle %s/%s/%s makes no Tk calls'%(width,view,state))
            check(tuple(canvas.items)==ids,'Roll retains Canvas item IDs')
            monitor[0]['pos']=.5;clock[0]+=.12;w.update();check('create' not in canvas.calls and 'delete' not in canvas.calls,'moving playhead reuses topology')
check(not w.jobs,'Roll creates no polling jobs')
check(w.rows==4,'Roll uses full widget height')
# Gear icon opens/closes Settings overlay and segmented toggles update sync/grid/rec_trig/launch.
w.width,w.height=800,400
control.zcontrollers=[]
monitor[0]={'state':0,'run':0,'layers':0,'pos':0.0,'bars':0,'bpm':120,'beat':0,'mute':0,'confirm':0,'slots':0,'msg':0}
clock[0]+=.3;w.update()
gear_hit=[h for h in w.hits if h[4]=='gear']
check(bool(gear_hit),'top-right gear icon hit zone exists')
if gear_hit:
    gx=(gear_hit[0][0]+gear_hit[0][2])/2; gy=(gear_hit[0][1]+gear_hit[0][3])/2
    clock[0]+=1.0; w._on_click(types.SimpleNamespace(x=gx,y=gy))
    check(w.settings_open,'tapping gear opens Settings overlay')
    sync_free=[h for h in w.hits if h[4]=='sseg' and h[5]==('sync',1)]
    grid_free=[h for h in w.hits if h[4]=='sseg' and h[5]==('grid',1)]
    rec_note=[h for h in w.hits if h[4]=='sseg' and h[5]==('rec_trig',1)]
    check(bool(sync_free) and bool(grid_free) and bool(rec_note),'Settings exposes SYNC, GRID, REC START toggles')
    if sync_free:
        clock[0]+=1.0; w._on_click(types.SimpleNamespace(x=(sync_free[0][0]+sync_free[0][2])/2,y=(sync_free[0][1]+sync_free[0][3])/2))
        check(proc.controllers_dict['sync'].value==1,'tapping SYNC FREE sets sync=1')
    if grid_free:
        clock[0]+=1.0; w._on_click(types.SimpleNamespace(x=(grid_free[0][0]+grid_free[0][2])/2,y=(grid_free[0][1]+grid_free[0][3])/2))
        check(proc.controllers_dict['grid'].value==1,'tapping GRID FREE sets grid=1')
        launch_hits=[h for h in w.hits if h[4]=='sseg' and h[5][0]=='launch']
        check(not launch_hits,'LAUNCH is disabled/greyed out when GRID=FREE')
    if rec_note:
        clock[0]+=1.0; w._on_click(types.SimpleNamespace(x=(rec_note[0][0]+rec_note[0][2])/2,y=(rec_note[0][1]+rec_note[0][3])/2))
        check(proc.controllers_dict['rec_trig'].value==1,'tapping REC START 1ST NOTE sets rec_trig=1')
    clock[0]+=1.0; w._on_click(types.SimpleNamespace(x=gx,y=gy))
    check(not w.settings_open,'tapping gear again closes Settings overlay')
# Top Eka tabs exist and tapping a tab selects Zynthian's controller page.
selected_pages=[]
control.list_data=[(g,0,'',proc,None) for g in W.TAB_GROUPS]
control.select=lambda idx:selected_pages.append(idx)
tab_hits=[h for h in w.hits if h[4]=='tab']
check(len(tab_hits)==6,'all 6 Eka tabs are drawn in the top bar')
if len(tab_hits)==6:
    clock[0]+=1.0; w._on_click(types.SimpleNamespace(x=(tab_hits[4][0]+tab_hits[4][2])/2,y=(tab_hits[4][1]+tab_hits[4][3])/2))
    check(selected_pages==[4],'tapping Edit tab selects Edit controller page')
# No "Loading loop" text while recording (state=2).
w._snapshot_next=0; w._snapshot_identity=(1, 2000); w._snapshot_buffer=bytearray(100)
monitor[0]={'state':2,'run':1,'layers':1,'pos':0.2,'bars':0.5,'bpm':120,'beat':1,'mute':0,'confirm':0,'slots':0,'msg':0}
clock[0]+=.12;w.update()
rec_texts=[it.get('text','') for it in w.widget_canvas.canvas.items.values() if it['kind']=='text']
check(not any('Loading loop' in t for t in rec_texts),'no Loading loop flicker while recording')
w._snapshot_next=None; w._snapshot_identity=None
# Edit page Trim mode: toggle Trim, move handles, tap Crop -> sends ui_trim.
control.zcontrollers=[Ctrl('eapply')]
w.data={'loop_len':3840,'bpb':4,'mute':0,'transp':[0]*8,'vel':[100]*8,'layers':[[(0,480,60)]],'ccs':[],'fnotes':[[(0,480,0x90,60,100)]],'opens':[]}
w._snapshot_source=w._source_version=9
monitor[0]={'state':4,'run':1,'layers':1,'pos':0.0,'bars':1.0,'bpm':120,'beat':0,'mute':0,'confirm':0,'slots':0,'msg':0}
clock[0]+=.3;w.update()
trim_btn=[h for h in w.hits if h[4]=='trim_toggle']
check(bool(trim_btn),'Edit page shows Trim button')
if trim_btn:
    clock[0]+=1.0; w._on_click(types.SimpleNamespace(x=(trim_btn[0][0]+trim_btn[0][2])/2,y=(trim_btn[0][1]+trim_btn[0][3])/2))
    check(w.trim_mode and w.trim_geo is not None,'tapping Trim enables Trim overlay')
    w.trim_a,w.trim_b=0.25,0.75; w._frame_key=None; w._render()
    crop_btn=[h for h in w.hits if h[4]=='trim_crop']
    check(bool(crop_btn),'Crop button appears when Trim handles moved')
    if crop_btn:
        clock[0]+=1.0; w._on_click(types.SimpleNamespace(x=(crop_btn[0][0]+crop_btn[0][2])/2,y=(crop_btn[0][1]+crop_btn[0][3])/2))
        check(proc.controllers_dict['ui_trim_a'].value==960 and proc.controllers_dict['ui_trim_b'].value==2880 and not w.trim_mode,'Crop sends trim_a/trim_b and exits Trim mode')
# WAIT NOTE text & seconds display in Grid=Free, plus slot note thumbnails.
monitor[0]={'state':1,'run':1,'layers':1,'pos':0.0,'bars':1.5,'bpm':120,'beat':0,'mute':0,'confirm':0,'slots':1,'msg':0}
clock[0]+=.3;w.update()
texts=[it.get('text','') for it in w.widget_canvas.canvas.items.values() if it['kind']=='text']
check(any('WAIT NOTE' in t and 'FREE' in t for t in texts),'WAIT NOTE and FREE shown when armed with 1st Note + Sync Free')
check(any('3.0 s' in t for t in texts),'Grid=Free displays duration in seconds')
control.zcontrollers=[Ctrl('sdel')]
w.slot_thumbs=[None]*16
w.slot_thumbs[0]=(4,bytes([0x18 if c%4==0 else 0 for c in range(24)]))
w._thumb_ver=1
clock[0]+=.3;w.update()
slot_rects=[it for it in w.widget_canvas.canvas.items.values() if it['kind']=='rect' and it.get('fill')=='#141414']
check(len(slot_rects)>=6,'recorded slot renders mini piano-roll note thumbnails')
proc.controllers_dict['sync'].set_value(0); proc.controllers_dict['grid'].set_value(0); proc.controllers_dict['rec_trig'].set_value(0)
control.zcontrollers=[]
w.undo();check(proc.controllers_dict['undo'].value==1,'Undo pulse starts')
w.hide();check(proc.controllers_dict['undo'].value==0,'hide ends owned Undo pulse')
w.show();w.undo();proc.controllers_dict['undo'].value=2;w.hide();check(proc.controllers_dict['undo'].value==2,'hide preserves later external controller value')
w.show();proc.controllers_dict['undo'].value=0;w.undo();clock[0]+=.1;w.update();check(proc.controllers_dict['undo'].value==0,'host refresh finishes Undo')
# A transient trigger ends at zero before any snapshot can run on the UI thread.
w._snapshot_source=w._source_version=7
check(w._ui_put(ndel=(0,240,64)),'fresh note delete sent through patch controllers')
check(proc.controllers_dict['ui_ndel'].writes[-2:]==[1,0] and proc.controllers_dict['ui_ndel'].value==0,'touch command returns synchronously to zero')
w._snapshot_source=6;w._source_version=7;before=list(proc.controllers_dict['ui_ndel'].writes)
check(not w._ui_put(ndel=(0,240,64)) and proc.controllers_dict['ui_ndel'].writes==before,'stale coordinates cannot edit changed loop')
# CC revisions: deduplicate bindings, never drive own controls, and replay same values on later loops.
received=[]
target=types.SimpleNamespace(processor=types.SimpleNamespace(id=99,chain_id=7),midi_control_change=lambda v:received.append(v))
own=types.SimpleNamespace(processor=proc,midi_control_change=lambda v:received.append('OWN'))
key=(7<<16)|(2<<8)|74
cm.chain_midi_cc_binding[key]=[target,own];cm.absolute_midi_cc_binding[(2<<8)|74]=[target]
p=[0]*53;p[5]=1;p[7]=2|(74<<4)|(99<<11)
w._cc_sequence=10;p[2]=11;w._follow_cc(p)
check(received==[99],'CC reaches a learned controller once, never own binding')
w._follow_cc(p);check(received==[99],'unchanged CC packet does not replay')
p[2]=12;w._follow_cc(p);check(received==[99,99],'later loop repeats the same CC value')
w.hide();old_polls=w.ipc_polls;clock[0]+=.5;w.update();check(w.ipc_polls==old_polls,'hidden widget does not poll/follow CC')
w.show();w._follow_cc(p);check(received==[99,99],'show establishes CC baseline without replaying old values')
# Jalv monitor IPC backoff: 10 Hz idle, 4 Hz while turning knobs (immediate redraw without IPC), visibility guard, fast 40 Hz during paged transfers.
control.zcontrollers=[Ctrl('eapply')]
w.data={'loop_len':3840,'bpb':4,'mute':0,'transp':[0]*8,'vel':[100]*8,'layers':[[(0,480,60)]],'ccs':[],'fnotes':[[(0,480,0x90,60,100)]],'opens':[]}
w._snapshot_source=w._source_version=9
w._clear_transfer();w._view_pending=-2
clock[0]+=.5;w.update()
polls0=w.ipc_polls
for _ in range(300):
    clock[0]+=1.0/30.0;w.update()
idle_polls=w.ipc_polls-polls0
check(70<=idle_polls<=110,'idle monitor IPC throttled to ~10 Hz (got %d)'%idle_polls)
# Knob move redraws immediately without blocking on monitor IPC and backs off to 4 Hz.
polls1=w.ipc_polls
canvas=w.widget_canvas.canvas;canvas.calls.clear()
proc.controllers_dict['transp'].set_value(3)
clock[0]+=.033;w.update()
check(w.ipc_polls==polls1,'knob turn does not trigger immediate monitor IPC')
check(bool(canvas.calls),'knob turn redraws immediately during IPC backoff')
clock[0]+=.12;w.update()
check(w.ipc_polls==polls1,'monitor IPC stays backed off to 250 ms while knob is active')
clock[0]+=.15;w.update()
check(w.ipc_polls==polls1+1,'monitor IPC resumes after 250 ms knob backoff interval')
# Screen hidden (zyngui_control.shown=False) stops monitor IPC.
polls2=w.ipc_polls
control.shown=False;clock[0]+=.5;w.update()
check(w.ipc_polls==polls2,'zyngui_control.shown=False blocks monitor IPC')
control.shown=True;clock[0]+=.3;w.update()
check(w.ipc_polls==polls2+1,'zyngui_control.shown=True resumes monitor IPC')
# Paged transfer keeps fast 40 Hz (0.025 s) monitor polling even after a knob change.
w._snapshot_next=0
polls3=w.ipc_polls
for _ in range(10):
    clock[0]+=.03;w.update()
check(w.ipc_polls==polls3+10,'in-flight snapshot transfer polls at fast 0.025 s cadence')
w._snapshot_next=None;w._view_pending=-2
control.zcontrollers=[]
# Real C snapshot publisher -> Python decoder, with asynchronous CC/history mode multiplexing.
server_path=os.environ.get('EKA_ROLL_NATIVE_SERVER')
if server_path:
    import subprocess
    server=subprocess.Popen([server_path,'--serve'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        def reply(request):
            server.stdin.write(str(request)+'\n');server.stdin.flush()
            values=list(map(float,server.stdout.readline().split()));check(len(values)==53,'native Roll packet size')
            m=dict(zip(W.VIEW_KEYS,values));m.update(state=4,run=1,layers=2,pos=.25,bars=1,bpm=120,beat=1,mute=0,confirm=0,slots=0,msg=0)
            return m
        w.set_processor(Processor());proc=w.processor;w.show()
        check(w._last_monitor_ts==0.0 and w._last_param_ts==0.0 and w._last_update_params is None,'set_processor resets IPC backoff state')
        for i in range(150):
            request=int(proc.controllers_dict['view_page'].value)
            monitor[0]=reply(request)
            clock[0]+=.033 if w._transfer_in_flight() else .11
            w.update()
            if w.data is not None and w._snapshot_source==w._source_version and w._snapshot_next is None:break
        check(w.data is not None and [len(x) for x in w.data['layers']]==[97,97],'complete exact native note snapshot assembled')
        if w.data:
            for layer in w.data['fnotes']:
                check(layer==[(i*37,60+i,0x92,48+i%24,80+i%30) for i in range(97)],'native events preserve ticks/duration/channel/pitch/velocity')
            check(w.data['ccs']==[(i*240,0xB2,74,20+i*20) for i in range(3)],'all recorded CC events survive')
        # Completed unchanged data keeps CC mode and does not request another history capture.
        for i in range(5):
            monitor[0]=reply(int(proc.controllers_dict['view_page'].value));clock[0]+=.11;w.update()
        check(w._view_pending==-2,'settled widget stays in live CC mode')
        writes=len(proc.controllers_dict['view_page'].writes)
        for i in range(10):monitor[0]=reply(-2);clock[0]+=.11;w.update()
        check(len(proc.controllers_dict['view_page'].writes)==writes,'no repeated controller commands for idle CC mode')
        last=w.data;bad=dict(monitor[0]);bad['view_a']=bad['view_b']=-1;w.monitors=bad;w._receive_view()
        check(w.data is last,'busy publication cannot corrupt snapshot')
        bad=dict(monitor[0]);bad['view_b']+=1;w.monitors=bad;check(w._view_packet() is None,'torn reply rejected')
        bad=dict(monitor[0]);bad['view_data1']=float('nan');w.monitors=bad;check(w._view_packet() is None,'NaN packet rejected')
        monitor[0]=reply(-1000002);clock[0]+=.11;w.update()
        for i in range(150):
            monitor[0]=reply(int(proc.controllers_dict['view_page'].value))
            clock[0]+=.033 if w._transfer_in_flight() else .11
            w.update()
            if w.data['fnotes'][0][0][3]==72:break
        check(w.data['fnotes'][0][0][3]==72,'changed source requests fresh snapshot')
        # Actual Export command -> worker SMF plus exact snapshot -> explicit host sequencer action.
        patterns=[]
        def write_pattern(notes,ccs,length,bpb,chan):
            patterns.append((notes,ccs,length,bpb,chan));return 17
        w._write_pattern=write_pattern
        monitor[0]=reply(-1000003);clock[0]+=.11;w.update()
        for i in range(150):
            monitor[0]=reply(int(proc.controllers_dict['view_page'].value))
            clock[0]+=.033 if w._transfer_in_flight() else .11
            w.update()
            if patterns:break
        check(len(patterns)==1 and len(patterns[0][0])==194 and len(patterns[0][1])==3,'native Export reaches sequencer once with complete notes/CC')
        check(patterns and patterns[0][0][0][3]==72,'sequencer export uses frozen exact current pitch')
        for i in range(10):monitor[0]=reply(int(proc.controllers_dict['view_page'].value));clock[0]+=.11;w.update()
        check(len(patterns)==1,'unchanged export sequence cannot export twice')
        w.set_processor(Processor());check(w.data is None and w.monitors is None and not w._snapshot_buffer,'new processor discards prior instance data')
    finally:
        server.stdin.close();server.wait(timeout=10)
# Deferred row layout belongs to this visible processor and is canceled on hide/change.
class GUI(Frame):
    def __init__(self): super().__init__();self.state_manager=types.SimpleNamespace(chain_manager=cm)
gui=GUI();w.zyngui=gui;w.show();layouts=[]
control.display_widget=lambda name:layouts.append(name)
w._set_rows(w.rows+1);late=next(iter(gui.jobs.values()))
w.hide();late();check(not gui.jobs and not layouts,'hide cancels/rejects delayed row layout')
w.show();w._set_rows(w.rows+1);late=next(iter(gui.jobs.values()))
w.set_processor(Processor());late();check(not layouts,'processor change rejects old row layout')
w._set_rows(w.rows+1);gui.drain_jobs();check(len(layouts)==1,'visible row layout runs once')
# Hot reload replaces a registry hook while preserving host fallback behaviour.
fallback=[]
def old_hook(params): fallback.append(params);return 'host'
old_hook._eka_roll=True
hook_control=types.SimpleNamespace(cuia_v5_zynpot_switch=old_hook,zgui_controllers=[])
W._hook_control_cuia(hook_control)
check(hook_control.cuia_v5_zynpot_switch._eka_roll_registry is W.ROLL_WIDGETS,'hot reload replaces old registry hook')
check(hook_control.cuia_v5_zynpot_switch((0,'S'))=='host' and len(fallback)==1,'hook preserves normal host handling')
import ast
source=open(os.path.join(ROOT,'ui/zynthian_widget_eka_roll.py')).read();tree=ast.parse(source)
imports=[x.names[0].name for x in ast.walk(tree) if isinstance(x,ast.Import)]
check(not set(imports)&{'mmap','glob','threading','ctypes','os'},'no private transport imports')
check('/dev/shm' not in source and '.after(' not in source and 'open(' not in source,'no polling, private files or widget I/O')
check('get_monitors' not in W.zynthian_widget_eka_roll.__dict__,'host owns monitor retrieval')
w.destroy();check(not w.jobs and W.ROLL_WIDGETS.get(42) is not w,'destroy drops gestures and registry ownership')
print('OK: Roll widget, %d failed'%fails)
sys.exit(bool(fails))
