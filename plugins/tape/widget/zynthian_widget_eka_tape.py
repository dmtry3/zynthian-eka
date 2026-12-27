#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Eka Tape: виджет в стиле экрана Aeros.
#   Loop:  сверху тонкая полоса темпа и шестерёнка; строки дорожек: точка парта, круг позиции
#          с номером, полоса цикла с линией позиции; справа MASTER; снизу три вкладки.
#   Mixer: на каждую дорожку круг, кнопка M и сдвоенный фейдер; справа MASTER.
#   Настройки (шестерёнка): разделы с сегментами и ползунками, прокрутка пальцем.
# Чёрный фон без плашек, цвет несёт состояние. Виджет читает выходные порты (self.monitors),
# настройки пишет через контроллеры Zynthian (это LV2-параметры плагина), ничего не ждёт.
import logging
import math
from pathlib import Path
import time
import tkinter
import tkinter.font
import weakref

from zyngui import zynthian_gui_config
from zyngui import zynthian_widget_base

MULTI_INSTANCE = True

MONITOR_REFRESH_SEC = 0.10
KNOB_ACTIVE_HOLD_SEC = 0.30
KNOB_MONITOR_SEC = 0.25
PEAK_FAST_MONITOR_SEC = 0.025
DRAG_INTERVAL = 0.033

# ---------- палитра (цвета состояний из ТЗ, оттенки как у Aeros) ----------
BG = "#000000"
TAB = "#262626"
GRID = "#2e2e2e"
DIM = "#5a5a5a"
TEXT = "#ffffff"
GREEN = "#3ddc4a"      # активная дорожка, текущий парт
BLUE = "#4a86e8"       # играет
RED = "#ff3b30"        # запись, конец цикла
ORANGE = "#ffb000"     # овердаб
GRAY = "#8c8c8c"       # mute
PURPLE = "#a66bff"     # reverse
EMPTY = "#3a3a3a"      # пустая дорожка: тёмный контур
METER_OFF = ("#0b1d0d", "#1f1c07", "#220a09")   # погашенные сегменты: зелёный, жёлтый, красный
METER_ON = ("#3ddc4a", "#ffd23a", "#ff3b30")

# Коды порта o_action, как enum Action в lv2/eka_tape.cpp: (подпись, цвет)
ACTIONS = [
    ("READY", DIM),
    ("REC / DUB", RED),
    ("UNDO", ORANGE),
    ("REDO", ORANGE),
    ("RESET TRACK", GRAY),
    ("RESET ALL", GRAY),
    ("MUTE", GRAY),
    ("REVERSE", PURPLE),
    ("LOCK", ORANGE),
    ("NEXT TRACK", GREEN),
    ("PREV TRACK", GREEN),
    ("NEXT PART", GREEN),
    ("PREV PART", GREEN),
    ("PLAY / STOP", BLUE),
    ("LOOP", TEXT),
    ("MIXER", TEXT),
    ("SOLO", "#ffd23a"),
    ("FADE CLEAR", ORANGE),
]
# LV2 waveform pages; 512 original signed 8-bit min/max columns are retained.
PK_TRACKS, PK_COLS, PK_LAYERS = 6, 512, 8
PEAK_KEYS = (["peak_a", "peak_request", "peak_context", "peak_revision", "peak_info", "peak_layer", "peak_seconds"]
             + ["peak_changed%d" % (i + 1) for i in range(6)]
             + ["peak_data%d" % (i + 1) for i in range(50)] + ["peak_b"])
# Цвета слоёв овердабов (полупрозрачно поверх волны), по номеру слоя
LAYER_COLORS = ["#ff6b6b", "#ffd43b", "#69db7c", "#4dabf7", "#da77f2", "#ff922b", "#38d9a9", "#f783ac"]
DOUBLE_TAP_S = 0.35                     # двойной тап по фейдеру или панораме — значение по умолчанию
MIN_DB, MAX_DB = -60.0, 6.0             # −60 = −∞


def db_to_frac(db):
    """Шкала фейдера как у Aeros: 0 дБ на 3/4 высоты, вниз — плавно к −∞."""
    if db <= MIN_DB:
        return 0.0
    if db >= 0:
        return 0.75 + 0.25 * min(db, MAX_DB) / MAX_DB
    return 0.75 * (1.0 - math.sqrt(-db / -MIN_DB))


def frac_to_db(f):
    f = max(0.0, min(1.0, f))
    if f >= 0.75:
        return (f - 0.75) / 0.25 * MAX_DB
    if f <= 0.01:
        return MIN_DB
    return MIN_DB * (1.0 - f / 0.75) ** 2


SPEED_MIN_ST, SPEED_MAX_ST = -24.0, 12.0     # 0,25× .. 2× в полутонах
SNAP_NAMES = ("FREE", "SEMI", "OCT")
PITCH_MAX = 12.0        # сдвиг высоты дорожки (этап 8), ± полутонов
PITCH_MAGNET = 0.15     # у целого полутона ползунок прилипает, между ними — плавно
PSTAT_MSG = {1: ("PITCH OFF: CPU", RED), 2: ("PITCH N/A", RED)}  # порт o_pstat


def pitch_snap(v):
    """Ползунок высоты: в пределах PITCH_MAGNET от целого полутона — целый, иначе как есть (0,01)."""
    v = max(-PITCH_MAX, min(PITCH_MAX, v))
    r = round(v)
    return float(r) if abs(v - r) < PITCH_MAGNET else round(v, 2)


def pitch_label(v):
    return "%+d" % round(v) if abs(v - round(v)) < 0.005 else "%+.2f" % v
GLIDE_STEPS = [0, 50, 100, 150, 250, 400, 600, 1000, 1500, 2000]


def speed_snap(sp, snap):
    """Как snap_speed в ядре: полутоны или октавы."""
    if snap == 0 or sp <= 0:
        return sp
    st = 12.0 * math.log2(sp)
    q = 12.0 if snap == 2 else 1.0
    return 2.0 ** (round(st / q) * q / 12.0)


def lin_to_frac(v):
    """Пик (линейный) в положение на шкале фейдера."""
    return db_to_frac(20.0 * math.log10(v)) if v > 1e-4 else 0.0


FLT_HP_BIT, FLT_LP_BIT, FLT_BP_BIT = 1, 2, 4
FLT_CYAN = "#38a8ff"


def log_to_frac(v, lo, hi):
    v = max(lo, min(hi, float(v)))
    return math.log(v / lo) / math.log(hi / lo)


def frac_to_log(f, lo, hi):
    f = max(0.0, min(1.0, float(f)))
    return lo * ((hi / lo) ** f)


def fmt_hz(hz):
    return "%d Hz" % int(round(hz)) if hz < 1000.0 else ("%.2f kHz" % (hz / 1000.0) if hz < 10000.0 else "%.1f kHz" % (hz / 1000.0))

# Состояния дорожки (порт o_stN, как TrackView::state в core/looper.h)
ST_EMPTY, ST_ARMED, ST_REC, ST_PLAY, ST_DUB = range(5)
ACTION_HOLD_S = 1.5     # сколько подпись последнего действия горит вместо подсказки
FLASH_S = 0.2           # вспышка полосы темпа на сильной доле: ярко и гаснет
FONT_PREFS = ("DejaVu Sans Condensed", "DejaVu Sans", "Liberation Sans Narrow", "Liberation Sans")

# Настройки: (символ LV2-параметра, подпись, список значений, как показать значение)
FADE_STEPS = [10, 20, 50, 100, 150, 200, 300, 500, 750, 1000, 1500, 2000, 3000, 4000, 5000, 6000, 8000, 10000]
REV_STEPS = [5, 10, 20, 30, 50, 75, 100, 150, 200, 300, 500, 750, 1000]


def _ms(v):
    return "%d ms" % v if v < 1000 else "%.1f s" % (v / 1000.0)


def _len(v):
    return "FREE" if v == 0 else ("%d BAR" % v if v == 1 else "%d BARS" % v)


QUANT_NAMES = ("NOW", "BEAT", "BAR", "LOOP END")
LAT_STEPS = [0, 1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 40, 50, 60, 80, 100]
HOLD_STEPS = [200, 300, 400, 500, 600, 750, 1000, 1250, 1500, 2000]
RHOLD_STEPS = [500, 750, 1000, 1250, 1500, 2000, 2500, 3000]
THRESH_STEPS = [0, -60, -54, -48, -42, -36, -30, -24, -18, -12]  # старт по порогу (только Free), 0 выкл
DECAY_STEPS = [50, 60, 70, 75, 80, 85, 90, 95, 100]              # затухание старых слоёв при овердабе (%)
# Экран настроек: разделы, в разделе строки.
#   ("seg", символ, подпись, названия вариантов[, значения]) — сегментный переключатель;
#      значение = номер варианта или значение из списка
#   ("sl", символ, подпись, список значений, как показать) — ползунок по шагам списка
GRID_NAMES = ("2\u00d72", "4\u00d74", "6\u00d76")
GRID_CONFIRM_S = 3.0    # смена сетки или пула при записанных лупах: второе касание в течение 3 с
CONFIRM_SYMS = ("grid", "pool_mb")   # эти настройки стирают лупы
POOL_MB = [256, 512, 1024, 2048, 4096]
EXPORT_ROOT = "/zynthian/zynthian-my-data/capture"
DEFAULT_MIDI_CHAN = 11  # MIDI канал 12 (0-based), футсвитч по умолчанию
DEFAULT_MIDI_MAP = (
    (21, "reverse"),
    (22, "lock"),
    (23, "mute"),
    (24, "rec"),
    (25, "trk_next"),
    (27, "reset"),
    (28, "w_loop"),
    (29, "w_mixer"),
    (30, "undo"),
    (31, "part_next"),
)
SETTINGS = [
    ("EXPORT", [
        ("export", "export_dir", "EXPORT PART"),
    ]),
    ("GRID", [
        ("seg", "grid", "PARTS \u00d7 TRACKS", GRID_NAMES),
    ]),
    ("RECORDING", [
        ("seg", "rec_order", "REC ORDER", ("RPO", "ROP")),
        ("seg", "mode", "MODE", ("FREE", "QUANTIZE")),
        ("sl", "latency", "LATENCY", LAT_STEPS, lambda v: "OFF" if v == 0 else "%d ms" % v),
        ("seg", "count_in", "COUNT IN", ("OFF", "1 BAR", "2 BARS")),
        ("sl", "rec_thresh", "THRESHOLD", THRESH_STEPS, lambda v: "OFF" if v == 0 else "%d dB" % v),
        ("sl", "dub_decay", "DUB DECAY", DECAY_STEPS, lambda v: "100% (OFF)" if v >= 100 else "%d%%" % v),
    ]),
    ("QUANTIZE", [
        ("seg", "mute_q", "MUTE AT", QUANT_NAMES),
        ("seg", "part_q", "PART AT", QUANT_NAMES),
    ]),
    ("FADES", [
        ("sl", "fade_out", "FADE OUT", FADE_STEPS, _ms),
        ("sl", "fade_in", "FADE IN", FADE_STEPS, _ms),
        ("sl", "rev_time", "REVERSE", REV_STEPS, _ms),
    ]),
    ("TEMPO & SPEED", [
        ("sl", "tempo_glide", "TEMPO GLIDE", [100, 200, 300, 500, 750, 1000, 1500, 2000, 3000, 4000], _ms),
        ("seg", "spd_snap", "SPEED SNAP", SNAP_NAMES),
        ("sl", "spd_glide", "SPEED GLIDE", GLIDE_STEPS, lambda v: "OFF" if v == 0 else _ms(v)),
    ]),
    ("TRACK LENGTH", [
        ("sl", "len%d" % k, "TRACK %d" % k, list(range(17)), _len) for k in range(1, 7)
    ]),
    ("FOOTSWITCH", [
        ("sl", "hold_ms", "HOLD", HOLD_STEPS, _ms),
        ("sl", "reset_ms", "RESET HOLD", RHOLD_STEPS, _ms),
    ]),
    ("OUTPUT", [
        ("seg", "limiter", "LIMITER", ("OFF", "ON")),
    ]),
    ("MEMORY", [
        ("seg", "pool_mb", "POOL", ("256M", "512M", "1G", "2G", "4G"), POOL_MB),
    ]),
]
SCROLL_START_PX = 8     # палец ушёл по вертикали дальше — это прокрутка, а не касание
# Сессия (этап 7а): порт o_session — коды SessStatus из core/session.h, o_sess_prog — доля 0..1.
# Пока идёт (ждёт, пишет, читает) — показываем всё время; итог — несколько секунд, ошибку — дольше.
SESS_MSG = {
    1: ("SAVE: CLOSE REC / DUB", ORANGE),
    2: ("SAVING %d%%", ORANGE),
    3: ("SESSION SAVED", GREEN),
    4: ("LOADING %d%%", BLUE),
    5: ("SESSION LOADED", GREEN),
    6: ("PENDING", ORANGE),
    7: ("EXPORTING %d%%", ORANGE),
    8: ("EXPORTED", GREEN),
    10: ("NOT ENOUGH MEMORY", RED),
    11: ("WRONG SAMPLE RATE", RED),
    12: ("SESSION FILES MISSING", RED),
    13: ("SESSION FILE DAMAGED", RED),
    14: ("SAVE FAILED: DISK", RED),
    15: ("SESSION READ ERROR", RED),
    16: ("NOT SAVED: REC STILL ON", RED),
    17: ("EXPORT: NO LOOPS", RED),
}
SESS_BUSY = (1, 2, 4, 6, 7)
SESS_DONE_S = 3.0
SESS_ERR_S = 8.0
SETTING_DEFAULTS = {"rec_order": 0, "mode": 1, "mute_q": 2, "part_q": 3, "tempo_glide": 500, "spd_snap": 0,
                    "spd_glide": 150, "fade_out": 200, "fade_in": 200, "rev_time": 50,
                    "len1": 0, "len2": 0, "len3": 0, "len4": 0, "len5": 0, "len6": 0, "limiter": 1, "grid": 1,
                    "latency": 0, "hold_ms": 500, "reset_ms": 1000,
                    "pool_mb": 512, "count_in": 0, "rec_thresh": 0, "dub_decay": 100}


def mix(c1, c2, f):
    """Смесь цветов: f=0 -> c1, f=1 -> c2."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(x + (y - x) * f) for x, y in zip(a, b))


def track_color(state, muted, reversed_, active):
    """Цвет дорожки по приоритету из ТЗ."""
    if state == ST_REC:
        return RED
    if state == ST_DUB:
        return ORANGE
    if state == ST_EMPTY or state == ST_ARMED:
        return GREEN if active else EMPTY
    if muted:
        return GRAY
    if reversed_:
        return PURPLE
    if active:
        return GREEN
    return BLUE


class _Frame:
    """Кадр как список фигур: код рисования вызывает create_* как у холста, а на холст уходят только
    отличия от прошлого кадра (сдвинуть линию, сменить цвет). Перерисовывать всё 30 раз в секунду
    дорого: Tk-вызовы — почти всё время кадра. Фигуры сгруппированы по разделам (полоса темпа, строка
    дорожки…): если в разделе фигура появилась или пропала, сдвиг номеров не трогает другие разделы."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.prev = {}      # раздел -> [(id, тип, координаты, опции)]
        self.order = []     # разделы прошлого кадра
        self.cur = None
        self.pkeys = {}     # раздел -> ключ данных, из которых он нарисован
        self.phits = {}     # раздел -> зоны касаний, которые он добавил

    def begin(self, hits):
        """hits — список зон касаний кадра: раздел, взятый из прошлого кадра, возвращает в него свои."""
        self.ops = {}
        self.secs = []
        self.keys = {}
        self.reused = set()
        self.hits = hits
        self.hsec = {}      # раздел -> индекс начала его зон касаний
        self.phits_new = {}
        self.open = None
        self.section("base")

    def _close(self):
        if self.open is not None and self.open not in self.reused:
            self.phits_new[self.open] = self.hits[self.hsec[self.open]:]
        self.open = None

    def section(self, name, key=None):
        """Новый раздел. С ключом: если раздел с тем же ключом был в прошлом кадре — он берётся
        целиком оттуда (True), и рисовать его не нужно."""
        self._close()
        assert name not in self.ops, "раздел %s уже был в кадре" % name
        self.secs.append(name)
        self.keys[name] = key
        if key is not None and self.pkeys.get(name) == key and name in self.prev:
            self.ops[name] = None
            self.reused.add(name)
            self.hits.extend(self.phits.get(name, []))
            self.phits_new[name] = self.phits.get(name, [])
            self.cur = None
            self.open = name
            return True
        self.ops[name] = []
        self.cur = self.ops[name]
        self.hsec[name] = len(self.hits)
        self.open = name
        return False

    def _rec(self, typ, args, kw):
        coords = []
        for a in args:
            if isinstance(a, (list, tuple)):
                coords.extend(round(float(v), 1) for v in a)
            else:
                coords.append(round(float(a), 1))
        self.cur.append((typ, tuple(coords), kw))

    def create_rectangle(self, *a, **kw): self._rec("rectangle", a, kw)
    def create_oval(self, *a, **kw): self._rec("oval", a, kw)
    def create_line(self, *a, **kw): self._rec("line", a, kw)
    def create_polygon(self, *a, **kw): self._rec("polygon", a, kw)
    def create_arc(self, *a, **kw): self._rec("arc", a, kw)
    def create_text(self, *a, **kw): self._rec("text", a, kw)
    def create_image(self, *a, **kw): self._rec("image", a, kw)

    def commit(self):
        self._close()
        c = self.canvas
        new = {}
        last = None    # фигура, поверх которой ставить новую (порядок слоёв как в коде рисования)
        for name in self.secs:
            old = self.prev.get(name, [])
            if name in self.reused:  # раздел не менялся: на холсте всё как было
                new[name] = old
                if old:
                    last = old[-1][0]
                continue
            out = []
            for i, (typ, coords, kw) in enumerate(self.ops[name]):
                o = old[i] if i < len(old) else None
                if o is not None and o[1] == typ and not (set(o[3]) - set(kw)):
                    iid = o[0]
                    if o[2] != coords:
                        c.coords(iid, *coords)
                    if o[3] != kw:
                        c.itemconfigure(iid, **{k: v for k, v in kw.items() if o[3].get(k) != v})
                else:
                    if o is not None:
                        c.delete(o[0])
                    iid = getattr(c, "create_" + typ)(*coords, **kw)
                    if last is not None:
                        c.tag_raise(iid, last)
                    else:
                        c.tag_lower(iid)
                out.append((iid, typ, coords, kw))
                last = iid
            for o in old[len(out):]:
                c.delete(o[0])
            new[name] = out
        for name in self.order:
            if name not in new:
                for o in self.prev[name]:
                    c.delete(o[0])
        self.prev, self.order = new, list(self.secs)
        self.pkeys, self.phits = self.keys, self.phits_new


class zynthian_widget_eka_tape(zynthian_widget_base.zynthian_widget_base):

    def __init__(self, parent):
        super().__init__(parent)
        self.widget_canvas = tkinter.Canvas(self, highlightthickness=0, relief='flat', bg=BG)
        self.widget_canvas.grid(sticky='news')
        self.widget_canvas.bind("<ButtonPress-1>", self._on_press)
        self.widget_canvas.bind("<B1-Motion>", self._on_motion)
        self.widget_canvas.bind("<ButtonRelease-1>", self._on_release)
        self.widget_canvas.bind("<Unmap>", self._on_unmap)
        self.cv = _Frame(self.widget_canvas)  # всё рисование — через него
        self.drag = None          # (вид, символ, прямоугольник) пока палец на фейдере или панораме
        self._last_drag_ts = 0.0
        self._pending_drag = None
        self._block_release = False  # гасить всплытие release в Zynthian после drag/sdrag
        self.speed_slot = None    # открыт экран Speed этой дорожки (0..5)
        self.trim_slot = None     # открыт экран Trim (начало/конец лупа) этой дорожки (0..5)
        self.filter_slot = None   # открыт экран Filter (HP/LP/BP) этой дорожки (0..5)
        self.trim_snap = 0        # привязка маркеров Trim: 0 FREE, 1 BEAT, 2 BAR
        self.trim_zoom = False    # увеличение на обрезанный участок в окне Trim
        self.trim_mute_mode = False  # режим мьют-областей (кнопка M в окне Trim)
        self.trim_geo = None      # картинка большой волны в окне Trim
        self.track_hold = None    # долгий тап на дорожке (экран Loop) -> окно Trim
        self.last_tap = (None, 0.0)
        self.family = None
        self.fonts = {}
        self.last_bar = None
        self.flash_until = 0.0
        self.last_cnt = None
        self.action_until = 0.0
        self.last_widget = None
        self.settings_open = False
        self.sdrag = None         # касание на экране настроек: прокрутка, ползунок или выбор
        self.s_scroll = 0.0       # прокрутка настроек, px
        self.s_max = 0.0
        self.hits = []          # (x0, y0, x1, y1, действие, аргумент) для касаний
        self.peaks = [None] * PK_TRACKS  # кэш пиков по дорожкам
        self.grid_confirm = None  # (символ, вариант, до какого времени ждём второго касания)
        self.geo = {}            # картинки волн по строкам
        self.mon_t = 0.0         # когда пришли значения портов (между ними позиция досчитывается)
        self.flash_bar = None
        self.sess_code = None    # последний код сессии из порта и когда он появился
        self.sess_since = 0.0
        self.export_clippy = False
        self.export_pending_dir = None
        self.export_pending_name = ""
        self.export_pending_clippy = False
        self.export_saw_busy = False
        self.export_started_at = 0.0
        self.export_prev_sig = None
        self.export_msg = None   # (text, color, until)
        self.clippy_chain_id = None  # один чейн Clippy для экспортируемых партов (фраза = парт)
        self._midi_mapped_procs = weakref.WeakSet()
        self._peak_context = None
        self._peak_pending = None
        self._peak_parts = []
        self._peak_waves = {}
        self._peak_info = {}
        self._peak_last = {}
        self._peak_turn = 0
        self._peak_wait = 0
        self._peak_revisions = [0] * 6
        self._pulse_jobs = {}
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None

    def on_size(self, event):
        if not super().on_size(event):
            return
        self.widget_canvas.grid(row=0, column=0, sticky='news')
        self.refresh_gui()

    # ---------- контроллеры Zynthian (LV2-параметры настроек) ----------
    def _zval(self, sym):
        try:
            return int(round(float(self.processor.controllers_dict[sym].value)))
        except Exception:
            return SETTING_DEFAULTS.get(sym, 0)

    def _zset(self, sym, value):
        try:
            self.processor.controllers_dict[sym].set_value(value if isinstance(value, float) else int(value))
            return True
        except Exception:
            return False

    def _zcmd(self, sym, value):
        """Команда (tsel, psel, wsel, sreset, pit_reset, tmute): плагин сам возвращает параметр в 0, но
        контроллер Zynthian узнаёт об этом не сразу. Если там ещё старое значение, повторное нажатие
        Zynthian не отправит (значение не изменилось). Поэтому сначала 0, потом команда."""
        self._zset(sym, 0)
        return self._zset(sym, value)

    def _zpulse(self, sym):
        """Owned button pulse, advanced only by visible host refreshes."""
        now = time.monotonic()
        if self._zval(sym):
            self._zset(sym, 0)
            self._pulse_jobs[sym] = (now + .04, 0, 1)
        else:
            self._zset(sym, 1)
            self._pulse_jobs[sym] = (now + .08, 1, 0)

    def _zfloat(self, sym, default=0.0):
        try:
            return float(self.processor.controllers_dict[sym].value)
        except Exception:
            return default

    def _read_mzones(self, slot):
        """Мьют-области слота 0..5 текущего парта: кортеж из 8 элементов (None или (a, b))."""
        out = []
        for z in range(8):
            v = self._zval("mz%d_%d" % (slot + 1, z + 1))
            if v > 0:
                ia = (v >> 12) & 4095
                ib = v & 4095
                if ib > ia:
                    out.append((round(ia / 4095.0, 4), round(ib / 4095.0, 4)))
                    continue
            out.append(None)
        return tuple(out)

    def _write_mzone(self, slot, z_idx, a, b):
        """Записать мьют-область [a, b] (или 0 для удаления) в слот 0..5, индекс 0..7."""
        if b <= a + 1e-4:
            packed = 0
        else:
            ia = max(0, min(4095, int(round(a * 4095.0))))
            ib = max(0, min(4095, int(round(b * 4095.0))))
            packed = ((ia << 12) | ib) if ib > ia else 0
        self._zset("mz%d_%d" % (slot + 1, z_idx + 1), packed)

    def _clear_mzones(self, slot):
        for z in range(8):
            if self._zval("mz%d_%d" % (slot + 1, z + 1)) != 0:
                self._zset("mz%d_%d" % (slot + 1, z + 1), 0)

    def _snap_trim_frac(self, f, beats, bpb, quant):
        f = max(0.0, min(1.0, f))
        if quant and self.trim_snap > 0 and beats > 0.5:
            step_b = float(bpb) if self.trim_snap == 2 else 1.0
            snapped = round(f * beats / step_b) * step_b / beats
            if abs(f - 0.0) < 0.015:
                return 0.0
            if abs(f - 1.0) < 0.015:
                return 1.0
            return max(0.0, min(1.0, snapped))
        return f

    # ---------- касания ----------
    def _cancel_track_hold(self):
        th = self.track_hold
        self.track_hold = None
        if th and th.get("after_id"):
            try:
                self.after_cancel(th["after_id"])
            except Exception:
                pass

    def _on_track_hold(self, expected=None):
        th = self.track_hold
        if not th or not self.shown or (expected is not None and th is not expected):
            return
        th["after_id"] = None
        th["fired"] = True
        slot = th["slot"]
        m = self.monitors or {}
        st = int(m.get("o_st%d" % (slot + 1), 0))
        ln = float(m.get("o_len%d" % (slot + 1), 0.0))
        if st in (ST_PLAY, ST_DUB) and ln > 0.0:
            self.trim_slot = slot
            self.speed_slot = None
            self.filter_slot = None
            self.settings_open = False
        else:
            self._zcmd("tsel", slot + 1)
        self.refresh_gui()

    def _on_press(self, event):
        if not self.shown:
            return
        self._cancel_track_hold()
        self._block_release = False
        for (x0, y0, x1, y1, what, arg) in self.hits:
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                if what in ("sseg", "ssl", "sdef", "sbody", "sexp", "sclippy"):
                    # что это было, станет ясно по движению пальца: прокрутка или ползунок
                    self.sdrag = {"what": what, "arg": arg, "x": event.x, "y": event.y,
                                  "scroll": self.s_scroll, "mode": None}
                    self._block_release = True
                    return "break"
                if what == "speed":  # метка скорости у дорожки: экран Speed
                    self.speed_slot = arg
                    self.trim_slot = None
                    self.filter_slot = None
                    self.settings_open = False
                    self.refresh_gui()
                    return
                if what == "flt_open":  # кнопка FLT в Mixer: экран Filter
                    self.filter_slot = arg
                    self.speed_slot = None
                    self.trim_slot = None
                    self.settings_open = False
                    self.refresh_gui()
                    return
                if what == "screen":  # кнопка Loop <-> Mixer слева от темпа
                    self.settings_open = False
                    self.speed_slot = None
                    self.trim_slot = None
                    self.filter_slot = None
                    self._zcmd("wsel", arg)
                    self.refresh_gui()
                    return
                if what == "trow":  # строка дорожки на Loop: короткий тап — выбор, долгий — окно Trim
                    hold_ms = max(250, min(1500, self._zval("hold_ms")))
                    th = {"slot": arg, "x": event.x, "y": event.y, "fired": False, "after_id": None}
                    th["after_id"] = self.after(hold_ms, lambda th=th: self._on_track_hold(th))
                    self.track_hold = th
                    return
                if what in ("tsel", "psel", "pload"):  # касание строки дорожки / точки парта / подтверждение пресета
                    self._zcmd(what, arg)
                    self.refresh_gui()
                    return
                if what == "tclose":
                    self.trim_slot = None
                    self.trim_zoom = False
                    self.trim_mute_mode = False
                    self.refresh_gui()
                    return
                if what == "tmute_mode":
                    self.trim_mute_mode = not self.trim_mute_mode
                    self.refresh_gui()
                    return
                if what == "mclear":
                    self._clear_mzones(arg)
                    self.refresh_gui()
                    return
                if what == "tnext":  # вкладка TRACK N в окне Trim: следующая записанная дорожка (или по кругу)
                    n = getattr(self, "cur_n", 4)
                    m = self.monitors or {}
                    cur = self.trim_slot
                    for k in range(1, n + 1):
                        cand = (cur + k) % n
                        st = int(m.get("o_st%d" % (cand + 1), 0))
                        ln = float(m.get("o_len%d" % (cand + 1), 0.0))
                        if st in (ST_PLAY, ST_DUB) and ln > 0.0:
                            self.trim_slot = cand
                            self.trim_zoom = False
                            break
                    self.refresh_gui()
                    return
                if what == "treset":
                    trk_num = arg
                    self._zset("trma%d" % trk_num, 0.0)
                    self._zset("trmb%d" % trk_num, 1.0)
                    self._zset("tfi%d" % trk_num, 0.0)
                    self._zset("tfo%d" % trk_num, 0.0)
                    self.trim_zoom = False
                    self.refresh_gui()
                    return
                if what == "tsnap":
                    if self._zval("mode") == 1:
                        self.trim_snap = (self.trim_snap + 1) % 3
                    self.refresh_gui()
                    return
                if what == "tzoom":
                    self.trim_zoom = not self.trim_zoom
                    self.refresh_gui()
                    return
                if what == "tcrop":
                    self._zcmd("tcrop", arg)
                    self.trim_zoom = False
                    self.refresh_gui()
                    return
                if what == "tmul":
                    self._zcmd("tmul", arg)
                    self.trim_zoom = False
                    self.refresh_gui()
                    return
                if what == "tpbake":
                    self._zcmd("tpbake", arg)
                    self.refresh_gui()
                    return
                if what in ("tfi", "tfo"):
                    now = time.monotonic()
                    key = (what, arg)
                    if self.last_tap[0] == key and now - self.last_tap[1] < DOUBLE_TAP_S:
                        self._zset(arg, 0.0)
                        self.last_tap = (None, 0.0)
                        self.drag = None
                    else:
                        self.last_tap = (key, now)
                        self.drag = (what, arg, (x0, y0, x1, y1))
                        self._drag_to(event)
                    self._block_release = True
                    self.refresh_gui()
                    return "break"
                if what == "trimwave":
                    slot, trk_num, wx0, wx1, wy0, wy1, ta, tb, beats, bpb, quant, ln, v0, v1 = arg
                    vspan = max(1e-4, v1 - v0)
                    if self.trim_mute_mode:
                        u = max(0.0, min(1.0, (event.x - wx0) / max(1.0, wx1 - wx0)))
                        f = max(0.0, min(1.0, v0 + u * vspan))
                        mzones = self._read_mzones(slot)
                        # 1) проверяем захват края существующей мьют-области (±14 px)
                        best_edge = None
                        best_dist = 15.0
                        for zi, mz in enumerate(mzones):
                            if not mz:
                                continue
                            za, zb = mz
                            xza = wx0 + (wx1 - wx0) * (za - v0) / vspan
                            xzb = wx0 + (wx1 - wx0) * (zb - v0) / vspan
                            da, db = abs(event.x - xza), abs(event.x - xzb)
                            if da < best_dist:
                                best_dist = da
                                best_edge = (zi, "a")
                            if db < best_dist:
                                best_dist = db
                                best_edge = (zi, "b")
                        if best_edge is not None:
                            zi, edge = best_edge
                            self.drag = ("mz_edge", (slot, zi, edge, beats, bpb, quant, ln, v0, v1),
                                         (wx0, wy0, wx1, wy1))
                            self._drag_to(event)
                            self._block_release = True
                            self.refresh_gui()
                            return "break"
                        # 2) проверяем попадание внутрь существующей зоны -> двойной тап удаляет
                        hit_z = None
                        for zi, mz in enumerate(mzones):
                            if mz and mz[0] <= f <= mz[1]:
                                hit_z = zi
                                break
                        if hit_z is not None:
                            now = time.monotonic()
                            key = ("mz_del", slot, hit_z)
                            if self.last_tap[0] == key and now - self.last_tap[1] < DOUBLE_TAP_S:
                                self._write_mzone(slot, hit_z, 0.0, 0.0)
                                self.last_tap = (None, 0.0)
                            else:
                                self.last_tap = (key, now)
                            self._block_release = True
                            self.refresh_gui()
                            return "break"
                        # 3) пустое место -> создать новую мьют-область проведением пальца
                        free_z = next((zi for zi, mz in enumerate(mzones) if mz is None), None)
                        if free_z is not None:
                            f0 = self._snap_trim_frac(f, beats, bpb, quant)
                            self.drag = ("mz_new", (slot, free_z, f0, beats, bpb, quant, ln, v0, v1),
                                         (wx0, wy0, wx1, wy1))
                            self._block_release = True
                            self.refresh_gui()
                            return "break"
                        return "break"
                    xa = wx0 + (wx1 - wx0) * (ta - v0) / vspan
                    xb = wx0 + (wx1 - wx0) * (tb - v0) / vspan
                    # сверху флажок START (вправо от xa), снизу флажок END (влево от xb)
                    if event.y <= wy0 + 28 and xa - 14 <= event.x <= xa + 34:
                        which = "a"
                    elif event.y >= wy1 - 28 and xb - 34 <= event.x <= xb + 14:
                        which = "b"
                    else:
                        which = "a" if abs(event.x - xa) <= abs(event.x - xb) else "b"
                    self.drag = ("trim", (which, trk_num, beats, bpb, quant, ln, v0, v1), (wx0, wy0, wx1, wy1))
                    self._drag_to(event)
                    self._block_release = True
                    self.refresh_gui()
                    return "break"
                if what == "sclose":
                    self.speed_slot = None
                    self.refresh_gui()
                    return
                if what == "snext":  # вкладка TRACK N на экране Speed: переключить дорожку по кругу
                    self.speed_slot = (self.speed_slot + 1) % getattr(self, "cur_n", 4)
                    self.refresh_gui()
                    return
                if what == "sreset":
                    self._zcmd("sreset", arg)
                    self.refresh_gui()
                    return
                if what == "snap":
                    self._zset("spd_snap", (self._zval("spd_snap") + 1) % 3)
                    self.refresh_gui()
                    return
                if what == "sglide":
                    cur = self._zval("spd_glide")
                    i = min(range(len(GLIDE_STEPS)), key=lambda k: abs(GLIDE_STEPS[k] - cur))
                    self._zset("spd_glide", GLIDE_STEPS[(i + 1) % len(GLIDE_STEPS)])
                    self.refresh_gui()
                    return
                if what == "preset":
                    self._zcmd("pit_reset", arg)
                    self.refresh_gui()
                    return
                if what == "pval":  # двойной тап по значению высоты — 0
                    now = time.monotonic()
                    if self.last_tap[0] == ("pval", arg) and now - self.last_tap[1] < DOUBLE_TAP_S:
                        self._zcmd("pit_reset", arg)
                        self.last_tap = (None, 0.0)
                    else:
                        self.last_tap = (("pval", arg), now)
                    self.refresh_gui()
                    return
                if what == "sval":  # двойной тап по значению скорости — сброс
                    now = time.monotonic()
                    if self.last_tap[0] == ("sval", arg) and now - self.last_tap[1] < DOUBLE_TAP_S:
                        self._zcmd("sreset", arg)
                        self.last_tap = (None, 0.0)
                    else:
                        self.last_tap = (("sval", arg), now)
                    self.refresh_gui()
                    return
                if what == "fclose":
                    self.filter_slot = None
                    self.refresh_gui()
                    return
                if what == "fnext":  # вкладка TRACK N на экране Filter: переключить дорожку по кругу
                    self.filter_slot = (self.filter_slot + 1) % getattr(self, "cur_n", 4)
                    self.refresh_gui()
                    return
                if what == "mode_cycle":  # левая вкладка в подокнах: SPEED -> FILTER -> TRIM -> SPEED
                    m = self.monitors or {}
                    if self.speed_slot is not None:
                        self.filter_slot, self.speed_slot = self.speed_slot, None
                    elif self.filter_slot is not None:
                        slot = self.filter_slot
                        st_v = int(m.get("o_st%d" % (slot + 1), 0))
                        ln_v = float(m.get("o_len%d" % (slot + 1), 0.0))
                        self.filter_slot = None
                        if st_v in (ST_PLAY, ST_DUB) and ln_v > 0.0:
                            self.trim_slot = slot
                        else:
                            self.speed_slot = slot
                    elif self.trim_slot is not None:
                        self.speed_slot, self.trim_slot = self.trim_slot, None
                        self.trim_zoom = False
                    self.refresh_gui()
                    return
                if what == "flt_tog":
                    msym, bit = arg
                    self._zset(msym, self._zval(msym) ^ bit)
                    self.refresh_gui()
                    return
                if what == "flt_bypass":
                    self._zset(arg, 0)
                    self.refresh_gui()
                    return
                if what == "flt_reset":
                    self._zcmd("freset", arg)
                    self.refresh_gui()
                    return
                if what == "flt_sl":
                    # arg = (sym, msym, bit, kind, lo, hi, default)
                    sym, msym, bit, kind, lo, hi, default = arg
                    now = time.monotonic()
                    key = ("flt_sl", sym)
                    if self.last_tap[0] == key and now - self.last_tap[1] < DOUBLE_TAP_S:
                        self._zset(sym, default)
                        self.last_tap = (None, 0.0)
                        self.drag = None
                    else:
                        self.last_tap = (key, now)
                        cur_m = self._zval(msym)
                        if not (cur_m & bit):
                            self._zset(msym, cur_m | bit)  # потянули ползунок — секция включилась
                        self.drag = ("flt_sl", arg, (x0, y0, x1, y1))
                        self._drag_to(event)
                    self._block_release = True
                    self.refresh_gui()
                    return "break"
                if what in ("sslider", "pslider"):
                    self.drag = (what, arg, (x0, y0, x1, y1))
                    self._drag_to(event)
                    self._block_release = True
                    self.refresh_gui()
                    return "break"
                if what in ("fader", "pan"):
                    now = time.monotonic()
                    key = (what, arg)
                    if self.last_tap[0] == key and now - self.last_tap[1] < DOUBLE_TAP_S:
                        self._zset(arg, 0.0 if what == "fader" else 0)  # двойной тап: 0 дБ / центр
                        self.last_tap = (None, 0.0)
                        self.drag = None
                    else:
                        self.last_tap = (key, now)
                        self.drag = (what, arg, (x0, y0, x1, y1))
                        self._drag_to(event)
                    self._block_release = True
                    self.refresh_gui()
                    return "break"
                if what == "chm":
                    self._zset(arg, (self._zval(arg) + 1) % 3)  # ST -> L -> R
                elif what == "mute":
                    self._zcmd("tmute", arg)
                elif what == "rec":
                    self._zpulse("rec")
                elif what == "solo":
                    self._zcmd("tsolo", arg)
                elif what == "lim":
                    self._zset("limiter", 1 - self._zval("limiter"))
                elif what == "gear":
                    self.settings_open = not self.settings_open
                    if self.settings_open:
                        self.speed_slot = None
                        self.trim_slot = None
                        self.filter_slot = None
                    self.s_scroll = 0.0
                self.refresh_gui()
                return

    def _drag_to(self, event):
        if not self.drag:
            return
        what, sym, (x0, y0, x1, y1) = self.drag
        if what == "flt_sl":
            psym, _msym, _bit, kind, lo, hi, _def = sym
            f = max(0.0, min(1.0, (event.x - (x0 + 8)) / max(1.0, x1 - x0 - 16)))
            if kind == "hz":
                val = round(frac_to_log(f, lo, hi), 1)
                self._zset(psym, float(val))
            elif kind == "q":
                val = round(frac_to_log(f, lo, hi), 3)
                self._zset(psym, float(val))
            else:  # mix 0..100
                self._zset(psym, int(round(lo + f * (hi - lo))))
            return
        if what == "sslider":
            f = (event.x - x0) / max(1.0, x1 - x0)
            st = SPEED_MIN_ST + max(0.0, min(1.0, f)) * (SPEED_MAX_ST - SPEED_MIN_ST)
            sp = speed_snap(2.0 ** (st / 12.0), self._zval("spd_snap"))
            if abs(12.0 * math.log2(sp)) < 0.15:
                sp = 1.0  # у 1× прилипает
            self._zset(sym, round(max(0.25, min(2.0, sp)), 4))
            return
        if what == "pslider":  # ползунок встроен с полями по 10 px с каждой стороны
            f = (event.x - (x0 + 10)) / max(1.0, x1 - x0 - 20)
            self._zset(sym, pitch_snap((max(0.0, min(1.0, f)) * 2.0 - 1.0) * PITCH_MAX))
            return
        if what in ("tfi", "tfo"):
            f = max(0.0, min(1.0, (event.x - (x0 + 6)) / max(1.0, x1 - x0 - 12)))
            val = 0.0 if f < 0.02 else round(f * 0.5, 4)
            self._zset(sym, val)
            return
        if what == "mz_edge":
            slot, zi, edge, beats, bpb, quant, ln, v0, v1 = sym
            u = max(0.0, min(1.0, (event.x - x0) / max(1.0, x1 - x0)))
            f = self._snap_trim_frac(v0 + u * (v1 - v0), beats, bpb, quant)
            mz = self._read_mzones(slot)[zi]
            if not mz:
                return
            za, zb = mz
            min_gap = max(0.005, min(0.15, 0.02 / max(0.1, ln)))
            if edge == "a":
                za = min(f, zb - min_gap)
            else:
                zb = max(f, za + min_gap)
            self._write_mzone(slot, zi, max(0.0, za), min(1.0, zb))
            return
        if what == "mz_new":
            slot, zi, f0, beats, bpb, quant, ln, v0, v1 = sym
            u = max(0.0, min(1.0, (event.x - x0) / max(1.0, x1 - x0)))
            f1 = self._snap_trim_frac(v0 + u * (v1 - v0), beats, bpb, quant)
            min_gap = max(0.005, min(0.15, 0.02 / max(0.1, ln)))
            if abs(f1 - f0) >= min_gap:
                self._write_mzone(slot, zi, min(f0, f1), max(f0, f1))
            else:
                self._write_mzone(slot, zi, 0.0, 0.0)
            return
        if what == "trim":
            which, trk_num, beats, bpb, quant, ln, v0, v1 = sym
            u = max(0.0, min(1.0, (event.x - x0) / max(1.0, x1 - x0)))
            f = self._snap_trim_frac(v0 + u * (v1 - v0), beats, bpb, quant)
            min_gap = max(0.01, min(0.2, 0.03 / max(0.1, ln)))
            if which == "a":
                tb = self._zfloat("trmb%d" % trk_num, 1.0)
                f = min(f, tb - min_gap)
                self._zset("trma%d" % trk_num, round(max(0.0, f), 4))
            else:
                ta = self._zfloat("trma%d" % trk_num, 0.0)
                f = max(f, ta + min_gap)
                self._zset("trmb%d" % trk_num, round(min(1.0, f), 4))
            return
        if what == "fader":
            f = (y1 - event.y) / max(1.0, y1 - y0)
            self._zset(sym, round(frac_to_db(f), 1))
        else:
            v = (event.x - (x0 + x1) / 2.0) / max(1.0, (x1 - x0) / 2.0) * 100.0
            v = int(round(max(-100.0, min(100.0, v))))
            self._zset(sym, 0 if abs(v) < 4 else v)  # у центра прилипает к C

    def _slide(self, arg, x):
        """Ползунок настроек: положение пальца -> ближайший шаг списка."""
        sym, values, tx0, tx1 = arg
        f = max(0.0, min(1.0, (x - tx0) / max(1.0, tx1 - tx0)))
        v = values[int(round(f * (len(values) - 1)))]
        if v != self._zval(sym):
            self._zset(sym, v)

    def _tap_confirm(self, sym, k, value):
        """Смена сетки или пула стирает все лупы: если они есть, нужно второе касание в течение 3 с."""
        now = time.monotonic()
        if value == self._zval(sym):
            self.grid_confirm = None
            return
        loops = int((self.monitors or {}).get("o_parts", 0)) != 0
        gc = self.grid_confirm
        if not loops or (gc and gc[0] == sym and gc[1] == k and now < gc[2]):
            self._zset(sym, value)
            self.grid_confirm = None
        else:
            self.grid_confirm = (sym, k, now + GRID_CONFIRM_S)

    def _apply_drag_event(self, event):
        d = self.sdrag
        if d:
            dx, dy = event.x - d["x"], event.y - d["y"]
            if d["mode"] is None:
                if abs(dy) >= SCROLL_START_PX and abs(dy) > abs(dx):
                    d["mode"] = "scroll"
                elif d["what"] == "ssl" and abs(dx) >= 4:
                    d["mode"] = "slide"
            if d["mode"] == "scroll":
                self.s_scroll = max(0.0, min(self.s_max, d["scroll"] - dy))
            elif d["mode"] == "slide":
                self._slide(d["arg"], event.x)
            if d["mode"]:
                self._draw()
            return "break"
        if self.drag:
            self._drag_to(event)
            self._draw()
            return "break"

    def _on_motion(self, event):
        if not self.shown:
            return
        zc = getattr(self, "zyngui_control", None)
        if zc is not None and not getattr(zc, "shown", True):
            return
        if self.track_hold:
            if math.hypot(event.x - self.track_hold["x"], event.y - self.track_hold["y"]) > 20:
                self._cancel_track_hold()
            return
        if not (self.sdrag or self.drag):
            return
        now = time.monotonic()
        if (now - self._last_drag_ts) < DRAG_INTERVAL:
            self._pending_drag = event
            return "break"
        self._last_drag_ts = now
        self._last_param_ts = now
        self._pending_drag = None
        return self._apply_drag_event(event)

    def _on_unmap(self, event=None):
        self._pending_drag = None
        self.drag = None
        self.sdrag = None

    def _on_release(self, event):
        if not self.shown:
            return
        if self._pending_drag is not None:
            pev = self._pending_drag
            self._pending_drag = None
            if self.sdrag or self.drag:
                self._apply_drag_event(pev)
        if self.track_hold:
            th = self.track_hold
            self._cancel_track_hold()
            if not th["fired"]:
                self._zcmd("tsel", th["slot"] + 1)
                self.refresh_gui()
            return
        block = self._block_release or bool(self.drag) or bool(self.sdrag)
        self._block_release = False
        self.drag = None
        d, self.sdrag = self.sdrag, None
        if d and d["mode"] is None and event is not None:  # простое касание
            if d["what"] == "sseg" and d["arg"][0] in CONFIRM_SYMS:
                self._tap_confirm(*d["arg"])
            elif d["what"] == "sseg":
                self._zset(d["arg"][0], d["arg"][2])
            elif d["what"] == "ssl":
                self._slide(d["arg"], event.x)
            elif d["what"] == "sclippy":
                self.export_clippy = not self.export_clippy
            elif d["what"] == "sexp":
                self._start_export()
            elif d["what"] == "sdef":  # двойной тап по подписи настройки: значение по умолчанию
                sym = d["arg"]
                now = time.monotonic()
                if self.last_tap[0] == ("sdef", sym) and now - self.last_tap[1] < DOUBLE_TAP_S:
                    if sym in SETTING_DEFAULTS:
                        self._zset(sym, SETTING_DEFAULTS[sym])
                    self.last_tap = (None, 0.0)
                else:
                    self.last_tap = (("sdef", sym), now)
            self.refresh_gui()
        if block:
            return "break"

    # ---------- текст, который всегда влезает в свою клетку ----------
    def _family(self):
        if self.family is None:
            have = set(tkinter.font.families(self))
            self.family = next((f for f in FONT_PREFS if f in have), zynthian_gui_config.font_family)
        return self.family

    def _font(self, px, bold):
        key = (px, bold)
        f = self.fonts.get(key)
        if f is None:
            f = tkinter.font.Font(family=self._family(), size=-px, weight="bold" if bold else "normal")
            self.fonts[key] = f
        return f

    def _fit(self, text, max_w, max_h, bold):
        """Самый крупный шрифт, в котором text влезает в клетку; None, если не влезает совсем.
        Подбор дорогой (замеры текста), поэтому результат кэшируется."""
        key = (text, int(max_w), int(max_h), bold)
        try:
            return self.fit_cache[key]
        except AttributeError:
            self.fit_cache = {}
        except KeyError:
            pass
        if len(self.fit_cache) > 2000:
            self.fit_cache.clear()
        f = self._fit_measure(text, max_w, max_h, bold)
        self.fit_cache[key] = f
        return f

    def _fit_measure(self, text, max_w, max_h, bold):
        px = max(6, int(max_h))
        while True:
            f = self._font(px, bold)
            if f.measure(text) <= max_w and f.metrics("linespace") <= max_h:
                return f
            if px <= 6:
                return None
            px = max(6, int(px * 0.9))

    def _text(self, x, y, text, max_w, max_h, color, anchor="center", bold=True):
        if not text or max_w < 4 or max_h < 4:
            return
        f = self._fit(text, max_w, max_h, bold)
        if f is not None:
            self.cv.create_text(x, y, text=text, fill=color, anchor=anchor, font=f)

    # ---------- общие элементы ----------
    def _pie(self, cx, cy, r, color, frac, empty):
        """Круг позиции, как у Aeros: заполненный сектор = пройденная часть цикла.
        У пустой дорожки круга нет, остаётся только номер."""
        c = self.cv
        if empty:
            return
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=mix(color, BG, 0.62), width=0)
        if frac > 0.002:
            if frac > 0.998:
                c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=color, width=0)
            else:
                c.create_arc(cx - r, cy - r, cx + r, cy + r, start=90, extent=-360.0 * frac, fill=color, width=0)

    def _meter(self, x0, y0, x1, y1, level=0.0):
        """Сегментный индикатор: зелёный, сверху жёлтый и красный."""
        c = self.cv
        n = max(6, int((y1 - y0) / 10))
        seg = (y1 - y0) / n
        lit = int(round(level * n))
        for i in range(n):
            frac = (i + 1) / n
            k = 2 if frac > 0.9 else (1 if frac > 0.75 else 0)
            col = METER_ON[k] if i < lit else METER_OFF[k]
            sy1 = y1 - i * seg
            c.create_rectangle(x0, sy1 - seg * 0.62, x1, sy1, fill=col, width=0)

    def _master(self, x0, y0, x1, y1):
        m = self.monitors or {}
        levels = tuple(lin_to_frac(float(m.get(sym, 0.0))) for sym in ("o_mpk_l", "o_mpk_r"))
        lab_h = min((y1 - y0) * 0.08, 18)
        n = max(6, int((y1 - y0 - lab_h * 1.4) / 10))
        lits = tuple(int(round(level * n)) for level in levels)
        if self.cv.section("master", (x0, y0, x1, y1, lits)):
            return
        self._text((x0 + x1) / 2, y0 + lab_h / 2, "MASTER", x1 - x0, lab_h, TEXT)
        mw = (x1 - x0) * 0.28
        mid = (x0 + x1) / 2
        self._meter(mid - mw * 1.15, y0 + lab_h * 1.4, mid - mw * 0.15, y1, levels[0])
        self._meter(mid + mw * 0.15, y0 + lab_h * 1.4, mid + mw * 1.15, y1, levels[1])

    def _lock_icon(self, cx, cy, r):
        """Значок замка (Lock): дужка и корпус."""
        c = self.cv
        c.create_arc(cx - r * 0.55, cy - r * 1.0, cx + r * 0.55, cy + r * 0.1, start=0, extent=180,
                     style="arc", outline=ORANGE, width=max(2, int(r * 0.28)))
        c.create_rectangle(cx - r * 0.8, cy - r * 0.35, cx + r * 0.8, cy + r * 0.75, fill=ORANGE, width=0)

    def _gear(self, cx, cy, r, color):
        """Значок шестерёнки: зубцы и кольцо."""
        c = self.cv
        for k in range(8):
            a = k * math.pi / 4
            x, y = cx + math.cos(a) * r * 0.82, cy + math.sin(a) * r * 0.82
            t = r * 0.2
            c.create_rectangle(x - t, y - t, x + t, y + t, fill=color, width=0)
        c.create_oval(cx - r * 0.72, cy - r * 0.72, cx + r * 0.72, cy + r * 0.72, fill=color, width=0)
        c.create_oval(cx - r * 0.3, cy - r * 0.3, cx + r * 0.3, cy + r * 0.3, fill=BG, width=0)

    # ---------- кадр ----------
    def _read_param_snapshot(self):
        proc = self.processor
        if proc is None:
            return None
        ctrls = getattr(proc, "controllers_dict", None)
        if not ctrls:
            return None
        return tuple((k, c.value) for k, c in ctrls.items() if k != "peak_page")

    def _peaks_active(self):
        if self._peak_pending is not None:
            return True
        m = self.monitors
        if not m:
            return False
        n = int(round(m.get("o_grid", 4)))
        if n not in (2, 4, 6):
            n = 4
        for i in range(1, n + 1):
            if int(m.get("o_st%d" % i, 0)) in (ST_REC, ST_DUB):
                return True
        return False

    def update(self):
        if not getattr(self, "shown", True):
            return
        zc = getattr(self, "zyngui_control", None)
        if zc is not None and not getattr(zc, "shown", True):
            return
        if self.processor is None:
            return

        now = time.monotonic()
        snap = self._read_param_snapshot()
        if self._last_update_params is None:
            self._last_update_params = snap
            params_changed = False
        else:
            params_changed = (snap != self._last_update_params)
            if params_changed:
                self._last_update_params = snap
                self._last_param_ts = now

        knob_active = (now - self._last_param_ts) < KNOB_ACTIVE_HOLD_SEC
        if knob_active:
            interval = KNOB_MONITOR_SEC
        elif self._peaks_active():
            interval = PEAK_FAST_MONITOR_SEC
        else:
            interval = MONITOR_REFRESH_SEC

        if self._last_monitor_ts <= 0.0 or (now - self._last_monitor_ts) >= interval:
            self._last_monitor_ts = now
            super().update()
            self._last_update_params = self._read_param_snapshot()
        elif params_changed:
            # Fast incremental redraw without blocking on Jalv monitor IPC
            self.refresh_gui(poll_peaks=False)
        elif self._pulse_jobs:
            self._advance_pulses()

    def refresh_gui(self, poll_peaks=True):
        if not self.shown:
            return
        self.mon_t = time.monotonic()
        self._advance_pulses()
        if poll_peaks:
            self._receive_peaks()
        self._draw()

    def set_processor(self, processor):
        if processor is not self.processor:
            self._cancel_gestures()
            self.monitors = None
            self._reset_peaks()
            self.export_pending_dir = None
            self.clippy_chain_id = None
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None
        super().set_processor(processor)
        if processor is not None:
            self._ensure_default_midi_map(processor)

    def _ensure_default_midi_map(self, processor):
        """Применить MIDI-маппинг футсвитча по умолчанию (канал 12, chain mapping),
        если у контроллеров ещё нет привязок и CC не занят в этой цепочке или глобально."""
        if processor in self._midi_mapped_procs:
            return
        zg = getattr(self, "zyngui", None)
        cm = getattr(zg, "chain_manager", None) if zg else None
        ctrls = getattr(processor, "controllers_dict", None)
        chain_id = getattr(processor, "chain_id", None)
        if chain_id is None:
            chain = getattr(processor, "chain", None)
            chain_id = getattr(chain, "chain_id", None)
        if cm is None or not ctrls or chain_id is None or not hasattr(cm, "add_midi_binding"):
            logging.info(
                "Eka Tape default MIDI map skipped: cm=%s ctrls=%d chain=%s",
                cm is not None, len(ctrls) if ctrls else 0, chain_id,
            )
            return
        self._midi_mapped_procs.add(processor)
        step_zmip = None
        try:
            from zyngine import zynthian_chain_manager
            step_zmip = getattr(zynthian_chain_manager, "ZMIP_STEP_INDEX", None)
        except Exception:
            pass
        used_cc = set()
        bindings = getattr(cm, "midi_cc_binding", None)
        unpack = getattr(cm, "unpack_midi_bind_key", None)
        if isinstance(bindings, dict) and callable(unpack):
            for key, zctrls in bindings.items():
                if not zctrls:
                    continue
                try:
                    cc, chan, zmip, cid = unpack(key)
                    if step_zmip is not None and zmip == step_zmip:
                        continue
                    if cid in (chain_id, 0xff) and chan in (DEFAULT_MIDI_CHAN, 0xff):
                        used_cc.add(cc)
                except Exception:
                    pass
        get_bind = getattr(cm, "get_midi_binding_from_zctrl", None)
        added = 0
        skipped_busy = 0
        skipped_bound = 0
        for cc, sym in DEFAULT_MIDI_MAP:
            zctrl = ctrls.get(sym)
            if zctrl is None:
                continue
            if cc in used_cc:
                skipped_busy += 1
                continue
            try:
                if callable(get_bind):
                    try:
                        existing = get_bind(zctrl, filter_automate=False, max_results=1)
                    except TypeError:
                        existing = get_bind(zctrl, max_results=1)
                    if existing:
                        skipped_bound += 1
                        continue
                if step_zmip is not None and step_zmip > 0:
                    for zmip in range(step_zmip):
                        cm.add_midi_binding(zctrl, cc, DEFAULT_MIDI_CHAN, zmip=zmip, chain_id=chain_id)
                else:
                    cm.add_midi_binding(zctrl, cc, DEFAULT_MIDI_CHAN, zmip=None, chain_id=chain_id)
                used_cc.add(cc)
                added += 1
            except Exception as e:
                logging.warning("Eka Tape default MIDI map %s (CC %d) failed: %s", sym, cc, e)
        logging.info(
            "Eka Tape default MIDI map: proc=%s chain=%s added=%d busy=%d bound=%d",
            getattr(processor, "id", "?"), chain_id, added, skipped_busy, skipped_bound,
        )
        if added:
            self._refresh_midi_bind_labels()
            if zg is not None and hasattr(zg, "after_idle"):
                try:
                    zg.after_idle(self._refresh_midi_bind_labels)
                except Exception:
                    pass

    def _refresh_midi_bind_labels(self):
        zc = getattr(self, "zyngui_control", None)
        for ctrl_ui in getattr(zc, "zgui_controllers", ()) if zc else ():
            try:
                ctrl_ui.set_midi_bind()
            except Exception:
                pass

    def show(self):
        super().show()
        self._peak_pending = None
        self._peak_parts = []

    def hide(self):
        self._cancel_gestures()
        super().hide()

    def destroy(self):
        self.hide()
        super().destroy()

    def _cancel_gestures(self):
        self._cancel_track_hold()
        for sym, (_, owned, _) in list(self._pulse_jobs.items()):
            if self._zval(sym) == owned:
                self._zset(sym, 0)
        self._pulse_jobs.clear()
        self.drag = self.sdrag = self.track_hold = None
        self._block_release = False
        self.last_tap = (None, 0.0)

    def _advance_pulses(self):
        now = time.monotonic()
        for sym, (deadline, owned, pending) in list(self._pulse_jobs.items()):
            if now < deadline:
                continue
            if self._zval(sym) == owned:
                self._zset(sym, pending)
                if pending:
                    self._pulse_jobs[sym] = (now + .08, 1, 0)
                    continue
            self._pulse_jobs.pop(sym, None)

    def _draw(self):
        m = self.monitors or {}
        c = self.cv
        self.hits = []
        c.begin(self.hits)
        w, h = max(self.width, 120), max(self.height, 80)
        now = time.monotonic()
        dt = min(0.5, max(0.0, now - self.mon_t)) if self.mon_t else 0.0

        flags = int(m.get("o_flags", 0))
        n = int(round(m.get("o_grid", 4)))
        if n not in (2, 4, 6):
            n = 4

        def mask(key, shift):  # флаги дорожек: маски плагина, у старого плагина — упакованный o_flags
            v = m.get(key)
            return int(v) if v is not None else (flags >> shift) & 15
        mutes, revs, stops, locks = mask("o_mutes", 0), mask("o_revs", 4), mask("o_stops", 16), mask("o_locks", 20)
        solos = int(m.get("o_solos", 0))
        st = {
            "bpm": float(m.get("o_bpm", 0.0)),
            "bpb": max(1, min(16, int(round(m.get("o_bpb", 4))))),
            "bar": int(m.get("o_bar", 0)),
            "beat": float(m.get("o_beat", 0.0)),
            "src": int(m.get("o_tsrc", 0)),
            "act": int(m.get("o_action", 0)),
            "cnt": int(m.get("o_act_cnt", 0)),
            "track": int(m.get("o_track", 0)) % n,
            "part": int(m.get("o_part", 0)) % n,
            "n": n,
            "pend": int(m.get("o_pend", -1)),
            "parts": int(m.get("o_parts", 0)),
            "ps_pending": (stops >> 6) & 3,
            "rec_next": bool(flags >> 24 & 1),
            "widget": int(m.get("o_widget", 0)),
            "count": int(round(m.get("o_count", 0.0))),  # счёт перед записью на активной: долей до начала
            "pstat": int(round(m.get("o_pstat", 0.0))),  # сдвиг высоты: 0 работает, 1 перегрузка, 2 недоступен
            "quantize": self._zval("mode") == 1,
            "rop": self._zval("rec_order") == 1,
            "tracks": [],
        }
        for i in range(n):
            trk_num = st["part"] * n + i + 1
            ta = max(0.0, min(1.0, self._zfloat("trma%d" % trk_num, 0.0)))
            tb = max(0.0, min(1.0, self._zfloat("trmb%d" % trk_num, 1.0)))
            if tb <= ta:
                ta, tb = 0.0, 1.0
            st["tracks"].append({
                "state": int(m.get("o_st%d" % (i + 1), 0)),
                "pos": float(m.get("o_pos%d" % (i + 1), 0.0)),
                "len": float(m.get("o_len%d" % (i + 1), 0.0)),
                "muted": bool(mutes >> i & 1),
                "mute_pending": bool(mutes >> (6 + i) & 1),
                "solo": bool(solos >> i & 1),
                "solo_pending": bool(solos >> (6 + i) & 1),
                "fade_clearing": bool(solos >> (12 + i) & 1),
                "reversed": bool(revs >> i & 1),
                "stopped": bool(stops >> i & 1),
                "locked": bool(locks >> i & 1),
                "speed": float(m.get("o_spd%d" % (i + 1), 1.0)),
                "espeed": float(m.get("o_espd%d" % (i + 1), 1.0)),
                "pitch": self._zfloat("pit%d" % trk_num, 0.0),
                "trim_a": ta,
                "trim_b": tb,
                "trim_fi": max(0.0, min(0.5, self._zfloat("tfi%d" % trk_num, 0.0))),
                "trim_fo": max(0.0, min(0.5, self._zfloat("tfo%d" % trk_num, 0.0))),
                "mzones": self._read_mzones(i),
            })
        if not 0 <= st["act"] < len(ACTIONS):
            st["act"] = 0
        st["sess"] = self._session_msg(m, now)
        # между обновлениями портов доли и позиции идут по времени; пока транспорт стоит и ничего
        # не звучит и не пишется, счёт стоит в 0 — не досчитываем (иначе цифры и точки дёргаются)
        ticking = m.get("o_rolling", 1.0) >= 0.5 or any(
            tr["state"] in (ST_REC, ST_PLAY, ST_DUB) and not tr["stopped"] for tr in st["tracks"])
        if dt > 0 and ticking:
            beat = st["beat"] + dt * st["bpm"] / 60.0
            st["bar"] += int(beat // st["bpb"])
            st["beat"] = beat % st["bpb"]
        if dt > 0:
            for tr in st["tracks"]:
                if tr["state"] in (ST_PLAY, ST_DUB) and tr["len"] > 0 and not tr["stopped"]:
                    d = dt / tr["len"] * max(0.0, tr["espeed"])
                    ta, tb = tr["trim_a"], tr["trim_b"]
                    span = max(1e-4, tb - ta)
                    tr["pos"] = ta + ((tr["pos"] - ta + (-d if tr["reversed"] else d)) % span)

        # вспышка на сильной доле: смена такта (досчитанная по позиции из аудиопотока)
        fb = self.flash_bar
        if fb is not None and st["src"] and (st["bar"] > fb or st["bar"] < fb - 1):
            self.flash_until = now + FLASH_S
        if fb is None or st["bar"] > fb or st["bar"] < fb - 1:
            self.flash_bar = st["bar"]
        if self.last_cnt is not None and st["cnt"] != self.last_cnt:
            self.action_until = now + ACTION_HOLD_S
        self.last_cnt = st["cnt"]
        # футсвитч переключил Loop/Mixer: настройки закрываются
        if self.last_widget is not None and st["widget"] != self.last_widget:
            self.settings_open = False
            self.speed_slot = None
            self.trim_slot = None
            self.filter_slot = None
        self.last_widget = st["widget"]

        top_h = int(min(max(h * 0.12, 18), 46))
        tab_h = int(min(max(h * 0.11, 16), 40))
        gap = max(2, int(h * 0.012))
        body = (0, top_h + gap, w, h - tab_h - gap)
        self.cur_n = st["n"]
        if self.speed_slot is not None and self.speed_slot >= st["n"]:
            self.speed_slot = None
        if self.filter_slot is not None and self.filter_slot >= st["n"]:
            self.filter_slot = None
        if self.trim_slot is not None:
            if self.trim_slot >= st["n"]:
                self.trim_slot = None
            else:
                ttr = st["tracks"][self.trim_slot]
                if ttr["state"] not in (ST_PLAY, ST_DUB) or ttr["len"] <= 0:
                    self.trim_slot = None
        if self.trim_slot is None and self.speed_slot is None and self.filter_slot is None and self.settings_open:
            # настройки прокручиваются: строки за краем закрываются полосой темпа и вкладками
            self._settings(*body)
            c.create_rectangle(0, 0, w, body[1], fill=BG, width=0)
            c.create_rectangle(0, body[3], w, h, fill=BG, width=0)
            self._tempo_bar(st, 0, 0, w, top_h, now)
        else:
            self._tempo_bar(st, 0, 0, w, top_h, now)
        if self.trim_slot is not None:
            self._trim_view(st, *body)
        elif self.speed_slot is not None:
            self._speed_view(st, *body)
        elif self.filter_slot is not None:
            self._filter_view(st, *body)
        elif self.settings_open:
            pass
        elif st["widget"] == 1:
            self._mixer(st, *body)
        else:
            self._loop(st, *body)
        self._tabs(st, 0, h - tab_h, w, h, now)
        c.commit()

    def _export_flash(self, text, color, dur=None):
        if dur is None:
            dur = SESS_ERR_S if color == RED else SESS_DONE_S
        self.export_msg = (text, color, time.monotonic() + dur)

    def _export_project_name(self):
        name = ""
        zg = getattr(self, "zyngui", None)
        sm = getattr(zg, "state_manager", None) if zg else None
        fpath = getattr(sm, "last_snapshot_fpath", "") if sm else ""
        if fpath:
            base = Path(fpath).name
            if base.lower().endswith(".zss"):
                base = base[:-4]
            if base.lower() not in ("", "default", "last_state"):
                name = base
        clean = name.replace("/", "_").replace("\0", "").strip()
        if clean in ("", ".", ".."):
            return "Eka Tape"
        return clean

    def _pick_export_dir(self, base_name):
        return str(Path(EXPORT_ROOT) / base_name)

    @staticmethod
    def _export_manifest_sig(dest):
        try:
            st = (Path(dest) / "export.txt").stat()
            return (st.st_mtime_ns, st.st_ino)
        except OSError:
            return None

    def _start_export(self):
        if self.export_pending_dir:
            return
        if self.processor is None:
            return
        zctrl = self.processor.controllers_dict.get("export_dir")
        if zctrl is None:
            self._export_flash("EXPORT UNAVAILABLE", RED)
            return
        base = self._export_project_name()
        dest = self._pick_export_dir(base)
        self.export_pending_dir = dest
        self.export_pending_name = base
        self.export_pending_clippy = self.export_clippy
        self.export_saw_busy = False
        self.export_started_at = time.monotonic()
        self.export_prev_sig = self._export_manifest_sig(dest)
        try:
            if getattr(zctrl, "value", None) == dest and hasattr(zctrl, "send_value"):
                zctrl.send_value()
            else:
                zctrl.set_value(dest)
        except Exception as e:
            logging.error("Eka Tape export trigger failed: %s", e)
            self.export_pending_dir = None
            self._export_flash("EXPORT FAILED", RED)

    def _find_clippy_proc(self, cm, chain_id):
        chain = cm.get_chain(chain_id) if hasattr(cm, "get_chain") else cm.chains.get(chain_id)
        if not chain:
            return None
        for p in getattr(chain, "get_processors", lambda: [])():
            if getattr(p, "eng_code", None) == "CL":
                return p
        for slot in getattr(chain, "synth_slots", []):
            for p in slot:
                if getattr(p, "eng_code", None) == "CL":
                    return p
        return None

    def _clippy_insert_pos(self, cm):
        pinned_pos = cm.get_pinned_pos() if hasattr(cm, "get_pinned_pos") else None
        src_chain_id = getattr(self.processor, "chain_id", None)
        if src_chain_id is None:
            src_chain = getattr(self.processor, "chain", None)
            src_chain_id = getattr(src_chain, "chain_id", None)
        chains = getattr(cm, "chains", {})
        if src_chain_id is not None and src_chain_id in chains:
            tape_pos = (cm.get_chain_index(src_chain_id)
                        if hasattr(cm, "get_chain_index") else list(chains).index(src_chain_id))
            if pinned_pos is not None and tape_pos < pinned_pos:
                return tape_pos + 1
            if pinned_pos is not None:
                return pinned_pos
            return tape_pos + 1
        return pinned_pos

    def _copy_processor_state_no_midi(self, src_proc, dst_proc, skip_ctrls=()):
        state = src_proc.get_state()
        clean = dict(state)
        ctrls = {}
        for sym, cstate in state.get("controllers", {}).items():
            if sym in skip_ctrls:
                continue
            if isinstance(cstate, dict) and "value" in cstate:
                ctrls[sym] = {"value": cstate["value"]}
        clean["controllers"] = ctrls
        dst_proc.set_state(clean)

    def _copy_post_tape_chain(self, cm, dst_chain_id):
        mi_skip = ("mute", "solo", "pfl", "record")
        src_chain = getattr(self.processor, "chain", None)
        if src_chain is None:
            src_chain_id = getattr(self.processor, "chain_id", None)
            if src_chain_id is not None:
                src_chain = cm.get_chain(src_chain_id) if hasattr(cm, "get_chain") else cm.chains.get(src_chain_id)
        dst_chain = cm.get_chain(dst_chain_id) if hasattr(cm, "get_chain") else cm.chains.get(dst_chain_id)
        if src_chain is None:
            return cm.add_processor(dst_chain_id, "MI", midi_autolearn=False) is not None

        audio_slots = list(getattr(src_chain, "audio_slots", []) or [])
        tape_idx = None
        for idx, slot in enumerate(audio_slots):
            if self.processor in slot:
                tape_idx = idx
                break
        after_slots = audio_slots[tape_idx + 1:] if tape_idx is not None else []
        has_mi_after = any(
            getattr(p, "eng_code", None) == "MI"
            for slot in after_slots for p in slot
        )

        dst_mi_ok = False
        if not has_mi_after:
            dst_mi = cm.add_processor(dst_chain_id, "MI", midi_autolearn=False)
            if not dst_mi:
                return False
            dst_mi_ok = True
            src_mi = getattr(src_chain, "zynmixer_proc", None)
            if src_mi is not None and getattr(src_mi, "eng_code", None) == "MI":
                try:
                    self._copy_processor_state_no_midi(src_mi, dst_mi, mi_skip)
                except Exception as e:
                    logging.warning("Eka Tape Clippy: copy MI state failed: %s", e)

        for src_slot in after_slots:
            dst_slot_idx = None
            for src_proc in src_slot:
                eng_code = getattr(src_proc, "eng_code", None)
                if not eng_code or eng_code == "MR":
                    continue
                if eng_code == "MI":
                    dst_proc = cm.add_processor(dst_chain_id, "MI", midi_autolearn=False)
                    if not dst_proc:
                        return False
                    dst_mi_ok = True
                    try:
                        self._copy_processor_state_no_midi(src_proc, dst_proc, mi_skip)
                    except Exception as e:
                        logging.warning("Eka Tape Clippy: copy MI state failed: %s", e)
                    dst_slot_idx = dst_chain.get_slot(dst_proc) if dst_chain else None
                    continue
                try:
                    dst_proc = cm.add_processor(dst_chain_id, eng_code, midi_autolearn=False)
                    if dst_proc is None:
                        logging.warning("Eka Tape Clippy: failed to add processor %s", eng_code)
                        continue
                    if dst_chain is not None:
                        if dst_slot_idx is None:
                            dst_slot_idx = dst_chain.get_slot(dst_proc)
                        else:
                            cur_idx = dst_chain.get_slot(dst_proc)
                            if (cur_idx is not None and cur_idx != dst_slot_idx
                                    and dst_chain.audio_slots[cur_idx] == [dst_proc]):
                                dst_chain.audio_slots.pop(cur_idx)
                                dst_chain.audio_slots[dst_slot_idx].append(dst_proc)
                                dst_chain.rebuild_graph()
                    self._copy_processor_state_no_midi(src_proc, dst_proc)
                except Exception as e:
                    logging.warning("Eka Tape Clippy: copy processor %s failed: %s", eng_code, e)

        if not dst_mi_ok:
            if not cm.add_processor(dst_chain_id, "MI", midi_autolearn=False):
                return False
        if dst_chain is not None and hasattr(dst_chain, "rebuild_graph"):
            dst_chain.rebuild_graph()
        return True

    def _add_export_to_clippy(self, dest, proj):
        manifest = Path(dest) / "export.txt"
        tracks = []
        try:
            with open(manifest, "r", encoding="utf-8") as f:
                for raw in f:
                    ln = raw.strip()
                    if not ln.startswith("t "):
                        continue
                    head, sep, fname = ln.partition("|")
                    if not sep or not fname:
                        continue
                    parts = head.split()
                    if len(parts) < 4:
                        continue
                    part = int(parts[1])
                    slot = int(parts[2])
                    beats = float(parts[3])
                    tracks.append((part, slot, beats, fname))
        except Exception as e:
            logging.error("Eka Tape export manifest read failed: %s", e)
            self._export_flash("EXPORTED (CLIPPY ERR)", ORANGE)
            return
        if not tracks:
            return
        zg = getattr(self, "zyngui", None)
        cm = getattr(zg, "chain_manager", None) if zg else None
        sm = getattr(zg, "state_manager", None) if zg else None
        zynseq = getattr(sm, "zynseq", None) if sm else None
        if cm is None or sm is None or zynseq is None:
            return
        loaded = 0
        prev_active_id = getattr(cm, "active_chain_id", None)
        created_any = False
        try:
            for part, _slot, beats, fname in tracks:
                fpath = Path(dest) / fname
                if not fpath.is_file():
                    continue
                chain_id = self.clippy_chain_id
                proc = self._find_clippy_proc(cm, chain_id) if chain_id is not None else None
                created = False
                if proc is None:
                    chain_pos = self._clippy_insert_pos(cm)
                    chain_id = cm.add_chain(None, title=proj, chain_pos=chain_pos)
                    if chain_id is None:
                        continue
                    created = True
                    created_any = True
                    proc = cm.add_processor(chain_id, "CL", midi_autolearn=False)
                    if not proc or not self._copy_post_tape_chain(cm, chain_id):
                        cm.remove_chain(chain_id)
                        continue
                    self.clippy_chain_id = chain_id
                n_beats = max(1, int(round(beats)))
                clip_name = "Part %d" % (part + 1)
                ok = proc.engine.load_bounced_clip(proc, part, str(fpath), n_beats, name=clip_name)
                if ok:
                    loaded += 1
                elif created:
                    cm.remove_chain(chain_id)
                    self.clippy_chain_id = None
            if created_any and prev_active_id is not None and prev_active_id in getattr(cm, "chains", {}):
                cm.set_active_chain_by_id(prev_active_id)
            if loaded > 0:
                cm.rebuild_optimisation_cache()
                try:
                    import zynautoconnect
                    zynautoconnect.request_audio_connect(True)
                except Exception:
                    pass
                sm.sync = True
                zynseq.refresh_state()
                self._export_flash("EXPORTED + CLIPPY", GREEN)
            else:
                self._export_flash("EXPORTED (CLIPPY ERR)", ORANGE)
        except Exception as e:
            logging.error("Eka Tape Clippy integration failed: %s", e)
            self._export_flash("EXPORTED (CLIPPY ERR)", ORANGE)

    def _session_msg(self, m, now):
        """Строка сессии для полосы темпа: (текст, цвет) или None."""
        code = int(round(m.get("o_session", 0.0)))
        if code != self.sess_code:
            self.sess_code = code
            self.sess_since = now
        if self.export_pending_dir:
            if code in (1, 7):
                self.export_saw_busy = True
            elif code == 8:
                sig = self._export_manifest_sig(self.export_pending_dir)
                if self.export_saw_busy or (sig is not None and sig != self.export_prev_sig):
                    dest = self.export_pending_dir
                    proj = self.export_pending_name
                    do_clippy = self.export_pending_clippy
                    self.export_pending_dir = None
                    if do_clippy:
                        self._add_export_to_clippy(dest, proj)
            elif code >= 10 and (self.export_saw_busy or now - self.export_started_at > 0.25):
                self.export_pending_dir = None
            elif now - self.export_started_at > 130.0:
                self.export_pending_dir = None
        if self.export_msg is not None:
            if now < self.export_msg[2]:
                return self.export_msg[0], self.export_msg[1]
            self.export_msg = None
        if code not in SESS_MSG:
            return None
        if code not in SESS_BUSY and now - self.sess_since > (SESS_ERR_S if code >= 10 else SESS_DONE_S):
            return None
        text, color = SESS_MSG[code]
        if "%d" in text:
            text = text % int(min(1.0, max(0.0, m.get("o_sess_prog", 0.0))) * 100)
        return text, color

    def _tempo_bar(self, st, x0, y0, x1, y1, now):
        c = self.cv
        hh, w = y1 - y0, x1 - x0
        flash = int(24 + 120 * (self.flash_until - now) / FLASH_S) if now < self.flash_until else None
        beat_i = min(st["bpb"] - 1, max(0, int(st["beat"]))) if st["src"] else -1
        sess = st.get("sess")
        # меняется раз в долю (и во время вспышки сильной доли, и когда меняется строка сессии)
        mixer = st["widget"] == 1
        if c.section("tempo", (x0, y0, x1, y1, flash, st["src"], st["bpm"], st["bpb"], st["bar"], beat_i,
                               self.settings_open, sess, mixer)):
            return
        if flash is not None:  # вспышка: сразу светло-серый, гаснет к чёрному
            v = flash
            c.create_rectangle(x0, y0, x1, y1, fill="#%02x%02x%02x" % (v, v, v), width=0)
        cy = (y0 + y1) / 2
        # слева кнопка соседнего экрана: на Loop — MIX, на Mixer — LOOP (этап 7б)
        btn_w = hh * 1.9
        bx0, by0, bx1, by1 = x0 + 3, y0 + hh * 0.14, x0 + btn_w - 3, y1 - hh * 0.14
        c.create_rectangle(bx0, by0, bx1, by1, fill=TAB, outline="#4a4a4a", width=1)
        self._text((bx0 + bx1) / 2, cy, "LOOP" if mixer else "MIX", (bx1 - bx0) * 0.84, (by1 - by0) * 0.62,
                   "#b0b0b0")
        self.hits.append((x0, y0, x0 + btn_w, y1, "screen", 1 if mixer else 2))
        x0, w = x0 + btn_w, w - btn_w
        if st["src"]:
            bpm = st["bpm"]
            s = "%.1f" % bpm if abs(bpm - round(bpm)) > 0.05 else "%d" % round(bpm)
            self._text(x0 + w * 0.015, cy, s, w * 0.13, hh * 0.86, TEXT, "w")
            self._text(x0 + w * 0.15, cy + hh * 0.12, "BPM", w * 0.06, hh * 0.4, DIM, "w")
            self._text(x0 + w * 0.30, cy, "%d.%d" % (st["bar"] + 1, beat_i + 1), w * 0.12, hh * 0.86, TEXT)
            self._text(x0 + w * 0.38, cy + hh * 0.12, "%d/4" % st["bpb"], w * 0.06, hh * 0.4, DIM, "w")
        else:
            self._text(x0 + w * 0.015, cy, "NO TEMPO", w * 0.3, hh * 0.7, RED, "w")
        # точки долей: первая крупнее и ярче, текущая горит
        gear_w = hh * 1.3
        dx0, dx1 = x0 + w * 0.47, x1 - gear_w - w * 0.01
        if sess:  # сохранение или загрузка сессии: строка вместо точек долей (темп и такт видны)
            text, color = sess
            if text == "PENDING":
                gap = max(4, (dx1 - dx0) * 0.03)
                split = dx0 + (dx1 - dx0) * 0.68
                by0, by1 = y0 + hh * 0.12, y1 - hh * 0.12
                c.create_rectangle(dx0, by0, split - gap / 2, by1, fill=TAB, outline=ORANGE, width=2)
                self._text((dx0 + split - gap / 2) / 2, cy, "LOAD PRESET",
                           (split - gap / 2 - dx0) * 0.9, hh * 0.56, ORANGE)
                self.hits.append((dx0, y0, split - gap / 2, y1, "pload", 1))
                c.create_rectangle(split + gap / 2, by0, dx1, by1, fill=TAB, outline="#707070", width=2)
                self._text((split + gap / 2 + dx1) / 2, cy, "KEEP",
                           (dx1 - split - gap / 2) * 0.88, hh * 0.56, TEXT)
                self.hits.append((split + gap / 2, y0, dx1, y1, "pload", 2))
            else:
                c.create_rectangle(dx0, y0 + hh * 0.12, dx1, y1 - hh * 0.12, fill=TAB, outline=color, width=2)
                self._text((dx0 + dx1) / 2, cy, text, (dx1 - dx0) * 0.92, hh * 0.6, color)
            self._gear(x1 - gear_w / 2, cy, hh * 0.32, GREEN if self.settings_open else "#9a9a9a")
            self.hits.append((x1 - gear_w, y0, x1, y1, "gear", None))
            return
        n = st["bpb"]
        step = (dx1 - dx0) / n
        rmax = min(hh * 0.3, step * 0.4)
        # сильная доля заметно ярче и крупнее остальных: белая с ореолом, слабые — серые
        for i in range(n):
            r = rmax if i == 0 else rmax * 0.55
            on = i == beat_i
            col = (TEXT if on else "#4a4a4a") if i == 0 else ("#8a8a8a" if on else "#262626")
            cx = dx0 + step * (i + 0.5)
            if i == 0 and on:
                g = r * 1.35
                c.create_oval(cx - g, cy - g, cx + g, cy + g, outline="#b0b0b0", width=2)
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=col, width=0)
        # шестерёнка: вкладка настроек
        gx = x1 - gear_w / 2
        self._gear(gx, cy, hh * 0.32, GREEN if self.settings_open else "#9a9a9a")
        self.hits.append((x1 - gear_w, y0, x1, y1, "gear", None))

    def _loop(self, st, x0, y0, x1, y1):
        c = self.cv
        w = x1 - x0
        n = st["n"]
        row_h = (y1 - y0) / float(n)
        u = min(row_h, (y1 - y0) / 4.0)   # размер значков: в 2×2 строки высокие, значки как в 4×4
        part_w = u * 0.5
        master_w = max(34, w * 0.085)
        wx1 = x1 - master_w - 4
        blink = int(time.monotonic() * 3) % 2 == 0
        beats_per_s = st["bpm"] / 60.0 if st["bpm"] > 0 else 2.0
        for i in range(n):
            tr = st["tracks"][i]
            ry0, ry1 = y0 + i * row_h, y0 + (i + 1) * row_h
            cy = (ry0 + ry1) / 2
            recorded = bool(st["parts"] >> i & 1)
            current, pending = i == st["part"], i == st["pend"]
            # цвет дорожки по приоритету из ТЗ; ожидание такта мигает красным
            active = i == st["track"]
            state = tr["state"]
            color = track_color(state, tr["muted"], tr["reversed"], active)
            if state == ST_ARMED:
                color = RED if blink else EMPTY
            elif tr["stopped"]:
                color = mix(color, BG, 0.55)  # транспорт стоит: дорожка затихла и ждёт пуска
            has_loop = state in (ST_PLAY, ST_DUB) and tr["len"] > 0
            pie_r = u * 0.3
            pcx, pcy = x0 + part_w + u * 0.42, cy - u * 0.1
            wx0 = x0 + part_w + u * 0.9
            bw = wx1 - wx0
            # неподвижная часть строки: перерисовывается, только когда меняются её данные
            d = self._read_peaks(i) if (has_loop or state == ST_REC) else None
            ratio = (tr["speed"] / tr["espeed"]) if (tr["espeed"] > 1e-3 and tr["speed"] > 1e-3) else 1.0
            key = (x0, y0, x1, y1, n, active, state, color, has_loop, recorded, current, pending,
                   blink if pending else None, round(tr["speed"], 2), round(tr["pitch"], 2), round(ratio, 3),
                   round(tr["trim_a"], 4), round(tr["trim_b"], 4),
                   round(tr["trim_fi"], 3), round(tr["trim_fo"], 3), tr["mzones"],
                   st["quantize"], st["bpm"], st["bpb"],
                   round(tr["len"], 2) if state == ST_REC else tr["len"],
                   (d["seq"], d["live"], d.get("rec") and d["rec"][0]) if d else None,
                   self._zval("len%d" % (i + 1)) if state == ST_REC else None,
                   st["count"] if (active and state == ST_ARMED) else 0)
            if not c.section("row%d" % i, key):
                # точка парта (строка i = парт i), как столбик точек у Aeros:
                # пустой — контур, записанный — заливка, текущий — зелёный, ожидающий — мигает
                px = x0 + part_w / 2
                pr = u * 0.11
                col = GREEN if (current or pending) else ("#b0b0b0" if recorded else DIM)
                if not (pending and not blink):
                    if recorded or current:
                        c.create_oval(px - pr, cy - pr, px + pr, cy + pr, fill=col, width=0)
                    else:
                        c.create_oval(px - pr, cy - pr, px + pr, cy + pr, outline=col, width=max(1, int(pr * 0.35)))
                sp, pt = tr["speed"], tr["pitch"]
                changed = abs(sp - 1.0) > 1e-3 or abs(pt) > 1e-3
                label = "%.2f×" % sp if abs(pt) < 1e-3 else "%.2f× %s" % (sp, pitch_label(pt))
                self._text(pcx, cy + u * 0.37, label, u * 0.8, u * 0.22, ORANGE if changed else DIM, bold=changed)
                self.hits.append((x0 + part_w, cy + u * 0.22, x0 + part_w + u * 0.85, cy + u * 0.5, "speed", i))
                # быстрый Rec / Stop: тап по кругу позиции на активной пустой, взведённой,
                # записывающейся или пишущей овердаб дорожке;
                # быстрый Mute: тап по кругу позиции на уже активной играющей дорожке
                if active and state in (ST_EMPTY, ST_ARMED, ST_REC, ST_DUB):
                    self.hits.append((pcx - pie_r * 1.25, pcy - pie_r * 1.25,
                                      pcx + pie_r * 1.25, pcy + pie_r * 1.25, "rec", i + 1))
                elif active and has_loop:
                    self.hits.append((pcx - pie_r * 1.25, pcy - pie_r * 1.25,
                                      pcx + pie_r * 1.25, pcy + pie_r * 1.25, "mute", i + 1))
                # касание (этап 7б): точка — переход в парт i, остальная строка — выбор (долгий тап — Trim)
                # (метка скорости и круг выше в списке: они проверяются первыми)
                self.hits.append((x0, ry0, x0 + part_w, ry1, "psel", i + 1))
                self.hits.append((x0 + part_w, ry0, wx1, ry1, "trow", i))
                # волна цикла: сумма цветом дорожки, слои овердабов полупрозрачно поверх
                if state == ST_REC:
                    self._rec_wave(st, i, wx0, wx1, cy, row_h, color, u)
                if has_loop:
                    ta, tb = tr["trim_a"], tr["trim_b"]
                    tfi, tfo = tr["trim_fi"], tr["trim_fo"]
                    self._waves(i, wx0, wx1, cy, row_h * 0.42, color, ta, tb, mzones=tr["mzones"])
                    if st["quantize"]:
                        # тонкие линии долей, толстые — тактов (по исходному темпу записи: speed/espeed)
                        beats = tr["len"] * beats_per_s * ratio
                        nb = int(round(beats))
                        if 0 < nb <= 64:
                            for b in range(1, nb):
                                frac_b = b / beats
                                x = wx0 + bw * frac_b
                                bar_line = b % st["bpb"] == 0
                                in_trim = ta <= frac_b <= tb
                                lcol = ("#9a9a9a" if in_trim else "#383838") if bar_line else (
                                    "#3c3c3c" if in_trim else "#1c1c1c")
                                c.create_line(x, cy - row_h * 0.38, x, cy + row_h * 0.38,
                                              fill=lcol, width=2 if bar_line else 1)
                    if ta > 0.001:
                        xa = wx0 + bw * ta
                        c.create_line(xa, ry0 + 3, xa, ry1 - 3, fill=GREEN, width=2)
                    xb = wx0 + bw * tb if tb < 0.999 else wx1 - 1
                    c.create_line(xb, ry0 + 3, xb, ry1 - 3, fill=RED, width=2)  # конец цикла
                    if tfi > 0.002:
                        xa = wx0 + bw * ta
                        xfi = xa + bw * (tb - ta) * tfi
                        c.create_line(xa, ry1 - 4, xfi, ry0 + 4, fill=GREEN, width=2)
                    if tfo > 0.002:
                        xfo = xb - bw * (tb - ta) * tfo
                        c.create_line(xfo, ry0 + 4, xb, ry1 - 4, fill=RED, width=2)
                elif state != ST_REC:
                    c.create_line(wx0, cy, wx1, cy, fill=GRID, width=1)
                if active and state == ST_ARMED and st["count"] > 0:
                    # счёт перед записью (этап 8): крупно, сколько долей до начала записи
                    cnt = str(st["count"])
                    self._text((wx0 + wx1) / 2, cy, cnt, bw * 0.3, row_h * 0.8, RED)
            # подвижная часть: круг позиции с номером, замок, линия позиции — каждый кадр
            c.section("rowp%d" % i)
            if has_loop:
                ta, tb = tr["trim_a"], tr["trim_b"]
                frac = max(0.0, min(1.0, (tr["pos"] - ta) / max(1e-4, tb - ta)))
            else:
                frac = 1.0 if state == ST_REC else 0.0
            self._pie(pcx, pcy, pie_r, color, frac, empty=not (has_loop or state == ST_REC))
            if tr["fade_clearing"] and blink:
                c.create_oval(pcx - pie_r - 2, pcy - pie_r - 2, pcx + pie_r + 2, pcy + pie_r + 2,
                              outline=ORANGE, width=2)
            elif (tr["solo"] or (tr["solo_pending"] and blink)) and has_loop:
                c.create_oval(pcx - pie_r - 2, pcy - pie_r - 2, pcx + pie_r + 2, pcy + pie_r + 2,
                              outline="#ffd23a", width=2)
            elif tr["mute_pending"] and blink:  # ждёт границы такта для mute/unmute
                c.create_oval(pcx - pie_r - 2, pcy - pie_r - 2, pcx + pie_r + 2, pcy + pie_r + 2,
                              outline=GRAY, width=2)
            elif active and (has_loop or state == ST_REC) and color != GREEN:
                # активную дорожку видно по зелёному ободку, даже если она в Mute/Reverse/Rec/Dub
                c.create_oval(pcx - pie_r - 2, pcy - pie_r - 2, pcx + pie_r + 2, pcy + pie_r + 2,
                              outline=GREEN, width=2)
            num_col = TEXT if (has_loop or state == ST_REC) else (GREEN if active else DIM)
            self._text(pcx, pcy, str(i + 1), pie_r * 1.3, pie_r * 1.3, num_col)
            if tr["locked"]:
                self._lock_icon(pcx + pie_r * 1.05, cy - u * 0.24, u * 0.11)
            if has_loop:
                x = wx0 + bw * min(1.0, max(0.0, tr["pos"]))
                c.create_line(x, ry0 + 3, x, ry1 - 3, fill=TEXT, width=2)              # позиция
                c.create_oval(x - 3, ry0 + 1, x + 3, ry0 + 7, fill=TEXT, width=0)
        self._master(wx1 + 6, y0, x1 - 4, y1)

    # ---------- волны ----------
    def _reset_peaks(self):
        self._peak_context = None
        self._peak_pending = None
        self._peak_parts = []
        self._peak_waves = {}
        self._peak_info = {}
        self._peak_last = {}
        self._peak_turn = 0
        self._peak_wait = 0
        self._peak_revisions = [0] * 6
        self.peaks = [None] * PK_TRACKS
        self.geo = {}

    def _request_peak_page(self, request):
        try:
            z = self.processor.controllers_dict["peak_page"]
            if int(z.value) == request:
                z.send_value()
            else:
                z.set_value(request)
            self._peak_pending = request
            self._peak_wait = 0
            return True
        except Exception:
            return False

    def _peak_packet(self):
        m = dict(self.monitors or {})
        try:
            v = [float(m[k]) for k in PEAK_KEYS]
            if not all(math.isfinite(x) for x in v) or v[0] != v[-1] or not 0 <= v[0] <= 16777215:
                return None
            if any(x != int(x) or not 0 <= x <= 16777215 for i, x in enumerate(v) if i != 6):
                return None
            if not 0 <= v[6] <= 86400:
                return None
            request, context, rev, info, layer = map(int, v[1:6])
            if request > 767 or (context >> 3) not in (2, 4, 6) or (context & 7) >= (context >> 3):
                return None
            if info & ~32767 or (info & 1023) > PK_COLS or ((info >> 10) & 15) > PK_LAYERS:
                return None
            return request, context, rev, info, layer, v[6], tuple(map(int, v[7:13])), tuple(map(int, v[13:-1]))
        except (KeyError, ValueError, TypeError, OverflowError):
            return None

    def _receive_peaks(self):
        packet = self._peak_packet()
        if packet is None:
            self._retry_peak_page()
            return
        request, context, rev, info, layer, seconds, revisions, packed = packet
        if context != self._peak_context:
            self._reset_peaks()
            self._peak_context = context
        self._peak_revisions = revisions
        if self._peak_pending == request:
            track, wave, page = request >> 7, (request >> 3) & 15, request & 7
            if wave < 11 and page < 7 and track < (context >> 3):
                signature = (context, track, wave, rev, info, layer, seconds)
                if page == 0:
                    self._peak_parts = [signature, bytearray()]
                if self._peak_parts and self._peak_parts[0] == signature:
                    raw = self._peak_parts[1]
                    if len(raw) == page * 150:
                        for word in packed:
                            raw.extend(word.to_bytes(3, "little"))
                        nrec = info & 1023
                        last_page = min(6, max(0, (nrec * 2 - 1) // 150)) if (wave == 2 and nrec > 0) else 6
                        if page < last_page:
                            self._request_peak_page(request + 1)
                            return
                        if len(raw) < 1024:
                            raw.extend(b"\x80" * (1024 - len(raw)))
                        data = bytes(raw[:1024])
                        mn, mx = tuple(x - 128 for x in data[::2]), tuple(x - 128 for x in data[1::2])
                        if any(a > b for a, b in zip(mn, mx)):
                            self._peak_pending = None; self._peak_parts = []
                            return
                        self._peak_waves[track, wave] = (rev, mn, mx, layer, info, seconds)
                        self._peak_info[track] = info
                        self._peak_turn += 1
                        self._peak_last[track, wave] = self._peak_turn
                        self._compose_peaks(track)
                        self._peak_pending = None; self._peak_parts = []
                    else:
                        self._peak_pending = None; self._peak_parts = []
                else:
                    self._peak_pending = None; self._peak_parts = []
        elif self._peak_pending is not None:
            self._retry_peak_page()
            return
        self._schedule_peak_wave()

    def _retry_peak_page(self):
        if self._peak_pending is not None:
            self._peak_wait += 1
            if self._peak_wait >= 8:
                self._request_peak_page(self._peak_pending)

    def _schedule_peak_wave(self):
        if self._peak_pending is not None or self._peak_context is None:
            return
        jobs = []
        tracks = [self.trim_slot] if self.trim_slot is not None else range(self._peak_context >> 3)
        if self.settings_open or self.speed_slot is not None or self.filter_slot is not None:
            return
        if self.trim_slot is None and int((self.monitors or {}).get("o_widget", 0)) == 1:
            return
        for i in tracks:
            info = self._peak_info.get(i, 0)
            st_i = int((self.monitors or {}).get("o_st%d" % (i + 1), 0))
            if st_i == ST_REC:
                waves = [2]
            else:
                waves = [0] + ([2] if info & 1023 else []) + ([1] if info & 16384 else [])
                waves += list(range(3, 3 + ((info >> 10) & 15)))
            for wave in waves:
                cached = self._peak_waves.get((i, wave))
                if cached is None or cached[0] != self._peak_revisions[i]:
                    # Ages guarantee layer colours make progress even during recording.
                    age = self._peak_last.get((i, wave), -1000 if wave < 3 else -900)
                    jobs.append((age + (4 if wave >= 3 else 0), i, wave))
        if jobs:
            _, track, wave = min(jobs)
            self._request_peak_page((track << 7) | (wave << 3))

    def _compose_peaks(self, i):
        waves = self._peak_waves
        info = self._peak_info.get(i, 0)
        base = waves.get((i, 0))
        zero = (0,) * PK_COLS
        summed = (base[1], base[2]) if base else (zero, zero)
        old = self.peaks[i]
        d = {"sum": summed, "dub": None, "rec": None, "layers": []}
        dub, rec = waves.get((i, 1)), waves.get((i, 2))
        if info & 16384 and dub:
            d["dub"] = (dub[1], dub[2])
        if info & 1023 and rec:
            d["rec"] = (rec[4] & 1023, rec[5], rec[1][:rec[4] & 1023], rec[2][:rec[4] & 1023])
        for j in range((info >> 10) & 15):
            w = waves.get((i, j + 3))
            if w:
                d["layers"].append((w[3], w[1], w[2]))
        peak = max(1, max(summed[1]), -min(summed[0]))
        d["gain"] = min(4.0, 120.0 / peak)
        if old is not None and all(old.get(k) == v for k, v in d.items()):
            return
        d["seq"] = (old["seq"] + 1) if old else 1
        d["live"] = d["seq"]
        self.peaks[i] = d

    def _read_peaks(self, i):
        return self.peaks[i]

    def _rec_wave(self, st, i, x0, x1, cy, row_h, color, u):
        """Запись основы: волна растёт слева направо, черты тактов, счёт тактов.
        Фиксированная длина — вся полоса и есть цикл; свободная — полоса заполняется,
        потом колонки сливаются вдвое (это делает ядро) и волна сжимается к левой половине."""
        c = self.cv
        tr = st["tracks"][i]
        bw = x1 - x0
        hh = row_h * 0.42
        c.create_rectangle(x0, cy - hh, x1, cy + hh, fill=mix(color, BG, 0.88), width=0)
        d = self._read_peaks(i)
        rec = d.get("rec") if d else None
        n, col_s = (rec[0], rec[1]) if rec else (0, 0.0)
        span_s = col_s * PK_COLS if col_s > 0 else 0.0     # секунд во всю ширину полосы
        bars_txt = None
        if st["quantize"] and st["bpm"] > 0:
            bar_s = st["bpb"] * 60.0 / st["bpm"]
            if span_s > 0 and bar_s > 0 and span_s / bar_s <= 64:
                k = 1
                while k * bar_s < span_s - 1e-3:     # черты тактов
                    x = x0 + bw * k * bar_s / span_s
                    c.create_line(x, cy - hh, x, cy + hh, fill="#5a2020", width=2)
                    k += 1
            done = int(tr["len"] / bar_s + 1e-6) if bar_s > 0 else 0
            target = self._zval("len%d" % (i + 1))
            if target > 0:
                bars_txt = "%d / %d BARS" % (min(done + 1, target), target)
            else:
                bars_txt = "BAR %d" % (done + 1)
        if rec and n >= 2:
            k = hh * min(4.0, 120.0 / max(1, max(rec[3]), -min(rec[2]))) / 127.0
            step = max(1, int(n / max(16.0, bw * n / PK_COLS / 2.0)))
            top, bot = [], []
            for a in range(0, n, step):
                e = min(n, a + step)
                x = x0 + bw * (a + e) / 2.0 / PK_COLS
                top += [x, cy - max(0.5, max(rec[3][a:e]) * k)]
                bot += [x, cy - min(-0.5, min(rec[2][a:e]) * k)]
            botrev = []
            for j in range(len(bot) // 2 - 1, -1, -1):
                botrev += bot[2 * j:2 * j + 2]
            c.create_polygon(top + botrev, fill=color, outline="")
            frac = n / float(PK_COLS)
            if span_s > 0 and tr["len"] > 0:
                frac = max(frac, min(1.0, tr["len"] / span_s))
            xe = x0 + bw * frac
            c.create_line(xe, cy - hh, xe, cy + hh, fill=TEXT, width=2)       # голова записи
        txt = bars_txt or "REC %.1f s" % tr["len"]
        self._text(x1 - 6, cy - hh * 0.62, txt, bw * 0.3, u * 0.26, TEXT, "e")

    def _waves(self, i, x0, x1, cy, hh, color, trim_a=0.0, trim_b=1.0, cache_key=None, v0=0.0, v1=1.0, mzones=()):
        """Волна дорожки — картинкой: столбцы пикселей считаются только при изменении пиков (во время
        овердаба — только изменившиеся столбцы), а на кадре Tk лишь копирует готовую картинку.
        Многоугольники волн перерисовывались бы целиком при каждом сдвиге линии позиции.
        Сумма — цветом дорожки, слои овердабов и текущий овердаб — полупрозрачно поверх (смесь цветов)."""
        d = self._read_peaks(i)
        if not d:
            return
        W, H = max(2, int(x1 - x0)), max(2, int(2 * hh))
        ck = i if cache_key is None else cache_key
        g = self.geo.get(ck)
        if not g or g["size"] != (W, H):
            g = {"size": (W, H), "img": tkinter.PhotoImage(width=W, height=H), "cols": None, "key": None}
            self.geo[ck] = g
        vspan = max(1e-4, v1 - v0)
        xa = int(round((trim_a - v0) / vspan * W))
        xb = int(round((trim_b - v0) / vspan * W))
        mz_px = tuple(
            (int(round((mz[0] - v0) / vspan * W)), int(round((mz[1] - v0) / vspan * W)))
            for mz in mzones if mz
        )
        key = (d["seq"], d["live"], color, xa, xb, mz_px, round(v0, 4), round(v1, 4))
        if g["key"] != key:
            cols = self._wave_columns(d, W, H, color, xa, xb, v0, v1, mz_px)
            old = g["cols"]
            if old is None or len(old) != W or g["key"][2] != color or g["key"][6:] != key[6:]:
                rows = zip(*cols)
                g["img"].put(" ".join("{" + " ".join(r) + "}" for r in rows))
            else:  # дорос овердаб или сдвинулись границы: только изменившиеся столбцы, подряд идущие — одним куском
                x = 0
                while x < W:
                    if cols[x] == old[x]:
                        x += 1
                        continue
                    e = x
                    while e < W and cols[e] != old[e]:
                        e += 1
                    rows = zip(*cols[x:e])
                    g["img"].put(" ".join("{" + " ".join(r) + "}" for r in rows), to=(x, 0))
                    x = e
            g["cols"], g["key"] = cols, key
        self.cv.create_image(int(x0), int(cy) - H // 2, image=g["img"], anchor="nw")

    def _wave_columns(self, d, W, H, color, xa=0, xb=None, v0=0.0, v1=1.0, mz_px=()):
        """Цвета пикселей по столбцам: для каждого столбца список из H цветов сверху вниз."""
        if xb is None:
            xb = W
        n = PK_COLS
        k = (H / 2.0) * d["gain"] / 127.0
        mid = H / 2.0
        vspan = max(1e-4, v1 - v0)

        def spans(mn, mx):
            out = []
            for x in range(W):
                f0 = v0 + vspan * x / W
                f1 = v0 + vspan * (x + 1) / W
                a = max(0, min(n - 1, int(f0 * n)))
                e = max(a + 1, min(n, int(math.ceil(f1 * n))))
                hi, lo = max(mx[a:e]), min(mn[a:e])
                yt = int(max(0, mid - hi * k))
                yb = int(min(H, mid - lo * k + 1))
                if yb - yt < 1:
                    yt, yb = int(mid), int(mid) + 1
                out.append((yt, yb))
            return out

        base = spans(d["sum"][0], d["sum"][1])
        dim_col = mix(color, BG, 0.72)
        over = [(mix(LAYER_COLORS[no % len(LAYER_COLORS)], color, 0.5),
                 mix(LAYER_COLORS[no % len(LAYER_COLORS)], BG, 0.5), spans(mn, mx))
                for (no, mn, mx) in reversed(d["layers"])]
        if d["dub"]:
            no = (d["layers"][0][0] + 1) if d["layers"] else 1
            c = LAYER_COLORS[no % len(LAYER_COLORS)]
            over.append((mix(c, color, 0.5), mix(c, BG, 0.5), spans(d["dub"][0], d["dub"][1])))
        mute_bg = "#1b0c0c"
        mute_wave = mix(color, mute_bg, 0.78)
        cols = []
        for x in range(W):
            yt, yb = base[x]
            in_mz = False
            for m0, m1 in mz_px:
                if m0 <= x < m1:
                    in_mz = True
                    break
            if in_mz:
                col = [mute_bg] * H
                col[yt:yb] = [mute_wave] * (yb - yt)
            elif x < xa or x >= xb:
                col = [BG] * H
                col[yt:yb] = [dim_col] * (yb - yt)
            else:
                col = [BG] * H
                col[yt:yb] = [color] * (yb - yt)
                for on_wave, on_bg, sp in over:
                    lt, lb = sp[x]
                    if lb - lt <= 1:
                        continue  # тишина в слое
                    col[lt:lb] = [on_bg] * (lb - lt)
                    a, b = max(lt, yt), min(lb, yb)
                    if b > a:
                        col[a:b] = [on_wave] * (b - a)
            cols.append(col)
        return cols

    def _mixer(self, st, x0, y0, x1, y1):
        """Mixer по образцу Aeros: дорожки играющего парта (2, 4 или 6), справа Master.
        Отдельного Dry нет: вход слышен через фейдер и панораму активной дорожки.
        Каждая полоса — разделы: неподвижная часть, индикатор (перерисовывается, только когда меняется
        число горящих сегментов), ручка фейдера, круг позиции (каждый кадр)."""
        c = self.cv
        m = self.monitors or {}
        w, hh = x1 - x0, y1 - y0
        side_w = max(44, w * 0.13)
        ng = st["n"]
        cw = (w - side_w - 6) / float(ng)
        ew = min(cw, (w - side_w - 6) / 4.0)   # ширина ручек: в 2×2 как в 4×4, по центру полосы
        base = st["part"] * ng
        geo = (x0, y0, x1, y1, ng)
        lab_h = max(10, hh * 0.07)
        for i in range(ng):
            tr = st["tracks"][i]
            n = base + i + 1
            cx0 = x0 + i * cw
            mid = cx0 + cw / 2
            ex0 = mid - ew / 2
            active = i == st["track"]
            col = track_color(tr["state"], tr["muted"], tr["reversed"], active)
            if active and tr["state"] == ST_PLAY:  # в микшере активная зелёная и в reverse, и в mute
                col = GREEN                        # (mute видно по кнопке M)
            has_loop = tr["state"] in (ST_PLAY, ST_DUB)
            r = min(ew * 0.16, hh * 0.075)
            pan = self._zval("pan%d" % n)
            chm = self._zval("chm%d" % n)  # 0 стерео, 1 только L, 2 только R
            fltm = self._zval("fltm%d" % n)
            db = self._zfloat("lev%d" % n)
            py0 = y0 + 2 * r + hh * 0.04
            ph = max(10, hh * 0.065)
            by0 = py0 + ph + hh * 0.03
            bh = max(13, hh * 0.075)
            bgap = 3
            by1 = by0 + bh + bgap
            fy0, fy1 = by1 + bh + hh * 0.04, y1 - lab_h - 4
            blink = int(time.monotonic() * 3) % 2 == 0
            mpend = tr["mute_pending"]
            spend = tr["solo_pending"]
            if not c.section("mix%d" % i, (geo, i, n, col, tr["muted"], mpend, tr["solo"], spend,
                                           blink if (mpend or spend) else None,
                                           pan, chm, fltm, round(db, 1))):
                if i:
                    c.create_line(cx0, y0, cx0, y1, fill="#1c1c1c", width=1)
                # панорама: полоса, метка центра, бегунок
                px0, px1 = ex0 + ew * 0.10, ex0 + ew * 0.90
                c.create_rectangle(px0, py0, px1, py0 + ph, fill="#1a1a1a", width=0)
                c.create_line((px0 + px1) / 2, py0, (px0 + px1) / 2, py0 + ph, fill=DIM)
                kx = (px0 + px1) / 2 + (px1 - px0) / 2 * pan / 100.0
                c.create_rectangle(kx - 3, py0 - 1, kx + 3, py0 + ph + 1, fill=TEXT, width=0)
                self.hits.append((px0 - 4, py0 - 6, px1 + 4, py0 + ph + 6, "pan", "pan%d" % n))
                # кнопки 2×2: сверху ST/L/R и FLT, снизу M и S
                bw = (ew * 0.80 - bgap) / 2.0
                split = chm in (1, 2)
                bx = ex0 + ew * 0.10
                fx = bx + bw + bgap
                c.create_rectangle(bx, by0, bx + bw, by0 + bh, fill="#3a2a5a" if split else "#262626", width=0)
                self._text(bx + bw / 2, by0 + bh / 2, ("ST", "L", "R")[chm if split else 0], bw * 0.88, bh * 0.7,
                           PURPLE if split else "#b0b0b0")
                self.hits.append((bx, by0, bx + bw, by0 + bh, "chm", "chm%d" % n))
                flt_on = fltm != 0
                c.create_rectangle(fx, by0, fx + bw, by0 + bh, fill="#1a3e54" if flt_on else "#262626", width=0)
                self._text(fx + bw / 2, by0 + bh / 2, "FLT", bw * 0.88, bh * 0.7, FLT_CYAN if flt_on else "#b0b0b0")
                self.hits.append((fx, by0, fx + bw, by0 + bh, "flt_open", i))
                mfill = (GRAY if blink else mix(col, BG, 0.4)) if mpend else (GRAY if tr["muted"] else mix(col, BG, 0.4))
                c.create_rectangle(bx, by1, bx + bw, by1 + bh, fill=mfill, width=0)
                self._text(bx + bw / 2, by1 + bh / 2, "M", bw * 0.8, bh * 0.74, TEXT)
                self.hits.append((bx, by1, bx + bw, by1 + bh, "mute", i + 1))
                sfill = ("#ffd23a" if blink else "#262626") if spend else ("#ffd23a" if tr["solo"] else "#262626")
                stcol = BG if (tr["solo"] or (spend and blink)) else "#b0b0b0"
                c.create_rectangle(fx, by1, fx + bw, by1 + bh, fill=sfill, width=0)
                self._text(fx + bw / 2, by1 + bh / 2, "S", bw * 0.8, bh * 0.74, stcol)
                self.hits.append((fx, by1, fx + bw, by1 + bh, "solo", i + 1))
                self._text(mid, y1 - lab_h / 2 - 2, "-\u221e" if db <= MIN_DB else "%+.1f" % db, ew * 0.8, lab_h,
                           DIM, bold=False)
            # фейдер: индикатор пика и ручка уровня
            pk = float(m.get("o_pk%d" % (i + 1), 0.0))
            self._fader(geo, "mix%d" % i, mid, fy0, fy1, ew, db, pk, None, "lev%d" % n)
            # круг позиции с номером — каждый кадр
            c.section("mixp%d" % i)
            hw = min(cw * 0.45, max(r * 1.8, 22))  # касание круга — активная дорожка (этап 7б)
            self.hits.append((mid - hw, y0, mid + hw, py0 - 6, "tsel", i + 1))
            self._pie(mid, y0 + r + 3, r, col, tr["pos"] if has_loop else 0.0, empty=not has_loop)
            self._text(mid, y0 + r + 3, str(i + 1), r * 1.3, r * 1.3, TEXT if has_loop else col)
        # справа: Master с ограничителем
        sx0 = x1 - side_w
        mid = sx0 + side_w / 2.0
        top_h = max(14, hh * 0.09)
        lim = self._zval("limiter") == 1
        mdb = self._zfloat("mst_db")
        if not c.section("mixside", (geo, lim, round(mdb, 1))):
            c.create_line(sx0 - 3, y0, sx0 - 3, y1, fill="#2a2a2a", width=1)
            self._text(mid, y0 + top_h / 2 + 2, "MASTER", side_w * 0.9, top_h * 0.8, TEXT)
            ly0 = y0 + top_h + 6
            c.create_rectangle(mid - side_w * 0.4, ly0, mid + side_w * 0.4, ly0 + top_h,
                               fill="#2a3a20" if lim else "#262626", width=0)
            self._text(mid, ly0 + top_h / 2, "LIM", side_w * 0.7, top_h * 0.7, GREEN if lim else DIM)
            self.hits.append((mid - side_w * 0.4, ly0, mid + side_w * 0.4, ly0 + top_h, "lim", None))
            self._text(mid, y1 - lab_h / 2 - 2, "-\u221e" if mdb <= MIN_DB else "%+.1f" % mdb, side_w * 0.9,
                       lab_h, DIM, bold=False)
        self._fader(geo, "mst_db", mid, y0 + top_h * 2 + 14, y1 - lab_h - 4, side_w, mdb,
                    float(m.get("o_mpk_l", 0.0)), float(m.get("o_mpk_r", 0.0)), "mst_db")

    def _fader(self, geo, name, mid, fy0, fy1, cw, db, pk_l, pk_r, sym):
        """Сдвоенная шкала сегментов (горит по пику) и белая ручка уровня; тянется пальцем.
        Шкала — свой раздел: перерисовывается, только когда меняется число горящих сегментов."""
        c = self.cv
        fw = cw * 0.11
        n = max(6, int((fy1 - fy0) / 8))
        seg = (fy1 - fy0) / n
        sides = ((-1, pk_l), (1, pk_r if pk_r is not None else pk_l))
        lits = tuple(int(round(lin_to_frac(pk) * n)) if pk is not None else 0 for _, pk in sides)
        # фон столбиков, до трёх цветных полос по уровню (зелёная, жёлтая, красная зоны) и маска
        # промежутков между сегментами: на кадр меняются только полосы
        zones = (0, int(0.78 * n), int(0.92 * n), n)
        if not c.section(name + "m0", (geo, n)):
            for side, _ in sides:
                fx = mid + side * fw * 0.9
                c.create_rectangle(fx - fw / 2, fy1 - (n - 1) * seg - seg * 0.55, fx + fw / 2, fy1, fill="#1e1e1e",
                                   width=0)
        if not c.section(name + "m1", (geo, lits)):
            for (side, _), lit in zip(sides, lits):
                fx = mid + side * fw * 0.9
                for k in range(3):
                    a_, b_ = zones[k], min(lit, zones[k + 1])
                    if b_ > a_:
                        c.create_rectangle(fx - fw / 2, fy1 - (b_ - 1) * seg - seg * 0.55, fx + fw / 2,
                                           fy1 - a_ * seg, fill=METER_ON[k], width=0, state="normal")
                    else:
                        c.create_rectangle(fx - fw / 2, fy1, fx + fw / 2, fy1, fill=METER_ON[k], width=0,
                                           state="hidden")
        if not c.section(name + "m2", (geo, n)):
            for side, _ in sides:
                fx = mid + side * fw * 0.9
                for j in range(n - 1):
                    sy = fy1 - j * seg
                    c.create_rectangle(fx - fw / 2 - 1, sy - seg, fx + fw / 2 + 1, sy - seg * 0.55, fill=BG, width=0)
        if c.section(name + "k", (geo, round(db, 2))):
            return
        # метка 0 дБ
        z = fy1 - (fy1 - fy0) * 0.75
        c.create_line(mid - cw * 0.3, z, mid - cw * 0.22, z, fill=DIM)
        ky = fy1 - (fy1 - fy0) * db_to_frac(db)
        kh = max(5, min(9, (fy1 - fy0) * 0.04))
        c.create_rectangle(mid - cw * 0.2, ky - kh, mid + cw * 0.2, ky + kh, fill=TEXT, width=0)
        self.hits.append((mid - cw * 0.35, fy0 - kh, mid + cw * 0.35, fy1 + kh, "fader", sym))

    def _speed_view(self, st, x0, y0, x1, y1):
        """Скорость дорожки как у ленты (0,25–2×) и сдвиг высоты без смены темпа (±12 полутонов):
        сверху значения (двойной тап — сброс), под ними два ползунка, внизу кнопки."""
        c = self.cv
        c.section("speed")
        slot = self.speed_slot
        n = st["part"] * st["n"] + slot + 1
        sym = "spd%d" % n
        psym = "pit%d" % n
        snap = self._zval("spd_snap")
        sp = speed_snap(self._zfloat(sym, 1.0), snap)
        st_val = 12.0 * math.log2(sp) if sp > 0 else 0.0
        pt = self._zfloat(psym, 0.0)
        tr = st["tracks"][slot]
        w, hh = x1 - x0, y1 - y0
        pad = max(10, w * 0.04)
        # значения: скорость слева, высота справа
        vh = hh * 0.2
        col = ORANGE if abs(sp - 1.0) > 1e-3 else TEXT
        pcol = ORANGE if abs(pt) > 1e-3 else TEXT
        self._text(x0 + w * 0.2, y0 + vh / 2 + 4, "%.2f×" % sp, w * 0.3, vh, col)
        self._text(x0 + w * 0.42, y0 + vh * 0.32 + 4, "%+.1f st" % st_val, w * 0.12, vh * 0.4, DIM, bold=False)
        if abs(tr["espeed"] - tr["speed"]) > 1e-3:  # следование темпу поверх ручной
            self._text(x0 + w * 0.42, y0 + vh * 0.78 + 4, "tempo %.3f×" % tr["espeed"], w * 0.12, vh * 0.32, DIM,
                       bold=False)
        self.hits.append((x0, y0, x0 + w * 0.5, y0 + vh + 8, "sval", slot + 1))
        pmsg = PSTAT_MSG.get(st.get("pstat", 0))
        self._text(x0 + w * 0.56, y0 + vh * 0.32 + 4, "PITCH", w * 0.08, vh * 0.4, DIM, bold=False)
        self._text(x0 + w * 0.78, y0 + vh / 2 + 4, pitch_label(pt) + " st", w * 0.3, vh, pcol)
        self.hits.append((x0 + w * 0.5, y0, x1, y0 + vh + 8, "pval", slot + 1))
        sx0, sx1 = x0 + pad, x1 - pad
        lab_h = max(10, hh * 0.07)

        def ticks(sy, lo, hi, major, label):
            c.create_line(sx0, sy, sx1, sy, fill="#3a3a3a", width=4)
            for v in range(int(lo), int(hi) + 1):
                x = sx0 + (sx1 - sx0) * (v - lo) / (hi - lo)
                big = v % major == 0
                th = hh * (0.06 if big else 0.025)
                c.create_line(x, sy - th, x, sy + th, fill="#b0b0b0" if big else "#4a4a4a", width=2 if big else 1)
                if big:  # крайние подписи — внутрь от края
                    anc = "w" if v == int(lo) else ("e" if v == int(hi) else "center")
                    lx = x - 4 if anc == "w" else (x + 4 if anc == "e" else x)
                    self._text(lx, sy + th + lab_h * 0.7, label(v), (sx1 - sx0) / 7.0, lab_h, DIM, anc, bold=False)

        def knob(sy, frac, colr):
            kx = sx0 + (sx1 - sx0) * max(0.0, min(1.0, frac))
            kh = hh * 0.07
            c.create_rectangle(kx - 7, sy - kh, kx + 7, sy + kh, fill=colr, width=0)

        # скорость: полутона, подписи на октавах
        sy = y0 + vh + hh * 0.13
        ticks(sy, SPEED_MIN_ST, SPEED_MAX_ST, 12, lambda v: "%g×" % (2.0 ** (v / 12.0)))
        knob(sy, (st_val - SPEED_MIN_ST) / (SPEED_MAX_ST - SPEED_MIN_ST), col)
        self.hits.append((sx0 - 10, sy - hh * 0.1, sx1 + 10, sy + hh * 0.1, "sslider", sym))
        # высота: полутона, подписи через 6
        py = sy + hh * 0.27
        ticks(py, -PITCH_MAX, PITCH_MAX, 6, lambda v: "%+d" % v if v else "0")
        knob(py, (pt + PITCH_MAX) / (2 * PITCH_MAX), pcol)
        if pmsg:  # перегрузка или Stretch недоступен: над ползунком высоты
            self._text(x0 + w / 2, py - hh * 0.1, pmsg[0], w * 0.5, hh * 0.05, pmsg[1])
        self.hits.append((sx0 - 10, py - hh * 0.1, sx1 + 10, py + hh * 0.1, "pslider", psym))
        # кнопки: 1×, высота 0, BAKE (запечь сдвиг в буфер), привязка, плавный ход
        by0 = y1 - hh * 0.2
        bh = hh * 0.18
        gap = max(5, w * 0.015)
        can_bake = abs(pt) > 0.01 and tr["state"] == ST_PLAY and tr["len"] > 0
        buttons = [("1×", "sreset", slot + 1, GREEN),
                   ("PITCH 0", "preset", slot + 1, GREEN),
                   ("BAKE", "tpbake", slot + 1, ORANGE if can_bake else DIM),
                   ("SNAP: " + SNAP_NAMES[snap % 3], "snap", None, TEXT),
                   ("GLIDE %d" % self._zval("spd_glide"), "sglide", None, TEXT)]
        bw = (w - 2 * pad - (len(buttons) - 1) * gap) / float(len(buttons))
        for k, (label, kind, arg, colr) in enumerate(buttons):
            bx = x0 + pad + k * (bw + gap)
            c.create_rectangle(bx, by0, bx + bw, by0 + bh, fill="#202020", width=0)
            self._text(bx + bw / 2, by0 + bh / 2, label, bw * 0.9, bh * 0.58, colr)
            if kind != "tpbake" or can_bake:
                self.hits.append((bx, by0, bx + bw, by0 + bh, kind, arg))

    def _filter_view(self, st, x0, y0, x1, y1):
        """Окно фильтра дорожки: три независимые секции HP, LP и BP (все три могут быть включены
        одновременно). Слева кнопка вкл/выкл секции, справа ползунки частоты, Q и (для BP) Mix.
        Двойной тап по ползунку — сброс в значение по умолчанию; движение ползунка включает секцию."""
        c = self.cv
        c.section("filter")
        slot = self.filter_slot
        n = st["part"] * st["n"] + slot + 1
        msym = "fltm%d" % n
        mask = self._zval(msym)
        hp_hz = self._zfloat("fhpf%d" % n, 20.0)
        hp_q = self._zfloat("fhpq%d" % n, 0.707)
        lp_hz = self._zfloat("flpf%d" % n, 20000.0)
        lp_q = self._zfloat("flpq%d" % n, 0.707)
        bp_hz = self._zfloat("fbpf%d" % n, 1000.0)
        bp_q = self._zfloat("fbpq%d" % n, 1.5)
        bp_mix = self._zval("fbpm%d" % n)
        w, hh = x1 - x0, y1 - y0
        pad = max(8, w * 0.025)
        gap = max(6, hh * 0.03)
        bot_h = max(26, hh * 0.16)
        row_h = (hh - bot_h - gap * 4) / 3.0
        btn_w = max(54, w * 0.14)
        sl_x0 = x0 + pad + btn_w + gap
        sl_w = x1 - pad - sl_x0

        def draw_slider(sx0, sy0, sx1, sy1, label, frac, col, on, arg):
            c.create_rectangle(sx0, sy0, sx1, sy1, fill="#1a1a1a", outline="#323232", width=1)
            f = max(0.0, min(1.0, frac))
            fx = sx0 + 8 + (sx1 - sx0 - 16) * f
            fill_c = mix(col, BG, 0.65) if on else "#252525"
            c.create_rectangle(sx0 + 1, sy0 + 1, fx, sy1 - 1, fill=fill_c, width=0)
            c.create_rectangle(fx - 3, sy0 + 2, fx + 3, sy1 - 2, fill=col if on else "#6a6a6a", width=0)
            self._text((sx0 + sx1) / 2, (sy0 + sy1) / 2, label, (sx1 - sx0) * 0.9, (sy1 - sy0) * 0.56,
                       TEXT if on else DIM, bold=on)
            self.hits.append((sx0, sy0, sx1, sy1, "flt_sl", arg))

        rows = [
            ("HP", FLT_HP_BIT, FLT_CYAN, [
                ("FREQ " + fmt_hz(hp_hz), log_to_frac(hp_hz, 20.0, 8000.0), 0.66,
                 ("fhpf%d" % n, msym, FLT_HP_BIT, "hz", 20.0, 8000.0, 20.0)),
                ("Q %.2f" % hp_q, log_to_frac(hp_q, 0.5, 10.0), 0.34,
                 ("fhpq%d" % n, msym, FLT_HP_BIT, "q", 0.5, 10.0, 0.707)),
            ]),
            ("LP", FLT_LP_BIT, ORANGE, [
                ("FREQ " + fmt_hz(lp_hz), log_to_frac(lp_hz, 120.0, 20000.0), 0.66,
                 ("flpf%d" % n, msym, FLT_LP_BIT, "hz", 120.0, 20000.0, 20000.0)),
                ("Q %.2f" % lp_q, log_to_frac(lp_q, 0.5, 10.0), 0.34,
                 ("flpq%d" % n, msym, FLT_LP_BIT, "q", 0.5, 10.0, 0.707)),
            ]),
            ("BP", FLT_BP_BIT, PURPLE, [
                ("FREQ " + fmt_hz(bp_hz), log_to_frac(bp_hz, 80.0, 12000.0), 0.44,
                 ("fbpf%d" % n, msym, FLT_BP_BIT, "hz", 80.0, 12000.0, 1000.0)),
                ("Q %.2f" % bp_q, log_to_frac(bp_q, 0.5, 10.0), 0.28,
                 ("fbpq%d" % n, msym, FLT_BP_BIT, "q", 0.5, 10.0, 1.5)),
                ("MIX %d%%" % bp_mix, bp_mix / 100.0, 0.28,
                 ("fbpm%d" % n, msym, FLT_BP_BIT, "mix", 0, 100, 100)),
            ]),
        ]

        for idx, (name, bit, col, sliders) in enumerate(rows):
            ry0 = y0 + gap + idx * (row_h + gap)
            ry1 = ry0 + row_h
            on = bool(mask & bit)
            bx0, bx1 = x0 + pad, x0 + pad + btn_w
            c.create_rectangle(bx0, ry0, bx1, ry1, fill=mix(col, BG, 0.55) if on else "#222222",
                               outline=col if on else "#3a3a3a", width=2 if on else 1)
            self._text((bx0 + bx1) / 2, (ry0 + ry1) / 2, name, btn_w * 0.8, row_h * 0.55,
                       TEXT if on else "#8a8a8a")
            self.hits.append((bx0, ry0, bx1, ry1, "flt_tog", (msym, bit)))
            cx = sl_x0
            sgap = max(5, w * 0.012)
            avail = sl_w - sgap * (len(sliders) - 1)
            for label, frac, share, arg in sliders:
                sw = avail * share
                draw_slider(cx, ry0, cx + sw, ry1, label, frac, col, on, arg)
                cx += sw + sgap

        # нижний ряд кнопок: BYPASS ALL и RESET
        by0 = y1 - bot_h
        by1 = y1 - 2
        bw = (w - 2 * pad - gap) / 2.0
        any_on = mask != 0
        c.create_rectangle(x0 + pad, by0, x0 + pad + bw, by1, fill="#202020", width=0)
        self._text(x0 + pad + bw / 2, (by0 + by1) / 2, "BYPASS ALL", bw * 0.9, bot_h * 0.55,
                   ORANGE if any_on else DIM)
        if any_on:
            self.hits.append((x0 + pad, by0, x0 + pad + bw, by1, "flt_bypass", msym))
        rx0 = x0 + pad + bw + gap
        c.create_rectangle(rx0, by0, rx0 + bw, by1, fill="#202020", width=0)
        self._text(rx0 + bw / 2, (by0 + by1) / 2, "RESET", bw * 0.9, bot_h * 0.55, GREEN)
        self.hits.append((rx0, by0, rx0 + bw, by1, "flt_reset", slot + 1))

    def _trim_view(self, st, x0, y0, x1, y1):
        """Окно редактирования начала и конца лупа (по долгому тапу на треке):
        сверху START / LEN / END, в центре крупная волна с маркерами S/E и кривыми FADE IN/OUT,
        под волной ползунки FADE IN и FADE OUT (двойной тап — 0), внизу RESET / SNAP / ZOOM / ×2 / CROP."""
        c = self.cv
        slot = self.trim_slot
        tr = st["tracks"][slot]
        trk_num = st["part"] * st["n"] + slot + 1
        ta, tb = tr["trim_a"], tr["trim_b"]
        tfi, tfo = tr["trim_fi"], tr["trim_fo"]
        ln = tr["len"]
        w, hh = x1 - x0, y1 - y0
        pad = max(10, w * 0.03)
        wx0, wx1 = x0 + pad, x1 - pad
        bw = wx1 - wx0
        vh = hh * 0.14
        fh_bar = hh * 0.15
        bh = hh * 0.15
        wy0 = y0 + vh + 4
        wy1 = y1 - bh - fh_bar - 16
        cy = (wy0 + wy1) / 2.0
        active = slot == st["track"]
        color = track_color(tr["state"], tr["muted"], tr["reversed"], active)
        beats_per_s = st["bpm"] / 60.0 if st["bpm"] > 0 else 2.0
        ratio = (tr["speed"] / tr["espeed"]) if (tr["espeed"] > 1e-3 and tr["speed"] > 1e-3) else 1.0
        beats = ln * beats_per_s * ratio if st["quantize"] else 0.0
        trimmed = ta > 0.001 or tb < 0.999
        faded = tfi > 0.001 or tfo > 0.001
        d = self._read_peaks(slot)

        if self.trim_zoom and trimmed:
            zpad = max(0.03, (tb - ta) * 0.15)
            v0, v1 = max(0.0, ta - zpad), min(1.0, tb + zpad)
        else:
            v0, v1 = 0.0, 1.0
        vspan = max(1e-4, v1 - v0)

        def to_x(frac):
            return wx0 + bw * (frac - v0) / vspan

        def fmt_t(frac):
            sec = ln * frac
            return "%.2f s" % sec

        def fmt_fade(frac):
            ms = ln * (tb - ta) * frac * 1000.0
            if frac <= 0.001 or ms < 1.0:
                return "OFF"
            return "%d ms" % int(round(ms)) if ms < 1000.0 else "%.2f s" % (ms / 1000.0)

        snap_names = ("FREE", "BEAT", "BAR")
        snap_idx = self.trim_snap if st["quantize"] else 0
        mzones = tr["mzones"]
        has_mutes = any(mz is not None for mz in mzones)
        key = (x0, y0, x1, y1, slot, trk_num, color, round(ta, 4), round(tb, 4),
               round(tfi, 4), round(tfo, 4), round(ln, 3), self.trim_zoom, self.trim_mute_mode, mzones,
               st["quantize"], st["bpm"], st["bpb"], round(ratio, 3), snap_idx,
               (d["seq"], d["live"]) if d else None)
        if not c.section("trim", key):
            # верхняя строка: START | LEN | END | кнопка M (режим мьют-областей)
            mw = max(38, vh * 1.15)
            mx0, mx1 = wx1 - mw, wx1
            my0, my1 = y0 + 2, y0 + vh - 2
            end_x = mx0 - 10
            ty_lab = y0 + vh * 0.25
            ty_val = y0 + vh * 0.72
            self._text(wx0, ty_lab, "START", bw * 0.22, vh * 0.36, DIM, "w", bold=False)
            self._text(wx0, ty_val, fmt_t(ta), bw * 0.24, vh * 0.56, GREEN if ta > 0.001 else TEXT, "w")
            mid_x = (wx0 + end_x) / 2.0
            self._text(mid_x, ty_lab, "LOOP LEN", bw * 0.28, vh * 0.36, DIM, bold=False)
            self._text(mid_x, ty_val, fmt_t(tb - ta), bw * 0.30, vh * 0.56, ORANGE if trimmed else TEXT)
            self._text(end_x, ty_lab, "END", bw * 0.22, vh * 0.36, DIM, "e", bold=False)
            self._text(end_x, ty_val, fmt_t(tb), bw * 0.24, vh * 0.56, RED if tb < 0.999 else TEXT, "e")
            m_fill = ORANGE if self.trim_mute_mode else TAB
            m_out = ORANGE if (self.trim_mute_mode or has_mutes) else "#4a4a4a"
            m_txt = BG if self.trim_mute_mode else (ORANGE if has_mutes else TEXT)
            c.create_rectangle(mx0, my0, mx1, my1, fill=m_fill, outline=m_out, width=2)
            self._text((mx0 + mx1) / 2, (my0 + my1) / 2, "M", mw * 0.7, (my1 - my0) * 0.65, m_txt)
            self.hits.append((mx0 - 4, y0, wx1 + pad, y0 + vh, "tmute_mode", None))

            # рамка и волна (с учётом зума [v0, v1] и мьют-областей)
            c.create_rectangle(wx0, wy0, wx1, wy1, fill="#0c0c0c",
                               outline=ORANGE if self.trim_mute_mode else "#2a2a2a",
                               width=2 if self.trim_mute_mode else 1)
            self._waves(slot, wx0, wx1, cy, (wy1 - wy0) * 0.48, color, ta, tb,
                        cache_key=("trim", slot), v0=v0, v1=v1, mzones=mzones)
            if st["quantize"] and beats > 0:
                nb = int(round(beats))
                if 0 < nb <= 64:
                    for b in range(1, nb):
                        fb = b / beats
                        if fb < v0 or fb > v1:
                            continue
                        x = to_x(fb)
                        bar_line = b % st["bpb"] == 0
                        in_t = ta <= fb <= tb
                        lcol = ("#888888" if in_t else "#383838") if bar_line else (
                            "#2e2e2e" if in_t else "#1a1a1a")
                        c.create_line(x, wy0 + 2, x, wy1 - 2, fill=lcol, width=2 if bar_line else 1)

            # маркер START (линия и верхний флажок S вправо)
            xa = max(wx0, min(wx1, to_x(ta)))
            xb = max(wx0, min(wx1, to_x(tb)))
            # кривые Fade In / Fade Out поверх волны
            if tfi > 0.001:
                xfi = max(xa, min(xb, to_x(ta + (tb - ta) * tfi)))
                c.create_polygon(xa, wy0 + 1, xfi, wy0 + 1, xa, wy1 - 1, fill=mix(GREEN, BG, 0.72), outline="")
                c.create_line(xa, wy1 - 1, xfi, wy0 + 1, fill=GREEN, width=2)
            if tfo > 0.001:
                xfo = max(xa, min(xb, to_x(tb - (tb - ta) * tfo)))
                c.create_polygon(xfo, wy0 + 1, xb, wy0 + 1, xb, wy1 - 1, fill=mix(RED, BG, 0.72), outline="")
                c.create_line(xfo, wy0 + 1, xb, wy1 - 1, fill=RED, width=2)

            fw = max(24, min(36, bw * 0.045))
            fh = max(18, min(26, (wy1 - wy0) * 0.18))
            c.create_line(xa, wy0, xa, wy1, fill=GREEN, width=3)
            sx1 = min(wx1, xa + fw)
            sx0 = sx1 - fw
            c.create_rectangle(sx0, wy0, sx1, wy0 + fh, fill=GREEN, width=0)
            self._text((sx0 + sx1) / 2, wy0 + fh / 2, "S", fw * 0.7, fh * 0.75, BG)

            # маркер END (линия и нижний флажок E влево)
            c.create_line(xb, wy0, xb, wy1, fill=RED, width=3)
            ex0 = max(wx0, xb - fw)
            ex1 = ex0 + fw
            c.create_rectangle(ex0, wy1 - fh, ex1, wy1, fill=RED, width=0)
            self._text((ex0 + ex1) / 2, wy1 - fh / 2, "E", fw * 0.7, fh * 0.75, TEXT)

            # границы мьют-областей поверх волны
            mz_col = ORANGE if self.trim_mute_mode else "#9a5020"
            mz_w = 3 if self.trim_mute_mode else 2
            for mz in mzones:
                if not mz:
                    continue
                za, zb = mz
                if zb < v0 or za > v1:
                    continue
                xza = max(wx0, min(wx1, to_x(za)))
                xzb = max(wx0, min(wx1, to_x(zb)))
                if xzb - xza < 2:
                    continue
                c.create_line(xza, wy0 + 1, xza, wy1 - 1, fill=mz_col, width=mz_w)
                c.create_line(xzb, wy0 + 1, xzb, wy1 - 1, fill=mz_col, width=mz_w)
                c.create_line(xza, wy0 + 2, xzb, wy0 + 2, fill=mz_col, width=2)
                c.create_line(xza, wy1 - 2, xzb, wy1 - 2, fill=mz_col, width=2)
                if xzb - xza >= 20:
                    self._text((xza + xzb) / 2, cy, "M", min(24, (xzb - xza) * 0.6), (wy1 - wy0) * 0.24, mz_col)

            self.hits.append((wx0 - 16, wy0 - 10, wx1 + 16, wy1 + 10, "trimwave",
                              (slot, trk_num, wx0, wx1, wy0, wy1, ta, tb, beats, st["bpb"], st["quantize"], ln, v0, v1)))

            # полоса ползунков FADE IN и FADE OUT под волной (двойной тап — сброс в 0)
            fy0 = wy1 + 6
            fy1 = fy0 + fh_bar
            fgap = max(8, w * 0.02)
            fsw = (bw - fgap) / 2.0
            for k, (flab, fval, fcol, fkind, fsym) in enumerate([
                ("FADE IN", tfi, GREEN, "tfi", "tfi%d" % trk_num),
                ("FADE OUT", tfo, RED, "tfo", "tfo%d" % trk_num),
            ]):
                fx0 = wx0 + k * (fsw + fgap)
                fx1 = fx0 + fsw
                c.create_rectangle(fx0, fy0, fx1, fy1, fill="#161616", outline="#2a2a2a", width=1)
                frac = min(1.0, max(0.0, fval / 0.5))
                if frac > 0.002:
                    c.create_rectangle(fx0 + 1, fy0 + 1, fx0 + 1 + (fsw - 2) * frac, fy1 - 1,
                                       fill=mix(fcol, BG, 0.58), width=0)
                kx = fx0 + 6 + (fsw - 12) * frac
                c.create_rectangle(kx - 3, fy0 + 2, kx + 3, fy1 - 2,
                                   fill=fcol if fval > 0.001 else "#6a6a6a", width=0)
                self._text(fx0 + 8, (fy0 + fy1) / 2, flab, fsw * 0.45, fh_bar * 0.52,
                           TEXT if fval > 0.001 else DIM, "w")
                self._text(fx1 - 8, (fy0 + fy1) / 2, fmt_fade(fval), fsw * 0.42, fh_bar * 0.52,
                           fcol if fval > 0.001 else DIM, "e")
                self.hits.append((fx0, fy0, fx1, fy1, fkind, fsym))

            # нижние кнопки: RESET (или CLR MUTE в режиме M), SNAP, ZOOM, ×2, CROP
            by0 = y1 - bh - 2
            gap = max(5, w * 0.014)
            can_crop = (trimmed or faded or has_mutes) and tr["state"] == ST_PLAY
            can_mul = tr["state"] == ST_PLAY
            first_btn = (("CLR MUTE", "mclear", slot, ORANGE if has_mutes else DIM)
                         if self.trim_mute_mode else
                         ("RESET", "treset", trk_num, GREEN if (trimmed or faded) else DIM))
            buttons = [
                first_btn,
                ("SNAP: " + snap_names[snap_idx], "tsnap", None, TEXT if st["quantize"] else DIM),
                ("ZOOM", "tzoom", None, GREEN if (self.trim_zoom and trimmed) else (TEXT if trimmed else DIM)),
                ("×2", "tmul", slot + 1, TEXT if can_mul else DIM),
                ("CROP", "tcrop", slot + 1, ORANGE if can_crop else DIM),
            ]
            btn_w = (bw - gap * (len(buttons) - 1)) / float(len(buttons))
            for k, (label, kind, arg, colr) in enumerate(buttons):
                bx = wx0 + k * (btn_w + gap)
                bfill = mix(GREEN, BG, 0.65) if (kind == "tzoom" and self.trim_zoom and trimmed) else "#202020"
                c.create_rectangle(bx, by0, bx + btn_w, by0 + bh, fill=bfill, width=0)
                self._text(bx + btn_w / 2, by0 + bh / 2, label, btn_w * 0.9, bh * 0.56, colr)
                if (kind == "tcrop" and not can_crop) or (kind == "tmul" and not can_mul) or (kind == "tzoom" and not trimmed):
                    continue
                self.hits.append((bx, by0, bx + btn_w, by0 + bh, kind, arg))

        # подвижная линия позиции — отдельный раздел каждый кадр
        c.section("trimp")
        p = tr["pos"]
        if v0 <= p <= v1:
            px = to_x(p)
            c.create_line(px, wy0 + 2, px, wy1 - 2, fill=TEXT, width=2)
            c.create_oval(px - 3, wy0 + 1, px + 3, wy0 + 7, fill=TEXT, width=0)

    def _settings(self, x0, y0, x1, y1):
        """Настройки одной колонкой с разделами: выбор из 2-4 вариантов — сегменты, времена и длины —
        ползунки. Не влезает — прокрутка пальцем, справа полоса прокрутки."""
        c = self.cv
        c.section("settings")
        w, vh = x1 - x0, y1 - y0
        rh = int(min(max(vh * 0.15, 26), 54))      # строка
        hdr = int(rh * 0.62)                        # заголовок раздела
        pad = max(8, int(w * 0.02))
        sb_w = 4
        lab_x = x0 + pad + rh * 0.22
        cx0 = x0 + pad + w * 0.30                   # начало переключателя или ползунка
        cx1 = x1 - pad - sb_w - 4
        n = getattr(self, "cur_n", 4)
        # длины — только дорожкам текущей сетки
        sections = [(title, [it for it in items if not (it[1].startswith("len") and int(it[1][3:]) > n)])
                    for title, items in SETTINGS]
        total = sum(hdr + len(items) * rh for _, items in sections) + rh * 0.3
        self.s_max = max(0.0, total - vh)
        self.s_scroll = max(0.0, min(self.s_max, self.s_scroll))

        def visible(a, b):  # надписи только у строк, видных целиком: наполовину скрытых не читают
            return a >= y0 - 1 and b <= y1 + 1

        def hit(hx0, hy0, hx1, hy1, what, arg):
            hy0, hy1 = max(hy0, y0), min(hy1, y1)
            if hy1 - hy0 > 4:
                self.hits.append((hx0, hy0, hx1, hy1, what, arg))

        y = y0 - self.s_scroll
        now = time.monotonic()
        confirm = self.grid_confirm if self.grid_confirm and now < self.grid_confirm[2] else None
        for title, items in sections:
            if y + hdr > y0 and y < y1:
                ty = y + hdr * 0.58
                if visible(y, y + hdr):
                    f = self._fit(title, w * 0.4, hdr * 0.62, True)
                    if f is not None:
                        c.create_text(x0 + pad, ty, text=title, fill="#7d7d7d", anchor="w", font=f)
                        tx = x0 + pad + f.measure(title) + pad
                        c.create_line(tx, ty, cx1, ty, fill="#262626", width=1)
            y += hdr
            for item in items:
                ry0, ry1 = y, y + rh
                y += rh
                if ry1 <= y0 or ry0 >= y1:
                    continue
                kind, sym, label = item[:3]
                cy = (ry0 + ry1) / 2
                ih = rh * 0.68                      # высота переключателя и ползунка
                full = visible(ry0, ry1)
                if kind == "export":
                    if full:
                        self._text(lab_x, cy, label, cx0 - lab_x - pad, ih * 0.62, "#d8d8d8", "w")
                    sg = 6
                    cw = cx1 - cx0 - sg
                    bw1 = cw * 0.52
                    bw2 = cw - bw1
                    busy = bool(self.export_pending_dir) or self.sess_code in (1, 7)
                    efill, eedge, etxt = (mix(ORANGE, BG, 0.45), ORANGE, "EXPORTING...") if busy else (
                        mix(GREEN, BG, 0.5), GREEN, "EXPORT")
                    c.create_rectangle(cx0, cy - ih / 2, cx0 + bw1, cy + ih / 2, fill=efill, outline=eedge, width=1)
                    if full:
                        self._text(cx0 + bw1 / 2, cy, etxt, bw1 * 0.9, ih * 0.6, TEXT)
                    hit(cx0, ry0, cx0 + bw1, ry1, "sexp", None)
                    bx2 = cx0 + bw1 + sg
                    cfill, cedge, ctcol, ctxt = (
                        (mix(GREEN, BG, 0.5), GREEN, TEXT, "+ CLIPPY: ON")
                        if self.export_clippy else ("#161616", "#2a2a2a", "#8a8a8a", "+ CLIPPY: OFF"))
                    c.create_rectangle(bx2, cy - ih / 2, bx2 + bw2, cy + ih / 2, fill=cfill, outline=cedge, width=1)
                    if full:
                        self._text(bx2 + bw2 / 2, cy, ctxt, bw2 * 0.9, ih * 0.58, ctcol)
                    hit(bx2, ry0, bx2 + bw2, ry1, "sclippy", None)
                    if ry1 < y1:
                        c.create_line(x0 + pad, ry1, cx1, ry1, fill="#141414", width=1)
                    continue
                v = self._zval(sym)
                if v != SETTING_DEFAULTS.get(sym, v):  # отличается от значения по умолчанию
                    r = max(2, rh * 0.07)
                    c.create_oval(x0 + pad - r, cy - r, x0 + pad + r, cy + r, fill=GREEN, width=0)
                if sym == "pool_mb":  # рядом с подписью — заполнение пула или «меняется»
                    mm = self.monitors or {}
                    if mm.get("o_pool_mb") is not None and int(mm.get("o_pool_mb", 0)) == 0:
                        label = "POOL ..."
                    else:
                        label = "POOL %d%%" % int(round(100 * float(mm.get("o_pool", 0.0))))
                if full:
                    self._text(lab_x, cy, label, cx0 - lab_x - pad, ih * 0.62, "#d8d8d8", "w")
                if sym not in CONFIRM_SYMS:
                    hit(x0, ry0, cx0, ry1, "sdef", sym)
                if kind == "seg":
                    names = item[3]
                    vals = item[4] if len(item) > 4 else list(range(len(names)))
                    v = min(range(len(vals)), key=lambda q: abs(vals[q] - v))  # номер выбранного варианта
                    n = len(names)
                    sg = 3
                    sw = (cx1 - cx0 - sg * (n - 1)) / n
                    for k, name in enumerate(names):
                        sx = cx0 + k * (sw + sg)
                        on = k == v
                        fill, edge, tcol = (mix(GREEN, BG, 0.5), GREEN, TEXT) if on else ("#161616", "#2a2a2a", "#8a8a8a")
                        if confirm and confirm[0] == sym and confirm[1] == k:  # ждёт второго касания: стереть всё
                            fill = RED if int(now * 4) % 2 == 0 else mix(RED, BG, 0.5)
                            edge, tcol, name = RED, TEXT, "CLEAR ALL?"
                        c.create_rectangle(sx, cy - ih / 2, sx + sw, cy + ih / 2, fill=fill, outline=edge, width=1)
                        if full:
                            self._text(sx + sw / 2, cy, name, sw * 0.88, ih * 0.6, tcol)
                        hit(sx, ry0, sx + sw, ry1, "sseg", (sym, k, vals[k]))
                else:
                    values, fmt = item[3], item[4]
                    n = len(values)
                    i = min(range(n), key=lambda k: abs(values[k] - v))
                    try:
                        text = fmt(v)
                    except Exception:
                        text = str(v)
                    val_w = (cx1 - cx0) * 0.24
                    kr = ih * 0.32                  # бегунок
                    tx0, tx1 = cx0 + kr, cx1 - val_w - kr - pad * 0.5
                    kx = tx0 + (tx1 - tx0) * i / max(1, n - 1)
                    th = max(3, ih * 0.12)
                    c.create_rectangle(tx0, cy - th / 2, tx1, cy + th / 2, fill="#2a2a2a", width=0)
                    c.create_rectangle(tx0, cy - th / 2, kx, cy + th / 2, fill=mix(GREEN, BG, 0.35), width=0)
                    if n <= 17:  # шаги видны точками
                        dr = max(1.5, th * 0.35)
                        for k in range(n):
                            dx = tx0 + (tx1 - tx0) * k / max(1, n - 1)
                            c.create_oval(dx - dr, cy + th + dr, dx + dr, cy + th + 3 * dr,
                                          fill="#4a4a4a" if k > i else "#7aa77f", width=0)
                    c.create_oval(kx - kr, cy - kr, kx + kr, cy + kr, fill=TEXT, outline=GREEN, width=2)
                    if full:
                        self._text(cx1, cy, text, val_w, ih * 0.62, TEXT, "e")
                    hit(cx0 - pad * 0.5, ry0, cx1, ry1, "ssl", (sym, values, tx0, tx1))
                if ry1 < y1:
                    c.create_line(x0 + pad, ry1, cx1, ry1, fill="#141414", width=1)
        # полоса прокрутки
        if self.s_max > 0:
            sx = x1 - pad / 2 - sb_w
            c.create_rectangle(sx, y0 + 2, sx + sb_w, y1 - 2, fill="#1a1a1a", width=0)
            th = max(16, (vh - 4) * vh / total)
            ty = y0 + 2 + (vh - 4 - th) * self.s_scroll / self.s_max
            c.create_rectangle(sx, ty, sx + sb_w, ty + th, fill="#6a6a6a", width=0)
        self.hits.append((x0, y0, x1, y1, "sbody", None))  # остальное поле — прокрутка

    def _tabs(self, st, x0, y0, x1, y1, now):
        """Три вкладки снизу, как у Aeros: парт, дорожка и что сделает следующее нажатие Rec."""
        c = self.cv
        gap = 4
        tw = (x1 - x0 - gap * 2) / 3.0
        if st["rec_next"] and st["pend"] >= 0:
            hint, hcol = "REC \u2192 PART %d" % (st["pend"] + 1), RED
        elif st.get("ps_pending") == 1:
            hint, hcol = "WAIT STOP", GRAY
        elif st.get("ps_pending") == 2:
            hint, hcol = "WAIT PLAY", BLUE
        elif now < self.action_until and st["act"]:
            hint, hcol = ACTIONS[st["act"]]
        else:
            hint, hcol = self._rec_hint(st)
        if self.trim_slot is not None:
            items = [("TRIM \u25b8", TEXT), ("TRACK %d" % (self.trim_slot + 1), GREEN), ("CLOSE", GREEN)]
        elif self.speed_slot is not None:
            items = [("SPEED \u25b8", TEXT), ("TRACK %d" % (self.speed_slot + 1), GREEN), ("CLOSE", GREEN)]
        elif self.filter_slot is not None:
            items = [("FILTER \u25b8", FLT_CYAN), ("TRACK %d" % (self.filter_slot + 1), GREEN), ("CLOSE", GREEN)]
        elif self.settings_open:
            if self.grid_confirm and now < self.grid_confirm[2]:
                mid_item = ("TAP AGAIN TO CLEAR", RED)
            else:
                mid_item = ("SWIPE \u2195 TO SCROLL" if self.s_max > 0 else "TAP TO CHANGE", DIM)
            items = [("SETTINGS", TEXT), mid_item, ("CLOSE", GREEN)]
        else:
            part_txt = "PART %d" % (st["part"] + 1)
            if st["pend"] >= 0:
                part_txt += " \u2192 %d" % (st["pend"] + 1)
            items = [(part_txt, GREEN),
                     ("TRACK %d" % (st["track"] + 1), GREEN),
                     (hint, hcol)]
        if c.section("tabs", (x0, y0, x1, y1, tuple(items), self.trim_slot, self.speed_slot, self.filter_slot,
                              self.settings_open)):
            return
        for k, (text, color) in enumerate(items):
            tx0 = x0 + k * (tw + gap)
            c.create_rectangle(tx0, y0, tx0 + tw, y1, fill=TAB, width=0)
            self._text(tx0 + tw / 2, (y0 + y1) / 2, text, tw * 0.9, (y1 - y0) * 0.78, color)
        if self.trim_slot is not None:
            self.hits.append((x0, y0, x0 + tw, y1, "mode_cycle", None))
            self.hits.append((x0 + (tw + gap), y0, x0 + 2 * tw + gap, y1, "tnext", None))
            self.hits.append((x0 + 2 * (tw + gap), y0, x1, y1, "tclose", None))
        elif self.speed_slot is not None:
            self.hits.append((x0, y0, x0 + tw, y1, "mode_cycle", None))
            self.hits.append((x0 + (tw + gap), y0, x0 + 2 * tw + gap, y1, "snext", None))
            self.hits.append((x0 + 2 * (tw + gap), y0, x1, y1, "sclose", None))
        elif self.filter_slot is not None:
            self.hits.append((x0, y0, x0 + tw, y1, "mode_cycle", None))
            self.hits.append((x0 + (tw + gap), y0, x0 + 2 * tw + gap, y1, "fnext", None))
            self.hits.append((x0 + 2 * (tw + gap), y0, x1, y1, "fclose", None))
        elif self.settings_open:
            self.hits.append((x0 + 2 * (tw + gap), y0, x1, y1, "gear", None))

    def _rec_hint(self, st):
        """Подсказка, что сделает педаль Rec на активной дорожке (как подписи педалей Aeros)."""
        s = st["tracks"][st["track"]]["state"]
        if s == ST_EMPTY:
            return "RECORD", RED
        if s == ST_ARMED:
            if st.get("count", 0) > 0:
                return "COUNT IN", RED
            # Free: взведённая без счёта ждёт сигнала (старт по порогу)
            return ("WAIT BAR", RED) if st["quantize"] else ("WAIT SIGNAL", RED)
        if s == ST_REC:
            return ("OVERDUB", ORANGE) if st["rop"] else ("PLAY", BLUE)
        if s == ST_PLAY:
            return "OVERDUB", ORANGE
        return "PLAY", BLUE
