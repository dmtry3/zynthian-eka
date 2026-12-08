#!/usr/bin/python3
# Runs the Eka Pulse widget logic without Zynthian and without Tk.
import importlib.util
import os
import sys
import time
import types

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins/pulse")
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
    def create_polygon(self, *c, **k): return self._new("poly", c, k)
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
        self.calls.append("coords")
        for i in self._ids(tag):
            self.items[i]["coords"] = c

    def itemconfig(self, tag, **k):
        self.calls.append("configure")
        for i in self._ids(tag):
            self.items[i].update(k)

    def grid(self, *a, **k): pass
    def bind(self, *a, **k): pass


class Frame:
    def __init__(self, *a, **k): pass


tk = types.ModuleType("tkinter")
tk.Canvas, tk.Frame = Canvas, Frame
tk.font = types.ModuleType("tkinter.font")
sys.modules["tkinter"], sys.modules["tkinter.font"] = tk, tk.font

cfg = types.ModuleType("zyngui.zynthian_gui_config")
cfg.font_family, cfg.color_bg, cfg.color_tx, cfg.color_tx_off = "DejaVu Sans", "#000000", "#ffffff", "#707070"


class WidgetBase(Frame):
    def __init__(self, parent):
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
        self.monitors = self.processor.plugin.monitors()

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

spec = importlib.util.spec_from_file_location("w", os.path.join(ROOT, "ui", "zynthian_widget_eka_pulse.py"))
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)


DEFAULTS = [
    [0, 50, 50, 100, 20, 2, 16, 0, 0, -24, 0, 10],
    [0, 50, 50, 100, 21, 2, 5, 0, 0, -24, 0, 10],
    [0, 50, 30, 100, 22, 2, 7, 0, 0, -24, 0, 10],
    [0, 0, 50, 100, 2, 2, 8, 0, 0, -24, 0, 10],
]


class Plugin:
    def __init__(self, ctl):
        self.ctl = ctl
        self.q = [list(d) for d in DEFAULTS]
        self.on = [0, 0, 0, 1]
        self.sel = None
        self.face = None
        self.loads = 0
        self.cur_scene = 0
        self.scene_mask = 1
        self.last_scene_port = 0

    def run(self):
        sel = int(self.ctl["slot"].value) - 1
        face = [self.ctl[s].value for s in W.FACES]
        if self.sel != sel or self.face is None:
            self.sel, self.face = sel, face
        else:
            for v in range(len(W.FACES)):
                if face[v] != self.face[v]:
                    self.q[sel][v] = face[v]
                    self.ctl["s%d_%s" % (sel + 1, W.FACES[v])].value = face[v]
            self.face = face
        for s in range(4):
            self.on[s] = int(self.ctl["s%d_on" % (s + 1)].value)
        st_req = int(self.ctl["store_scene"].value)
        if 1 <= st_req <= 4:
            self.scene_mask |= (1 << (st_req - 1))
            self.cur_scene = st_req - 1
            self.ctl["store_scene"].value = 0
            self.last_scene_port = int(self.ctl["scene"].value)
            return
        if 6 <= st_req <= 8:
            clr = st_req - 5
            self.scene_mask = (self.scene_mask & ~(1 << clr)) | 1
            if self.cur_scene == clr:
                self.cur_scene = 0
            self.ctl["store_scene"].value = 0
            self.last_scene_port = int(self.ctl["scene"].value)
            return
        req_sc = int(self.ctl["scene"].value)
        if req_sc != self.last_scene_port:
            self.last_scene_port = req_sc
            if self.scene_mask & (1 << req_sc):
                self.cur_scene = req_sc

    def monitors(self):
        self.run()
        m = {
            "peak": 0.6, "out_peak": 0.5, "lim_gr": 0.0, "loads": self.loads,
            "bpm": 120, "sel": self.sel + 1, "cur_scene": self.cur_scene,
            "scene_mask": self.scene_mask,
            "on_mask": sum(1 << i for i in range(4) if self.on[i]),
        }
        for s in range(4):
            m["phase%d" % (s + 1)] = 0.25 * (s + 1) % 1.0
            m["val%d" % (s + 1)] = 0.5
            m["steps%d" % (s + 1)] = self.q[s][6]
            m["mode%d" % (s + 1)] = self.q[s][0]
        for v, sym in enumerate(W.FACES):
            m["cur_" + sym] = self.q[self.sel][v]
        return m


class Zctrl:
    def __init__(self, v):
        self.value = v
        self.options = {}

    def set_value(self, v):
        self.value = v

    def set_options(self, opts):
        self.options.update(opts)


class Processor:
    pass


class Control:
    def __init__(self):
        self.selected = None
        self.list_data = []
        self.screen_info = None

    def select(self, i):
        self.selected = i


ctl = {
    "slot": Zctrl(4), "mix": Zctrl(100), "low_split": Zctrl(0), "scene": Zctrl(0),
    "low_duck": Zctrl(0), "live_pad": Zctrl(0),
    "xy_x": Zctrl(50.0), "xy_y": Zctrl(50.0), "xy_on": Zctrl(0), "store_scene": Zctrl(0),
}
for v, sym in enumerate(W.FACES):
    ctl[sym] = Zctrl(DEFAULTS[3][v])
for s in range(4):
    ctl["s%d_on" % (s + 1)] = Zctrl(1 if s == 3 else 0)
    for v, sym in enumerate(W.FACES):
        ctl["s%d_%s" % (s + 1, sym)] = Zctrl(DEFAULTS[s][v])
    for k in range(16):
        ctl["s%d_lvl%d" % (s + 1, k + 1)] = Zctrl(100.0 if k % 2 == 0 else 0.0)
        ctl["s%d_shp%d" % (s + 1, k + 1)] = Zctrl(1)

proc = Processor()
proc.controllers_dict = ctl
proc.plugin = Plugin(ctl)
control = Control()
control.shown = True
control.list_data = [
    ("g_main", 0, 0, proc, 0),
    ("g_fx", 0, 0, proc, 0),
    ("g_curve", 0, 0, proc, 0),
    ("g_trigger", 0, 0, proc, 0),
    ("g_perform", 0, 0, proc, 0),
]
control.screen_info = control.list_data[0]

w = W.zynthian_widget_eka_pulse(control)
w.processor = proc


class Ev:
    def __init__(self, x, y):
        self.x, self.y = x, y


def tick(n=1):
    for _ in range(n):
        w.update()


def tap(x, y, hold=0.0):
    e = Ev(x, y)
    w._on_press(e)
    if hold and w.press:
        w.press = (w.press[0], w.press[1], w.press[2] - hold, w.press[3], w.press[4])
    w._on_release(e)


tick(2)
check(len(w.slot_boxes) == 4, "4 slot cards drawn")
check(len(w.step_boxes) == 8, "slot 4 shows 8 steps: got %d" % len(w.step_boxes))
check(len(w.tab_boxes) == 4, "4 top tabs drawn (Steps, Perform, Flow, ?)")
check(ctl["mode"].options.get("name") == "Mode" and ctl["param1"].options.get("name") == "Floor",
      "slot 4 sets dynamic encoder names: %s / %s" % (ctl["mode"].options.get("name"), ctl["param1"].options.get("name")))

# Tap on slot 3 selects slot 3 and switches page to FX, syncing steps to 7
x0, y0, x1, y1 = w.slot_boxes[2]
tap((x0 + x1) / 2, (y0 + y1) / 2)
check(ctl["slot"].value == 3, "tap on card 3 selects slot 3")
check(control.selected == 1, "switches to FX page")
tick(2)
check(ctl["steps"].value == 7, "steps knob synced to slot 3 (7)")
check(len(w.step_boxes) == 7, "7 step bars drawn for slot 3")
check(ctl["mode"].options.get("name") == "Mode" and ctl["param1"].options.get("name") == "Cutoff",
      "slot 3 sets Filter encoder names: %s / %s" % (ctl["mode"].options.get("name"), ctl["param1"].options.get("name")))

# Long press on slot 3 toggles s3_on
tap((x0 + x1) / 2, (y0 + y1) / 2, hold=0.8)
check(ctl["s3_on"].value == 1, "long press enables slot 3")
tick()
check(proc.plugin.on[2] == 1, "plugin sees slot 3 enabled")

# Swipe on step bars changes step level
sb = w.step_boxes[1]
sx, sy = (sb[0] + sb[2]) / 2, (sb[1] + sb[3]) / 2
w._on_press(Ev(sx, sy))
w._on_release(Ev(sx, sy))
check(40.0 <= ctl["s3_lvl2"].value <= 60.0, "touch on middle of step 2 sets ~50%%: %s" % ctl["s3_lvl2"].value)

# Tap on shape cell cycles shape 1 -> 2
shb = w.shape_boxes[1]
tap((shb[0] + shb[2]) / 2, (shb[1] + shb[3]) / 2)
check(ctl["s3_shp2"].value == 2, "shape tap cycled 1 -> 2")

# Inv button inverts levels
before = ctl["s3_lvl1"].value
ib = w.action_boxes["inv"]
tap((ib[0] + ib[2]) / 2, (ib[1] + ib[3]) / 2)
check(ctl["s3_lvl1"].value == 100.0 - before, "Inv button inverted step 1")

# Switch tabs Perform / Flow / Steps and test Perform + Flow controls
tb = w.tab_boxes[1]
tap((tb[0] + tb[2]) / 2, (tb[1] + tb[3]) / 2)
check(w.view == 1 and len(w.pad_boxes) == 9 and w.xy_box is not None, "Perform tab has 9 pads + XY pad")

# Hold TapeStop pad -> live_pad = 1, release -> live_pad = 0
pb0 = w.pad_boxes[0]
w._on_press(Ev((pb0[0] + pb0[2]) / 2, (pb0[1] + pb0[3]) / 2))
check(ctl["live_pad"].value == 1, "holding TapeStop sets live_pad=1")
w._on_release(Ev((pb0[0] + pb0[2]) / 2, (pb0[1] + pb0[3]) / 2))
check(ctl["live_pad"].value == 0, "releasing TapeStop resets live_pad=0")

# Hold Bypass pad -> mix = 0, release -> restores mix = 100
pb8 = w.pad_boxes[8]
w._on_press(Ev((pb8[0] + pb8[2]) / 2, (pb8[1] + pb8[3]) / 2))
check(ctl["mix"].value == 0.0, "holding Bypass sets mix=0")
w._on_release(Ev((pb8[0] + pb8[2]) / 2, (pb8[1] + pb8[3]) / 2))
check(ctl["mix"].value == 100.0, "releasing Bypass restores mix=100")

# Drag XY pad -> xy_on=1, release -> xy_on=0
xb = w.xy_box
w._on_press(Ev((xb[0] + xb[2]) / 2, (xb[1] + xb[3]) / 2))
check(ctl["xy_on"].value == 1, "XY press sets xy_on=1")
w._on_release(Ev((xb[0] + xb[2]) / 2, (xb[1] + xb[3]) / 2))
check(ctl["xy_on"].value == 0, "XY release sets xy_on=0")

# Tap on empty scene B does nothing
scb = w.scene_boxes[1]
tap((scb[0] + scb[2]) / 2, (scb[1] + scb[3]) / 2)
check(ctl["scene"].value == 0, "tap on empty scene B does not switch")

# Store + Scene B arms and stores scene B (2), then finger tap switches A <-> B
stb = w.store_box
tap((stb[0] + stb[2]) / 2, (stb[1] + stb[3]) / 2)
check(w.store_armed, "Store arms")
tap((scb[0] + scb[2]) / 2, (scb[1] + scb[3]) / 2)
check(not w.store_armed and ctl["store_scene"].value == 2, "Store + B sends store_scene=2")
tick(2)
check(proc.plugin.cur_scene == 1 and ctl["scene"].value == 1, "cur_scene moved to B after Store")
proc.plugin.run()  # audio thread observes synced scene port before next tap
sca = w.scene_boxes[0]
tap((sca[0] + sca[2]) / 2, (sca[1] + sca[3]) / 2)
check(ctl["scene"].value == 0, "finger tap switches back to saved scene A without clobbering")
tick(2)
check(proc.plugin.cur_scene == 0, "plugin switched to A")

# Long press on saved scene B clears it back to empty
tap((scb[0] + scb[2]) / 2, (scb[1] + scb[3]) / 2, hold=0.8)
check(ctl["store_scene"].value == 6, "long press on saved B sends clear (6)")
tick(2)
check(proc.plugin.scene_mask == 1, "scene B cleared back to empty")

tb = w.tab_boxes[2]
tap((tb[0] + tb[2]) / 2, (tb[1] + tb[3]) / 2)
check(w.view == 2 and w.flow_xover_box is not None, "switched to Flow tab")

# Drag Low Split frequency on crossover box
xb = w.flow_xover_box
w._on_press(Ev(xb[0] + (xb[2] - xb[0]) * 0.5, (xb[1] + xb[3]) / 2))
w._on_release(Ev(xb[0] + (xb[2] - xb[0]) * 0.5, (xb[1] + xb[3]) / 2))
check(60.0 <= ctl["low_split"].value <= 500.0, "Flow drag sets Low Split Hz: %s" % ctl["low_split"].value)

# Toggle Low Duck button
db = w.flow_duck_box
tap((db[0] + db[2]) / 2, (db[1] + db[3]) / 2)
check(ctl["low_duck"].value == 1, "Flow Low Duck toggled ON")

# Drag Threshold on meter box
mb = w.flow_meter_box
w._on_press(Ev((mb[0] + mb[2]) / 2, (mb[1] + mb[3]) / 2))
w._on_release(Ev((mb[0] + mb[2]) / 2, (mb[1] + mb[3]) / 2))
check(-45.0 <= ctl["threshold"].value <= -15.0, "Flow meter drag sets threshold: %s" % ctl["threshold"].value)

tb = w.tab_boxes[3]
tap((tb[0] + tb[2]) / 2, (tb[1] + tb[3]) / 2)
check(w.view == 3 and w.help_slot == 3, "opened ? Help tab for slot 3")
check(any("Cutoff" in str(it.get("text", "")) for it in w.widget_canvas.items.values()), "Help shows Filter Cutoff info")

tb = w.tab_boxes[0]
tap((tb[0] + tb[2]) / 2, (tb[1] + tb[3]) / 2)
check(w.view == 0, "returned to Steps tab")

# TIME: Chop mode displays action labels (THRU/1/8/1/16/1/2x/REV/STOP) and cycles on tap
ctl["slot"].value = 1
ctl["s1_mode"].value = 1
proc.plugin.q[0][0] = 1
ctl["s1_lvl1"].value = 0.0
w._last_monitor_ts = 0.0
tick(2)
check(any(it.get("text") == "THRU" for it in w.widget_canvas.items.values()), "TIME: Chop shows THRU badge")
shb0 = w.shape_boxes[0]
tap((shb0[0] + shb0[2]) / 2, (shb0[1] + shb0[3]) / 2)
check(ctl["s1_lvl1"].value == 15.0, "tap on THRU cycles to 1/8 (level 15): got %s" % ctl["s1_lvl1"].value)
check(any(it.get("text") == "1/8" for it in w.widget_canvas.items.values()), "TIME: Chop shows 1/8 badge after tap")

# Multi-resolution layout check (Zynthian 800x480, embedded 560x380, compact 480x240)
for width, height in ((800, 480), (560, 380), (480, 240), (800, 300)):
    w.width, w.height = width, height
    w.drawn = None
    w.refresh_gui()
    x0, y0, x1, y1, sy0, sy1 = w._steps_rect()
    check(34 <= sy1 - sy0 <= 54, "shape row has comfortable touch height (34..54px) at %dx%d: got %d" % (width, height, sy1 - sy0))
    check(y1 - y0 >= 120, "step bars area keeps enough height at %dx%d: got %d" % (width, height, y1 - y0))
    check(all(b[2] <= width and b[3] <= height for b in w.scene_boxes), "scene buttons fit %dx%d" % (width, height))

# Performance check
t0 = time.monotonic()
tick(50)
check(time.monotonic() - t0 < 2.0, "50 refreshes take %.2f s" % (time.monotonic() - t0))

# Controlled host clock: gestures/layout must not consume input history,
# and update() throttles Jalv monitor IPC (10 Hz idle, 4 Hz while turning knobs).
clock = [1000.0]
W.time = types.SimpleNamespace(monotonic=lambda: clock[0])
check("update" in W.zynthian_widget_eka_pulse.__dict__, "widget implements update() IPC backoff")
w._last_monitor_ts = 0.0
w._last_param_ts = 0.0
w._last_update_params = None
static_monitors = dict(proc.plugin.monitors())
proc.plugin.monitors = lambda: dict(static_monitors)
w.local_steps_until = 0
w.levels_hist = [0.5] * W.NCOLS
w.last_sample = clock[0]
static_monitors["peak"] = 0.5
canvas = w.widget_canvas
shape_calls = [0]
eval_shape = W.eval_shape
def counted_shape(*args):
    shape_calls[0] += 1
    return eval_shape(*args)
W.eval_shape = counted_shape
for view in range(4):
    w.view = view
    w.drawn = None
    clock[0] += 0.3
    tick(2)
    canvas.calls.clear()
    polls = w.ipc_polls
    shape_calls[0] = 0
    for _ in range(30):
        clock[0] += 0.032
        tick()
    check(6 <= w.ipc_polls - polls <= 10, "10 Hz monitor poll in view %d: got %d" % (view, w.ipc_polls - polls))
    check(shape_calls[0] == 0, "static view %d does not recompute the curve" % view)
    check(not canvas.calls, "static view %d sends no Tk writes: %s" % (view, canvas.calls[:8]))

# Knob movement backs off monitor IPC to ~4 Hz (250 ms) while redrawing immediately.
w.view = 0
w.drawn = None
clock[0] += 0.35
tick()
polls = w.ipc_polls
ctl["mix"].value = 50
tick()
check(w.ipc_polls == polls, "knob move redraws without immediate monitor IPC")
for step in range(10):
    clock[0] += 0.05
    ctl["mix"].value = 50 + step + 1
    tick()
check(1 <= w.ipc_polls - polls <= 3, "active knob turning throttles monitor IPC to ~4 Hz: got %d" % (w.ipc_polls - polls))
ctl["mix"].value = 100
clock[0] += 0.35
tick()

# Changing telemetry updates retained geometry/badges instead of rebuilding items.
w.view = 0
w.drawn = None
clock[0] += 0.35
tick(2)
item_ids = set(canvas.items)
canvas.calls.clear()
static_monitors.update(phase1=0.65, val1=0.75, bpm=137, lim_gr=0.3)
clock[0] += 0.11
tick()
check("coords" in canvas.calls and "configure" in canvas.calls, "changed telemetry updates geometry and badges")
check(set(canvas.items) == item_ids and "create" not in canvas.calls and "delete" not in canvas.calls,
      "telemetry retains canvas items")
# Slot selection, mode and scene updates retain the header, cards and buttons.
for key, value in (("on_mask", 15), ("cur_scene", 1), ("scene_mask", 3)):
    canvas.calls.clear()
    static_monitors[key] = value
    clock[0] += 0.11
    tick()
    check("create" not in canvas.calls and "delete" not in canvas.calls, "%s does not rebuild cards/buttons" % key)

canvas.calls.clear()
ctl["slot"].value = 2
static_monitors.update(sel=2, mode2=2, steps2=4)
clock[0] += 0.26
tick(2)
check(set(canvas.items) == item_ids and "create" not in canvas.calls and "delete" not in canvas.calls,
      "slot/mode/step-count changes retain every item")
check(len(w.step_boxes) == 4, "retained editor updates its touch targets")
ctl["slot"].value = 1
static_monitors["sel"] = 1
clock[0] += 0.26
tick(2)

history = list(w.levels_hist)
last_sample = w.last_sample
static_monitors["peak"] = 0.9
w.monitors = dict(static_monitors)
clock[0] += 0.3
for _ in range(10):
    w.refresh_gui(sample_telemetry=False)
check(w.levels_hist == history and w.last_sample == last_sample, "event redraws do not sample peak history")
tick()
check(w.levels_hist[-1] == 0.9 and w.levels_hist[:-1] == history[1:], "next host tick adds one peak sample")
history = list(w.levels_hist)
tick(5)
check(w.levels_hist == history, "intermediate host ticks do not accelerate peak history")
clock[0] += 3600
tick()
check(w.levels_hist[:-1] == history[1:], "long gaps add one current sample without replay")

# Deferred curve updates and the local-edit grace period still resolve on host ticks.
w.monitors = dict(static_monitors)
w.next_curve = clock[0] + 0.1
old_curve = canvas.items[w.curve_item]["coords"]
ctl["warp"].value = 70
w.refresh_gui(sample_telemetry=False)
check(canvas.items[w.curve_item]["coords"] == old_curve, "curve respects redraw throttle")
clock[0] += 0.2
tick()
check(canvas.items[w.curve_item]["coords"] != old_curve, "deferred curve updates without another knob change")
static_monitors["cur_lvl1"] = 15
w.monitors = dict(static_monitors)
ctl["s1_lvl1"].value = 90
w.local_steps_until = clock[0] + 0.25
w.refresh_gui(sample_telemetry=False)
local_coords = canvas.items[w.bar_items[0]]["coords"]
clock[0] += 0.3
tick()
check(canvas.items[w.bar_items[0]]["coords"] != local_coords, "live step monitors resume after local-edit grace")

# Hiding cancels momentary touch ownership, but preserves an external control edit.
w.view = 1
w.drawn = None
tick(2)
def hold_pad(pid):
    box = next(b for b in w.pad_boxes if b[4] == pid)
    ev = Ev((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    w._on_press(ev)
    return ev

for pid in (1, 8, 9):
    ctl["mix"].value = 73
    ev = hold_pad(pid)
    check(w.active_pad == pid, "pad %d starts" % pid)
    w.hide()
    check(w.active_pad == 0 and ctl["live_pad"].value == 0 and ctl["mix"].value == 73,
          "hide releases pad %d" % pid)
    canvas.calls.clear()
    polls = w.ipc_polls
    tick(5)
    w._on_press(ev)
    w._on_motion(ev)
    w._on_release(ev)
    check(not canvas.calls and w.ipc_polls == polls and w.active_pad == 0, "hidden updates/touch callbacks do nothing")
    w.show()

hold_pad(9)
ctl["mix"].value = 42
w.hide()
check(ctl["mix"].value == 42, "hide preserves externally changed mix")
w.show()
hold_pad(1)
ctl["live_pad"].value = 3
w.hide()
check(ctl["live_pad"].value == 3, "hide preserves externally changed live pad")
w.show()
ctl["live_pad"].value = 0
xx0, xy0, xx1, xy1 = w.xy_box
ev = Ev((xx0 + xx1) / 2, (xy0 + xy1) / 2)
w._on_press(ev)
check(ctl["xy_on"].value == 1, "XY starts")
w.hide()
check(ctl["xy_on"].value == 0 and not w.dragging_xy, "hide releases XY")
w.show()
hold_pad(9)
w.set_processor(None)
check(ctl["mix"].value == 42 and w.saved_mix is None, "processor switch releases old processor touch")
check(w._last_monitor_ts == 0.0 and w._last_param_ts == 0.0 and w._last_update_params is None,
      "set_processor resets IPC backoff state")
w.set_processor(proc)
hold_pad(1)
w.destroy()
check(ctl["live_pad"].value == 0, "destroy releases live pad")
w.show()
control.shown = False
polls = w.ipc_polls
canvas.calls.clear()
tick(5)
check(w.ipc_polls == polls and not canvas.calls, "hidden control screen skips monitor requests and drawing")
control.shown = True

print("%s: widget, %d failed" % ("FAIL" if fails else "OK", fails))
sys.exit(1 if fails else 0)
