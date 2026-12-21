#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Eka Pads widget for Zynthian: 4x4 pad grid,
# waveform inspector, Auto-Select syncing Zynthian's 4 physical encoders,
# and 8-scene 16-step sequencer with Overdub and M-VAVE SMC-PAD support.

import difflib
import json
import logging
import math
import os
import random
import re
import struct
import subprocess
import tempfile
import time
import tkinter
import tkinter.font
import urllib.parse

from zyngui import zynthian_gui_config
from zyngui import zynthian_widget_base

try:
    from zynlibs.zynseq import zynseq as zynseq_mod
except Exception:
    zynseq_mod = None

MULTI_INSTANCE = True

EP_PADS = 16
EP_SCENES = 8
EP_UI_SCENES = 5
EP_STEPS = 32
EP_STEPS_MIN = 4
EP_SCENE_SIZE = EP_PADS * EP_STEPS * 5 + EP_PADS * 2   # 2592 bytes
EP_SCENE_EXT_SIZE = EP_PADS * EP_STEPS * 5             # 2560 bytes (speed + aux1..4 p-locks)
EP_SHM_MAGIC = 0x45504144
EP_SHM_HDR_FMT = "<IIIiiiiiiiffiIiiiiiiiiiiiiiifIiiffif"
EP_SHM_HDR_SIZE = struct.calcsize(EP_SHM_HDR_FMT)      # 144 bytes
EP_PAD_FMT = "<ffffffiffffifiiiffffiiffiiiiiiiiffffffiiff"
EP_PAD_SIZE = struct.calcsize(EP_PAD_FMT)              # 168 bytes
EP_SHM_SIZE = EP_SHM_HDR_SIZE + EP_PADS * EP_PAD_SIZE + EP_SCENES * EP_SCENE_SIZE

# LV2 monitor transport page layout (matches eka_pads.c)
EP_VIEW_WORDS = 32
EP_VIEW_BYTES = EP_VIEW_WORDS * 3                      # 96 bytes per page
EP_VIEW_PAGE_HDR = 0                                   # 2 pages (144 bytes)
EP_VIEW_PAGE_PAD = 16                                  # 16 * 2 pages (160 bytes each)
EP_VIEW_PAGE_SCENE = 64                                # 8 * 27 pages (2592 bytes each)
EP_VIEW_PAGE_WAVE = 512                                # 16 * 6 pages (512 bytes each)
EP_VIEW_PAGE_SCENE_EXT = 640                           # 8 * 27 pages (2560 bytes ext p-locks each)
EP_SCENE_PAGES = 27
EP_WAVE_PAGES = 6
EP_VIEW_DATA_SYMS = tuple("out_view_d%d" % i for i in range(EP_VIEW_WORDS))

AUDIO_EXTS = (".wav", ".flac", ".aiff", ".aif", ".ogg", ".mp3")
PLAY_MODE_NAMES = ("16L", "Chrm", "16Vl", "16Fl")
PLAY_MODE_LABELS = ("Norm", "Chrm", "16Vl", "16Fl")
REPEAT_DIV_NAMES = ("Rpt", "1/8", "1/16", "16T", "1/32")
REPEAT_DIV_LABELS = ("Off", "1/8", "1/16", "16T", "1/32")
METRO_NAMES = ("Off", "Rec", "On")

# Packed seq_cmd operations matching eka_pads.c
CMD_SET_VEL = 1
CMD_SET_ROLL = 2
CMD_CLEAR_PAD = 3
CMD_CLEAR_SCENE = 4
CMD_COPY_SCENE = 5
CMD_TRIG_PAD = 6
CMD_SET_START = 7
CMD_SET_END = 8
CMD_SET_QUANT = 9
CMD_SET_RETRIG = 10
CMD_SET_MINVEL = 11
CMD_SET_XTALK = 12
CMD_SET_LFO = 13
CMD_SET_MOD_SD = 14
CMD_SET_MOD_AMT = 15

MOD_SRCS = ("Off", "Vel", "Rand", "LFO1", "LFO2", "Env")
MOD_DSTS = ("None", "Pitch", "Decay", "Filter", "Level", "Start", "Drive", "Pan", "Width", "Aux1", "Aux2")
LFO_WAVES = ("Sine", "Tri", "Saw", "Sqr", "S&H")
LFO_SYNC_DIVS = ("4/1", "2/1", "1/1", "1/2", "1/4", "1/8", "1/16", "1/8T", "1/16T")

LEN_PRESETS = (4, 8, 12, 16, 24, 32)
QUANT_NAMES = ("Off", "1/16", "1/8", "1/4")

TABS = ["Play", "Pads", "Mod", "Seq", "Kit"]
PLAY_GROUPS = ("g_play_fx", "g_play_mutes", "g_play_perf")
PLAY_GROUP_LABELS = ("FX", "Mute", "Perf")
TAB_GROUPS = ["g_play_fx", "g_sound", "g_mod", "g_seq", "g_notes"]
GROUP_TO_TAB = {
    "g_play_fx": 0,
    "g_play_mutes": 0,
    "g_play_perf": 0,
    "g_sound": 1,
    "g_trim": 1,
    "g_env": 1,
    "g_shape": 1,
    "g_mix": 1,
    "g_aux": 1,
    "g_mod": 2,
    "g_seq": 3,
    "g_stereo": 3,
    "g_notes": 4,
}
SCENE_NAMES = ["A", "B", "C", "D", "E", "F", "G", "H"]
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

# Row colors (bottom row = Kick/Snare, up to Perc/FX)
ROW_COLORS = ["#ff6b6b", "#ffa94d", "#4dabf7", "#9775fa"]
# Choke group colors (G1..G4: muted Red, Orange, Yellow, Green)
CHOKE_COLORS = ("#b57a7e", "#bd9975", "#bdb278", "#7ca886")
CHOKE_FILLS = ("#2b2022", "#2b251f", "#2b291f", "#1f2922")
CHOKE_OFF_BG = "#331216"
CHOKE_OFF_OUT = "#7a222a"
CHOKE_OFF_BAR = "#6b1d24"
CHOKE_OFF_FG = "#a3434b"
CHOKE_OFF_SUB = "#8f3840"
COL_BG = "#16161a"
COL_PANEL = "#222228"
COL_PAD = "#2a2a32"
COL_PAD_EMPTY = "#1b1b21"
COL_PAD_LOADED = "#343440"
COL_PAD_SEL = "#364fc7"
COL_ACCENT = "#4dabf7"
COL_REC = "#fa5252"
COL_PLAY = "#40c057"
COL_PEND = "#ffd43b"
COL_WAVE = "#4dabf7"
COL_DIM = "#666672"

REFRESH_SEC = 0.10
KNOB_ACTIVE_HOLD_SEC = 0.30
KNOB_MONITOR_SEC = 0.25
PAGING_MONITOR_SEC = 0.025
NPEAKS = 256

FREESOUND_API_URL = "https://freesound.org/apiv2/search/text/"
FREESOUND_API_BASE = "https://freesound.org/apiv2"
FREESOUND_FIELDS = "id,name,duration,tags,previews,username,avg_rating,pack"
FREESOUND_TAGS = (
    "kick", "snare", "hat", "clap", "perc", "808",
    "bass", "chord", "fx", "vocal", "loop", "one-shot",
)
FREESOUND_DUR_FILTERS = (
    ("Any", None),
    ("<2s", 2.0),
    ("<5s", 5.0),
    ("<15s", 15.0),
)
FREESOUND_SORTS = (
    ("Auto", None),
    ("Pop", "downloads_desc"),
    ("Top★", "rating_desc"),
    ("New", "created_desc"),
    ("Short", "duration_asc"),
)
FREESOUND_PAGE_SIZE = 6
FREESOUND_RECENT_MAX = 6


def _freesound_dir():
    base = os.environ.get("ZYNTHIAN_MY_DATA_DIR", "/zynthian/zynthian-my-data")
    return os.path.join(base, "files", "Samples", "Freesound")


def _freesound_key_path():
    return os.path.join(_freesound_dir(), ".freesound_api_key")


def _freesound_load_key():
    env_k = os.environ.get("FREESOUND_API_KEY", "").strip()
    if env_k:
        return env_k
    kp = _freesound_key_path()
    try:
        if os.path.isfile(kp):
            with open(kp, "r", encoding="utf-8") as f:
                return f.read().strip()
    except Exception:
        pass
    return ""


def _freesound_save_key(key):
    key = (key or "").strip()
    d = _freesound_dir()
    os.makedirs(d, exist_ok=True)
    kp = _freesound_key_path()
    with open(kp, "w", encoding="utf-8") as f:
        f.write(key + "\n")
    return key


def _freesound_sanitize_filename(sound_id, name, ext=".ogg"):
    raw = os.path.splitext(str(name or "sound"))[0]
    clean = re.sub(r"[^A-Za-z0-9._\- ]+", "_", raw).strip(" ._-")
    clean = re.sub(r"[_\s]+", "_", clean)
    if not clean:
        clean = "sound"
    clean = clean[:40].rstrip("._-") or "sound"
    if not ext.startswith("."):
        ext = "." + ext
    return "%d_%s%s" % (int(sound_id), clean, ext.lower())


FREESOUND_TAG_MAP = {
    "kick":     ("kick drum", "tag:kick"),
    "snare":    ("snare drum", "tag:snare"),
    "hat":      ("hihat", "(tag:hihat OR tag:hi-hat OR tag:hat)"),
    "clap":     ("clap drum", "tag:clap"),
    "perc":     ("percussion", "(tag:percussion OR tag:perc)"),
    "808":      ("808", "tag:808"),
    "bass":     ("bass", "tag:bass"),
    "chord":    ("chord", "tag:chord"),
    "fx":       ("fx", "tag:fx"),
    "vocal":    ("vocal", "tag:vocal"),
    "loop":     ("loop", "tag:loop"),
    "one-shot": ("one-shot", "(tag:one-shot OR tag:oneshot)"),
}


FREESOUND_VOCAB = (
    "acoustic", "african", "ambient", "analog", "arp", "atmospheric",
    "bass", "beat", "bell", "bongo", "boom", "brass", "break", "brush",
    "cabasa", "chime", "choir", "chord", "cinematic", "clap", "clave",
    "closed", "conga", "cowbell", "crash", "crisp", "cymbal", "darbuka",
    "dark", "deep", "delay", "dirty", "distorted", "djembe", "drone",
    "drum", "drums", "dub", "electric", "electro", "electronic", "epic",
    "ethnic", "flute", "funk", "glitch", "gong", "groove", "guitar",
    "hand", "hard", "heavy", "hihat", "hit", "house", "huge", "impact",
    "indian", "industrial", "jazz", "kalimba", "kick", "koto", "latin",
    "lead", "lofi", "loop", "marimba", "metal", "metallic", "minimal",
    "modular", "noise", "open", "orchestral", "organ", "oriental", "pad",
    "percussion", "piano", "pluck", "punch", "punchy", "reverb", "ride",
    "rim", "rimshot", "riser", "rock", "sample", "shaker", "short",
    "sidestick", "sitar", "snap", "snare", "soft", "sound", "splash",
    "stab", "steel", "stomp", "string", "strings", "sub", "sweep", "synth",
    "tabla", "taiko", "tambourine", "tape", "techno", "texture", "tom",
    "toms", "trap", "tribal", "vintage", "vinyl", "vocal", "voice", "warm",
    "wood", "woodblock", "world", "zap",
)


def _freesound_fix_typos(query):
    """Auto-correct obvious touchscreen typos against common audio/drum terms."""
    words = (query or "").strip().split()
    if not words:
        return "", False
    out = []
    changed = False
    for w in words:
        wl = w.lower()
        if len(wl) >= 4 and wl.isalpha() and wl not in FREESOUND_VOCAB:
            m = difflib.get_close_matches(wl, FREESOUND_VOCAB, n=1, cutoff=0.75)
            if m:
                out.append(m[0])
                changed = True
                continue
        out.append(w)
    return " ".join(out), changed


def _freesound_extract_pack_id(pack_val):
    if not pack_val:
        return None
    m = re.search(r"/packs/(\d+)/?", str(pack_val))
    return int(m.group(1)) if m else None


def _freesound_build_url(query, tags, max_dur, page, api_key, relaxed=False, sort_key=None):
    q_user = (query or "").strip()
    if relaxed and q_user:
        toks = [t for t in re.split(r"\s+", q_user) if t]
        q_parts = [" OR ".join(toks)] if len(toks) >= 2 else toks
    else:
        q_parts = [q_user] if q_user else []
    filters = []
    if not (relaxed and q_user):
        for t in (tags or ()):
            tl = str(t).strip().lower()
            mapped = FREESOUND_TAG_MAP.get(tl)
            if mapped:
                if not q_user:
                    q_parts.append(mapped[0])
                filters.append(mapped[1])
            else:
                ts = re.sub(r"[^A-Za-z0-9_\-]", "", tl)
                if ts:
                    if not q_user:
                        q_parts.append(ts)
                    filters.append("tag:%s" % ts)
    if max_dur is not None:
        filters.append("duration:[0 TO %g]" % float(max_dur))
    sort_val = sort_key if sort_key else ("score" if q_user else "downloads_desc")
    params = {
        "query": " ".join(q_parts).strip(),
        "sort": sort_val,
        "fields": FREESOUND_FIELDS,
        "page_size": str(FREESOUND_PAGE_SIZE),
        "page": str(max(1, int(page))),
        "token": (api_key or "").strip(),
    }
    if filters:
        params["filter"] = " ".join(filters)
    return FREESOUND_API_URL + "?" + urllib.parse.urlencode(params)


def _freesound_build_similar_url(sound_id, page, api_key):
    params = {
        "fields": FREESOUND_FIELDS,
        "page_size": str(FREESOUND_PAGE_SIZE),
        "page": str(max(1, int(page))),
        "token": (api_key or "").strip(),
    }
    return "%s/sounds/%d/similar/?%s" % (FREESOUND_API_BASE, int(sound_id), urllib.parse.urlencode(params))


def _freesound_build_pack_url(pack_id, page, api_key):
    params = {
        "fields": FREESOUND_FIELDS,
        "page_size": str(FREESOUND_PAGE_SIZE),
        "page": str(max(1, int(page))),
        "token": (api_key or "").strip(),
    }
    return "%s/packs/%d/sounds/?%s" % (FREESOUND_API_BASE, int(pack_id), urllib.parse.urlencode(params))


def _freesound_recent_path():
    return os.path.join(_freesound_dir(), ".recent.json")


def _freesound_load_recent():
    rp = _freesound_recent_path()
    try:
        if os.path.isfile(rp):
            with open(rp, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return [str(x).strip() for x in data if str(x).strip()][:FREESOUND_RECENT_MAX]
    except Exception:
        pass
    return []


def _freesound_save_recent(items):
    clean = []
    seen = set()
    for x in items or ():
        s = str(x).strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            clean.append(s)
        if len(clean) >= FREESOUND_RECENT_MAX:
            break
    try:
        d = _freesound_dir()
        os.makedirs(d, exist_ok=True)
        with open(_freesound_recent_path(), "w", encoding="utf-8") as f:
            json.dump(clean, f)
    except Exception:
        pass
    return clean


def _freesound_list_saved(query=""):
    fdir = _freesound_dir()
    if not os.path.isdir(fdir):
        return []
    q_words = [w.lower() for w in (query or "").strip().split() if w]
    rows = []
    try:
        for fn in os.listdir(fdir):
            if fn.startswith(".") or fn.endswith(".part"):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext not in (".ogg", ".mp3", ".wav", ".flac"):
                continue
            full = os.path.join(fdir, fn)
            if not os.path.isfile(full):
                continue
            try:
                st = os.stat(full)
                if st.st_size <= 0:
                    continue
                mtime = st.st_mtime
            except Exception:
                continue
            if q_words:
                fn_l = fn.lower()
                if not all(w in fn_l for w in q_words):
                    continue
            m = re.match(r"^(\d+)_(.+)$", os.path.splitext(fn)[0])
            if m:
                sid = int(m.group(1))
                name = m.group(2).replace("_", " ")
            else:
                sid = -(abs(hash(fn)) % 1000000 + 1)
                name = os.path.splitext(fn)[0].replace("_", " ")
            rows.append((mtime, {
                "id": sid,
                "name": name,
                "duration": 0.0,
                "tags": ["saved"],
                "url": "",
                "ext": ext,
                "username": "",
                "rating": 0.0,
                "pack_id": None,
                "local_path": full,
            }))
    except Exception:
        return []
    rows.sort(key=lambda x: x[0], reverse=True)
    return [r[1] for r in rows]


def note_short(n):
    n = int(n) & 127
    return "%s%d" % (NOTE_NAMES[n % 12], n // 12 - 1)


def note_name(n):
    n = int(n) & 127
    return "%s%d (%d)" % (NOTE_NAMES[n % 12], n // 12 - 1, n)


_SHORT_NAME_CACHE = {}


def _decode_pad_mode(mode_v):
    """Map LV2 pad_mode (0..5) -> (base_mode: 0=1-Shot, 1=Rev, 2=Loop; gate_on: bool)."""
    m = max(0, min(5, int(round(mode_v))))
    if m == 0:
        return 0, False
    if m == 1:
        return 0, True
    if m == 2:
        return 1, False
    if m == 3:
        return 1, True
    if m == 4:
        return 2, True
    return 2, False


def _encode_pad_mode(base_mode, gate_on):
    """Map (base_mode: 0..2, gate_on: bool) -> LV2 pad_mode (0..5)."""
    bm = max(0, min(2, int(base_mode)))
    if bm == 0:
        return 1 if gate_on else 0
    if bm == 1:
        return 3 if gate_on else 2
    return 4 if gate_on else 5


_FONT_CACHE = {}
_WRAP_CACHE = {}


def _clean_sample_name(path, pad_idx):
    if not path or path == "_":
        return "Pad %d" % (pad_idx + 1)
    base = os.path.splitext(os.path.basename(path))[0]
    # Strip leading "01_" numeric prefix for clean pad labels
    if len(base) > 3 and base[:2].isdigit() and base[2] in ("_", "-", " "):
        base = base[3:]
    return base.strip() or ("Pad %d" % (pad_idx + 1))


def short_sample_name(path, pad_idx):
    if not path or path == "_":
        return "Pad %d" % (pad_idx + 1)
    cached = _SHORT_NAME_CACHE.get(path)
    if cached is not None:
        return cached
    res = _clean_sample_name(path, pad_idx)[:10]
    if len(_SHORT_NAME_CACHE) > 256:
        _SHORT_NAME_CACHE.clear()
    _SHORT_NAME_CACHE[path] = res
    return res


def _measure_text(text, fam, fsize):
    if not text:
        return 0.0
    key = (fam, int(fsize))
    fobj = _FONT_CACHE.get(key)
    if fobj is None:
        try:
            fobj = tkinter.font.Font(family=fam, size=int(fsize))
        except Exception:
            fobj = False
        _FONT_CACHE[key] = fobj
    if fobj:
        try:
            return float(fobj.measure(text))
        except Exception:
            pass
    return float(len(text)) * max(5.0, float(fsize) * 0.78)


def _fit_text_line(text, max_w, fam, fsize, ellipsis="…"):
    if not text or _measure_text(text, fam, fsize) <= max_w:
        return text
    lo, hi = 1, len(text)
    best = ellipsis
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = text[:mid].rstrip(" _-") + ellipsis
        if _measure_text(cand, fam, fsize) <= max_w:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _wrap_pad_label(path, pad_idx, max_w, fam, fsize, max_lines=2):
    """Wrap sample name into 1..max_lines centered lines that never exceed max_w.
    Returns (wrapped_text, chosen_font_size)."""
    mw = max(18, int(max_w))
    fs_base = max(6, int(fsize))
    key = (path or "", int(pad_idx), mw, fam, fs_base, int(max_lines))
    cached = _WRAP_CACHE.get(key)
    if cached is not None:
        return cached

    raw = _clean_sample_name(path, pad_idx)
    if _measure_text(raw, fam, fs_base) <= mw:
        res = (raw, fs_base)
    elif max_lines <= 1:
        res = (_fit_text_line(raw, mw, fam, fs_base), fs_base)
    else:
        fs_wrap = max(6, fs_base - 1)
        if _measure_text(raw, fam, fs_wrap) <= mw:
            res = (raw, fs_wrap)
        else:
            words = raw.replace("_", " ").replace("-", " ").split()
            if not words:
                words = [raw]
            lines = []
            cur = ""
            i = 0
            while i < len(words):
                w = words[i]
                if not cur:
                    if _measure_text(w, fam, fs_wrap) <= mw:
                        cur = w
                        i += 1
                    elif len(lines) < max_lines - 1:
                        # Split oversized single token across lines
                        lo, hi, split_k = 1, len(w) - 1, 1
                        while lo <= hi:
                            mid = (lo + hi) // 2
                            if _measure_text(w[:mid], fam, fs_wrap) <= mw:
                                split_k = mid
                                lo = mid + 1
                            else:
                                hi = mid - 1
                        lines.append(w[:split_k])
                        words[i] = w[split_k:]
                    else:
                        cur = _fit_text_line(w, mw, fam, fs_wrap)
                        break
                else:
                    cand = cur + " " + w
                    if _measure_text(cand, fam, fs_wrap) <= mw:
                        cur = cand
                        i += 1
                    elif len(lines) < max_lines - 1:
                        lines.append(cur)
                        cur = ""
                    else:
                        cur = _fit_text_line(cand, mw, fam, fs_wrap)
                        break
            if cur:
                lines.append(cur)
            res = ("\n".join(lines[:max_lines]), fs_wrap)

    if len(_WRAP_CACHE) > 512:
        _WRAP_CACHE.clear()
    _WRAP_CACHE[key] = res
    return res


def pack_cmd(op, a=0, b=0, c=0, val=0):
    return ((op & 0xF) << 20) | ((a & 0x7) << 17) | ((b & 0xF) << 13) | ((c & 0x1F) << 8) | (val & 0xFF)


class _RetainedCanvas:
    """Retain Tk canvas items across frames; unchanged frames emit zero Tk calls."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.prev = []          # [(iid, typ, coords, kw), ...]
        self.prev_ops = None    # [(typ, coords, kw), ...]
        self.ops = []

    def begin(self):
        self.ops = []

    def _rec(self, typ, args, kw):
        n = len(args)
        if n == 4:
            coords = (round(args[0], 1), round(args[1], 1), round(args[2], 1), round(args[3], 1))
        elif n == 2:
            coords = (round(args[0], 1), round(args[1], 1))
        elif n == 1 and isinstance(args[0], tuple):
            coords = args[0]
        else:
            coords_l = []
            for a in args:
                if isinstance(a, (list, tuple)):
                    coords_l.extend(round(float(v), 1) for v in a)
                else:
                    coords_l.append(round(float(a), 1))
            coords = tuple(coords_l)
        self.ops.append((typ, coords, kw))

    def create_rectangle(self, *a, **kw): self._rec("rectangle", a, kw)
    def create_oval(self, *a, **kw): self._rec("oval", a, kw)
    def create_line(self, *a, **kw): self._rec("line", a, kw)
    def create_polygon(self, *a, **kw): self._rec("polygon", a, kw)
    def create_arc(self, *a, **kw): self._rec("arc", a, kw)
    def create_text(self, *a, **kw): self._rec("text", a, kw)
    def create_image(self, *a, **kw): self._rec("image", a, kw)

    def commit(self):
        ops = self.ops
        if self.prev_ops is not None and ops == self.prev_ops:
            return False
        c = self.canvas
        old = self.prev
        n_old = len(old)
        out = []
        last = None
        for i, (typ, coords, kw) in enumerate(ops):
            o = old[i] if i < n_old else None
            if o is not None and o[1] == typ:
                if o[2] == coords and o[3] == kw:
                    out.append(o)
                    last = o[0]
                    continue
                if o[3].keys() <= kw.keys():
                    iid = o[0]
                    if o[2] != coords:
                        c.coords(iid, *coords)
                    if o[3] != kw:
                        okw = o[3]
                        diff = {k: v for k, v in kw.items() if okw.get(k) != v}
                        if diff:
                            c.itemconfigure(iid, **diff)
                    out.append((iid, typ, coords, kw))
                    last = iid
                    continue
            if o is not None:
                c.delete(o[0])
            iid = getattr(c, "create_" + typ)(*coords, **kw)
            if last is not None:
                if hasattr(c, "tag_raise"):
                    c.tag_raise(iid, last)
            else:
                if hasattr(c, "tag_lower"):
                    c.tag_lower(iid)
            out.append((iid, typ, coords, kw))
            last = iid
        if n_old > len(out):
            for o in old[len(out):]:
                c.delete(o[0])
        self.prev = out
        self.prev_ops = list(ops)
        return True

    def reset(self):
        c = self.canvas
        for o in self.prev:
            try:
                c.delete(o[0])
            except Exception:
                pass
        self.prev = []
        self.prev_ops = None
        self.ops = []


class zynthian_widget_eka_pads(zynthian_widget_base.zynthian_widget_base):

    def __init__(self, parent):
        super().__init__(parent)
        self.tab = 0
        self.last_group = None
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None

        self.shm_seq = -1
        self.shm_hdr = None
        self.last_shm_mode = -1
        self.last_shm_learn = 0
        self.last_hit_seq = -1
        self._sel_pad_lock = None
        self.len_dragged = False
        self.pads_data = None      # list of 16 tuples (EpPadParams)
        self.scenes_data = None    # bytes of length 8*2592

        # LV2 paged monitor client state
        self._live_data_seq = 0
        self._live_wave_seq = 0
        self._last_view_pub_seq = 0
        self._last_view_req = -1
        self._hdr_pages = {}
        self._hdr_meta = 0
        self._hdr_synced_seq = 0
        self._hdr_edit_seq = -1
        self._hdr_edit_until = 0.0
        self._pad_pages = [{} for _ in range(EP_PADS)]
        self._pad_meta = [0] * EP_PADS
        self._pad_synced_seq = [0] * EP_PADS
        self._pad_edit_seq = [-1] * EP_PADS
        self._pad_edit_until = [0.0] * EP_PADS
        self._scene_pages = [{} for _ in range(EP_SCENES)]
        self._scene_meta = [0] * EP_SCENES
        self._scene_synced_seq = [0] * EP_SCENES
        self._scene_edit_seq = [-1] * EP_SCENES
        self._scene_edit_until = [0.0] * EP_SCENES
        self._scenes_buf = bytearray(EP_SCENES * EP_SCENE_SIZE)
        for _sc in range(EP_SCENES):
            _base = _sc * EP_SCENE_SIZE + EP_PADS * EP_STEPS * 5
            for _p in range(EP_PADS):
                self._scenes_buf[_base + EP_PADS + _p] = 16
        self._scene_ext_pages = [{} for _ in range(EP_SCENES)]
        self._scene_ext_meta = [0] * EP_SCENES
        self._scene_ext_synced_seq = [0] * EP_SCENES
        self._scene_ext_edit_seq = [-1] * EP_SCENES
        self._scene_ext_edit_until = [0.0] * EP_SCENES
        self._scenes_ext_buf = bytearray(EP_SCENES * EP_SCENE_EXT_SIZE)
        self._wave_pages = [{} for _ in range(EP_PADS)]
        self._wave_meta = [0] * EP_PADS
        self._pad_wave_seq = [0] * EP_PADS
        self._wave_retry_cnt = [0] * EP_PADS
        self._wave_retry_ts = [0.0] * EP_PADS
        self._last_view_req_ts = 0.0
        self.pad_peaks = [None] * EP_PADS
        self.pad_peaks_gen = [0] * EP_PADS
        self._want_wave_pad = 0
        self._pending_export_scene = None

        self.sel_pad = 0
        self.sel_step = 0
        self.step_popup = None     # None or (scene, pad, step)
        self.step_popup_vals = None  # [vel, chance, roll, micro, pitch_off, filt_off] optimistic UI state
        self.step_drag_override = None  # None or (scene, pad, step, vel) during vertical step drag
        self._step_hold_after = None
        self.sample_popup = None   # None or pad_idx (0..15)
        self.sample_popup_tab = 0  # 0 = Sound, 1 = Tools (Slice / Link / Copy-Swap)
        self.sample_popup_vals = None  # dict of optimistic control values while sample popup open
        self.slice_mode = 1        # 0=4 Grid, 1=8 Grid, 2=16 Grid, 3=Transients
        self.slice_sens = 50       # 0..100% transient sensitivity
        self.slice_choke = True    # put sliced pads into Choke Grp 1
        self.slice_from_p1 = True  # start slicing at P1 (or selected pad)
        self.slicer_popup = None   # None or pad_idx (0..15) when Interactive Slicer is open
        self.slicer_points = []    # sorted boundary percentages [0.0, ..., 100.0] (2..17 items)
        self.slicer_sel = 0        # selected slice index (0..len(points)-2)
        self.slicer_zoom = 1.0     # 1.0..16.0 continuous waveform zoom
        self.slicer_view_start = 0.0  # 0..100% left edge of zoomed waveform view
        self.slicer_choke_grp = 1  # 0=Off, 1..4=Choke Grp 1..4
        self.slicer_path = ""      # sample path currently loaded in slicer
        self.slicer_edited = False # True once user manually edits markers
        self.slicer_had_peaks = False
        self.slicer_orig_range = None  # (pad_idx, start_pct, end_pct) to restore on close if auditioned
        self.slicer_touched_src = False
        self.slicer_assigned = {}  # dst_pad -> slice_idx assigned in current slicer session
        self.slicer_drag_mi = None # marker index currently dragged (for live badge)
        self.wave_trim_locked = True  # Pads tab Start/End touch trim locked by default
        self.wave_zoom = 1.0          # 1.0..16.0 continuous zoom on Pads waveform
        self.wave_view_start = 0.0    # 0..100% left edge of zoomed Pads waveform
        self.wave_zoom_pad = -1       # pad index owning current wave_zoom
        self.wave_drag_which = None   # None / "start" / "end" during Pads trim drag
        self.pad_tool_op = 0       # 0 = Copy, 1 = Swap
        self._wave_hold_after = None
        self.seq_tools_popup = False
        self.euclid_hits = 4
        self.euclid_rot = 0
        self.folder_popup = False
        self.folder_list = []      # [(dir_path, label, count), ...]
        self.folder_page = 0
        # Freesound browser state
        self.fs_popup = False
        self.fs_pad = 0
        self.fs_orig_samples = {}   # pad_idx -> original sample path when popup opened
        self.fs_session_files = set()  # paths freshly downloaded in this session (auto-cleaned if unused)
        self.fs_query = ""
        self.fs_tags = []
        self.fs_dur_idx = 1         # default <2s (one-shots)
        self.fs_sort_idx = 0        # 0=Auto, 1=Pop, 2=Top*, 3=New, 4=Short
        self.fs_mode = "search"     # "search" | "similar" | "pack" | "saved"
        self.fs_mode_arg = None     # (id, label) for similar/pack
        self.fs_recent = []         # recent search queries (loaded on open)
        self.fs_page = 1
        self.fs_total_pages = 1
        self.fs_total_count = 0
        self.fs_results = []
        self.fs_status = ""
        self.fs_busy = False
        self.fs_dl_id = None
        self.fs_req_gen = 0
        self.fs_loaded_id = {}      # pad_idx -> sound_id currently loaded via Freesound
        self.fs_sel = -1            # highlighted result row index (for ALT arrow cursor)
        self._fs_auto_pick = None   # None | "first" | "last" after page turn via arrow keys
        self._fs_nav_queue = []     # thread-safe queue of arrow/back actions drained on Tk main thread
        self._fs_pending_query = None
        self._fs_pending_key = None
        self._fs_fb_level = 0       # 0=exact, 1=wider duration, 2=OR multi-word broad match
        self._fs_eff_query = ""
        self._fs_page_cache = {}    # cache_key -> (items, count, total_pages, status_note)
        self._fs_search_job = None  # (proc, tmp_path, gen, cache_key)
        self._fs_dl_job = None      # (proc, tmp_path, dst_path, pad_idx, sid, sname)
        self._fs_prefetch_job = None  # (proc, tmp_path, dst_path, sid)
        self._pending_audition = None  # None or (pad_idx, prev_wave_seq, deadline, vel)
        self._scene_hold_after = None
        self.notes_popup = False   # True when 16-pad MIDI note mapping window is open
        self.notes_reset_confirm_until = 0.0
        self.notes_drag_override = None  # None or (pad_idx, midi_note) during vertical pad drag
        self.last_synced_row_notes = None
        self.reset_confirm_until = 0.0
        self._reset_wait_seq = None
        self._reset_wait_until = 0.0
        self._cmd_nonce = 0
        self.last_synced_pad = -1
        self.last_synced_scene = -1
        self.copy_src = -1         # >=0 when waiting for user to tap destination scene
        self.copy_from_dst = None  # None or dst pad (0..15) when picking source pad to copy from

        self.peak_cache = {}       # path -> peaks list (populated from LV2 worker peaks)

        self.hit_boxes = []        # list of (x0, y0, x1, y1, action, arg)
        self.drag_info = None      # ("bpm"|"step", arg, start_y, start_val)
        self.last_tap = (None, 0.0)
        self.aux_targets = [None, None, None, None]  # [(target_id, label, (port_l, port_r)) or None, ...]
        self.last_aux_routes_str = None
        self.next_aux_check = 0.0
        self._aux_retry_after = 0.0
        self._own_jclient = None
        self.toast = ""
        self.toast_until = 0.0
        self.lfo_popup = None      # None, 0 (LFO 1), or 1 (LFO 2)
        # Play tab performance state
        self.xy_hold_mode = False  # False = Momentary auto-return, True = Hold/Latch
        self.perf_xy_override = None  # None or (filt, reso)
        self.perf_fx_local = 0     # 0..4 while holding Stut / Tape Stop
        self.perf_break_local = False
        self.perf_throw_local = False
        self.choke_mute_override = None
        self.choke_solo_override = None
        self._choke_hold_after = None
        self._wave_poly_cache = None
        self._has_steps_cache = None
        self._last_drag_draw = 0.0
        self._last_drag_ts = 0.0
        self._pending_drag = None

        self.widget_canvas = tkinter.Canvas(
            self, highlightthickness=0, relief="flat",
            bg=zynthian_gui_config.color_bg
        )
        self.cv = _RetainedCanvas(self.widget_canvas)
        self.widget_canvas.grid(sticky="news")
        self.widget_canvas.bind("<ButtonPress-1>", self._on_press)
        self.widget_canvas.bind("<B1-Motion>", self._on_motion)
        self.widget_canvas.bind("<ButtonRelease-1>", self._on_release)
        self.widget_canvas.bind("<Unmap>", self._on_unmap)

    def _cancel_all_holds(self):
        self._cancel_choke_hold()
        self._cancel_wave_hold()
        self._cancel_step_hold()
        if self._scene_hold_after is not None:
            try:
                self.after_cancel(self._scene_hold_after)
            except Exception:
                pass
            self._scene_hold_after = None

    def _cleanup_gestures(self):
        self._cancel_all_holds()
        self._release_momentary_fx()
        self.drag_info = None
        self.step_drag_override = None
        self.notes_drag_override = None
        self._pending_export_scene = None
        self.copy_from_dst = None
        self._pending_audition = None
        self._fs_cancel_jobs()
        self._fs_cleanup_unused()

    def _reset_view_state(self):
        self.shm_seq = -1
        self.shm_hdr = None
        self.last_shm_mode = -1
        self.last_shm_learn = 0
        self.last_hit_seq = -1
        self._sel_pad_lock = None
        self.pads_data = None
        self.scenes_data = None
        self._live_data_seq = 0
        self._live_wave_seq = 0
        self._last_view_pub_seq = 0
        self._last_view_req = -1
        self._hdr_pages.clear()
        self._hdr_meta = 0
        self._hdr_synced_seq = 0
        self._hdr_edit_seq = -1
        self._hdr_edit_until = 0.0
        for p in range(EP_PADS):
            self._pad_pages[p].clear()
            self._pad_meta[p] = 0
            self._pad_synced_seq[p] = 0
            self._pad_edit_seq[p] = -1
            self._pad_edit_until[p] = 0.0
            self._wave_pages[p].clear()
            self._wave_meta[p] = 0
            self._pad_wave_seq[p] = 0
            self._wave_retry_cnt[p] = 0
            self._wave_retry_ts[p] = 0.0
            self.pad_peaks[p] = None
            self.pad_peaks_gen[p] = 0
        for sc in range(EP_SCENES):
            self._scene_pages[sc].clear()
            self._scene_meta[sc] = 0
            self._scene_synced_seq[sc] = 0
            self._scene_edit_seq[sc] = -1
            self._scene_edit_until[sc] = 0.0
            self._scene_ext_pages[sc].clear()
            self._scene_ext_meta[sc] = 0
            self._scene_ext_synced_seq[sc] = 0
            self._scene_ext_edit_seq[sc] = -1
            self._scene_ext_edit_until[sc] = 0.0
        self.peak_cache.clear()
        self._wave_poly_cache = None
        self._has_steps_cache = None
        self.last_synced_pad = -1
        self.last_synced_scene = -1
        self.last_synced_row_notes = None
        self.copy_from_dst = None
        self.slicer_popup = None
        self.slicer_orig_range = None
        self.slicer_assigned = {}
        self.slicer_drag_mi = None
        self.wave_zoom = 1.0
        self.wave_view_start = 0.0
        self.wave_zoom_pad = -1
        self.wave_drag_which = None
        self.cv.reset()

    def set_processor(self, processor):
        prev = getattr(self, "processor", None)
        if processor is not prev:
            self._cleanup_gestures()
        if hasattr(super(), "set_processor"):
            super().set_processor(processor)
        else:
            self.processor = processor
        if processor is not prev:
            self._reset_view_state()
            self.aux_targets = [None, None, None, None]
            self.last_aux_routes_str = None
            self.next_aux_check = 0.0
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None
        if self.processor:
            self._ensure_aux_routes()

    def _read_param_snapshot(self):
        proc = self.processor
        if proc is None:
            return None
        ctrls = getattr(proc, "controllers_dict", None)
        if not ctrls:
            return None
        return tuple((sym, z.value) for sym, z in ctrls.items() if sym != "view_page")

    def _is_view_paging(self):
        if self._next_view_page() is not None:
            return True
        if self._last_view_req >= 0:
            m = self.monitors or {}
            if "out_view_req" in m:
                got = int(round(float(m["out_view_req"])))
                if got != self._last_view_req:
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

        knob_active = self._last_param_ts > 0.0 and (now - self._last_param_ts) < KNOB_ACTIVE_HOLD_SEC
        if knob_active:
            interval = KNOB_MONITOR_SEC
        elif self._is_view_paging():
            interval = PAGING_MONITOR_SEC
        else:
            interval = REFRESH_SEC

        page_changed = (self._current_group() != self.last_group)

        if self._last_monitor_ts <= 0.0 or (now - self._last_monitor_ts) >= interval:
            self._last_monitor_ts = now
            super().update()
        elif params_changed or page_changed:
            # Fast incremental redraw without blocking on Jalv monitor IPC
            self.refresh_gui()

    def show(self):
        if hasattr(super(), "show"):
            super().show()
        self.next_aux_check = 0.0
        if self.processor:
            self._ensure_aux_routes()

    def hide(self):
        self._cleanup_gestures()
        if hasattr(super(), "hide"):
            super().hide()

    def destroy(self):
        self._cleanup_gestures()
        if self._own_jclient is not None:
            try:
                self._own_jclient.close()
            except Exception:
                pass
            self._own_jclient = None
        if hasattr(super(), "destroy"):
            super().destroy()

    def on_size(self, event):
        if not super().on_size(event):
            return
        self.widget_canvas.grid(row=0, column=0, sticky="news")
        self.refresh_gui()

    # ---------- LV2 Monitor View Transport & Zynthian Controller Access ----------

    def _default_hdr_list(self):
        return [
            EP_SHM_MAGIC, 12, 0,
            0, 1, 0, 0, 0, -1, -1,
            120.0, 50.0, 100,
            0, 0, 25, 0, 0,
            0, 0, 0, 0, 0, 0, -1, 0, 4, 0,
            0.0, 0x32102100,
            0, 0, 0.0, 20.0, 0, 0.0,
        ]

    def _merge_live_monitors(self):
        m = self.monitors or {}
        if "out_data_seq" not in m and "out_live_flags" not in m:
            return False
        data_seq = int(round(float(m.get("out_data_seq", 0.0)))) & 0xFFFFFF
        wave_seq = int(round(float(m.get("out_wave_seq", 0.0)))) & 0xFFFFFF
        if data_seq > 0:
            self._live_data_seq = data_seq
        if wave_seq > 0:
            self._live_wave_seq = wave_seq

        if self._reset_wait_seq is not None:
            if (data_seq > 0 and data_seq != self._reset_wait_seq) or time.monotonic() >= self._reset_wait_until:
                self._reset_wait_seq = None
            else:
                return True

        h = list(self.shm_hdr) if (self.shm_hdr and len(self.shm_hdr) >= 36) else self._default_hdr_list()
        if data_seq > 0:
            h[2] = data_seq
        if "out_sel_pad" in m:
            h[3] = int(round(float(m["out_sel_pad"])))
        if "out_seq_scene" in m:
            h[7] = int(round(float(m["out_seq_scene"])))
        if "out_seq_pend" in m:
            h[8] = int(round(float(m["out_seq_pend"])))
        if "out_seq_step" in m:
            h[9] = int(round(float(m["out_seq_step"])))
        if "out_bpm" in m:
            h[10] = float(m["out_bpm"])
        if "out_hit_pack" in m:
            hp = int(round(float(m["out_hit_pack"]))) & 0xFFFFFF
            h[13] = hp & 0xFFFFF
            h[14] = (hp >> 20) & 0xF
        if "out_live_flags" in m:
            fl = int(round(float(m["out_live_flags"]))) & 0xFFFFFF
            h[6] = fl & 3
            h[4] = (fl >> 2) & 1
            h[5] = (fl >> 3) & 1
            h[30] = (fl >> 4) & 0xF
            h[31] = (fl >> 8) & 0xF
            h[34] = (fl >> 12) & 0x3F
            h[18] = (fl >> 18) & 3
            h[19] = (fl >> 20) & 7
            h[23] = (fl >> 23) & 1
        if "out_live_seq2" in m:
            s2 = int(round(float(m["out_live_seq2"]))) & 0xFFFFFF
            h[22] = s2 & 0x1F
            h[24] = ((s2 >> 5) & 0xF) - 1
            h[25] = (s2 >> 9) & 1
            h[26] = max(1, min(8, (s2 >> 10) & 0xF))
            h[27] = (s2 >> 14) & 7
            h[20] = (s2 >> 17) & 3
            h[21] = (s2 >> 19) & 1
        if "out_bar_phase" in m:
            h[35] = float(m["out_bar_phase"])
        self.shm_hdr = tuple(h)
        if data_seq > 0:
            self.shm_seq = data_seq
        return True

    def _consume_view_packet(self):
        m = self.monitors or {}
        if "out_view_a" not in m or "out_view_b" not in m:
            return False
        va = int(round(float(m.get("out_view_a", -1.0))))
        vb = int(round(float(m.get("out_view_b", -1.0))))
        if va <= 0 or va != vb:
            return False
        req = int(round(float(m.get("out_view_req", -1.0))))
        meta = int(round(float(m.get("out_view_meta", 0.0)))) & 0xFFFFFF
        if req < 0:
            return False
        raw = bytearray(EP_VIEW_BYTES)
        for i, sym in enumerate(EP_VIEW_DATA_SYMS):
            w = int(round(float(m.get(sym, 0.0)))) & 0xFFFFFF
            raw[3 * i] = w & 0xFF
            raw[3 * i + 1] = (w >> 8) & 0xFF
            raw[3 * i + 2] = (w >> 16) & 0xFF
        chunk = bytes(raw)
        self._last_view_pub_seq = va

        if EP_VIEW_PAGE_HDR <= req < EP_VIEW_PAGE_HDR + 2:
            sub = req - EP_VIEW_PAGE_HDR
            if meta != self._hdr_meta:
                self._hdr_pages.clear()
                self._hdr_meta = meta
            self._hdr_pages[sub] = chunk
            if len(self._hdr_pages) == 2:
                buf = (self._hdr_pages[0] + self._hdr_pages[1])[:EP_SHM_HDR_SIZE]
                hdr = struct.unpack_from(EP_SHM_HDR_FMT, buf, 0)
                if hdr[0] == EP_SHM_MAGIC:
                    self._hdr_synced_seq = meta
                    if self._reset_wait_seq is None:
                        if (self.shm_hdr and len(self.shm_hdr) >= 36
                                and time.monotonic() < self._hdr_edit_until
                                and (self.drag_info is not None or meta == self._hdr_edit_seq)):
                            h = list(hdr)
                            for hi in (12, 15, 16, 17, 26):
                                h[hi] = self.shm_hdr[hi]
                            self.shm_hdr = tuple(h)
                        else:
                            self.shm_hdr = hdr
                        self._merge_live_monitors()
        elif EP_VIEW_PAGE_PAD <= req < EP_VIEW_PAGE_PAD + EP_PADS * 2:
            pad = (req - EP_VIEW_PAGE_PAD) // 2
            sub = (req - EP_VIEW_PAGE_PAD) % 2
            if meta != self._pad_meta[pad]:
                self._pad_pages[pad].clear()
                self._pad_meta[pad] = meta
            self._pad_pages[pad][sub] = chunk
            if len(self._pad_pages[pad]) == 2:
                buf = (self._pad_pages[pad][0] + self._pad_pages[pad][1])[:EP_PAD_SIZE]
                ptup = struct.unpack_from(EP_PAD_FMT, buf, 0)
                if self.pads_data is None:
                    self.pads_data = [self._default_pad_tuple(i) for i in range(EP_PADS)]
                if not (time.monotonic() < self._pad_edit_until[pad]
                        and (self.drag_info is not None or meta == self._pad_edit_seq[pad])):
                    self.pads_data[pad] = ptup
                self._pad_synced_seq[pad] = meta
        elif EP_VIEW_PAGE_SCENE <= req < EP_VIEW_PAGE_SCENE + EP_SCENES * EP_SCENE_PAGES:
            sc = (req - EP_VIEW_PAGE_SCENE) // EP_SCENE_PAGES
            sub = (req - EP_VIEW_PAGE_SCENE) % EP_SCENE_PAGES
            if meta != self._scene_meta[sc]:
                self._scene_pages[sc].clear()
                self._scene_meta[sc] = meta
            self._scene_pages[sc][sub] = chunk
            if not (meta == self._scene_edit_seq[sc] and time.monotonic() < self._scene_edit_until[sc]):
                off = sc * EP_SCENE_SIZE + sub * EP_VIEW_BYTES
                rem = EP_SCENE_SIZE - sub * EP_VIEW_BYTES
                if rem > 0:
                    n = EP_VIEW_BYTES if rem > EP_VIEW_BYTES else rem
                    self._scenes_buf[off:off + n] = chunk[:n]
                    self.scenes_data = bytes(self._scenes_buf)
            if len(self._scene_pages[sc]) == EP_SCENE_PAGES:
                self._scene_synced_seq[sc] = meta
        elif EP_VIEW_PAGE_WAVE <= req < EP_VIEW_PAGE_WAVE + EP_PADS * EP_WAVE_PAGES:
            pad = (req - EP_VIEW_PAGE_WAVE) // EP_WAVE_PAGES
            sub = (req - EP_VIEW_PAGE_WAVE) % EP_WAVE_PAGES
            if meta == 0:
                self._wave_pages[pad].clear()
                self._wave_meta[pad] = 0
                self.pad_peaks[pad] = []
                self.pad_peaks_gen[pad] = 0
                self._pad_wave_seq[pad] = self._live_wave_seq
                self._wave_retry_ts[pad] = time.monotonic()
            else:
                if meta != self._wave_meta[pad]:
                    self._wave_pages[pad].clear()
                    self._wave_meta[pad] = meta
                self._wave_pages[pad][sub] = chunk
                if len(self._wave_pages[pad]) == EP_WAVE_PAGES:
                    if meta != self.pad_peaks_gen[pad] or not self.pad_peaks[pad]:
                        wbuf = b"".join(self._wave_pages[pad][k] for k in range(EP_WAVE_PAGES))[:NPEAKS * 2]
                        vals = struct.unpack("<%db" % (NPEAKS * 2), wbuf)
                        peaks = [(vals[2 * i] / 127.0, vals[2 * i + 1] / 127.0) for i in range(NPEAKS)]
                        self.pad_peaks[pad] = peaks
                        self.pad_peaks_gen[pad] = meta
                        ppath = self._pad_path(pad)
                        if ppath:
                            self.peak_cache[ppath] = peaks
                    self._pad_wave_seq[pad] = self._live_wave_seq
                    self._wave_retry_cnt[pad] = 0
        elif EP_VIEW_PAGE_SCENE_EXT <= req < EP_VIEW_PAGE_SCENE_EXT + EP_SCENES * EP_SCENE_PAGES:
            sc = (req - EP_VIEW_PAGE_SCENE_EXT) // EP_SCENE_PAGES
            sub = (req - EP_VIEW_PAGE_SCENE_EXT) % EP_SCENE_PAGES
            if meta != self._scene_ext_meta[sc]:
                self._scene_ext_pages[sc].clear()
                self._scene_ext_meta[sc] = meta
            self._scene_ext_pages[sc][sub] = chunk
            if not (meta == self._scene_ext_edit_seq[sc] and time.monotonic() < self._scene_ext_edit_until[sc]):
                off = sc * EP_SCENE_EXT_SIZE + sub * EP_VIEW_BYTES
                rem = EP_SCENE_EXT_SIZE - sub * EP_VIEW_BYTES
                if rem > 0:
                    n = EP_VIEW_BYTES if rem > EP_VIEW_BYTES else rem
                    self._scenes_ext_buf[off:off + n] = chunk[:n]
            if len(self._scene_ext_pages[sc]) == EP_SCENE_PAGES:
                self._scene_ext_synced_seq[sc] = meta
        return True

    def _next_view_page(self):
        dseq = self._live_data_seq
        wseq = self._live_wave_seq
        if dseq <= 0:
            return None

        # 1. Header (2 pages)
        if self._hdr_synced_seq != dseq:
            for sub in range(2):
                if self._hdr_meta != dseq or sub not in self._hdr_pages:
                    return EP_VIEW_PAGE_HDR + sub

        # 2. Pending sequencer export scene (highest priority when user triggered Export)
        if self._pending_export_scene is not None:
            sc = self._pending_export_scene & 7
            if self._scene_synced_seq[sc] != dseq:
                for sub in range(EP_SCENE_PAGES):
                    if self._scene_meta[sc] != dseq or sub not in self._scene_pages[sc]:
                        return EP_VIEW_PAGE_SCENE + sc * EP_SCENE_PAGES + sub

        # 3. Selected pad params (2 pages)
        sp = self.sel_pad & 15
        if self._pad_synced_seq[sp] != dseq:
            for sub in range(2):
                if self._pad_meta[sp] != dseq or sub not in self._pad_pages[sp]:
                    return EP_VIEW_PAGE_PAD + sp * 2 + sub

        # 4. Active waveform peaks (6 pages, or 1-page meta probe if already cached)
        if self.slicer_popup is not None:
            wp = self.slicer_popup & 15
        elif self.sample_popup is not None:
            wp = self.sample_popup & 15
        else:
            wp = sp
        need_wave = (wseq > 0 and (self._pad_wave_seq[wp] != wseq or self.pad_peaks[wp] is None))
        if not need_wave and wseq > 0 and not self.pad_peaks[wp] and self._pad_path(wp):
            if self._wave_retry_cnt[wp] < 8 and (time.monotonic() - self._wave_retry_ts[wp]) >= 0.35:
                self._wave_retry_cnt[wp] += 1
                self._wave_retry_ts[wp] = time.monotonic()
                need_wave = True
        if need_wave:
            if len(self._wave_pages[wp]) == EP_WAVE_PAGES:
                return EP_VIEW_PAGE_WAVE + wp * EP_WAVE_PAGES
            for sub in range(EP_WAVE_PAGES):
                if sub not in self._wave_pages[wp]:
                    return EP_VIEW_PAGE_WAVE + wp * EP_WAVE_PAGES + sub

        # 5. Active scene (27 pages): prioritize selected pad's lane & pad ranges first
        cur_sc = (self.shm_hdr[7] if self.shm_hdr else 0) & 7
        def _next_scene_page():
            if self._scene_synced_seq[cur_sc] != dseq:
                p_b0 = sp * EP_STEPS * 5
                p_b1 = p_b0 + EP_STEPS * 5 - 1
                sub0 = p_b0 // EP_VIEW_BYTES
                sub1 = min(EP_SCENE_PAGES - 1, p_b1 // EP_VIEW_BYTES)
                prio = list(range(sub0, sub1 + 1))
                if (EP_SCENE_PAGES - 1) not in prio:
                    prio.append(EP_SCENE_PAGES - 1)
                for sub in prio:
                    if self._scene_meta[cur_sc] != dseq or sub not in self._scene_pages[cur_sc]:
                        return EP_VIEW_PAGE_SCENE + cur_sc * EP_SCENE_PAGES + sub
                for sub in range(EP_SCENE_PAGES):
                    if self._scene_meta[cur_sc] != dseq or sub not in self._scene_pages[cur_sc]:
                        return EP_VIEW_PAGE_SCENE + cur_sc * EP_SCENE_PAGES + sub
            return None

        if self.tab in (0, 3) or self.step_popup is not None:
            pg = _next_scene_page()
            if pg is not None:
                return pg

        # 6. Remaining 15 pads (2 pages each)
        for p in range(EP_PADS):
            if self._pad_synced_seq[p] != dseq:
                for sub in range(2):
                    if self._pad_meta[p] != dseq or sub not in self._pad_pages[p]:
                        return EP_VIEW_PAGE_PAD + p * 2 + sub

        # 6b. Active scene in background on Pads/Mod/Kit tabs (after all 16 pads are synced)
        if not (self.tab in (0, 3) or self.step_popup is not None):
            pg = _next_scene_page()
            if pg is not None:
                return pg

        # 7. Extended per-step P-Locks (Speed + Aux 1..4) for active scene when on Seq tab or step popup
        if self.tab == 3 or self.step_popup is not None:
            esc = (self.step_popup[0] if self.step_popup is not None else cur_sc) & 7
            if self._scene_ext_synced_seq[esc] != dseq:
                ep_p = (self.step_popup[1] if self.step_popup is not None else sp) & 15
                p_b0 = ep_p * EP_STEPS * 5
                p_b1 = p_b0 + EP_STEPS * 5 - 1
                sub0 = p_b0 // EP_VIEW_BYTES
                sub1 = min(EP_SCENE_PAGES - 1, p_b1 // EP_VIEW_BYTES)
                for sub in range(sub0, sub1 + 1):
                    if self._scene_ext_meta[esc] != dseq or sub not in self._scene_ext_pages[esc]:
                        return EP_VIEW_PAGE_SCENE_EXT + esc * EP_SCENE_PAGES + sub
                for sub in range(EP_SCENE_PAGES):
                    if self._scene_ext_meta[esc] != dseq or sub not in self._scene_ext_pages[esc]:
                        return EP_VIEW_PAGE_SCENE_EXT + esc * EP_SCENE_PAGES + sub

        return None

    def _send_view_page(self, page_id):
        try:
            z = self.processor.controllers_dict["view_page"]
            z.set_value(page_id)
            self._last_view_req = page_id
            self._last_view_req_ts = time.monotonic()
            return True
        except Exception:
            return False

    def _read_lv2_view(self):
        has_live = self._merge_live_monitors()
        self._consume_view_packet()
        if not has_live:
            return False
        if self.drag_info is None:
            nxt = self._next_view_page()
            if nxt is not None:
                cur_req = int(round(self._mon("out_view_req", -1.0)))
                stale = (cur_req != nxt and (time.monotonic() - self._last_view_req_ts) >= 0.25)
                if nxt != self._last_view_req or stale:
                    self._send_view_page(nxt)
        return True

    def _read_shm(self):
        return self._read_lv2_view()

    def _step_get_raw(self, scene, pad, step):
        if not self.scenes_data:
            return 0, 0, 100, 0, 0
        idx = scene * EP_SCENE_SIZE + (pad * EP_STEPS + step) * 5
        if idx + 4 >= len(self.scenes_data):
            return 0, 0, 100, 0, 0
        vel, rb, ch, po, fo = struct.unpack_from("<BBBbb", self.scenes_data, idx)
        if ch == 0 or ch > 100:
            ch = 100
        return vel, rb, ch, po, fo

    def _step_get(self, scene, pad, step):
        vel, rb, ch, _po, _fo = self._step_get_raw(scene, pad, step)
        return vel, rb & 3, ch

    def _step_get_plock(self, scene, pad, step):
        vel, rb, ch, po, fo = self._step_get_raw(scene, pad, step)
        m6 = (rb >> 2) & 0x3F
        if m6 >= 32:
            m6 -= 64
        return vel, rb & 3, ch, m6, po, fo

    def _step_get_ext(self, scene, pad, step):
        idx = (int(scene) & 7) * EP_SCENE_EXT_SIZE + ((int(pad) & 15) * EP_STEPS + (int(step) & 31)) * 5
        if idx + 5 > len(self._scenes_ext_buf):
            return 0, 0, 0, 0, 0, 0
        spd, r0, r1, r2, r3 = struct.unpack_from("<BBBBB", self._scenes_ext_buf, idx)
        bmask = (
            (1 if (r0 & 0x80) else 0)
            | (2 if (r1 & 0x80) else 0)
            | (4 if (r2 & 0x80) else 0)
            | (8 if (r3 & 0x80) else 0)
        )
        return spd, r0 & 0x7F, r1 & 0x7F, r2 & 0x7F, r3 & 0x7F, bmask

    def _local_set_step_ext(self, scene, pad, step, speed=None, aux_i=None, aux_v=None, bar_mask=None):
        sc = int(scene) & 7
        p = int(pad) & 15
        st = int(step) & 31
        idx = sc * EP_SCENE_EXT_SIZE + (p * EP_STEPS + st) * 5
        cur = list(struct.unpack_from("<BBBBB", self._scenes_ext_buf, idx))
        if speed is not None:
            sv = int(speed)
            cur[0] = sv if (25 <= sv <= 200) else 0
        if aux_i is not None and 0 <= aux_i < 4 and aux_v is not None:
            av = int(aux_v)
            low = av if (1 <= av <= 101) else 0
            cur[1 + aux_i] = (cur[1 + aux_i] & 0x80) | low
        if bar_mask is not None:
            bm = int(bar_mask) & 0x0F
            for k in range(4):
                cur[1 + k] = (cur[1 + k] & 0x7F) | (0x80 if (bm & (1 << k)) else 0)
        struct.pack_into("<BBBBB", self._scenes_ext_buf, idx, *cur)
        self._scene_ext_edit_seq[sc] = self._live_data_seq
        self._scene_ext_edit_until[sc] = time.monotonic() + 0.50

    def _pad_range_get(self, scene, pad):
        if not self.scenes_data:
            return 0, 16
        base = scene * EP_SCENE_SIZE + EP_PADS * EP_STEPS * 5
        if base + EP_PADS + pad >= len(self.scenes_data):
            return 0, 16
        ps = self.scenes_data[base + pad]
        pe = self.scenes_data[base + EP_PADS + pad]
        if pe == 0:
            pe = 16
        if pe <= ps:
            pe = min(EP_STEPS, ps + 1)
        return ps, pe

    def _local_mark_scene_edit(self, scene):
        sc = int(scene) & 7
        self._scene_edit_seq[sc] = self._live_data_seq
        self._scene_edit_until[sc] = time.monotonic() + 0.50
        self.scenes_data = bytes(self._scenes_buf)

    def _local_set_pad_field(self, pad, idx, val):
        p = int(pad) & 15
        if self.pads_data is None:
            self.pads_data = [self._default_pad_tuple(i) for i in range(EP_PADS)]
        cur = list(self.pads_data[p])
        if 0 <= idx < len(cur):
            cur[idx] = val
            self.pads_data[p] = tuple(cur)
            self._pad_edit_seq[p] = self._live_data_seq
            self._pad_edit_until[p] = time.monotonic() + 0.60

    def _local_set_hdr_field(self, idx, val):
        h = list(self.shm_hdr) if (self.shm_hdr and len(self.shm_hdr) >= 36) else self._default_hdr_list()
        if 0 <= idx < len(h):
            h[idx] = val
            self.shm_hdr = tuple(h)
            self._hdr_edit_seq = self._live_data_seq
            self._hdr_edit_until = time.monotonic() + 0.60

    def _local_set_step(self, scene, pad, step, vel=None, roll=None, chance=None, micro=None, pitch=None, filt=None):
        sc = int(scene) & 7
        p = int(pad) & 15
        st = int(step) & 31
        idx = sc * EP_SCENE_SIZE + (p * EP_STEPS + st) * 5
        cur_vel, cur_rb, cur_ch, cur_po, cur_fo = struct.unpack_from("<BBBbb", self._scenes_buf, idx)
        if cur_ch == 0 or cur_ch > 100:
            cur_ch = 100
        if vel is not None:
            cur_vel = max(0, min(127, int(vel)))
        cur_roll = cur_rb & 3
        cur_m6 = (cur_rb >> 2) & 0x3F
        if roll is not None:
            cur_roll = int(roll) & 3
        if micro is not None:
            m = max(-30, min(30, int(micro)))
            cur_m6 = (m + 64) & 0x3F if m < 0 else (m & 0x3F)
        cur_rb = ((cur_m6 & 0x3F) << 2) | (cur_roll & 3)
        if chance is not None:
            cur_ch = max(1, min(100, int(chance)))
        if pitch is not None:
            cur_po = max(-24, min(24, int(pitch)))
        if filt is not None:
            cur_fo = max(-100, min(100, int(filt)))
        struct.pack_into("<BBBbb", self._scenes_buf, idx, cur_vel, cur_rb, cur_ch, cur_po, cur_fo)
        self._local_mark_scene_edit(sc)

    def _local_clear_pad(self, scene, pad):
        sc = int(scene) & 7
        p = int(pad) & 15
        idx = sc * EP_SCENE_SIZE + p * EP_STEPS * 5
        self._scenes_buf[idx:idx + EP_STEPS * 5] = b"\x00" * (EP_STEPS * 5)
        eidx = sc * EP_SCENE_EXT_SIZE + p * EP_STEPS * 5
        self._scenes_ext_buf[eidx:eidx + EP_STEPS * 5] = b"\x00" * (EP_STEPS * 5)
        self._scene_ext_edit_seq[sc] = self._live_data_seq
        self._scene_ext_edit_until[sc] = time.monotonic() + 0.50
        self._local_mark_scene_edit(sc)

    def _local_set_pad_range(self, scene, pad, which, val):
        sc = int(scene) & 7
        p = int(pad) & 15
        base = sc * EP_SCENE_SIZE + EP_PADS * EP_STEPS * 5
        if which == "beg":
            self._scenes_buf[base + p] = max(0, min(EP_STEPS - 1, int(val)))
        else:
            self._scenes_buf[base + EP_PADS + p] = max(1, min(EP_STEPS, int(val)))
        self._local_mark_scene_edit(sc)

    def _zval(self, sym, default=0.0):
        try:
            return float(self.processor.controllers_dict[sym].value)
        except Exception:
            return default

    def _zset(self, sym, val):
        try:
            z = self.processor.controllers_dict[sym]
            if z.value != val:
                z.set_value(val)
            return True
        except Exception:
            return False

    def _mon(self, key, default=0.0):
        try:
            return float((self.monitors or {}).get(key, default))
        except Exception:
            return default

    def _pad_path(self, pad_idx):
        try:
            z = self.processor.controllers_dict["sample%d" % (pad_idx + 1)]
            p = str(z.value) if z and z.value else ""
            return "" if p == "_" else p
        except Exception:
            return ""

    def _open_file_selector(self, pad_idx):
        try:
            z = self.processor.controllers_dict["sample%d" % (pad_idx + 1)]
            z.nudge(0)
        except Exception as e:
            logging.warning("Eka Pads widget: file selector failed => %s", e)

    def _set_local_sel_pad(self, pad_idx):
        p = int(pad_idx) & 15
        self.sel_pad = p
        self._sel_pad_lock = (p, time.monotonic() + 0.60)
        self._last_param_ts = 0.0
        self._zset("sel_pad", p)

    def _get_pad_note(self, pad_idx):
        if self.notes_drag_override and self.notes_drag_override[0] == pad_idx:
            return int(self.notes_drag_override[1]) & 127
        if self.pads_data and 0 <= pad_idx < len(self.pads_data):
            return int(self.pads_data[pad_idx][15]) & 127
        return 36 + (pad_idx & 15)

    def _sync_note_encoders(self, row):
        if not self.pads_data:
            return
        row = int(row) & 3
        notes = tuple(int(self.pads_data[row * 4 + col][15]) & 127 for col in range(4))
        for col in range(4):
            self._zset("pad_note%d" % (col + 1), notes[col])
        self.last_synced_row_notes = notes

    def _close_notes_popup(self, restore_group=True):
        if not self.notes_popup:
            return
        self.notes_popup = False
        self.notes_reset_confirm_until = 0.0
        self.notes_drag_override = None
        self._zset("learn", 0)
        if restore_group:
            self._select_page(self.tab)

    def _sync_encoders_to_pad(self, pad_idx):
        """When Auto-Select or tap switches pad, update Zynthian's 12 pad zctrls to that pad's values."""
        if not self.pads_data or pad_idx < 0 or pad_idx >= EP_PADS:
            return
        p = self.pads_data[pad_idx]
        s_coarse = round(float(p[4]), 1)
        s_fine = round(max(-1.0, min(1.0, float(p[4]) - s_coarse)), 3)
        e_coarse = round(float(p[5]), 1)
        e_fine = round(max(-1.0, min(1.0, float(p[5]) - e_coarse)), 3)
        mapping = (
            ("pad_pitch",  p[0]),
            ("pad_decay",  p[1]),
            ("pad_filter", p[2]),
            ("pad_level",  p[3]),
            ("pad_start",  s_coarse),
            ("pad_start_fine", s_fine),
            ("pad_end",    int(round(p[5]))),
            ("pad_end_ctrl", e_coarse),
            ("pad_end_fine", e_fine),
            ("pad_mode",   p[6]),
            ("pad_punch",  p[7]),
            ("pad_drive",  p[8]),
            ("pad_pan",    p[9]),
            ("pad_vel",    p[10]),
            ("pad_choke",  p[11]),
            ("pad_width",  p[12]),
            ("pad_aux1",      p[16] if len(p) > 16 else 0.0),
            ("pad_aux2",      p[17] if len(p) > 17 else 0.0),
            ("pad_aux3",      p[18] if len(p) > 18 else 0.0),
            ("pad_aux4",      p[19] if len(p) > 19 else 0.0),
            ("pad_lfo1_rate", p[22] if len(p) > 22 else 1.5),
            ("pad_lfo2_rate", p[23] if len(p) > 23 else 4.0),
            ("pad_mod1_amt",  p[32] if len(p) > 32 else 0.0),
            ("pad_mod2_amt",  p[33] if len(p) > 33 else 0.0),
            ("pad_attack",    p[36] if len(p) > 36 else 0.0),
            ("pad_reso",      p[37] if len(p) > 37 else 20.0),
            ("pad_release",   p[40] if len(p) > 40 else 15.0),
            ("pad_speed",     p[41] if len(p) > 41 else 100.0),
        )
        for sym, val in mapping:
            self._zset(sym, val)
        self._sync_note_encoders(pad_idx // 4)
        scene = int(round(self._mon("out_seq_scene", 0)))
        ps, pe = self._pad_range_get(scene, pad_idx)
        self._zset("pad_steps", pe)
        self._zset("pad_beg", ps + 1)

    # ---------- JACK Aux Send -> Zynthian Mixbus Routing ----------

    def _get_zyngui(self):
        zg = getattr(self, "zyngui", None)
        if zg is not None:
            return zg
        return getattr(zynthian_gui_config, "zyngui", None)

    def _get_jclient(self):
        # 1. Try Zynthian's existing JACK client in zynautoconnect
        for mod_name in ("zynautoconnect.zynthian_autoconnect", "zynautoconnect", "zyngine.zynautoconnect"):
            try:
                mod = __import__(mod_name, fromlist=["jclient"])
                jc = getattr(mod, "jclient", None)
                if jc is not None:
                    return jc
            except Exception:
                pass
        # 2. Try zyngui / state_manager
        try:
            zg = self._get_zyngui()
            if zg is not None:
                jc = getattr(zg, "jclient", None) or getattr(getattr(zg, "state_manager", None), "jclient", None)
                if jc is not None:
                    return jc
        except Exception:
            pass
        # 3. Fallback: open a lightweight non-audio JACK client directly
        if self._own_jclient is None:
            try:
                import jack
                self._own_jclient = jack.Client("eka_pads_aux", no_start_server=True)
            except Exception:
                self._own_jclient = None
        return self._own_jclient

    def _get_aux_out_ports(self, jclient, aux_idx):
        if not jclient:
            return None
        suf_l = ":aux%d_l" % (aux_idx + 1)
        suf_r = ":aux%d_r" % (aux_idx + 1)
        jn = None
        try:
            jn = self.processor.get_jackname()
        except Exception:
            try:
                jn = self.processor.engine.jackname
            except Exception:
                jn = None
        try:
            all_outs = jclient.get_ports(is_audio=True, is_output=True)
        except Exception:
            return None
        pl = pr = None
        for p in all_outs:
            nm = p.name
            if jn and not nm.startswith(jn + ":"):
                continue
            if nm.endswith(suf_l):
                pl = p
            elif nm.endswith(suf_r):
                pr = p
        if pl and pr:
            return pl, pr
        # Retry without jackname filter if jackname differed
        pl = pr = None
        for p in all_outs:
            nm = p.name
            if nm.endswith(suf_l):
                pl = p
            elif nm.endswith(suf_r):
                pr = p
        if pl and pr:
            return pl, pr
        return None

    def _find_ports_by_prefix(self, all_ins, prefix):
        pref_l = prefix.lower()
        found = [p for p in all_ins if p.name.lower().startswith(pref_l)]
        if len(found) >= 2:
            return found[0], found[1]
        if len(found) == 1:
            return found[0], found[0]
        return None

    def _resolve_chain_audio_in(self, all_ins, chain):
        # 1. Try first audio FX processor in chain (so Aux sends hit the Mixbus FX!)
        try:
            slots = getattr(chain, "audio_slots", None) or []
            for slot in slots:
                for proc in (slot if isinstance(slot, (list, tuple)) else [slot]):
                    jn = None
                    if callable(getattr(proc, "get_jackname", None)):
                        jn = proc.get_jackname()
                    elif getattr(proc, "engine", None) is not None:
                        jn = getattr(proc.engine, "jackname", None)
                    if jn:
                        pair = self._find_ports_by_prefix(all_ins, jn + ":")
                        if pair:
                            return pair
        except Exception:
            pass
        # 2. Try chain.get_audio_in() / chain.audio_in
        try:
            ain = chain.get_audio_in() if callable(getattr(chain, "get_audio_in", None)) else getattr(chain, "audio_in", None)
            if isinstance(ain, str):
                ain = [ain]
            if ain:
                for pat in ain:
                    if not pat:
                        continue
                    pair = self._find_ports_by_prefix(all_ins, str(pat))
                    if pair:
                        return pair
        except Exception:
            pass
        # 3. Try zynmixer strip input (zynmixer:input_01a / input_01b, or return_...)
        try:
            mc = getattr(chain, "mixer_chan", None)
            if mc is not None and int(mc) >= 0:
                idx = int(mc) + 1
                for fmt in ("zynmixer:input_%02d", "ZynMixer:input_%02d", "zynmixer_bus:input_%02d"):
                    pair = self._find_ports_by_prefix(all_ins, fmt % idx)
                    if pair:
                        return pair
        except Exception:
            pass
        return None

    def _list_mixbus_targets(self):
        targets = [("", "Off", None)]
        jclient = self._get_jclient()
        if not jclient:
            return targets
        try:
            all_ins = list(jclient.get_ports(is_audio=True, is_input=True, is_physical=False))
        except Exception:
            try:
                all_ins = list(jclient.get_ports(is_audio=True, is_input=True))
            except Exception:
                return targets

        seen_ports = set()
        own_cid = getattr(self.processor, "chain_id", None)
        own_jn = None
        try:
            own_jn = self.processor.get_jackname()
        except Exception:
            pass

        # 1. Discover Zynthian chains (Mixbuses & Audio FX chains) via chain_manager
        try:
            zg = self._get_zyngui()
            cm = getattr(zg, "chain_manager", None) if zg else None
            chains = getattr(cm, "chains", None) if cm else None
            if chains:
                for cid, chain in chains.items():
                    if own_cid is not None and cid == own_cid:
                        continue
                    is_aud = False
                    try:
                        is_aud = bool(chain.is_audio())
                    except Exception:
                        pass
                    if not is_aud:
                        is_aud = bool(getattr(chain, "audio_slots", None) or
                                      getattr(chain, "audio_in", None) or
                                      getattr(chain, "mixer_chan", None) is not None or
                                      cid == 0)
                    if not is_aud:
                        continue
                    pair = self._resolve_chain_audio_in(all_ins, chain)
                    if not pair:
                        continue
                    key = (pair[0].name, pair[1].name)
                    if key in seen_ports:
                        continue
                    seen_ports.add(key)
                    try:
                        title = chain.get_title() or ("Main" if cid == 0 else ("Bus %s" % cid))
                    except Exception:
                        title = "Main" if cid == 0 else ("Bus %s" % cid)
                    targets.append(("chain:%s" % cid, title[:18], key))
        except Exception as e:
            logging.debug("Eka Pads widget: chain_manager scan error => %s", e)

        # 2. Direct JACK fallback: add any zynmixer / FX stereo input pairs not yet listed
        by_group = {}
        for p in all_ins:
            nm = p.name
            if own_jn and nm.startswith(own_jn + ":"):
                continue
            if ":" not in nm:
                continue
            cli, port = nm.split(":", 1)
            cli_l = cli.lower()
            if cli_l in ("system", "mod-monitor", "zynthian_gui", "jack_capture"):
                continue
            # Group zynmixer:input_01a & input_01b under "zynmixer:input_01"
            if cli_l.startswith("zynmixer") and len(port) > 1 and port[-1] in ("a", "b", "L", "R"):
                grp = "%s:%s" % (cli, port[:-1])
                label = port[:-1].replace("input_", "Mix ").replace("return_", "Ret ")
            else:
                grp = cli
                label = cli
            by_group.setdefault(grp, [label, []])[1].append(p)

        for grp, (label, plist) in by_group.items():
            if len(plist) >= 2:
                key = (plist[0].name, plist[1].name)
            elif len(plist) == 1:
                key = (plist[0].name, plist[0].name)
            else:
                continue
            if key in seen_ports:
                continue
            seen_ports.add(key)
            targets.append(("jack:%s" % grp, label[:18], key))

        return targets

    @staticmethod
    def _aux_escape(s):
        out = []
        for ch in str(s):
            if ch in ("%", " ", ";", "@", ",", "=", "~"):
                out.append("%%%02X" % ord(ch))
            else:
                out.append(ch)
        return "".join(out)

    @staticmethod
    def _aux_unescape(s):
        s = str(s)
        out = []
        i = 0
        n = len(s)
        while i < n:
            if s[i] == "%" and i + 2 < n:
                try:
                    out.append(chr(int(s[i + 1:i + 3], 16)))
                    i += 3
                    continue
                except ValueError:
                    pass
            out.append(s[i])
            i += 1
        return "".join(out)

    def _find_bus_send_ports(self, jclient, dst_l, dst_r):
        if not jclient or not dst_l or not dst_r:
            return None
        try:
            conns_l = [getattr(c, "name", str(c)) for c in jclient.get_all_connections(dst_l)]
            conns_r = [getattr(c, "name", str(c)) for c in jclient.get_all_connections(dst_r)]
        except Exception:
            return None
        bl = next((c for c in conns_l if c.lower().startswith("zynmixer") and ":send_" in c.lower()), None)
        br = next((c for c in conns_r if c.lower().startswith("zynmixer") and ":send_" in c.lower()), None)
        if bl and br:
            return (bl, br)
        return None

    def _format_aux_routes(self):
        jclient = self._get_jclient()
        parts = []
        for t in self.aux_targets:
            if t and t[0] and t[2]:
                pl, pr = t[2]
                seg = "%s@%s,%s" % (
                    self._aux_escape(t[0]),
                    self._aux_escape(pl),
                    self._aux_escape(pr),
                )
                bus = self._find_bus_send_ports(jclient, pl, pr)
                if bus:
                    seg += "~%s,%s" % (self._aux_escape(bus[0]), self._aux_escape(bus[1]))
                parts.append(seg)
            else:
                parts.append("")
        return ";".join(parts) if any(parts) else "_"

    def _apply_aux_route(self, aux_idx, target, persist=True):
        self.aux_targets[aux_idx] = target if (target and target[2]) else None
        if persist:
            rstr = self._format_aux_routes()
            self.last_aux_routes_str = rstr
            self._zset("aux_routes", rstr)
        jclient = self._get_jclient()
        if not jclient:
            return
        outs = self._get_aux_out_ports(jclient, aux_idx)
        if not outs:
            logging.warning("Eka Pads widget: aux%d output ports not found in JACK", aux_idx + 1)
            return
        want = target[2] if (target and target[2]) else (None, None)
        already = [False, False]
        for ch in (0, 1):
            p = outs[ch]
            w = want[ch]
            try:
                for dst in jclient.get_all_connections(p):
                    dname = getattr(dst, "name", str(dst))
                    if w and dname == w:
                        already[ch] = True
                    else:
                        jclient.disconnect(p, dst)
            except Exception:
                pass
        if target and target[2]:
            dst_l, dst_r = target[2]
            try:
                if not already[0]:
                    jclient.connect(outs[0], dst_l)
                if not already[1]:
                    jclient.connect(outs[1], dst_r)
                if not (already[0] and already[1]):
                    logging.info("Eka Pads widget: Aux %d -> %s (%s, %s)", aux_idx + 1, target[1], dst_l, dst_r)
            except Exception as e:
                logging.warning("Eka Pads widget: aux%d connect failed => %s", aux_idx + 1, e)

    def _cycle_aux_target(self, aux_idx):
        targets = self._list_mixbus_targets()
        cur = self.aux_targets[aux_idx]
        cur_id = cur[0] if cur else ""
        idx = 0
        for i, t in enumerate(targets):
            if t[0] == cur_id:
                idx = i
                break
        nxt = targets[(idx + 1) % len(targets)]
        self._apply_aux_route(aux_idx, nxt)

    def _sync_saved_aux_routes(self):
        try:
            z = self.processor.controllers_dict.get("aux_routes")
            val = str(z.value) if (z and z.value is not None) else ""
        except Exception:
            return
        if val == self.last_aux_routes_str:
            return
        now = time.monotonic()
        if not val or val == "_":
            for ai in range(4):
                if self.aux_targets[ai] is not None:
                    self._apply_aux_route(ai, None, persist=False)
            self.last_aux_routes_str = val
            self._aux_retry_after = 0.0
            return
        if now < self._aux_retry_after:
            return
        raw = val
        # Guard against legacy atom:Path values where lilv prepended a bundle directory
        if raw.startswith("/"):
            for marker in ("/chain:", "/jack:", "/;"):
                idx = raw.find(marker)
                if idx >= 0:
                    raw = raw[idx + 1:]
                    break
        parts = raw.split(";")
        targets = self._list_mixbus_targets()
        by_id = {t[0]: t for t in targets}
        jclient = self._get_jclient()
        in_names = None
        all_matched = True
        for ai in range(4):
            seg = parts[ai] if ai < len(parts) else ""
            if not seg:
                if self.aux_targets[ai] is not None:
                    self._apply_aux_route(ai, None, persist=False)
                continue
            if "@" in seg:
                tid_enc, p_enc = seg.split("@", 1)
                tid = self._aux_unescape(tid_enc)
                if "~" in p_enc:
                    p_enc = p_enc.split("~", 1)[0]
                if "," in p_enc:
                    pl_enc, pr_enc = p_enc.split(",", 1)
                    fb_pair = (self._aux_unescape(pl_enc), self._aux_unescape(pr_enc))
                else:
                    p0 = self._aux_unescape(p_enc)
                    fb_pair = (p0, p0)
            else:
                tid = self._aux_unescape(seg)
                fb_pair = None
            if tid in by_id:
                self._apply_aux_route(ai, by_id[tid], persist=False)
            elif fb_pair and fb_pair[0] and fb_pair[1] and jclient:
                if in_names is None:
                    try:
                        in_names = {p.name for p in jclient.get_ports(is_audio=True, is_input=True)}
                    except Exception:
                        in_names = set()
                if fb_pair[0] in in_names and fb_pair[1] in in_names:
                    label = fb_pair[0].split(":", 1)[0][:18]
                    self._apply_aux_route(ai, (tid or ("jack:" + label), label, fb_pair), persist=False)
                else:
                    all_matched = False
            else:
                all_matched = False
        # Only mark as synced once all saved Mixbus targets exist in JACK (retry if chains still loading)
        if all_matched:
            self._aux_retry_after = 0.0
            canon = self._format_aux_routes()
            if canon != val and canon != "_":
                self.last_aux_routes_str = canon
                self._zset("aux_routes", canon)
            else:
                self.last_aux_routes_str = val
        else:
            self._aux_retry_after = now + 0.5

    def _ensure_aux_routes(self):
        self._sync_saved_aux_routes()
        now = time.monotonic()
        if now < self.next_aux_check:
            return
        self.next_aux_check = now + 0.5
        if not any(self.aux_targets):
            return
        jclient = self._get_jclient()
        if not jclient:
            return
        for aux_idx, target in enumerate(self.aux_targets):
            if not target or not target[2]:
                continue
            outs = self._get_aux_out_ports(jclient, aux_idx)
            if not outs:
                continue
            dst_l, dst_r = target[2]
            try:
                conns_l = [getattr(c, "name", str(c)) for c in jclient.get_all_connections(outs[0])]
                conns_r = [getattr(c, "name", str(c)) for c in jclient.get_all_connections(outs[1])]
                if dst_l not in conns_l:
                    jclient.connect(outs[0], dst_l)
                if dst_r not in conns_r:
                    jclient.connect(outs[1], dst_r)
            except Exception:
                pass

    # ---------- Export Active Scene -> ZynSeq (polyrhythm LCM-aligned) ----------

    def _toast(self, text, secs=3.5):
        self.toast = text
        self.toast_until = time.monotonic() + secs

    @staticmethod
    def _is_zynseq_playing(state):
        names = []
        if zynseq_mod:
            for n in ("SEQ_PLAYING", "SEQ_STARTING", "SEQ_STOPPING", "SEQ_RESTARTING"):
                v = getattr(zynseq_mod, n, None)
                if v is not None:
                    names.append(v)
        if names:
            return state in names
        stopped = getattr(zynseq_mod, "SEQ_STOPPED", 0) if zynseq_mod else 0
        return state != stopped

    @staticmethod
    def _lcm(a, b):
        if a <= 0 or b <= 0:
            return max(1, a, b)
        return (a // math.gcd(a, b)) * b

    def _build_export_events(self, scene, max_steps=256):
        """Collect all audible active pads in `scene`, compute polyrhythmic LCM length
        (aligned to whole beats = multiples of 4 steps, capped at `max_steps`),
        and unroll all hits including swing, micro-timing and ratchet rolls."""
        if not self.scenes_data:
            return 0, [], False
        swing = float(self.shm_hdr[11]) if (self.shm_hdr and len(self.shm_hdr) > 11) else 50.0
        swing = max(50.0, min(75.0, swing))
        swing_shift = (swing - 50.0) / 50.0

        any_solo = bool(self.pads_data and any(p[14] for p in self.pads_data))
        active_pads = []
        for p in range(EP_PADS):
            pinfo = self.pads_data[p] if self.pads_data else None
            mute = pinfo[13] if pinfo else 0
            solo = pinfo[14] if pinfo else 0
            if any_solo:
                if not solo:
                    continue
            elif mute:
                continue
            ps, pe = self._pad_range_get(scene, p)
            plen = max(1, pe - ps)
            has_hit = any(self._step_get_raw(scene, p, st)[0] > 0 for st in range(ps, pe))
            if not has_hit:
                continue
            midi_note = int(pinfo[15]) if pinfo else (36 + p)
            active_pads.append((p, midi_note & 127, ps, plen))

        if not active_pads:
            return 0, [], False

        total = 4  # ZynSeq works in integer beats (4 steps per beat)
        capped = False
        for (_p, _mn, _ps, plen) in active_pads:
            nxt = self._lcm(total, plen)
            if nxt > max_steps:
                capped = True
                total = max_steps
                break
            total = nxt

        events = []  # list of (pos_in_steps, midi_note, vel, dur_steps)
        for (p, midi_note, ps, plen) in active_pads:
            for g in range(total):
                rel = g % plen
                vel, rb, _ch, _po, _fo = self._step_get_raw(scene, p, ps + rel)
                if vel <= 0:
                    continue
                roll = rb & 3
                m6 = (rb >> 2) & 0x3F
                if m6 >= 32:
                    m6 -= 64
                micro = m6 / 64.0
                sw = swing_shift if (rel & 1) else 0.0
                base_pos = (g + sw + micro) % float(total)
                if roll > 0:
                    sub = roll + 1
                    dur = max(0.15, 0.8 / float(sub))
                    for k in range(sub):
                        pos = (base_pos + k / float(sub)) % float(total)
                        events.append((pos, midi_note, max(1, min(127, vel)), dur))
                else:
                    events.append((base_pos, midi_note, max(1, min(127, vel)), 0.5))

        return total, events, capped

    def _export_to_zynseq(self, scene):
        self._read_lv2_view()
        sc = scene & 7
        if self._live_data_seq > 0 and self._scene_synced_seq[sc] != self._live_data_seq:
            self._pending_export_scene = sc
            self._toast("Syncing Scene %s for export..." % SCENE_NAMES[sc], secs=2.5)
            nxt = self._next_view_page()
            if nxt is not None and nxt != self._last_view_req:
                self._send_view_page(nxt)
            return
        self._pending_export_scene = None
        total_steps, events, capped = self._build_export_events(sc)
        if total_steps <= 0 or not events:
            self._toast("Export: Scene %s is empty" % SCENE_NAMES[scene & 7])
            return
        try:
            zg = self._get_zyngui()
            zs = zg.state_manager.zynseq
            lib = zs.libseq
        except Exception as e:
            logging.error("Eka Pads: ZynSeq unavailable => %s", e)
            self._toast("ZynSeq unavailable")
            return

        chan = None
        try:
            mc = self.processor.midi_chan
            if isinstance(mc, int) and 0 <= mc < 16:
                chan = mc
        except Exception:
            pass
        if chan is None:
            try:
                ch = zg.chain_manager.get_chain(self.processor.chain_id)
                mc = getattr(ch, "midi_chan", None)
                if isinstance(mc, int) and 0 <= mc < 16:
                    chan = mc
            except Exception:
                pass
        if chan is None:
            chan = 0

        def _valid_pat(p):
            return isinstance(p, int) and 0 < p < 0xFFFFFFFF

        def _cell_pat(sc_idx, ph_idx):
            try:
                return int(lib.getPattern(sc_idx, ph_idx, chan, 0, 0))
            except Exception:
                return 0xFFFFFFFF

        def _pat_is_empty(p):
            if not _valid_pat(p):
                return True
            try:
                return bool(zs.is_pattern_empty(p))
            except Exception:
                return bool(lib.isPatternEmpty(p))

        try:
            zscene = int(getattr(zs, "scene", 0))
            num_phrases = int(getattr(zs, "phrases", 0))
            cur_phrase = int(getattr(zs, "phrase", 0))
            if num_phrases > 0:
                cur_phrase = max(0, min(cur_phrase, num_phrases - 1))

            target_phrase = cur_phrase
            cell_pat = _cell_pat(zscene, cur_phrase)
            try:
                playing = self._is_zynseq_playing(lib.getPlayState(zscene, cur_phrase, chan))
            except Exception:
                playing = False

            if playing:
                target = cell_pat if _valid_pat(cell_pat) else None
            elif _pat_is_empty(cell_pat):
                target = cell_pat if _valid_pat(cell_pat) else None
            else:
                found_phrase = None
                for ph in range(num_phrases):
                    if _pat_is_empty(_cell_pat(zscene, ph)):
                        found_phrase = ph
                        break
                if found_phrase is not None:
                    target_phrase = found_phrase
                elif hasattr(zs, "insert_phrase"):
                    zs.insert_phrase(zscene, num_phrases)
                    target_phrase = num_phrases
                cell_pat = _cell_pat(zscene, target_phrase)
                target = cell_pat if _valid_pat(cell_pat) else None

            assign = False
            if not _valid_pat(target):
                if hasattr(lib, "createPattern"):
                    target = int(lib.createPattern())
                else:
                    target = None
                    for n in range(1, 1000):
                        if _pat_is_empty(n):
                            target = n
                            break
                if not _valid_pat(target):
                    raise RuntimeError("no free pattern")
                assign = True

            if assign:
                try:
                    lib.addPattern(zscene, target_phrase, chan, 0, 0, target, True)
                except TypeError:
                    lib.addPattern(zscene, target_phrase, chan, 0, 0, target)

            spb = 4
            beats = max(1, total_steps // spb)
            nsteps = beats * spb
            prev_pat = None
            try:
                prev_pat = int(lib.getPatternIndex())
            except Exception:
                prev_pat = None

            try:
                lib.selectPattern(target)
                lib.clearPattern(target)
                lib.setBeatsInPattern(target, beats)
                lib.setStepsPerBeat(spb)

                for (pos, note, vel, dur) in events:
                    step = int(pos)
                    off = pos - step
                    if off < 0.02:
                        off = 0.0
                    elif off > 0.98:
                        step += 1
                        off = 0.0
                    lib.addNote(step % nsteps, note, vel, dur, off)

                try:
                    lib.setChannel(zscene, target_phrase, chan, 0, chan)
                except Exception:
                    pass
                try:
                    lib.updateSequenceInfo()
                except Exception:
                    pass
            finally:
                if _valid_pat(prev_pat) and prev_pat != target:
                    try:
                        lib.selectPattern(prev_pat)
                    except Exception:
                        pass

            try:
                zs.refresh_state()
            except Exception:
                pass

            bars_f = beats / 4.0
            bars_s = ("%d bar%s" % (int(bars_f), "s" if int(bars_f) != 1 else "")) if (beats % 4 == 0) else ("%d beats" % beats)
            cap_s = " (max)" if capped else ""
            msg = "ZynSeq Ph%d Pat %d: %s (%d st)%s" % (target_phrase + 1, target, bars_s, nsteps, cap_s)
            logging.info("Eka Pads: exported Sc %s -> ch%d %s", SCENE_NAMES[scene & 7], chan, msg)
            self._toast(msg)
        except Exception as e:
            logging.error("Eka Pads: ZynSeq export failed => %s", e)
            self._toast("ZynSeq export failed")

    def _send_cmd(self, op, a=0, b=0, c=0, val=0):
        try:
            z = self.processor.controllers_dict["seq_cmd"]
            if op == CMD_TRIG_PAD:
                # Nonce in unused `c` bits ensures repeated hits on the same pad always trigger
                self._cmd_nonce = (self._cmd_nonce + 1) & 0x1F
                c = self._cmd_nonce
            packed = pack_cmd(op, a, b, c, val)
            if z.value == packed:
                z.set_value(0)
            z.set_value(packed)
            # Reset only one-shot / destructive commands to 0 so Zynthian snapshots never replay them
            is_oneshot = (
                op in (CMD_TRIG_PAD, CMD_CLEAR_SCENE, CMD_COPY_SCENE)
                or (op == CMD_CLEAR_PAD and val in (0, 0xFF))
                or (op == CMD_SET_MOD_AMT and ((a == 4 and c == 1) or (a == 5 and c in (7, 8, 9, 10)) or a >= 6))
            )
            if is_oneshot:
                z.set_value(0)
        except Exception:
            pass

    @staticmethod
    def _is_audio_file(fn):
        return fn.lower().endswith(AUDIO_EXTS)

    def _sample_step(self, pad_idx, delta):
        """Step to previous/next audio file in the pad's current folder (or factory/user kit dir)."""
        cur = self._pad_path(pad_idx)
        folder = os.path.dirname(cur) if cur else ""
        if not folder or not os.path.isdir(folder):
            for cand in (
                os.path.join(os.environ.get("ZYNTHIAN_MY_DATA_DIR", "/zynthian/zynthian-my-data"), "files/Samples"),
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples"),
            ):
                if os.path.isdir(cand):
                    folder = cand
                    break
        if not folder or not os.path.isdir(folder):
            self._toast("No sample folder found", secs=2.0)
            return
        try:
            files = sorted(f for f in os.listdir(folder) if self._is_audio_file(f))
        except Exception:
            files = []
        if not files:
            self._toast("Folder has no audio files", secs=2.0)
            return
        cur_base = os.path.basename(cur) if cur else ""
        try:
            idx = files.index(cur_base)
            nxt = files[(idx + delta) % len(files)]
        except ValueError:
            nxt = files[0] if delta >= 0 else files[-1]
        full = os.path.join(folder, nxt)
        same = (cur == full)
        self._zset("sample%d" % (pad_idx + 1), full)
        self._ensure_peaks(full, pad_idx)
        self._schedule_audition(pad_idx, 110, immediate=same)
        self._toast("P%d: %s" % (pad_idx + 1, short_sample_name(full, pad_idx)), secs=1.8)

    def _scan_kit_folders(self):
        """Find directories containing audio samples for 1-tap Folder Kit loading."""
        roots = [
            os.path.join(os.environ.get("ZYNTHIAN_MY_DATA_DIR", "/zynthian/zynthian-my-data"), "files/Samples"),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples"),
        ]
        cur = self._pad_path(self.sel_pad)
        if cur:
            pdir = os.path.dirname(cur)
            if pdir and pdir not in roots:
                roots.insert(0, pdir)
        found = []
        seen = set()
        for root in roots:
            if not root or not os.path.isdir(root):
                continue
            rreal = os.path.realpath(root)
            for dirpath, dirnames, filenames in os.walk(root):
                depth = dirpath[len(root):].count(os.sep)
                if depth > 2:
                    dirnames[:] = []
                    continue
                dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
                rp = os.path.realpath(dirpath)
                if rp in seen:
                    continue
                aud = [f for f in filenames if self._is_audio_file(f)]
                if aud:
                    seen.add(rp)
                    label = os.path.basename(dirpath) or dirpath
                    if rp == rreal and label == "samples":
                        label = "Factory Kit"
                    found.append((dirpath, label[:22], len(aud)))
                if len(found) >= 48:
                    break
        self.folder_list = found
        self.folder_page = 0

    def _load_folder_kit(self, folder_path):
        if not folder_path or not os.path.isdir(folder_path):
            return
        try:
            files = sorted(f for f in os.listdir(folder_path) if self._is_audio_file(f))
        except Exception:
            files = []
        if not files:
            self._toast("No audio files in folder", secs=2.5)
            return
        n = min(EP_PADS, len(files))
        for i in range(EP_PADS):
            if i < n:
                full = os.path.join(folder_path, files[i])
                self._zset("sample%d" % (i + 1), full)
            else:
                self._zset("sample%d" % (i + 1), "_")
        self._toast("Loaded %d pads from %s" % (n, os.path.basename(folder_path)), secs=2.5)

    # ---------- Freesound Browser & Auto-Cleanup Cache ----------

    def _schedule_audition(self, pad_idx, vel=115, immediate=False):
        """Trigger pad only after LV2 worker swaps the new sample (prevents 5ms cut-off)."""
        p = int(pad_idx) & 15
        v = max(1, min(127, int(vel)))
        if immediate or self._live_wave_seq <= 0:
            self._pending_audition = None
            self._send_cmd(CMD_TRIG_PAD, b=p, val=v)
        else:
            self._pending_audition = (p, self._live_wave_seq, time.monotonic() + 2.5, v)

    def _hook_arrow_nav(self):
        """Intercept Zynthian ALT/arrow & BACK CUIA on zyngui_control while Freesound popup is open."""
        ctl = getattr(self, "zyngui_control", None)
        if ctl is None:
            return
        for method in ("arrow_up", "arrow_down", "arrow_left", "arrow_right", "back_action"):
            cur = ctl.__dict__.get(method)
            if getattr(cur, "_eka_pads_fs_hook", False):
                cur._eka_pads_widget = self
                continue
            orig = getattr(ctl, method, None)
            def _make_wrapper(mname, orig_fn):
                def _wrapped(*a, **kw):
                    w = getattr(_wrapped, "_eka_pads_widget", None)
                    if w is not None and getattr(w, "shown", True) and getattr(w, "fs_popup", False):
                        fn = getattr(w, mname, None)
                        if callable(fn) and fn():
                            return True
                    return orig_fn(*a, **kw) if callable(orig_fn) else False
                _wrapped._eka_pads_fs_hook = True
                _wrapped._eka_pads_widget = self
                return _wrapped
            try:
                setattr(ctl, method, _make_wrapper(method, orig))
            except Exception:
                pass

    def arrow_up(self):
        if not self.fs_popup:
            return False
        self._fs_nav_queue.append("up")
        return True

    def arrow_down(self):
        if not self.fs_popup:
            return False
        self._fs_nav_queue.append("down")
        return True

    def arrow_left(self):
        if not self.fs_popup:
            return False
        self._fs_nav_queue.append("left")
        return True

    def arrow_right(self):
        if not self.fs_popup:
            return False
        self._fs_nav_queue.append("right")
        return True

    def back_action(self):
        if not self.fs_popup:
            return False
        self._fs_nav_queue.append("close")
        return True

    def _fs_go_page(self, page, redraw=True):
        """Navigate to a page in the active Freesound mode (search / similar / pack / saved)."""
        pg = max(1, min(self.fs_total_pages, int(page)))
        if self.fs_mode == "saved":
            self._fs_load_saved(pg, redraw=redraw)
        elif self.fs_mode == "similar" and self.fs_mode_arg:
            self._fs_start_similar({"id": self.fs_mode_arg[0], "name": self.fs_mode_arg[1]}, pg, redraw=redraw)
        elif self.fs_mode == "pack" and self.fs_mode_arg:
            self._fs_start_pack({"pack_id": self.fs_mode_arg[0], "name": self.fs_mode_arg[1]}, pg, redraw=redraw)
        else:
            self._fs_start_search(pg, redraw=redraw, fallback=self._fs_fb_level)

    def _fs_process_nav(self):
        """Drain queued ALT/arrow/BACK navigation and keyboard callbacks safely on Tk main thread."""
        if self._fs_pending_key is not None:
            k = (self._fs_pending_key or "").strip()
            self._fs_pending_key = None
            try:
                _freesound_save_key(k)
                self.fs_status = "API key saved — tap Search or a Tag" if k else "API key cleared"
                self._toast("Freesound key saved" if k else "Freesound key cleared", secs=2.0)
            except Exception as e:
                self.fs_status = "Key save error: %s" % str(e)[:36]

        if self._fs_pending_query is not None:
            q = (self._fs_pending_query or "").strip()
            self._fs_pending_query = None
            self.fs_query = q
            self.fs_page = 1
            if self.fs_mode == "saved":
                self._fs_load_saved(1, redraw=False)
            else:
                self._fs_start_search(1, redraw=False)

        if not self._fs_nav_queue:
            return
        actions = list(self._fs_nav_queue)
        self._fs_nav_queue.clear()

        picked = False
        for act in actions:
            if act == "close":
                self._fs_close()
                return
            if act == "left":
                if self.fs_page > 1 and not self.fs_busy:
                    self._fs_auto_pick = "first"
                    self._fs_go_page(self.fs_page - 1, redraw=False)
                return
            if act == "right":
                if self.fs_page < self.fs_total_pages and not self.fs_busy:
                    self._fs_auto_pick = "first"
                    self._fs_go_page(self.fs_page + 1, redraw=False)
                return
            if not self.fs_results:
                continue
            if act == "down":
                if self.fs_sel < 0:
                    self.fs_sel = 0
                    picked = True
                elif self.fs_sel + 1 < len(self.fs_results):
                    self.fs_sel += 1
                    picked = True
                elif self.fs_page < self.fs_total_pages and not self.fs_busy:
                    self._fs_auto_pick = "first"
                    self._fs_go_page(self.fs_page + 1, redraw=False)
                    return
            elif act == "up":
                if self.fs_sel <= 0:
                    if self.fs_page > 1 and not self.fs_busy:
                        self._fs_auto_pick = "last"
                        self._fs_go_page(self.fs_page - 1, redraw=False)
                        return
                    self.fs_sel = 0
                    picked = True
                else:
                    self.fs_sel -= 1
                    picked = True
        if picked and 0 <= self.fs_sel < len(self.fs_results):
            self._fs_download_and_load(self.fs_results[self.fs_sel], cancel_active=True, redraw=False)

    def _fs_open(self, pad_idx=None):
        p = (self.sel_pad if pad_idx is None else int(pad_idx)) & 15
        self._hook_arrow_nav()
        self.fs_popup = True
        self.fs_pad = p
        self._set_local_sel_pad(p)
        self.fs_orig_samples = {p: self._pad_path(p)}
        self.fs_loaded_id = {}
        self.fs_dl_id = None
        self.fs_recent = _freesound_load_recent()
        if self.fs_results and not (0 <= self.fs_sel < len(self.fs_results)):
            self.fs_sel = 0
        key = _freesound_load_key()
        if not key and self.fs_mode != "saved":
            self.fs_status = "Tap 'Key' to set API token, or 'Saved' for offline"
        elif not self.fs_results and not self.fs_busy:
            self.fs_status = "Tap Search or a Tag chip to find sounds"
        self.refresh_gui()

    def _fs_cancel_prefetch(self):
        pjob = self._fs_prefetch_job
        if pjob is not None:
            proc, tmp_path = pjob[0], pjob[1]
            try:
                if proc.poll() is None:
                    proc.kill()
            except Exception:
                pass
            try:
                if tmp_path and os.path.isfile(tmp_path):
                    os.unlink(tmp_path)
            except Exception:
                pass
            self._fs_prefetch_job = None

    def _fs_cancel_jobs(self):
        for attr in ("_fs_search_job", "_fs_dl_job"):
            job = getattr(self, attr, None)
            if job is not None:
                proc, tmp_path = job[0], job[1]
                try:
                    if proc.poll() is None:
                        proc.kill()
                except Exception:
                    pass
                try:
                    if tmp_path and os.path.isfile(tmp_path):
                        os.unlink(tmp_path)
                except Exception:
                    pass
                setattr(self, attr, None)
        self._fs_cancel_prefetch()
        self.fs_busy = False
        self.fs_dl_id = None

    def _fs_close(self):
        if not self.fs_popup:
            return
        self._fs_cancel_jobs()
        self.fs_popup = False
        self._fs_cleanup_unused()
        self.fs_session_files.clear()
        self.fs_orig_samples.clear()
        self.refresh_gui()

    def _fs_set_pad(self, pad_idx):
        p = int(pad_idx) & 15
        self.fs_pad = p
        self._set_local_sel_pad(p)
        if p not in self.fs_orig_samples:
            self.fs_orig_samples[p] = self._pad_path(p)
        self._fs_cleanup_unused()
        self.refresh_gui()

    def _fs_revert(self):
        p = self.fs_pad & 15
        if p not in self.fs_orig_samples:
            return
        orig = self.fs_orig_samples[p]
        self._zset("sample%d" % (p + 1), orig if orig else "_")
        if orig:
            self._ensure_peaks(orig, p)
        self.fs_loaded_id.pop(p, None)
        self._fs_cleanup_unused()
        self._toast("P%d reverted" % (p + 1), secs=1.5)
        self.refresh_gui()

    def _fs_cleanup_unused(self):
        """Remove session-downloaded audition files not currently assigned to any pad."""
        if not self.fs_session_files:
            return
        used = set()
        for i in range(EP_PADS):
            pp = self._pad_path(i)
            if pp:
                used.add(os.path.realpath(pp))
        for op in self.fs_orig_samples.values():
            if op:
                used.add(os.path.realpath(op))
        for fp in list(self.fs_session_files):
            try:
                rp = os.path.realpath(fp)
            except Exception:
                rp = fp
            if rp not in used:
                try:
                    if os.path.isfile(fp):
                        os.unlink(fp)
                except Exception:
                    pass
                self.fs_session_files.discard(fp)

    def _fs_schedule_refresh(self):
        try:
            self.after(0, self.refresh_gui)
        except Exception:
            pass

    def _fs_open_keyboard(self, mode):
        zg = self._get_zyngui()
        if zg and hasattr(zg, "show_keyboard"):
            if mode == "key":
                zg.show_keyboard(self._fs_on_key_entered, _freesound_load_key())
            else:
                zg.show_keyboard(self._fs_on_query_entered, self.fs_query)
        else:
            if mode == "key":
                self._toast("Set FREESOUND_API_KEY or .freesound_api_key", secs=2.5)
            else:
                self._toast("Keyboard unavailable — use Tag chips", secs=2.0)

    def _fs_on_query_entered(self, text):
        self._fs_pending_query = text if text is not None else ""

    def _fs_on_key_entered(self, text):
        self._fs_pending_key = text if text is not None else ""

    def _fs_toggle_tag(self, tag):
        if tag in self.fs_tags:
            self.fs_tags.remove(tag)
        else:
            if len(self.fs_tags) >= 3:
                self.fs_tags.pop(0)
            self.fs_tags.append(tag)
            if tag == "loop" and self.fs_dur_idx == 1:
                self.fs_dur_idx = 3  # <15s so loops are not filtered out by <2s one-shot default
        self.fs_page = 1
        if self.fs_query or self.fs_tags:
            self._fs_start_search(1)
        else:
            self.fs_results = []
            self.fs_total_count = 0
            self.fs_total_pages = 1
            self.fs_status = "Tap Search or a Tag chip to find sounds"
            self.refresh_gui()

    def _fs_poll_jobs(self):
        """Poll non-blocking curl search/download subprocesses (no background threads)."""
        self._fs_process_nav()
        sjob = self._fs_search_job
        if sjob is not None:
            proc, tmp_path, gen, cache_key = sjob
            rc = proc.poll()
            if rc is not None:
                self._fs_search_job = None
                out_code = ""
                err_txt = ""
                try:
                    if proc.stdout:
                        out_code = proc.stdout.read().decode("utf-8", errors="replace").strip()
                    if proc.stderr:
                        err_txt = proc.stderr.read().decode("utf-8", errors="replace").strip()
                except Exception:
                    pass
                raw_json = ""
                try:
                    if os.path.isfile(tmp_path):
                        with open(tmp_path, "r", encoding="utf-8", errors="replace") as f:
                            raw_json = f.read()
                        os.unlink(tmp_path)
                except Exception:
                    pass
                if gen == self.fs_req_gen:
                    self.fs_busy = False
                    http_code = int(out_code) if out_code.isdigit() else 0
                    if rc != 0:
                        self.fs_status = "Network error: %s" % (err_txt or ("exit %d" % rc))[:32]
                    elif http_code == 401:
                        self.fs_status = "Invalid API key (401) — tap 'Key'"
                    elif http_code == 429:
                        self.fs_status = "Rate limit (429) — try again soon"
                    elif http_code >= 400:
                        self.fs_status = "HTTP error %d" % http_code
                    else:
                        try:
                            data = json.loads(raw_json) if raw_json else {}
                            items = []
                            for row in data.get("results") or ():
                                prev = row.get("previews") or {}
                                dl_url = prev.get("preview-hq-ogg") or prev.get("preview-lq-ogg")
                                ext = ".ogg"
                                if not dl_url:
                                    dl_url = prev.get("preview-hq-mp3") or prev.get("preview-lq-mp3")
                                    ext = ".mp3"
                                if not dl_url:
                                    continue
                                items.append({
                                    "id": int(row.get("id", 0)),
                                    "name": str(row.get("name") or "sound"),
                                    "duration": float(row.get("duration") or 0.0),
                                    "tags": list(row.get("tags") or ())[:4],
                                    "url": dl_url,
                                    "ext": ext,
                                    "username": str(row.get("username") or ""),
                                    "rating": float(row.get("avg_rating") or 0.0),
                                    "pack_id": _freesound_extract_pack_id(row.get("pack")),
                                })
                            cnt = int(data.get("count") or len(items))
                            # Smart fallback cascade if exact search query returned 0 results on page 1
                            if not items and self.fs_mode == "search" and self.fs_page == 1:
                                dur_cur = FREESOUND_DUR_FILTERS[self.fs_dur_idx % len(FREESOUND_DUR_FILTERS)][1]
                                eff_q = self._fs_eff_query or self.fs_query
                                if self._fs_fb_level == 0 and dur_cur is not None and dur_cur < 10.0:
                                    self._fs_start_search(1, redraw=False, fallback=1)
                                    return
                                if self._fs_fb_level < 2 and eff_q and (len(eff_q.split()) >= 2 or self.fs_tags):
                                    self._fs_start_search(1, redraw=False, fallback=2)
                                    return
                            total_pages = max(1, (cnt + FREESOUND_PAGE_SIZE - 1) // FREESOUND_PAGE_SIZE)
                            note = ""
                            if self.fs_mode == "similar":
                                note = " similar"
                            elif self.fs_mode == "pack":
                                note = " in pack"
                            elif self._fs_eff_query and self._fs_eff_query.lower() != self.fs_query.lower():
                                note = " (%s)" % self._fs_eff_query
                            elif self._fs_fb_level >= 2:
                                note = " (broad)"
                            elif self._fs_fb_level == 1:
                                note = " (<10s)"
                            if cache_key is not None and items:
                                if len(self._fs_page_cache) >= 24:
                                    self._fs_page_cache.pop(next(iter(self._fs_page_cache)))
                                self._fs_page_cache[cache_key] = (items, cnt, total_pages, note)
                            self._fs_apply_page_results(items, cnt, total_pages, note)
                        except Exception as e:
                            self.fs_status = "Parse error: %s" % str(e)[:30]

        djob = self._fs_dl_job
        if djob is not None:
            proc, tmp_path, dst_path, pad_idx, sid, sname = djob
            rc = proc.poll()
            if rc is not None:
                self._fs_dl_job = None
                self.fs_dl_id = None
                err_txt = ""
                try:
                    if proc.stderr:
                        err_txt = proc.stderr.read().decode("utf-8", errors="replace").strip()
                except Exception:
                    pass
                try:
                    if rc == 0 and os.path.isfile(tmp_path) and os.path.getsize(tmp_path) > 0:
                        os.replace(tmp_path, dst_path)
                        self.fs_session_files.add(dst_path)
                        self._fs_assign_path(pad_idx, dst_path, sid, sname)
                        self.fs_status = "Loaded onto P%d" % (pad_idx + 1)
                        self._fs_maybe_prefetch()
                    else:
                        if os.path.isfile(tmp_path):
                            os.unlink(tmp_path)
                        self.fs_status = "Download failed: %s" % (err_txt or ("exit %d" % rc))[:28]
                except Exception as e:
                    try:
                        if os.path.isfile(tmp_path):
                            os.unlink(tmp_path)
                    except Exception:
                        pass
                    self.fs_status = "Download failed: %s" % str(e)[:28]

        pjob = self._fs_prefetch_job
        if pjob is not None:
            proc, tmp_path, dst_path, _psid = pjob
            rc = proc.poll()
            if rc is not None:
                self._fs_prefetch_job = None
                try:
                    if rc == 0 and os.path.isfile(tmp_path) and os.path.getsize(tmp_path) > 0:
                        os.replace(tmp_path, dst_path)
                        self.fs_session_files.add(dst_path)
                    elif os.path.isfile(tmp_path):
                        os.unlink(tmp_path)
                except Exception:
                    try:
                        if os.path.isfile(tmp_path):
                            os.unlink(tmp_path)
                    except Exception:
                        pass

    def _fs_apply_page_results(self, items, cnt, total_pages, note=""):
        self.fs_results = list(items)
        self.fs_total_count = int(cnt)
        self.fs_total_pages = max(1, int(total_pages))
        if items:
            self.fs_status = "%d sounds%s" % (cnt, note)
            ap = self._fs_auto_pick
            self._fs_auto_pick = None
            if ap == "last":
                self.fs_sel = len(items) - 1
                self._fs_download_and_load(items[self.fs_sel], cancel_active=True, redraw=False)
            elif ap == "first":
                self.fs_sel = 0
                self._fs_download_and_load(items[0], cancel_active=True, redraw=False)
            else:
                self.fs_sel = 0
                self._fs_maybe_prefetch()
        else:
            self.fs_status = "No sounds found"
            self._fs_auto_pick = None
            self.fs_sel = -1

    def _fs_launch_api(self, url, cache_key, status_msg, page, redraw=True):
        if cache_key is not None and cache_key in self._fs_page_cache:
            self.fs_page = max(1, int(page))
            self.fs_busy = False
            items, cnt, total_pages, note = self._fs_page_cache[cache_key]
            self._fs_apply_page_results(items, cnt, total_pages, note)
            if redraw:
                self.refresh_gui()
            return
        if self._fs_search_job is not None:
            old_p, old_tmp = self._fs_search_job[0], self._fs_search_job[1]
            try:
                if old_p.poll() is None:
                    old_p.kill()
            except Exception:
                pass
            try:
                if os.path.isfile(old_tmp):
                    os.unlink(old_tmp)
            except Exception:
                pass
            self._fs_search_job = None
        self.fs_req_gen += 1
        gen = self.fs_req_gen
        self.fs_page = max(1, int(page))
        self.fs_busy = True
        self.fs_status = status_msg
        tmp_path = os.path.join(tempfile.gettempdir(), "eka_fs_search_%d_%d.json" % (os.getpid(), gen))
        try:
            proc = subprocess.Popen(
                ["curl", "-sS", "-L", "--max-time", "12", "-A", "EkaPads-Zynthian/1.0",
                 "-w", "%{http_code}", "-o", tmp_path, url],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            self._fs_search_job = (proc, tmp_path, gen, cache_key)
        except Exception as e:
            self.fs_busy = False
            self.fs_status = "Search error: %s" % str(e)[:32]
        if redraw:
            self.refresh_gui()

    def _fs_record_recent(self, query):
        q = (query or "").strip()
        if not q:
            return
        cur = [q] + [x for x in self.fs_recent if x.lower() != q.lower()]
        self.fs_recent = _freesound_save_recent(cur)

    def _fs_start_search(self, page=1, redraw=True, fallback=0):
        self.fs_mode = "search"
        self.fs_mode_arg = None
        key = _freesound_load_key()
        if not key:
            self.fs_status = "No API key — tap 'Key' to enter token"
            self.fs_busy = False
            if redraw:
                self.refresh_gui()
            return
        if not self.fs_query and not self.fs_tags:
            self.fs_status = "Enter search words or pick a Tag"
            self.fs_busy = False
            if redraw:
                self.refresh_gui()
            return
        if page == 1 and fallback == 0 and self.fs_query:
            self._fs_record_recent(self.fs_query)
        self._fs_fb_level = int(fallback)
        eff_q, fixed = _freesound_fix_typos(self.fs_query)
        self._fs_eff_query = eff_q if fixed else self.fs_query
        if fallback >= 2:
            st = "Broadening search..."
        elif fallback == 1:
            st = "Searching longer sounds..."
        elif fixed:
            st = "Searching '%s'..." % eff_q[:24]
        else:
            st = "Searching Freesound..."
        dur_val = FREESOUND_DUR_FILTERS[self.fs_dur_idx % len(FREESOUND_DUR_FILTERS)][1]
        if fallback == 1 and dur_val is not None and dur_val < 10.0:
            dur_val = 10.0
        elif fallback >= 2:
            dur_val = None if (dur_val is None or dur_val >= 10.0) else 15.0
        sort_key = FREESOUND_SORTS[self.fs_sort_idx % len(FREESOUND_SORTS)][1]
        pg = max(1, int(page))
        url = _freesound_build_url(
            self._fs_eff_query, self.fs_tags, dur_val, pg, key,
            relaxed=(fallback >= 2), sort_key=sort_key,
        )
        ck = ("search", self._fs_eff_query.lower(), tuple(self.fs_tags), dur_val, sort_key, self._fs_fb_level, pg)
        self._fs_launch_api(url, ck, st, pg, redraw=redraw)

    def _fs_start_similar(self, item, page=1, redraw=True):
        if not item or int(item.get("id") or 0) <= 0:
            return
        key = _freesound_load_key()
        if not key:
            self.fs_status = "No API key — tap 'Key' to enter token"
            if redraw:
                self.refresh_gui()
            return
        sid = int(item["id"])
        sname = str(item.get("name") or "sound")
        self.fs_mode = "similar"
        self.fs_mode_arg = (sid, sname)
        pg = max(1, int(page))
        url = _freesound_build_similar_url(sid, pg, key)
        ck = ("similar", sid, pg)
        self._fs_launch_api(url, ck, "Finding similar to %s..." % sname[:18], pg, redraw=redraw)

    def _fs_start_pack(self, item, page=1, redraw=True):
        if not item or not item.get("pack_id"):
            return
        key = _freesound_load_key()
        if not key:
            self.fs_status = "No API key — tap 'Key' to enter token"
            if redraw:
                self.refresh_gui()
            return
        pid = int(item["pack_id"])
        sname = str(item.get("name") or "pack")
        self.fs_mode = "pack"
        self.fs_mode_arg = (pid, sname)
        pg = max(1, int(page))
        url = _freesound_build_pack_url(pid, pg, key)
        ck = ("pack", pid, pg)
        self._fs_launch_api(url, ck, "Loading pack #%d..." % pid, pg, redraw=redraw)

    def _fs_load_saved(self, page=1, redraw=True):
        self._fs_cancel_jobs()
        self.fs_mode = "saved"
        self.fs_mode_arg = None
        all_saved = _freesound_list_saved(self.fs_query)
        cnt = len(all_saved)
        total_pages = max(1, (cnt + FREESOUND_PAGE_SIZE - 1) // FREESOUND_PAGE_SIZE)
        pg = max(1, min(total_pages, int(page)))
        self.fs_page = pg
        start = (pg - 1) * FREESOUND_PAGE_SIZE
        page_items = all_saved[start:start + FREESOUND_PAGE_SIZE]
        self._fs_apply_page_results(page_items, cnt, total_pages, " saved")
        if not page_items:
            self.fs_status = "No saved Freesound files yet"
        if redraw:
            self.refresh_gui()

    def _fs_random_page(self):
        if self.fs_busy or self.fs_total_pages <= 1:
            return
        max_p = min(self.fs_total_pages, 50)
        cand = [p for p in range(1, max_p + 1) if p != self.fs_page]
        if not cand:
            return
        rp = random.choice(cand)
        self._fs_auto_pick = "first"
        self._fs_go_page(rp, redraw=True)

    def _fs_maybe_prefetch(self):
        """Quietly pre-download the next result row so arrow-down surfing feels instant."""
        if not self.fs_popup or self.fs_mode == "saved":
            return
        if self._fs_dl_job is not None or self._fs_prefetch_job is not None or not self.fs_results:
            return
        ni = (self.fs_sel + 1) if self.fs_sel >= 0 else 0
        if not (0 <= ni < len(self.fs_results)):
            return
        item = self.fs_results[ni]
        dl_url = item.get("url")
        if not dl_url:
            return
        sid = int(item["id"])
        fdir = _freesound_dir()
        fname = _freesound_sanitize_filename(sid, item.get("name"), item.get("ext", ".ogg"))
        dst = os.path.join(fdir, fname)
        if os.path.isfile(dst) and os.path.getsize(dst) > 0:
            return
        tmp = dst + ".pre.part"
        try:
            os.makedirs(fdir, exist_ok=True)
            proc = subprocess.Popen(
                ["curl", "-sS", "-L", "-f", "--max-time", "20", "-A", "EkaPads-Zynthian/1.0",
                 "-o", tmp, dl_url],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            self._fs_prefetch_job = (proc, tmp, dst, sid)
        except Exception:
            pass

    def _fs_assign_path(self, pad_idx, full_path, sound_id, name):
        p = int(pad_idx) & 15
        same = (self._pad_path(p) == full_path)
        self._zset("sample%d" % (p + 1), full_path)
        self._ensure_peaks(full_path, p)
        self._schedule_audition(p, 115, immediate=same)
        self.fs_loaded_id[p] = sound_id
        self._fs_cleanup_unused()
        self._toast("P%d: %s" % (p + 1, _clean_sample_name(full_path, p)[:18]), secs=1.8)

    def _fs_download_and_load(self, item, cancel_active=False, redraw=True):
        if not item:
            return
        sid = int(item["id"])
        p = self.fs_pad & 15
        local_path = item.get("local_path")
        if local_path and os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
            self._fs_assign_path(p, local_path, sid, item.get("name"))
            if redraw:
                self.refresh_gui()
            return
        if not item.get("url"):
            return
        fdir = _freesound_dir()
        fname = _freesound_sanitize_filename(sid, item.get("name"), item.get("ext", ".ogg"))
        dst = os.path.join(fdir, fname)
        if self._fs_dl_job is not None:
            if not cancel_active:
                return
            old_p, old_tmp = self._fs_dl_job[0], self._fs_dl_job[1]
            try:
                if old_p.poll() is None:
                    old_p.kill()
            except Exception:
                pass
            try:
                if os.path.isfile(old_tmp):
                    os.unlink(old_tmp)
            except Exception:
                pass
            self._fs_dl_job = None
            self.fs_dl_id = None
        if os.path.isfile(dst) and os.path.getsize(dst) > 0:
            self._fs_assign_path(p, dst, sid, item.get("name"))
            self._fs_maybe_prefetch()
            if redraw:
                self.refresh_gui()
            return
        # Promote matching background prefetch to active download instead of restarting
        if self._fs_prefetch_job is not None:
            pp, ptmp, pdst, psid = self._fs_prefetch_job
            self._fs_prefetch_job = None
            if psid == sid and pdst == dst:
                self.fs_dl_id = sid
                self.fs_status = "Downloading %s..." % str(item.get("name") or "")[:24]
                self._fs_dl_job = (pp, ptmp, pdst, p, sid, item.get("name") or "sound")
                if redraw:
                    self.refresh_gui()
                return
            try:
                if pp.poll() is None:
                    pp.kill()
            except Exception:
                pass
            try:
                if ptmp and os.path.isfile(ptmp):
                    os.unlink(ptmp)
            except Exception:
                pass
        self.fs_dl_id = sid
        self.fs_status = "Downloading %s..." % str(item.get("name") or "")[:24]
        dl_url = item["url"]
        sname = item.get("name") or "sound"
        tmp = dst + ".part"
        try:
            os.makedirs(fdir, exist_ok=True)
            proc = subprocess.Popen(
                ["curl", "-sS", "-L", "-f", "--max-time", "25", "-A", "EkaPads-Zynthian/1.0",
                 "-o", tmp, dl_url],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            )
            self._fs_dl_job = (proc, tmp, dst, p, sid, sname)
        except Exception as e:
            self.fs_dl_id = None
            self.fs_status = "Download failed: %s" % str(e)[:28]
        if redraw:
            self.refresh_gui()

    def _get_pad_peaks(self, pad_idx, path=None):
        if pad_idx is not None and 0 <= pad_idx < EP_PADS:
            pk = self.pad_peaks[pad_idx]
            if pk is not None:
                return pk
        if path:
            return self.peak_cache.get(path)
        return None

    def _send_pad_range(self, pad_idx, sp, ep):
        """Send 12-bit 0.03125%-resolution Start/End (0..3200 via a=4) and return quantized (sp, ep)."""
        sv = max(0, min(3196, int(round(float(sp) * 32.0))))
        ev = max(sv + 4, min(3200, int(round(float(ep) * 32.0))))
        self._send_cmd(CMD_SET_MOD_AMT, a=4, b=pad_idx, c=2 + ((sv >> 8) & 15), val=(sv & 0xFF))
        self._send_cmd(CMD_SET_MOD_AMT, a=4, b=pad_idx, c=16 + ((ev >> 8) & 15), val=(ev & 0xFF))
        return round(sv * (100.0 / 3200.0), 3), round(ev * (100.0 / 3200.0), 3)

    def _compute_slices(self, path, mode, sens, pad_idx=None):
        """Return list of (start_pct, end_pct) tuples in [0..100] for Auto-Slice."""
        if mode in (0, 1, 2):
            n = (4, 8, 16)[mode]
            return [(i * 100.0 / n, (i + 1) * 100.0 / n) for i in range(n)]
        # Mode 3: Log-compressed adaptive transient onset detection with attack backtrack
        peaks = self._get_pad_peaks(pad_idx, path)
        if not peaks or len(peaks) < 8:
            return [(i * 100.0 / 8.0, (i + 1) * 100.0 / 8.0) for i in range(8)]
        n = len(peaks)
        env = [max(abs(mn), abs(mx)) for (mn, mx) in peaks]
        mx_e = max(env) or 1.0
        env = [e / mx_e for e in env]
        # Log-compressed envelope boosts quiet percussive hits (hi-hats, ghost snares)
        log_k = 12.0
        inv_log = 1.0 / math.log1p(log_k)
        lenv = [math.log1p(log_k * e) * inv_log for e in env]
        # 2-bin positive onset rise (catches both sharp 1-bin and 2-bin attacks)
        rise = [0.0] * n
        for i in range(1, n):
            prev_min = lenv[i - 1] if i == 1 else min(lenv[i - 1], lenv[i - 2])
            d = lenv[i] - prev_min
            rise[i] = d if d > 0.0 else 0.0
        # Adaptive local baseline rejects ripples in loud decay tails
        win = 6
        novelty = [0.0] * n
        for i in range(1, n):
            w0 = max(0, i - win)
            w1 = min(n, i + win + 1)
            loc_mean = sum(rise[w0:w1]) / float(w1 - w0)
            nv = rise[i] - 0.55 * loc_mean
            novelty[i] = nv if nv > 0.0 else 0.0
        # Threshold & min_gap controlled by sensitivity (0..100%)
        s_norm = max(0, min(100, sens)) / 100.0
        thr = 0.34 - 0.28 * s_norm
        amp_floor = 0.08 - 0.05 * s_norm
        min_gap = max(3, int(round(n / (28.0 + 28.0 * s_norm))))
        # Detect first active sound instead of pinning Slice 1 to 0%
        first_idx = 0
        for i in range(0, n - 2):
            if env[i] >= max(0.04, amp_floor):
                first_idx = max(0, i - 1)  # 1-bin pre-roll to preserve attack
                break
        # Collect ALL onset candidates across the entire sample (no early break!)
        cands = []  # (onset_idx, strength)
        for i in range(max(2, first_idx + min_gap), n - 1):
            nv = novelty[i]
            if nv >= thr and env[i] >= amp_floor:
                prev_nv = novelty[i - 1]
                next_nv = novelty[i + 1] if (i + 1 < n) else 0.0
                if nv >= prev_nv and nv >= next_nv:
                    # Backtrack up to 2 bins to the true attack start (valley before peak)
                    st = i
                    for _ in range(2):
                        if st > 0 and env[st - 1] < env[st] and env[st - 1] <= env[i] * 0.55:
                            st -= 1
                        else:
                            break
                    if cands and (st - cands[-1][0]) < min_gap:
                        if nv > cands[-1][1]:
                            cands[-1] = (st, nv)
                    elif st > first_idx + 1:
                        cands.append((st, nv))
        # If more than 16 hits detected, keep the 16 strongest across the full sample
        if len(cands) > EP_PADS - 1:
            cands.sort(key=lambda item: item[1], reverse=True)
            cands = cands[:EP_PADS - 1]
            cands.sort(key=lambda item: item[0])
        starts = [first_idx] + [st for (st, _) in cands]
        if len(starts) < 2:
            s0 = (first_idx * 100.0) / float(n)
            if s0 >= 80.0:
                s0 = 0.0
            span = 100.0 - s0
            return [(s0 + i * span / 8.0, s0 + (i + 1) * span / 8.0) for i in range(8)]
        out = []
        for idx, st in enumerate(starts):
            en = starts[idx + 1] if idx + 1 < len(starts) else n
            s_pct = (st * 100.0) / float(n)
            e_pct = (en * 100.0) / float(n)
            if e_pct > s_pct + 0.5:
                out.append((s_pct, e_pct))
        return out[:EP_PADS]

    def _apply_auto_slice(self, src_pad):
        path = self._pad_path(src_pad)
        if not path:
            self._toast("Load a sample first", secs=2.0)
            return
        slices = self._compute_slices(path, self.slice_mode, self.slice_sens, pad_idx=src_pad)
        base_pad = 0 if self.slice_from_p1 else src_pad
        applied = 0
        for i, (sp, ep) in enumerate(slices):
            tp = base_pad + i
            if tp >= EP_PADS:
                break
            self._zset("sample%d" % (tp + 1), path)
            self._send_pad_range(tp, sp, ep)
            if self.slice_choke:
                self._send_cmd(CMD_SET_MOD_AMT, a=5, b=tp, c=6, val=1)
            applied += 1
        self.last_synced_pad = -1
        self._toast("Sliced %d pads (P%d..P%d)" % (applied, base_pad + 1, base_pad + applied), secs=2.5)

    def _slicer_recompute(self, pad_idx):
        path = self._pad_path(pad_idx)
        self.slicer_path = path
        self.slicer_edited = False
        if not path:
            self.slicer_points = []
            self.slicer_sel = 0
            self.slicer_had_peaks = False
            return
        peaks = self._get_pad_peaks(pad_idx, path)
        self.slicer_had_peaks = bool(peaks)
        slices = self._compute_slices(path, self.slice_mode, self.slice_sens, pad_idx=pad_idx)
        pts = []
        for (sp, ep) in slices:
            sp_r = round(max(0.0, min(99.5, float(sp))), 2)
            ep_r = round(max(sp_r + 0.4, min(100.0, float(ep))), 2)
            if not pts:
                pts.append(sp_r)
            elif sp_r > pts[-1] + 0.4:
                pts.append(sp_r)
            if ep_r > pts[-1] + 0.4:
                pts.append(ep_r)
        if len(pts) < 2:
            pts = [0.0, 100.0]
        if len(pts) > EP_PADS + 1:
            pts = pts[:EP_PADS + 1]
        self.slicer_points = pts
        n_sl = max(1, len(pts) - 1)
        self.slicer_sel = max(0, min(n_sl - 1, self.slicer_sel))

    def _slicer_slices(self):
        pts = self.slicer_points
        if len(pts) < 2:
            return []
        return [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]

    def _open_slicer(self, pad_idx):
        p = int(pad_idx) & 15
        self.sample_popup = None
        self.sample_popup_vals = None
        self.copy_from_dst = None
        self.slicer_popup = p
        self.slicer_sel = 0
        self.slicer_zoom = 1.0
        self.slicer_view_start = 0.0
        self.slicer_assigned = {}
        self.slicer_touched_src = False
        self.slicer_drag_mi = None
        pinfo = self.pads_data[p] if (self.pads_data and 0 <= p < len(self.pads_data)) else None
        self.slicer_orig_range = (p, float(pinfo[4]), float(pinfo[5])) if pinfo else (p, 0.0, 100.0)
        self._slicer_recompute(p)

    def _wave_view_span(self):
        z = max(1.0, min(32.0, float(self.wave_zoom)))
        span = 100.0 / z
        v0 = max(0.0, min(100.0 - span, float(self.wave_view_start)))
        self.wave_view_start = v0
        return v0, v0 + span

    def _wave_set_zoom(self, new_zoom, center_pct=None, anchor_frac=0.5):
        z = max(1.0, min(32.0, float(new_zoom)))
        if center_pct is None:
            v0, v1 = self._wave_view_span()
            center_pct = 0.5 * (v0 + v1)
        span = 100.0 / z
        af = max(0.0, min(1.0, float(anchor_frac)))
        self.wave_zoom = z
        self.wave_view_start = max(0.0, min(100.0 - span, center_pct - af * span))

    def _slicer_view_span(self):
        z = max(1.0, min(32.0, float(self.slicer_zoom)))
        span = 100.0 / z
        v0 = max(0.0, min(100.0 - span, float(self.slicer_view_start)))
        self.slicer_view_start = v0
        return v0, v0 + span

    def _slicer_set_zoom(self, new_zoom, center_pct=None, anchor_frac=0.5):
        z = max(1.0, min(32.0, float(new_zoom)))
        if center_pct is None:
            slices = self._slicer_slices()
            if slices and 0 <= self.slicer_sel < len(slices):
                sp, ep = slices[self.slicer_sel]
                center_pct = 0.5 * (sp + ep)
            else:
                v0, v1 = self._slicer_view_span()
                center_pct = 0.5 * (v0 + v1)
        span = 100.0 / z
        af = max(0.0, min(1.0, float(anchor_frac)))
        self.slicer_zoom = z
        self.slicer_view_start = max(0.0, min(100.0 - span, center_pct - af * span))

    def _slicer_ensure_visible(self, pct):
        v0, v1 = self._slicer_view_span()
        span = v1 - v0
        if span >= 99.9:
            return
        margin = span * 0.12
        if pct < v0 + margin or pct > v1 - margin:
            self.slicer_view_start = max(0.0, min(100.0 - span, pct - 0.5 * span))

    def _slicer_add_marker_at(self, pct):
        pts = self.slicer_points
        if len(pts) < 2 or len(pts) >= EP_PADS + 1:
            return
        pct = round(max(0.0, min(100.0, float(pct))), 2)
        for existing in pts:
            if abs(existing - pct) < 0.5:
                return
        pts.append(pct)
        pts.sort()
        idx = pts.index(pct)
        self.slicer_sel = max(0, min(len(pts) - 2, idx))
        self.slicer_edited = True

    def _close_slicer(self):
        if self.slicer_popup is None:
            return
        if self.slicer_orig_range is not None and not self.slicer_touched_src:
            op, os_pct, oe_pct = self.slicer_orig_range
            self._send_pad_range(op, os_pct, oe_pct)
            self._local_set_pad_field(op, 4, os_pct)
            self._local_set_pad_field(op, 5, oe_pct)
        self.slicer_popup = None
        self.slicer_orig_range = None
        self.slicer_assigned = {}
        self.slicer_touched_src = False
        self.slicer_drag_mi = None

    def _slicer_audition(self, pad_idx, slice_idx):
        slices = self._slicer_slices()
        if not slices or slice_idx < 0 or slice_idx >= len(slices):
            return
        sp, ep = slices[slice_idx]
        self._send_pad_range(pad_idx, sp, ep)
        self._send_cmd(CMD_TRIG_PAD, b=pad_idx, val=110)

    def _slicer_add_marker(self):
        pts = self.slicer_points
        if len(pts) < 2 or len(pts) >= EP_PADS + 1:
            return
        si = max(0, min(len(pts) - 2, self.slicer_sel))
        mid = round((pts[si] + pts[si + 1]) * 0.5, 2)
        if mid <= pts[si] + 0.5 or mid >= pts[si + 1] - 0.5:
            return
        pts.insert(si + 1, mid)
        self.slicer_edited = True

    def _slicer_del_marker(self):
        pts = self.slicer_points
        if len(pts) <= 2:
            return
        si = max(0, min(len(pts) - 2, self.slicer_sel))
        # Remove the start boundary of selected slice (or end boundary if slice 0)
        rem_idx = si if si > 0 else 1
        if 0 < rem_idx < len(pts) - 1:
            pts.pop(rem_idx)
            self.slicer_sel = max(0, min(len(pts) - 2, si - (1 if si > 0 else 0)))
            self.slicer_edited = True

    def _slicer_write_slice_to_pad(self, src_pad, slice_idx, dst_pad):
        path = self._pad_path(src_pad)
        slices = self._slicer_slices()
        if not path or slice_idx < 0 or slice_idx >= len(slices):
            return False
        sp, ep = slices[slice_idx]
        dst = int(dst_pad) & 15
        if dst != src_pad or self._pad_path(dst) != path:
            self._zset("sample%d" % (dst + 1), path)
        qs, qe = self._send_pad_range(dst, sp, ep)
        self._local_set_pad_field(dst, 4, qs)
        self._local_set_pad_field(dst, 5, qe)
        if self.slicer_choke_grp > 0:
            self._send_cmd(CMD_SET_MOD_AMT, a=5, b=dst, c=6, val=self.slicer_choke_grp)
            self._local_set_pad_field(dst, 11, int(self.slicer_choke_grp))
        if self.pad_peaks[src_pad] is not None:
            self.pad_peaks[dst] = self.pad_peaks[src_pad]
        if dst == src_pad:
            self.slicer_touched_src = True
        self.slicer_assigned[dst] = slice_idx
        self.last_synced_pad = -1
        return True

    def _slicer_apply_all(self, src_pad):
        path = self._pad_path(src_pad)
        slices = self._slicer_slices()
        if not path or not slices:
            self._toast("Load a sample first", secs=2.0)
            return
        base_pad = 0 if self.slice_from_p1 else src_pad
        applied = 0
        for i in range(len(slices)):
            tp = base_pad + i
            if tp >= EP_PADS:
                break
            if self._slicer_write_slice_to_pad(src_pad, i, tp):
                applied += 1
        self._toast("Sliced %d pads (P%d..P%d)" % (applied, base_pad + 1, base_pad + applied), secs=2.5)

    def _load_factory_kit(self):
        kit_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")
        if not os.path.isdir(kit_dir):
            return
        wavs = sorted(f for f in os.listdir(kit_dir) if f.lower().endswith(".wav"))
        for i, fn in enumerate(wavs[:EP_PADS]):
            full = os.path.join(kit_dir, fn)
            try:
                z = self.processor.controllers_dict["sample%d" % (i + 1)]
                z.set_value(full)
            except Exception:
                pass

    @staticmethod
    def _default_pad_tuple(pad_idx):
        return (
            0.0, 100.0, 0.0, 80.0,
            0.0, 100.0, 0,
            0.0, 0.0, 0.0, 75.0,
            0, 0.0, 0, 0,
            36 + (pad_idx & 15),
            0.0, 0.0, 0.0, 0.0,
            0, 1, 1.5, 4.0,
            0, 0, 0, 0,
            0, 0, 0, 0,
            0.0, 0.0, 0.0, 0.0,
            0.0, 20.0, 0, 0,
            15.0, 100.0,
        )

    def _reset_all_defaults(self):
        """Clear all samples, scenes, pad params, modulation, filters, and Aux routes to factory defaults."""
        self._cancel_step_hold()
        self._cancel_wave_hold()
        self.step_popup = None
        self.step_popup_vals = None
        self.step_drag_override = None
        self.sample_popup = None
        self.sample_popup_vals = None
        self.seq_tools_popup = False
        self.folder_popup = False
        self.lfo_popup = None
        self.notes_popup = False
        self.notes_reset_confirm_until = 0.0
        self.notes_drag_override = None
        self.copy_src = -1
        self.xy_hold_mode = False
        self.perf_xy_override = None
        self.perf_fx_local = 0
        self.perf_break_local = False
        self.perf_throw_local = False
        self.choke_mute_override = None
        self.choke_solo_override = None
        self._cancel_choke_hold()

        # 1. Disconnect & clear all 4 Aux routes in JACK
        for ai in range(4):
            self._apply_aux_route(ai, None, persist=False)
        self.last_aux_routes_str = "_"
        self._zset("aux_routes", "_")

        # 2. Clear sample paths & reset Zynthian control ports to factory defaults BEFORE C full reset
        for i in range(EP_PADS):
            self._zset("sample%d" % (i + 1), "_")

        defaults = (
            ("sel_pad", 0),
            ("follow", 1),
            ("learn", 0),
            ("mute_mask", 0),
            ("solo_mask", 0),
            ("pad_end", 100),
            ("pad_end_ctrl", 100.0),
            ("pad_start_fine", 0.0),
            ("pad_end_fine", 0.0),
            ("seq_bpm", 120),
            ("seq_mode", 0),
            ("seq_scene", 1),
            ("seq_swing", 50.0),
            ("master_vol", 85.0),
            ("stereo_width", 100.0),
            ("pad_steps", 16),
            ("pad_beg", 1),
            ("pad_pitch", 0.0),
            ("pad_decay", 100.0),
            ("pad_filter", 0.0),
            ("pad_level", 80.0),
            ("pad_start", 0.0),
            ("pad_mode", 0),
            ("pad_punch", 0.0),
            ("pad_drive", 0.0),
            ("pad_pan", 0.0),
            ("pad_vel", 75.0),
            ("pad_choke", 0),
            ("pad_width", 0.0),
            ("pad_aux1", 0.0),
            ("pad_aux2", 0.0),
            ("pad_aux3", 0.0),
            ("pad_aux4", 0.0),
            ("pad_lfo1_rate", 1.5),
            ("pad_lfo2_rate", 4.0),
            ("pad_mod1_amt", 0.0),
            ("pad_mod2_amt", 0.0),
            ("pad_attack", 0.0),
            ("pad_release", 15.0),
            ("pad_speed", 100.0),
            ("pad_reso", 20.0),
            ("pad_note1", 36),
            ("pad_note2", 37),
            ("pad_note3", 38),
            ("pad_note4", 39),
            ("bus_glue", 0.0),
            ("perf_filter", 0.0),
            ("perf_reso", 20.0),
            ("perf_stutter", 0),
            ("perf_throw", 0),
            ("choke_mute1", 0),
            ("choke_mute2", 0),
            ("choke_mute3", 0),
            ("choke_mute4", 0),
            ("perf_tape", 0),
            ("perf_break", 0),
            ("perf_repeat", 0),
            ("perf_16lvl", 0),
        )
        for sym, val in defaults:
            self._zset(sym, val)

        # 3. Trigger atomic full reset in C DSP core LAST (kills voices, unloads all 16 samples,
        #    resets all 16 pad params + mod/LFOs + 8 scenes + filters + reports clean state back)
        self._send_cmd(CMD_CLEAR_SCENE, val=0xFF)

        # 4. Hold optimistic default UI state until C bumps shm seq (prevents stale SHM echo!)
        if self.shm_seq >= 0:
            self._reset_wait_seq = self.shm_seq
            self._reset_wait_until = time.monotonic() + 1.0
        self.pads_data = [self._default_pad_tuple(i) for i in range(EP_PADS)]
        sc_buf = bytearray(EP_SCENES * EP_SCENE_SIZE)
        for sc in range(EP_SCENES):
            base = sc * EP_SCENE_SIZE + EP_PADS * EP_STEPS * 5
            for p in range(EP_PADS):
                sc_buf[base + EP_PADS + p] = 16
        self.scenes_data = bytes(sc_buf)
        self._scenes_ext_buf = bytearray(EP_SCENES * EP_SCENE_EXT_SIZE)
        if self.shm_hdr and len(self.shm_hdr) >= 36:
            h = list(self.shm_hdr)
            h[3] = 0; h[4] = 1; h[5] = 0; h[6] = 0; h[7] = 0; h[8] = -1; h[9] = -1
            h[10] = 120.0; h[11] = 50.0; h[12] = 100
            h[15] = 25; h[16] = 0; h[17] = 0
            h[18] = 0; h[19] = 0; h[20] = 0; h[21] = 0; h[22] = 0
            h[23] = 0; h[24] = -1; h[25] = 0; h[26] = 4; h[27] = 0
            h[28] = 0.0; h[29] = 0x32102100
            h[30] = 0; h[31] = 0; h[32] = 0.0; h[33] = 20.0; h[34] = 0; h[35] = 0.0
            self.shm_hdr = tuple(h)
        self.last_shm_mode = 0
        self.last_shm_learn = 0
        self.last_synced_row_notes = (36, 37, 38, 39)
        self.sel_pad = 0
        self.last_synced_pad = 0
        self.last_synced_scene = 0
        self.peak_cache.clear()
        for p in range(EP_PADS):
            self.pad_peaks[p] = None
            self.pad_peaks_gen[p] = 0
            self._pad_wave_seq[p] = 0
            self._wave_pages[p].clear()
        self._toast("All reset to default")

    def _ensure_peaks(self, path, pad_idx=None):
        if pad_idx is not None and 0 <= pad_idx < EP_PADS:
            self._want_wave_pad = pad_idx

    # ---------- Tab <-> Knob Page Sync ----------

    def _select_group(self, target):
        try:
            for i, row in enumerate(self.zyngui_control.list_data):
                if len(row) >= 5 and row[0] == target and row[3] is self.processor:
                    self.zyngui_control.select(i)
                    self.last_group = target
                    return
        except Exception:
            pass

    def _select_page(self, tab):
        self._select_group(TAB_GROUPS[tab])

    def _current_group(self):
        try:
            info = self.zyngui_control.screen_info
            return info[0] if (info and len(info) >= 5 and info[3] is self.processor) else None
        except Exception:
            return None

    def _follow_page(self):
        group = self._current_group()
        if group == self.last_group:
            return
        self.last_group = group
        target_tab = GROUP_TO_TAB.get(group)
        if target_tab is not None and self.tab != target_tab:
            self.tab = target_tab

    # ---------- Drawing ----------

    def _font_size(self):
        return max(8, min(max(self.height, 40) // 18, 12))

    def refresh_gui(self):
        if not self.processor:
            return
        self._follow_page()
        self._read_shm()
        self._ensure_aux_routes()

        if self._pending_audition is not None:
            ap, prev_wseq, deadline, avel = self._pending_audition
            now_a = time.monotonic()
            if self._live_wave_seq > 0 and self._live_wave_seq != prev_wseq:
                self._pending_audition = None
                self._send_cmd(CMD_TRIG_PAD, b=ap, val=avel)
            elif now_a >= deadline:
                self._pending_audition = None

        # Sync seq_mode & learn zctrls whenever plugin updates them (transport / MIDI Learn completion)
        if self.shm_hdr:
            cur_mode = self.shm_hdr[6]
            if cur_mode != self.last_shm_mode:
                self._zset("seq_mode", cur_mode)
                self.last_shm_mode = cur_mode

            cur_learn = self.shm_hdr[5]
            if cur_learn != self.last_shm_learn:
                prev_learn = self.last_shm_learn
                self._zset("learn", cur_learn)
                self.last_shm_learn = cur_learn
                if prev_learn == 1 and cur_learn == 0 and self.notes_popup and self.pads_data:
                    lp = self.shm_hdr[3]
                    if 0 <= lp < EP_PADS:
                        mn = int(self.pads_data[lp][15]) & 127
                        self._toast("Pad %d -> %s" % (lp + 1, note_name(mn)), secs=2.0)

            # In Play / Pads / Mod / Seq tabs, hitting a physical MIDI pad switches to that pad when Auto-Select (follow) is on
            follow = int(self.shm_hdr[4]) if len(self.shm_hdr) > 4 else int(round(self._zval("follow", 1)))
            hit_seq = self.shm_hdr[13]
            last_hit = self.shm_hdr[14]
            if hit_seq != self.last_hit_seq:
                prev_hs = self.last_hit_seq
                self.last_hit_seq = hit_seq
                if prev_hs >= 0 and follow and self.tab in (0, 1, 2, 3) and 0 <= last_hit < EP_PADS and last_hit != self.sel_pad:
                    self.sel_pad = last_hit
                    self._sel_pad_lock = None
                    self._zset("sel_pad", last_hit)
                    self.last_synced_pad = -1

        # Track Auto-Select pad & scene from shared memory / plugin monitor
        shm_pad = self.shm_hdr[3] if self.shm_hdr else int(round(self._mon("out_sel_pad", self.sel_pad)))
        if self._sel_pad_lock is not None:
            lock_pad, lock_until = self._sel_pad_lock
            if shm_pad == lock_pad or time.monotonic() >= lock_until:
                self._sel_pad_lock = None
            else:
                shm_pad = lock_pad
        if 0 <= shm_pad < EP_PADS:
            self.sel_pad = shm_pad
        cur_scene = 0 if self._reset_wait_seq is not None else int(round(self._mon("out_seq_scene", 0)))
        sel_ready = (self._sel_pad_lock is None)
        pad_fresh = (self._live_data_seq <= 0 or self._pad_synced_seq[self.sel_pad] == self._live_data_seq)
        if (self._reset_wait_seq is None and sel_ready and pad_fresh
                and (self.sel_pad != self.last_synced_pad or cur_scene != self.last_synced_scene)
                and self.pads_data is not None):
            self.last_synced_pad = self.sel_pad
            self.last_synced_scene = cur_scene
            self._sync_encoders_to_pad(self.sel_pad)
        elif self._reset_wait_seq is None and self.pads_data is not None:
            row = (self.sel_pad >> 2) & 3
            row_notes = tuple(int(self.pads_data[row * 4 + col][15]) & 127 for col in range(4))
            if row_notes != self.last_synced_row_notes:
                self._sync_note_encoders(row)

        if self._pending_export_scene is not None and self._live_data_seq > 0:
            psc = self._pending_export_scene & 7
            if self._scene_synced_seq[psc] == self._live_data_seq:
                self._export_to_zynseq(psc)

        w, h = max(int(self.width), 160), max(int(self.height), 120)
        c = self.cv
        c.begin()
        self.hit_boxes = []

        fam = zynthian_gui_config.font_family
        fs = self._font_size()
        top_h = max(36, fs * 3 + 8)

        self._draw_topbar(c, w, top_h, fam, fs)

        if self.tab == 0:
            self._draw_play_tab(c, w, h, top_h, fam, fs)
        elif self.tab == 1:
            self._draw_pads_tab(c, w, h, top_h, fam, fs)
        elif self.tab == 2:
            self._draw_mod_tab(c, w, h, top_h, fam, fs)
        elif self.tab == 3:
            self._draw_seq_tab(c, w, h, top_h, fam, fs)
        else:
            self._draw_kit_tab(c, w, h, top_h, fam, fs)

        if self.fs_popup:
            self._fs_poll_jobs()
            self._draw_freesound_popup(c, w, h, top_h, fam, fs)

        if self.toast and time.monotonic() < self.toast_until:
            tw = min(w - 16, max(180, len(self.toast) * (fs - 1) + 24))
            tx0 = (w - tw) / 2
            ty0 = h - max(28, fs * 2 + 10)
            c.create_rectangle(tx0, ty0, tx0 + tw, h - 4, fill="#1b3a2b", outline="#40c057", width=2)
            c.create_text(w / 2, (ty0 + h - 4) / 2, text=self.toast, fill="#e6fcf5", font=(fam, fs, "bold"))

        c.commit()

    def _add_btn(self, c, x0, y0, x1, y1, text, fill, fg, fam, fs, action, arg=None, outline="#444450"):
        c.create_rectangle(x0, y0, x1, y1, fill=fill, outline=outline)
        c.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=text, fill=fg, font=(fam, fs))
        self.hit_boxes.append((x0, y0, x1, y1, action, arg))

    def _draw_topbar(self, c, w, top_h, fam, fs):
        c.create_rectangle(0, 0, w, top_h, fill=COL_BG, outline="")
        x = 4
        bw = max(48, int(w * 0.094))
        tab_fs = fs + 1
        for i, name in enumerate(TABS):
            sel = (i == self.tab)
            tab_col = "#40c057" if (i == 0 and sel) else (COL_ACCENT if sel else COL_PANEL)
            out_col = "#69db7c" if (i == 0 and sel) else (COL_ACCENT if sel else "#444452")
            c.create_rectangle(x, 2, x + bw, top_h - 3,
                               fill=tab_col, outline=out_col, width=2 if sel else 1)
            c.create_text(x + bw / 2, (top_h - 1) / 2, text=name,
                          fill="#000000" if sel else "#f0f0f5", font=(fam, tab_fs, "bold"))
            self.hit_boxes.append((x, 2, x + bw, top_h - 3, "tab", i))
            x += bw + 4

        # Compact performance pills: on Play tab -> knob page switcher (FX / Mute / Perf);
        # on other tabs -> 16 Levels/Chromatic + Note Repeat
        play_mode = int(self.shm_hdr[18]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
        rpt_div = int(self.shm_hdr[19]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
        fsmall = max(7, fs - 1)
        if self.tab == 0:
            cur_pg = self.last_group if self.last_group is not None else PLAY_GROUPS[0]
            pw_k = max(30, min(46, int(w * 0.052)))
            x += 2
            for gi, gid in enumerate(PLAY_GROUPS):
                sel_g = (cur_pg == gid)
                self._add_btn(c, x, 3, x + pw_k, top_h - 4,
                              PLAY_GROUP_LABELS[gi],
                              "#1f3d2b" if sel_g else COL_PANEL,
                              "#69db7c" if sel_g else "#a0a4b8", fam, fsmall,
                              "play_group", gid,
                              outline="#40c057" if sel_g else "#3e3e4c")
                x += pw_k + 3
        else:
            pw_p = max(40, int(w * 0.068))
            x += 2
            pm_on = (play_mode > 0)
            self._add_btn(c, x, 3, x + pw_p, top_h - 4,
                          PLAY_MODE_NAMES[play_mode % len(PLAY_MODE_NAMES)],
                          "#5f3dc4" if pm_on else COL_PANEL,
                          "#ffffff" if pm_on else "#a0a4b8", fam, fsmall,
                          "cycle_play_mode", (play_mode + 1) % len(PLAY_MODE_NAMES),
                          outline="#b197fc" if pm_on else "#3e3e4c")
            x += pw_p + 4
            rp_on = (rpt_div > 0)
            self._add_btn(c, x, 3, x + pw_p, top_h - 4,
                          REPEAT_DIV_NAMES[rpt_div % len(REPEAT_DIV_NAMES)],
                          "#d9480f" if rp_on else COL_PANEL,
                          "#ffffff" if rp_on else "#a0a4b8", fam, fsmall,
                          "cycle_repeat_div", (rpt_div + 1) % len(REPEAT_DIV_NAMES),
                          outline="#ffa94d" if rp_on else "#3e3e4c")

        # Status pills on top right: Scene / Fill / Chain / Count-in + BPM + Seq state
        scene = int(round(self._mon("out_seq_scene", 0)))
        pend = int(round(self._mon("out_seq_pend", -1)))
        bpm = int(round(self.shm_hdr[10])) if self.shm_hdr else int(round(self._zval("seq_bpm", 120)))
        smode = self.shm_hdr[6] if self.shm_hdr else int(round(self._zval("seq_mode", 0)))
        cnt_rem = int(self.shm_hdr[22]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
        fill_ret = int(self.shm_hdr[24]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else -1
        chain_on = int(self.shm_hdr[25]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
        if cnt_rem > 0:
            beat_left = ((cnt_rem - 1) // 4) + 1
            info = "COUNT %d  %d BPM" % (beat_left, bpm)
            st_col = COL_PEND
        else:
            st_txt = "REC" if smode == 2 else ("PLAY" if smode == 1 else "STOP")
            st_col = COL_REC if smode == 2 else (COL_PLAY if smode == 1 else COL_DIM)
            if fill_ret >= 0:
                sc_txt = "Fill %s->%s" % (SCENE_NAMES[scene & 7], SCENE_NAMES[fill_ret & 7])
            else:
                pref = "Ch " if chain_on else "Sc "
                sc_txt = "%s%s" % (pref, SCENE_NAMES[scene & 7])
                if 0 <= pend < EP_SCENES:
                    sc_txt += "->%s" % SCENE_NAMES[pend]
            info = "%s %d [%s]" % (sc_txt, bpm, st_txt)
        c.create_text(w - 6, top_h / 2, anchor="e", text=info, fill=st_col, font=(fam, max(8, fs - 1)))

    def _get_choke_masks(self):
        now = time.monotonic()
        shm_m = int(self.shm_hdr[30]) & 0xF if (self.shm_hdr and len(self.shm_hdr) >= 36) else 0
        shm_s = int(self.shm_hdr[31]) & 0xF if (self.shm_hdr and len(self.shm_hdr) >= 36) else 0
        if self.choke_mute_override is not None:
            mv, until = self.choke_mute_override
            if now < until and shm_m != mv:
                shm_m = mv
            else:
                self.choke_mute_override = None
        if self.choke_solo_override is not None:
            sv, until = self.choke_solo_override
            if now < until and shm_s != sv:
                shm_s = sv
            else:
                self.choke_solo_override = None
        return shm_m, shm_s

    def _set_choke_masks(self, mute_mask=None, solo_mask=None):
        now = time.monotonic()
        if mute_mask is not None:
            m = int(mute_mask) & 0xF
            self.choke_mute_override = (m, now + 0.30)
            ok = True
            for g in range(4):
                if not self._zset("choke_mute%d" % (g + 1), 1 if (m & (1 << g)) else 0):
                    ok = False
            if not ok:
                self._send_cmd(CMD_SET_MOD_AMT, a=6, c=11, val=m)
        if solo_mask is not None:
            s = int(solo_mask) & 0xF
            self.choke_solo_override = (s, now + 0.30)
            self._send_cmd(CMD_SET_MOD_AMT, a=6, c=12, val=s)

    def _get_perf_xy(self):
        now = time.monotonic()
        pf = float(self.shm_hdr[32]) if (self.shm_hdr and len(self.shm_hdr) >= 36) else 0.0
        pr = float(self.shm_hdr[33]) if (self.shm_hdr and len(self.shm_hdr) >= 36) else 20.0
        if self.perf_xy_override is not None:
            ov_f, ov_r, until = self.perf_xy_override
            if until is None or now < until:
                return ov_f, ov_r
            self.perf_xy_override = None
        return pf, pr

    def _send_perf_xy(self, filt, reso, persistent=False):
        fv = max(-100, min(100, int(round(filt))))
        rv = max(0, min(100, int(round(reso))))
        until = None if persistent else (time.monotonic() + 0.30)
        self.perf_xy_override = (float(fv), float(rv), until)
        if not self._zset("perf_filter", float(fv)):
            self._send_cmd(CMD_SET_MOD_AMT, a=6, c=13, val=fv + 100)
        if not self._zset("perf_reso", float(rv)):
            self._send_cmd(CMD_SET_MOD_AMT, a=6, c=14, val=rv)
        return fv, rv

    def _apply_perf_xy(self, x0, y0, x1, y1, x, y):
        tx = max(0.0, min(1.0, (x - x0) / max(1.0, x1 - x0)))
        ty = max(0.0, min(1.0, (y - y0) / max(1.0, y1 - y0)))
        filt = int(round((tx * 200.0 - 100.0) / 2.0)) * 2
        if abs(filt) <= 3:
            filt = 0
        reso = int(round(((1.0 - ty) * 100.0) / 2.0)) * 2
        return self._send_perf_xy(filt, reso, persistent=True)

    def _send_perf_flags(self):
        val = (1 if self.perf_break_local else 0) | (2 if self.perf_throw_local else 0)
        self._send_cmd(CMD_SET_MOD_AMT, a=6, c=16, val=val)

    def _set_perf_fx_ctl(self, fx_val, prev_fx=0):
        if fx_val == 4:
            if not self._zset("perf_tape", 1):
                self._send_cmd(CMD_SET_MOD_AMT, a=6, c=15, val=4)
        elif fx_val in (1, 2, 3):
            if not self._zset("perf_stutter", fx_val):
                self._send_cmd(CMD_SET_MOD_AMT, a=6, c=15, val=fx_val)
        else:
            ok = True
            if prev_fx == 4:
                ok = self._zset("perf_tape", 0)
            elif prev_fx in (1, 2, 3):
                ok = self._zset("perf_stutter", 0)
            else:
                ok = self._zset("perf_stutter", 0) and self._zset("perf_tape", 0)
            if not ok:
                self._send_cmd(CMD_SET_MOD_AMT, a=6, c=15, val=0)

    def _set_perf_break_ctl(self, on):
        self.perf_break_local = bool(on)
        if not self._zset("perf_break", 1 if on else 0):
            self._send_perf_flags()

    def _set_perf_throw_ctl(self, on):
        self.perf_throw_local = bool(on)
        if not self._zset("perf_throw", 1 if on else 0):
            self._send_perf_flags()

    def _set_repeat_div_ctl(self, div):
        d = int(div) % len(REPEAT_DIV_NAMES)
        if not self._zset("perf_repeat", d):
            self._send_cmd(CMD_SET_MOD_AMT, a=6, c=1, val=d)

    def _set_play_mode_ctl(self, mode):
        m = int(mode) % len(PLAY_MODE_NAMES)
        if not self._zset("perf_16lvl", m):
            self._send_cmd(CMD_SET_MOD_AMT, a=6, c=0, val=m)

    def _release_momentary_fx(self):
        if self.perf_fx_local != 0:
            prev = self.perf_fx_local
            self.perf_fx_local = 0
            self._set_perf_fx_ctl(0, prev_fx=prev)
        if self.perf_break_local:
            self._set_perf_break_ctl(False)
        if self.perf_throw_local:
            self._set_perf_throw_ctl(False)

    def _cancel_choke_hold(self):
        if self._choke_hold_after is not None:
            try:
                self.after_cancel(self._choke_hold_after)
            except Exception:
                pass
            self._choke_hold_after = None

    def _on_choke_hold_timeout(self, grp):
        self._choke_hold_after = None
        if self.drag_info and self.drag_info[0] == "choke_hold" and self.drag_info[1] == grp:
            self.drag_info = None
            _cm, cs = self._get_choke_masks()
            new_s = cs ^ (1 << grp)
            self._set_choke_masks(solo_mask=new_s)
            self._toast("Solo G%d" % (grp + 1) if (new_s & (1 << grp)) else "Solo G%d Off" % (grp + 1), secs=1.5)
            self.refresh_gui()

    def _draw_play_tab(self, c, w, h, top_h, fam, fs):
        pad_m = 6
        y0 = top_h + pad_m
        fsmall = max(7, fs - 1)
        ftiny = max(6, fs - 2)

        scene = int(round(self._mon("out_seq_scene", 0)))
        pend = int(round(self._mon("out_seq_pend", -1)))
        smode = self.shm_hdr[6] if self.shm_hdr else int(round(self._zval("seq_mode", 0)))
        play_mode = int(self.shm_hdr[18]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
        rpt_div = int(self.shm_hdr[19]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
        fill_ret = int(self.shm_hdr[24]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else -1
        bar_phase = float(self.shm_hdr[35]) if (self.shm_hdr and len(self.shm_hdr) >= 36) else 0.0
        choke_mute, choke_solo = self._get_choke_masks()
        perf_filt, perf_reso = self._get_perf_xy()
        fx_flags = int(self.shm_hdr[34]) if (self.shm_hdr and len(self.shm_hdr) >= 36) else 0
        cur_fx = self.perf_fx_local if self.perf_fx_local else (fx_flags & 0xF)
        is_break = self.perf_break_local or bool(fx_flags & 0x10)
        is_throw = self.perf_throw_local or bool(fx_flags & 0x20)

        # ---- Bottom Full-Width: 4-Beat Bar Progress + 5 Large Scene Buttons (A..E, hold = 1-Bar Fill) ----
        prog_h = 8
        sc_h = max(46, fs * 3 + 16)
        sc_y0 = h - pad_m - sc_h
        prog_y0 = sc_y0 - prog_h - 4
        beat_w = (w - 2 * pad_m - 12) / 4.0
        for b in range(4):
            bx0 = pad_m + b * (beat_w + 4)
            bx1 = bx0 + beat_w
            c.create_rectangle(bx0, prog_y0, bx1, prog_y0 + prog_h, fill="#1a1c24", outline="#2f3342", width=1)
            b_start = b * 4.0
            if smode >= 1 and bar_phase >= b_start + 4.0:
                fx, fcol, fst = bx1 - 1, "#2b6cb0", "normal"
            elif smode >= 1 and bar_phase > b_start:
                frac = max(0.0, min(1.0, (bar_phase - b_start) / 4.0))
                fx = bx0 + 1 + frac * max(1.0, bx1 - bx0 - 2)
                fcol, fst = (COL_PEND if fill_ret >= 0 else COL_ACCENT), "normal"
            else:
                fx, fcol, fst = bx0 + 2, "#2b6cb0", "hidden"
            c.create_rectangle(bx0 + 1, prog_y0 + 1, fx, prog_y0 + prog_h - 1,
                               fill=fcol, outline="", state=fst)

        sbw = (w - 2 * pad_m + 4) / float(EP_UI_SCENES)
        for s in range(EP_UI_SCENES):
            sx0 = pad_m + s * sbw
            sx1 = sx0 + sbw - 4
            is_fill = (fill_ret >= 0 and s == scene)
            if is_fill:
                bg, fg, out_c = "#e64980", "#ffffff", "#ff8787"
                lbl = "Fill %s->%s" % (SCENE_NAMES[s], SCENE_NAMES[fill_ret & 7])
            elif s == scene:
                bg, fg, out_c = COL_ACCENT, "#000000", "#a5d8ff"
                lbl = "Scene " + SCENE_NAMES[s]
            elif s == pend:
                bg, fg, out_c = COL_PEND, "#000000", "#fff3bf"
                lbl = "Next " + SCENE_NAMES[s]
            else:
                bg, fg, out_c = COL_PANEL, "#f0f0f5", "#444452"
                lbl = "Scene " + SCENE_NAMES[s]
            self._add_btn(c, sx0, sc_y0, sx1, h - pad_m, lbl, bg, fg, fam, fs + 1, "scene", s, outline=out_c)

        # ---- Main Two-Column Performance Area ----
        body_y1 = prog_y0 - 6
        body_h = max(140, body_y1 - y0)
        mid_x = w // 2
        lx0, lx1 = pad_m, mid_x - 4
        rx0, rx1 = mid_x + 4, w - pad_m
        lw = max(100, lx1 - lx0)
        rw = max(100, rx1 - rx0)

        # ==== LEFT COLUMN: Choke Groups (top) + Note Repeat (mid) + 16 Levels (bot) ====
        gap_y = 6
        ch_h = int(body_h * 0.44)
        rpt_h = int(body_h * 0.27)
        l16_h = max(44, body_h - ch_h - rpt_h - 2 * gap_y)

        # 1) CHOKE GROUP MUTE (4 tall buttons G1..G4 + All On)
        hdr_h = max(18, fs + 8)
        c.create_text(lx0 + 2, y0 + hdr_h / 2, anchor="w",
                      text="CHOKE MUTE  (hold=Solo)", fill="#a8aebf", font=(fam, ftiny, "bold"))
        any_choke_mod = bool(choke_mute or choke_solo)
        all_w = max(56, int(lw * 0.22))
        self._add_btn(c, lx1 - all_w, y0, lx1, y0 + hdr_h, "All On",
                      "#e03131" if any_choke_mod else COL_PANEL,
                      "#ffffff" if any_choke_mod else "#787c8c",
                      fam, ftiny, "choke_all_on", None,
                      outline="#ff8787" if any_choke_mod else "#383844")

        gy0 = y0 + hdr_h + 3
        gy1 = y0 + ch_h
        gw4 = (lw - 12) / 4.0
        for g in range(4):
            gx0 = lx0 + g * (gw4 + 4)
            gx1 = gx0 + gw4
            gpads = [p for p in range(EP_PADS) if self.pads_data and int(self.pads_data[p][11]) == (g + 1)]
            glvl = max((self._mon("out_pad_lvl%d" % (p + 1), 0.0) for p in gpads), default=0.0)
            is_m = bool(choke_mute & (1 << g))
            is_s = bool(choke_solo & (1 << g))
            accent = CHOKE_COLORS[g]
            cfill = CHOKE_FILLS[g]

            if is_s:
                bg, out_c, out_w = "#473b19", "#ffd43b", 2
            elif is_m:
                bg, out_c, out_w = CHOKE_OFF_BG, CHOKE_OFF_OUT, 2
            elif glvl > 0.06:
                bg, out_c, out_w = cfill, accent, 2
            elif gpads:
                bg, out_c, out_w = cfill, accent, 1
            else:
                bg, out_c, out_w = "#1b1b22", "#2d2e38", 1

            c.create_rectangle(gx0, gy0, gx1, gy1, fill=bg, outline=out_c, width=out_w)
            c.create_rectangle(gx0 + 1, gy0 + 1, gx1 - 1, gy0 + 6,
                               fill=CHOKE_OFF_BAR if is_m else accent, width=0)
            show_m = (glvl > 0.02 and not is_m)
            bw_m = max(2, int((gx1 - gx0 - 6) * min(glvl, 1.0))) if show_m else 2
            c.create_rectangle(gx0 + 3, gy1 - 6, gx0 + 3 + bw_m, gy1 - 2,
                               fill="#ffd43b", width=0, state="normal" if show_m else "hidden")

            gh_box = gy1 - gy0
            c.create_text((gx0 + gx1) / 2, gy0 + gh_box * 0.36, text="G%d" % (g + 1),
                          fill=CHOKE_OFF_FG if is_m else ("#ffd43b" if is_s else (accent if gpads else "#686c7c")),
                          font=(fam, fs + 3, "bold"))
            if is_s:
                sub, sub_col = "SOLO", "#ffd43b"
            elif is_m:
                sub, sub_col = "MUTE", CHOKE_OFF_SUB
            elif len(gpads) == 1:
                sub, _ = _wrap_pad_label(self._pad_path(gpads[0]), gpads[0], max(24.0, gx1 - gx0 - 8.0), fam, ftiny, max_lines=1)
                sub_col = "#c0c6d8"
            elif len(gpads) > 1:
                sub, sub_col = "%d pads" % len(gpads), "#c0c6d8"
            else:
                sub, sub_col = "—", "#555866"
            c.create_text((gx0 + gx1) / 2, gy0 + gh_box * 0.68, text=sub, fill=sub_col,
                          font=(fam, ftiny, "bold" if (is_m or is_s) else "normal"))
            self.hit_boxes.append((gx0, gy0, gx1, gy1, "choke_grp", g))

        # 2) NOTE REPEAT (5 direct-tap buttons: Off | 1/8 | 1/16 | 16T | 1/32)
        ry_sec = y0 + ch_h + gap_y
        lbl_h = max(14, ftiny + 6)
        c.create_text(lx0 + 2, ry_sec + lbl_h / 2, anchor="w",
                      text="NOTE REPEAT", fill="#ffa94d" if rpt_div > 0 else "#a8aebf", font=(fam, ftiny, "bold"))
        rby0 = ry_sec + lbl_h + 2
        rby1 = ry_sec + rpt_h
        bw5 = (lw - 12) / 5.0
        for di, dlab in enumerate(REPEAT_DIV_LABELS):
            bx0 = lx0 + di * (bw5 + 3)
            bx1 = bx0 + bw5
            sel = (rpt_div == di)
            if sel and di > 0:
                bg, fg, out_c = "#d9480f", "#ffffff", "#ffa94d"
            elif sel:
                bg, fg, out_c = "#323646", "#f0f0f5", "#6c7288"
            else:
                bg, fg, out_c = COL_PANEL, "#b0b4c4", "#3a3d4c"
            self._add_btn(c, bx0, rby0, bx1, rby1, dlab, bg, fg, fam, fsmall,
                          "set_repeat_div", di, outline=out_c)

        # 3) 16 LEVELS (4 direct-tap buttons: Norm | Chrm | 16Vl | 16Fl)
        ly_sec = ry_sec + rpt_h + gap_y
        sel_name = short_sample_name(self._pad_path(self.sel_pad), self.sel_pad)
        c.create_text(lx0 + 2, ly_sec + lbl_h / 2, anchor="w",
                      text="16 LEVELS  •  P%d %s" % (self.sel_pad + 1, sel_name),
                      fill="#b197fc" if play_mode > 0 else "#a8aebf", font=(fam, ftiny, "bold"))
        lby0 = ly_sec + lbl_h + 2
        lby1 = body_y1
        bw4 = (lw - 9) / 4.0
        for pi, plab in enumerate(PLAY_MODE_LABELS):
            bx0 = lx0 + pi * (bw4 + 3)
            bx1 = bx0 + bw4
            sel = (play_mode == pi)
            if sel and pi > 0:
                bg, fg, out_c = "#5f3dc4", "#ffffff", "#b197fc"
            elif sel:
                bg, fg, out_c = "#323646", "#f0f0f5", "#6c7288"
            else:
                bg, fg, out_c = COL_PANEL, "#b0b4c4", "#3a3d4c"
            self._add_btn(c, bx0, lby0, bx1, lby1, plab, bg, fg, fam, fsmall,
                          "set_play_mode", pi, outline=out_c)

        # ==== RIGHT COLUMN: Master Filter XY-Pad (top) + Punch-in FX 2x3 (bot) ====
        xy_sec_h = int(body_h * 0.56)
        fx_y0 = y0 + xy_sec_h + gap_y

        # 1) MASTER FILTER XY-PAD (X = LP/HP, Y = Reso, Mom / Hold toggle)
        filt_active = abs(perf_filt) >= 2.0
        if not filt_active:
            f_txt = "Open"
        elif perf_filt < 0:
            f_txt = "LP %d%% · R%d" % (abs(int(round(perf_filt))), int(round(perf_reso)))
        else:
            f_txt = "HP %d%% · R%d" % (int(round(perf_filt)), int(round(perf_reso)))
        c.create_text(rx0 + 2, y0 + hdr_h / 2, anchor="w",
                      text="MASTER FILTER  •  %s" % f_txt,
                      fill="#da77f2" if (filt_active and perf_filt < 0) else ("#66d9e8" if filt_active else "#a8aebf"),
                      font=(fam, ftiny, "bold"))
        mw_btn = max(58, int(rw * 0.20))
        self._add_btn(c, rx1 - mw_btn, y0, rx1, y0 + hdr_h,
                      "Hold" if self.xy_hold_mode else "Mom",
                      "#5f3dc4" if self.xy_hold_mode else "#1f3d2b",
                      "#ffffff" if self.xy_hold_mode else "#63e6be",
                      fam, ftiny, "xy_mode_toggle", None,
                      outline="#b197fc" if self.xy_hold_mode else "#40c057")

        xy0 = y0 + hdr_h + 3
        xy1 = y0 + xy_sec_h
        xymid = (rx0 + rx1) * 0.5
        xy_col = "#da77f2" if perf_filt < -2.0 else ("#66d9e8" if perf_filt > 2.0 else "#4dabf7")
        c.create_rectangle(rx0, xy0, rx1, xy1, fill="#12131a",
                           outline=xy_col if filt_active else "#3a3e4e", width=2 if filt_active else 1)
        # Subtle quadrant grid
        for frac in (0.25, 0.5, 0.75):
            gx = rx0 + frac * rw
            gy = xy0 + frac * (xy1 - xy0)
            c.create_line(gx, xy0 + 2, gx, xy1 - 2,
                          fill="#2e3244" if frac == 0.5 else "#1d202b", width=1,
                          dash=(3, 3) if frac == 0.5 else ())
            c.create_line(rx0 + 2, gy, rx1 - 2, gy, fill="#1d202b", width=1)
        # Edge labels
        c.create_text(rx0 + 6, (xy0 + xy1) / 2, anchor="w", text="LP", fill="#6a5478", font=(fam, ftiny, "bold"))
        c.create_text(rx1 - 6, (xy0 + xy1) / 2, anchor="e", text="HP", fill="#466e78", font=(fam, ftiny, "bold"))
        c.create_text(xymid, xy1 - 4, anchor="s", text="OPEN", fill="#4a5064", font=(fam, max(6, ftiny - 1)))
        c.create_text(rx0 + 6, xy0 + 4, anchor="nw", text="RESO", fill="#4a5064", font=(fam, max(6, ftiny - 1)))

        # Shaded sweep fill + crosshair + glowing puck
        px = rx0 + ((max(-100.0, min(100.0, perf_filt)) + 100.0) / 200.0) * rw
        py = xy1 - (max(0.0, min(100.0, perf_reso)) / 100.0) * max(1.0, xy1 - xy0)
        xa, xb = (xymid, px) if px >= xymid else (px, xymid)
        c.create_rectangle(xa, xy0 + 2, xb, xy1 - 2,
                           fill="#2b1938" if perf_filt < 0 else "#152f38", outline="",
                           state="normal" if filt_active else "hidden")
        c.create_line(px, xy0 + 2, px, xy1 - 2, fill=xy_col, width=1)
        c.create_line(rx0 + 2, py, rx1 - 2, py, fill=xy_col, width=1)
        r_pk = 8
        c.create_oval(px - r_pk, py - r_pk, px + r_pk, py + r_pk,
                      fill=xy_col if filt_active else "#2e3548", outline="#ffffff", width=2)
        self.hit_boxes.append((rx0, xy0, rx1, xy1, "perf_xy", (rx0, xy0, rx1, xy1)))

        # 2) PUNCH-IN FX (2 rows x 3 large momentary hold buttons)
        c.create_text(rx0 + 2, fx_y0 + lbl_h / 2, anchor="w",
                      text="PUNCH-IN FX  (hold)",
                      fill="#66d9e8" if (cur_fx or is_break or is_throw) else "#a8aebf",
                      font=(fam, ftiny, "bold"))
        fb_y0 = fx_y0 + lbl_h + 2
        fb_h = max(60, body_y1 - fb_y0)
        row_h = (fb_h - 4) / 2.0
        bw3 = (rw - 8) / 3.0

        # Row 1: Stut 1/4 | Stut 1/8 | Stut 1/16
        for ci, (fx_id, lbl) in enumerate(((1, "Stut 1/4"), (2, "Stut 1/8"), (3, "Stut 1/16"))):
            bx0 = rx0 + ci * (bw3 + 4)
            bx1 = bx0 + bw3
            on = (cur_fx == fx_id)
            self._add_btn(c, bx0, fb_y0, bx1, fb_y0 + row_h, lbl,
                          "#1098ad" if on else "#1a2832",
                          "#ffffff" if on else "#99e9f2",
                          fam, fsmall, "perf_fx_hold", fx_id,
                          outline="#ffffff" if on else "#2b6c7a")

        # Row 2: Tape Stop | Break (Drop) | Aux1 Throw
        r2y0 = fb_y0 + row_h + 4
        on_ts = (cur_fx == 4)
        self._add_btn(c, rx0, r2y0, rx0 + bw3, body_y1, "Tape Stop",
                      "#e67700" if on_ts else "#2e2418",
                      "#000000" if on_ts else "#ffd43b",
                      fam, fsmall, "perf_fx_hold", 4,
                      outline="#ffffff" if on_ts else "#8c5c1a")

        bx_br = rx0 + bw3 + 4
        self._add_btn(c, bx_br, r2y0, bx_br + bw3, body_y1, "Break",
                      "#e03131" if is_break else "#2e1a1f",
                      "#ffffff" if is_break else "#ffa8a8",
                      fam, fsmall, "perf_break_hold", None,
                      outline="#ffffff" if is_break else "#8c2b36")

        bx_th = rx0 + 2 * (bw3 + 4)
        self._add_btn(c, bx_th, r2y0, rx1, body_y1, "Aux1 Throw",
                      "#7048e8" if is_throw else "#241d36",
                      "#ffffff" if is_throw else "#d0bfff",
                      fam, fsmall, "perf_throw_hold", None,
                      outline="#ffffff" if is_throw else "#5b4494")

    def _draw_pads_tab(self, c, w, h, top_h, fam, fs):
        pad_m = 4
        y0 = top_h + pad_m
        split_x = int(w * 0.52)
        play_mode = int(self.shm_hdr[18]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
        if self.copy_from_dst is not None and self.copy_from_dst != self.sel_pad:
            self.copy_from_dst = None

        # ---- Left: 4x4 Hardware Pad Grid (bottom row = Pads 1..4, top row = Pads 13..16) ----
        gw = split_x - pad_m * 2
        gh = h - y0 - pad_m
        cw = gw / 4.0
        ch = gh / 4.0
        fsmall = max(7, fs - 2)
        sel_pinfo = self.pads_data[self.sel_pad] if self.pads_data else None
        base_note = int(sel_pinfo[15]) if sel_pinfo else (36 + self.sel_pad)

        for p in range(EP_PADS):
            col_i = p % 4
            row_hw = p // 4               # 0 = bottom, 3 = top
            row_ui = 3 - row_hw
            px0 = pad_m + col_i * cw + 2
            py0 = y0 + row_ui * ch + 2
            px1 = pad_m + (col_i + 1) * cw - 2
            py1 = y0 + (row_ui + 1) * ch - 2

            if play_mode > 0 and self.copy_from_dst is None:
                # 16 Levels / Chromatic mode: all 16 pads play selected pad at different Pitch / Vel / Filter
                is_root = (p == 0 or p == 12) if play_mode == 1 else (p == 15)
                if play_mode == 1:
                    bg = "#364fc7" if is_root else "#22253a"
                    accent = "#74c0fc" if is_root else "#9775fa"
                    lbl = "%s (%+d)" % (note_short(base_note + p), p)
                    sub = "P%d" % (self.sel_pad + 1)
                elif play_mode == 2:
                    vv = 8 + (p * 119) // 15
                    bg = "#1f2e3a"
                    accent = "#63e6be"
                    lbl = "Vel %d" % vv
                    sub = "%d%%" % int(round(vv * 100.0 / 127.0))
                else:
                    fo = -90 + p * 12
                    bg = "#2b1f38" if fo < 0 else "#1f2c38"
                    accent = "#da77f2" if fo < 0 else "#66d9e8"
                    lbl = ("LP %d" % abs(fo)) if fo < -2 else (("HP %d" % fo) if fo > 2 else "Open")
                    sub = "Flt"
                c.create_rectangle(px0, py0, px1, py1, fill=bg, outline=accent if is_root else "#3e3e52", width=2 if is_root else 1)
                c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + 5, fill=accent, width=0)
                if play_mode == 2:
                    bw_v = max(2, int((px1 - px0 - 4) * ((p + 1) / 16.0)))
                    c.create_rectangle(px0 + 2, py1 - 5, px0 + 2 + bw_v, py1 - 1, fill=accent, width=0)
                c.create_text(px0 + 3, py0 + 7, anchor="nw", text=str(p + 1), fill="#9090a4", font=(fam, max(6, fsmall - 1)))
                c.create_text((px0 + px1) / 2, (py0 + py1) / 2, text=lbl, fill="#f8f9fa", font=(fam, fsmall, "bold"))
                c.create_text((px0 + px1) / 2, py1 - 10, text=sub, fill="#9ea4b8", font=(fam, max(6, fsmall - 1)))
                self.hit_boxes.append((px0, py0, px1, py1, "pad_16lvl", p))
                continue

            lvl = self._mon("out_pad_lvl%d" % (p + 1), 0.0)
            is_sel = (p == self.sel_pad)
            pinfo = self.pads_data[p] if self.pads_data else None
            mute = pinfo[13] if pinfo else 0
            solo = pinfo[14] if pinfo else 0
            choke = pinfo[11] if pinfo else 0
            pmode = int(pinfo[6]) if pinfo else 0
            is_loop_latch = (pmode == 5)
            is_loop_gate = (pmode == 4)
            is_latched_on = (is_loop_latch and lvl > 0.05)
            lpad = int(pinfo[38]) if (pinfo and len(pinfo) > 39) else 0
            lmode = int(pinfo[39]) if (pinfo and len(pinfo) > 39) else 0

            has_sample = bool(self._pad_path(p))
            if is_sel:
                bg = COL_PAD_SEL if has_sample else "#253478"
            else:
                bg = COL_PAD_LOADED if has_sample else COL_PAD_EMPTY
            if is_latched_on:
                bg = "#267a5b" if is_sel else "#1d5c45"
            elif lvl > 0.05:
                bg = "#4c6ef5" if is_sel else "#3b4261"
            accent = ROW_COLORS[row_hw]
            choke_col = CHOKE_COLORS[choke - 1] if (1 <= choke <= 4) else None
            in_copy_pick = (self.copy_from_dst is not None)
            has_src_wav = has_sample if in_copy_pick else False
            if in_copy_pick:
                if p == self.copy_from_dst:
                    outline, out_w = "#ffffff", 2
                elif has_src_wav:
                    bg = "#233442"
                    outline, out_w = "#66d9e8", 2
                else:
                    bg = "#1e1e26"
                    outline, out_w = "#363644", 1
            else:
                default_out = "#525264" if has_sample else "#272730"
                outline = (
                    "#ffffff" if is_sel else (
                        "#51cf66" if is_latched_on else (
                            "#ffd43b" if solo else (choke_col if choke_col else default_out)
                        )
                    )
                )
                out_w = 2 if (is_sel or is_latched_on or choke_col) else 1

            c.create_rectangle(px0, py0, px1, py1, fill=bg, outline=outline, width=out_w)
            top_bar_col = (
                "#51cf66" if (is_latched_on and not mute) else (
                    "#444444" if mute else (accent if has_sample else "#2d2d38")
                )
            )
            c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + 5, fill=top_bar_col, width=0)
            bar_w = max(2, int((px1 - px0 - 4) * min(lvl, 1.0))) if lvl > 0.02 else 2
            c.create_rectangle(px0 + 2, py1 - 4, px0 + 2 + bar_w, py1 - 1,
                               fill="#69db7c" if is_latched_on else "#ffd43b", width=0,
                               state="normal" if lvl > 0.02 else "hidden")

            pad_label, pad_fs = _wrap_pad_label(
                self._pad_path(p), p, max(20.0, px1 - px0 - 8.0), fam, fsmall, max_lines=2
            )
            c.create_text((px0 + px1) / 2, (py0 + py1) / 2 + 1, text=pad_label,
                          fill="#888888" if mute else ("#f5f5fa" if has_sample else "#585868"),
                          font=(fam, pad_fs), justify="center")
            c.create_text(px0 + 3, py0 + 7, anchor="nw", text=str(p + 1),
                          fill="#a8a8ba" if has_sample else "#505060",
                          font=(fam, max(6, fsmall - 1)))
            link_b = (("R%d" if lmode else "L%d") % lpad) if lpad > 0 else ""
            badge = ("S" if solo else "") + ("M" if mute else "") + link_b
            c.create_text(px1 - 3, py0 + 7, anchor="ne", text=badge,
                          fill="#ffd43b" if solo else ("#ff6b6b" if mute else "#66d9e8"),
                          font=(fam, max(6, fsmall - 1)),
                          state="normal" if badge else "hidden")
            loop_lbl = ("▶∞" if is_latched_on else "∞") if is_loop_latch else ("∞G" if is_loop_gate else "")
            br_txt = (loop_lbl + (" C%d" % choke if choke_col else "")) if loop_lbl else (("C%d" % choke) if choke_col else "")
            br_col = "#69db7c" if is_latched_on else (choke_col if choke_col else ("#6ea888" if is_loop_latch else "#74c0fc"))
            c.create_text(px1 - 3, py1 - 5, anchor="se",
                          text=br_txt,
                          fill=br_col,
                          font=(fam, max(6, fsmall - 1), "bold"),
                          state="normal" if br_txt else "hidden")
            if in_copy_pick:
                if p == self.copy_from_dst:
                    self.hit_boxes.append((px0, py0, px1, py1, "pad_copy_from_cancel", None))
                else:
                    self.hit_boxes.append((px0, py0, px1, py1, "pad_copy_from_pick", (p, self.copy_from_dst)))
            else:
                self.hit_boxes.append((px0, py0, px1, py1, "pad", p))

        # ---- Right: Selected Pad Inspector + Waveform + Scene Bar ----
        rx0 = split_x + 4
        rx1 = w - pad_m
        rw = max(80, rx1 - rx0)
        bh = max(22, fs * 2 + 4)

        # Row 1: Action buttons (< | Load | > | Slice | Mute | Solo | Lock)
        pinfo = self.pads_data[self.sel_pad] if self.pads_data else None
        mute = pinfo[13] if pinfo else 0
        solo = pinfo[14] if pinfo else 0

        arrow_w = max(20.0, rw * 0.07)
        rem_w = max(50.0, rw - 2 * arrow_w - 16.0)
        bw5 = rem_w / 5.0
        cx = rx0
        self._add_btn(c, cx, y0, cx + arrow_w, y0 + bh, "<", COL_PANEL, "#e0e0f0", fam, fsmall, "sample_step", (self.sel_pad, -1))
        cx += arrow_w + 2
        self._add_btn(c, cx, y0, cx + bw5, y0 + bh, "Load", COL_ACCENT, "#000000", fam, fsmall, "load", self.sel_pad)
        cx += bw5 + 2
        self._add_btn(c, cx, y0, cx + arrow_w, y0 + bh, ">", COL_PANEL, "#e0e0f0", fam, fsmall, "sample_step", (self.sel_pad, 1))
        cx += arrow_w + 3
        self._add_btn(c, cx, y0, cx + bw5, y0 + bh, "Slice", "#3d3318", COL_PEND, fam, fsmall, "slicer_open", self.sel_pad, outline=COL_PEND)
        cx += bw5 + 3
        self._add_btn(c, cx, y0, cx + bw5, y0 + bh, "Mute",
                      COL_REC if mute else COL_PANEL, "#000000" if mute else "#e0e0e0", fam, fsmall, "mute", self.sel_pad)
        cx += bw5 + 3
        self._add_btn(c, cx, y0, cx + bw5, y0 + bh, "Solo",
                      COL_PEND if solo else COL_PANEL, "#000000" if solo else "#e0e0e0", fam, fsmall, "solo", self.sel_pad)
        cx += bw5 + 3
        locked = self.wave_trim_locked
        lbg = COL_PANEL if locked else "#473614"
        lout = "#4a4e5e" if locked else COL_PEND
        lfg = "#cfd4e0" if locked else COL_PEND
        c.create_rectangle(cx, y0, rx1, y0 + bh, fill=lbg, outline=lout, width=1)
        # Crisp vector padlock icon (closed when locked, lifted shackle when unlocked)
        lcx = (cx + rx1) * 0.5
        lcy = y0 + bh * 0.5
        bw_l = max(9.0, min(13.0, bh * 0.44))
        bh_l = max(7.0, min(10.0, bh * 0.34))
        by0 = lcy - 1.0
        by1 = by0 + bh_l
        sx_l = bw_l * 0.32
        sh_top = by0 - max(5.0, bh * 0.24)
        sh_r_bot = by0 if locked else (by0 - 3.5)
        c.create_line(lcx - sx_l, by0, lcx - sx_l, sh_top + 2.0, lcx, sh_top, lcx + sx_l, sh_top + 2.0, lcx + sx_l, sh_r_bot,
                      fill=lfg, width=2, smooth=True)
        c.create_rectangle(lcx - bw_l * 0.5, by0, lcx + bw_l * 0.5, by1, fill=lfg, outline="")
        self.hit_boxes.append((cx, y0, rx1, y0 + bh, "wave_trim_lock_toggle", None))

        # Waveform box (zoomable 1x..16x; Start/End markers locked by default until padlock is opened)
        if self.wave_zoom_pad != self.sel_pad:
            self.wave_zoom = 1.0
            self.wave_view_start = 0.0
            self.wave_zoom_pad = self.sel_pad
            self.wave_drag_which = None
        wy0 = y0 + bh + 5
        sc_h = max(44, fs * 3 + 16)
        aux_h = max(18, fs + 8)
        info_h = max(16, fs + 6)
        wy1 = max(wy0 + 28, h - pad_m - sc_h - aux_h - info_h - 14)
        v0, v1 = self._wave_view_span()
        vspan = max(0.1, v1 - v0)
        pad_x = 10
        wx0 = rx0 + pad_x
        wx1 = rx1 - pad_x
        ww = max(1.0, wx1 - wx0)
        c.create_rectangle(rx0, wy0, rx1, wy1, fill="#111116", outline="#383844")
        path = self._pad_path(self.sel_pad)
        trim_edit = bool(path and not self.wave_trim_locked)
        c.create_rectangle(rx0 + 1, wy0 + 1, rx1 - 1, wy0 + 20, fill="#151926", outline="",
                           state="normal" if trim_edit else "hidden")
        c.create_rectangle(rx0 + 1, wy1 - 16, rx1 - 1, wy1 - 1, fill="#151926", outline="",
                           state="normal" if trim_edit else "hidden")
        peaks = None
        if path:
            self._ensure_peaks(path, self.sel_pad)
            peaks = self._get_pad_peaks(self.sel_pad, path)
        if path and peaks:
            wkey = (self.sel_pad, id(peaks), round(wx0, 1), round(wx1, 1), round(wy0, 1), round(wy1, 1), round(v0, 2), round(v1, 2))
            cached_w = self._wave_poly_cache
            if cached_w is not None and cached_w[0] == wkey:
                poly_pts = cached_w[1]
            else:
                n = len(peaks)
                mid = (wy0 + wy1) * 0.5
                amp = (wy1 - wy0) * 0.42
                f0 = (v0 / 100.0) * (n - 1)
                f1 = (v1 / 100.0) * (n - 1)
                i0 = max(0, int(math.floor(f0)))
                i1 = min(n - 1, int(math.ceil(f1)))
                top_pts = []
                bot_pts = []
                for i in range(i0, i1 + 1):
                    pct_i = (i * 100.0) / float(max(1, n - 1))
                    xx = round(max(wx0, min(wx1, wx0 + ((pct_i - v0) / vspan) * ww)), 1)
                    mn, mx = peaks[i]
                    y_hi = round(mid - mx * amp - 0.5, 1)
                    y_lo = round(mid - mn * amp + 0.5, 1)
                    top_pts.append(xx)
                    top_pts.append(y_hi)
                    bot_pts.append(y_lo)
                    bot_pts.append(xx)
                if len(top_pts) >= 4:
                    bot_pts.reverse()
                    poly_pts = tuple(top_pts + bot_pts)
                else:
                    poly_pts = (round(wx0, 1), round(wy0, 1), round(wx0, 1), round(wy0, 1), round(wx0, 1), round(wy0, 1))
                self._wave_poly_cache = (wkey, poly_pts)
            c.create_polygon(poly_pts, fill=COL_WAVE, outline="", state="normal")
        else:
            c.create_polygon((round(rx0, 1), round(wy0, 1), round(rx0, 1), round(wy0, 1), round(rx0, 1), round(wy0, 1)),
                             fill=COL_WAVE, outline="", state="hidden")
        wy_mid = wy0 + (wy1 - wy0) * 0.50
        wx_mid = (rx0 + rx1) * 0.50
        in_copy_empty = (not path and self.copy_from_dst == self.sel_pad)
        show_empty_grid = (not path and not in_copy_empty)
        if in_copy_empty:
            c.create_text(wx_mid, wy0 + (wy1 - wy0) * 0.30,
                          text="Tap source pad -> P%d" % (self.sel_pad + 1),
                          fill="#66d9e8", font=(fam, fs, "bold"), state="normal")
        elif path and not peaks:
            c.create_text(wx_mid, (wy0 + wy1) / 2, text="Reading...",
                          fill=COL_DIM, font=(fam, fsmall), state="normal")
        else:
            c.create_text(wx_mid, (wy0 + wy1) / 2, text="",
                          fill=COL_DIM, font=(fam, fsmall), state="hidden")
        # Horizontal & vertical dividers (empty 2x2 grid or copy-pick mode)
        c.create_line(rx0 + 10, wy_mid, rx1 - 10, wy_mid,
                      fill="#66d9e8" if in_copy_empty else "#2a2c38", width=1,
                      state="normal" if not path else "hidden")
        c.create_line(wx_mid, wy0 + 10, wx_mid, wy1 - 10,
                      fill="#2a2c38", width=1,
                      state="normal" if show_empty_grid else "hidden")
        # Copy-pick cancel prompt
        c.create_text(wx_mid, wy0 + (wy1 - wy0) * 0.76,
                      text="Tap here to Cancel" if in_copy_empty else "",
                      fill="#ffd43b", font=(fam, fsmall, "bold"),
                      state="normal" if in_copy_empty else "hidden")
        # 2x2 empty pad actions: Load WAV | Copy from / Freesound | —
        q_y0 = wy0 + (wy_mid - wy0) * 0.50
        q_y1 = wy_mid + (wy1 - wy_mid) * 0.50
        q_x0 = rx0 + (wx_mid - rx0) * 0.50
        q_x1 = wx_mid + (rx1 - wx_mid) * 0.50
        grid_st = "normal" if show_empty_grid else "hidden"
        c.create_text(q_x0, q_y0, text="Load WAV", fill="#d0d4e2",
                      font=(fam, fs), state=grid_st)
        c.create_text(q_x1, q_y0, text="Copy from", fill="#66d9e8",
                      font=(fam, fs), state=grid_st)
        c.create_text(q_x0, q_y1, text="Freesound", fill="#63e6be",
                      font=(fam, fs), state=grid_st)
        c.create_text(q_x1, q_y1, text="—", fill="#4a4d5c",
                      font=(fam, fs), state=grid_st)
        # Dimmed trimmed-out regions + Start & End markers + handles (all fixed retained slots)
        has_markers = bool(path and pinfo)
        st_pct = float(pinfo[4]) if has_markers else 0.0
        en_pct = float(pinfo[5]) if has_markers else 100.0
        sx_raw = wx0 + ((st_pct - v0) / vspan) * ww
        ex_raw = wx0 + ((en_pct - v0) / vspan) * ww
        show_dim_l = bool(has_markers and st_pct > v0 + 0.05)
        show_dim_r = bool(has_markers and en_pct < v1 - 0.05)
        dim_lx = max(rx0 + 1, min(rx1 - 1, sx_raw))
        dim_rx = max(rx0 + 1, min(rx1 - 1, ex_raw))
        c.create_rectangle(rx0 + 1, wy0 + 1, dim_lx, wy1 - 1, fill="#080a10", stipple="gray50", outline="",
                           state="normal" if show_dim_l else "hidden")
        c.create_rectangle(dim_rx, wy0 + 1, rx1 - 1, wy1 - 1, fill="#080a10", stipple="gray50", outline="",
                           state="normal" if show_dim_r else "hidden")
        st_vis = bool(has_markers and (v0 - 0.5 <= st_pct <= v1 + 0.5))
        en_vis = bool(has_markers and (v0 - 0.5 <= en_pct <= v1 + 0.5))
        sx = max(wx0, min(wx1, sx_raw))
        ex = max(wx0, min(wx1, ex_raw))
        s_col = "#ffffff" if self.wave_drag_which == "start" else COL_PEND
        e_col = "#ffffff" if self.wave_drag_which == "end" else "#74c0fc"
        c.create_line(sx, wy0 + 1, sx, wy1 - 1, fill=s_col, width=2,
                      state="normal" if st_vis else "hidden")
        c.create_line(ex, wy0 + 1, ex, wy1 - 1, fill=e_col, width=2 if trim_edit else 1,
                      dash=() if trim_edit else (3, 2),
                      state="normal" if en_vis else "hidden")
        # Draggable top/bottom triangles (visible only when unlocked)
        hw = 8
        hh = 11
        c.create_polygon(sx - hw, wy0 + 1, sx + hw, wy0 + 1, sx, wy0 + hh, fill=s_col, outline="",
                         state="normal" if (trim_edit and st_vis) else "hidden")
        c.create_polygon(sx - hw, wy1 - 1, sx + hw, wy1 - 1, sx, wy1 - hh, fill=s_col, outline="",
                         state="normal" if (trim_edit and st_vis) else "hidden")
        c.create_polygon(ex - hw, wy0 + 1, ex + hw, wy0 + 1, ex, wy0 + hh, fill=e_col, outline="",
                         state="normal" if (trim_edit and en_vis) else "hidden")
        c.create_polygon(ex - hw, wy1 - 1, ex + hw, wy1 - 1, ex, wy1 - hh, fill=e_col, outline="",
                         state="normal" if (trim_edit and en_vis) else "hidden")
        # Playhead (always retained in fixed slot)
        ph = self._mon("out_pad_playhead", -1.0) if path else -1.0
        ph_pct = ph * 100.0
        has_ph = bool(path and 0.0 <= ph <= 1.0 and v0 <= ph_pct <= v1)
        px = max(wx0, min(wx1, wx0 + ((ph_pct - v0) / vspan) * ww)) if has_ph else wx0
        c.create_line(px, wy0 + 1, px, wy1 - 1, fill="#ffffff", width=2,
                      state="normal" if has_ph else "hidden")
        # Compact zoom reset badge (top-right inside waveform when zoomed > 1x)
        wz_on = bool(path and self.wave_zoom > 1.05)
        wz_txt = ("%.1fx" % self.wave_zoom) if self.wave_zoom < 9.95 else ("%dx" % int(round(self.wave_zoom)))
        zb_x0, zb_y0, zb_x1, zb_y1 = rx1 - 40, wy0 + 3, rx1 - 3, wy0 + 21
        c.create_rectangle(zb_x0, zb_y0, zb_x1, zb_y1, fill="#1e3a52", outline="#4dabf7", width=1,
                           state="normal" if wz_on else "hidden")
        c.create_text((zb_x0 + zb_x1) * 0.5, (zb_y0 + zb_y1) * 0.5, text=wz_txt,
                      fill="#cfe8ff", font=(fam, max(6, fsmall - 1), "bold"),
                      state="normal" if wz_on else "hidden")
        # Live trim readout badge while dragging Start/End
        has_db = bool(self.wave_drag_which in ("start", "end") and has_markers)
        db_pct = st_pct if self.wave_drag_which == "start" else en_pct
        db_txt = ("Start %.2f%%" % db_pct) if self.wave_drag_which == "start" else ("End %.2f%%" % db_pct)
        db_x = max(rx0 + 48, min(rx1 - 48, sx if self.wave_drag_which == "start" else ex))
        c.create_rectangle(db_x - 45, wy1 - 21, db_x + 45, wy1 - 3, fill="#1a2232", outline="#74c0fc", width=1,
                           state="normal" if has_db else "hidden")
        c.create_text(db_x, wy1 - 12, text=db_txt, fill="#ffffff", font=(fam, max(6, fsmall - 1), "bold"),
                      state="normal" if has_db else "hidden")
        if path:
            if wz_on:
                self.hit_boxes.append((zb_x0, zb_y0, zb_x1, zb_y1, "wave_zoom_reset", None))
            self.hit_boxes.append((rx0, wy0, rx1, wy1, "wave_trim", (self.sel_pad, st_pct, en_pct, wx0, wx1, v0, v1, wy0, wy1)))
        elif in_copy_empty:
            self.hit_boxes.append((rx0, wy0, rx1, wy1, "pad_copy_from_cancel", None))
        else:
            self.hit_boxes.append((rx0, wy0, wx_mid, wy_mid, "load", self.sel_pad))
            self.hit_boxes.append((wx_mid, wy0, rx1, wy_mid, "pad_copy_from_start", self.sel_pad))
            self.hit_boxes.append((rx0, wy_mid, wx_mid, wy1, "freesound_open", self.sel_pad))

        # Parameter summary readout + compact Aux 1 / Aux 2 / Width sliders for selected pad
        iy0 = wy1 + 3
        if pinfo:
            line1 = "P%d  Pt %+.0f  Dec %d%%  Flt %+d  Lvl %d%%  Wid %+d%%" % (
                self.sel_pad + 1, pinfo[0], int(round(pinfo[1])), int(round(pinfo[2])),
                int(round(pinfo[3])), int(round(pinfo[12]))
            )
            c.create_text(rx0 + 2, iy0, anchor="nw", text=line1, fill="#d0d0dc", font=(fam, fsmall), state="normal")
        else:
            c.create_text(rx0 + 2, iy0, anchor="nw", text="", fill="#d0d0dc", font=(fam, fsmall), state="hidden")

        ay0 = iy0 + info_h + 2
        ay1 = ay0 + aux_h
        aw4 = (rw - 9) / 4.0
        aux_cols = (
            ("#66d9e8", "#1c3d47"),
            ("#da77f2", "#3b1f47"),
            ("#ffd43b", "#473b19"),
            ("#63e6be", "#1e453b"),
        )
        for ai in range(4):
            sym = "pad_aux%d" % (ai + 1)
            val = pinfo[16 + ai] if (pinfo and len(pinfo) > 16 + ai) else self._zval(sym, 0.0)
            col_hi, col_fill = aux_cols[ai]
            tgt = self.aux_targets[ai]
            tname = tgt[1][:4] if tgt else ("A%d" % (ai + 1))
            lbl = "%s %d" % (tname, int(round(val)))
            ax0 = rx0 + ai * (aw4 + 3)
            ax1 = ax0 + aw4
            c.create_rectangle(ax0, ay0, ax1, ay1, fill="#1a1c24",
                               outline=col_hi if val > 0.5 else "#383844", width=1)
            show_a = (val > 0.5)
            fx = (ax0 + 1 + (min(val, 100.0) / 100.0) * max(1.0, (ax1 - ax0 - 2))) if show_a else (ax0 + 2)
            ast = "normal" if show_a else "hidden"
            c.create_rectangle(ax0 + 1, ay0 + 1, fx, ay1 - 1, fill=col_fill, outline="", state=ast)
            c.create_rectangle(ax0 + 1, ay0 + 1, fx, ay0 + 3, fill=col_hi, width=0, state=ast)
            c.create_text((ax0 + ax1) / 2, (ay0 + ay1) / 2,
                          text=lbl,
                          fill=col_hi if show_a else "#9090a4", font=(fam, max(6, fsmall - 1), "bold"))
            self.hit_boxes.append((ax0, ay0, ax1, ay1, "aux_slider", (sym, 0.0, 100.0, ax0, ax1)))

        # Quick 5-Scene Launch Bar at bottom right (large A..E buttons)
        sy0 = h - pad_m - sc_h
        sc_btn_h = h - pad_m - sy0
        scene = int(round(self._mon("out_seq_scene", 0)))
        pend = int(round(self._mon("out_seq_pend", -1)))
        sbw = rw / float(EP_UI_SCENES)
        for s in range(EP_UI_SCENES):
            sx0 = rx0 + s * sbw
            sx1 = sx0 + sbw - 3
            bg = COL_ACCENT if s == scene else (COL_PEND if s == pend else COL_PANEL)
            fg = "#000000" if (s == scene or s == pend) else "#f0f0f5"
            self._add_btn(c, sx0, sy0, sx1, sy0 + sc_btn_h, "Sc " + SCENE_NAMES[s],
                          bg, fg, fam, fs + 1, "scene", s)

        # Sample Settings popup overlay when waveform is long-pressed
        if self.sample_popup is not None:
            self._draw_sample_popup(c, w, h, top_h, fam, fs)

        # Interactive Slicer overlay when Slice is tapped
        if self.slicer_popup is not None:
            self._draw_slicer_popup(c, w, h, top_h, fam, fs)

    def _draw_sample_popup(self, c, w, h, top_h, fam, fs):
        self.hit_boxes = []
        p = self.sample_popup
        pinfo = self.pads_data[p] if (self.pads_data and 0 <= p < len(self.pads_data)) else None
        pad_col = ROW_COLORS[(p // 4) & 3]
        fsmall = max(7, fs - 1)
        vals = self.sample_popup_vals or {}

        def _val(sym, idx, default):
            if sym in vals:
                return float(vals[sym])
            if pinfo and idx is not None and idx < len(pinfo):
                return float(pinfo[idx])
            return float(self._zval(sym, default))

        pw = max(300, min(int(w * 0.90), 700))
        ph = max(230, min(int((h - top_h) * 0.90), 380))
        px0 = (w - pw) // 2
        py0 = top_h + max(4, (h - top_h - ph) // 2)
        px1, py1 = px0 + pw, py0 + ph

        # Dimmed backdrop + modal card
        c.create_rectangle(0, top_h, w, h, fill="#0b0b0f", stipple="gray50", outline="")
        c.create_rectangle(px0, py0, px1, py1, fill=COL_BG, outline=pad_col, width=2)

        pad_i = 8
        ix0, ix1 = px0 + pad_i, px1 - pad_i
        iw = max(120, ix1 - ix0)

        # Header bar: Pad name + [Sound | Tools] toggle + Play + Load + Close
        hdr_h = max(26, fs * 2 + 6)
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + hdr_h, fill=COL_PANEL, outline="")
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + 4, fill=pad_col, width=0)
        bw_h = max(36, int(iw * 0.105))
        bw_fs = max(30, int(iw * 0.08))
        bx_close = ix1 - bw_h
        bx_fs = bx_close - bw_fs - 4
        bx_load = bx_fs - bw_h - 4
        bx_play = bx_load - bw_h - 4
        bx_tools = bx_play - bw_h - 6
        bx_sound = bx_tools - bw_h - 2
        pname = _clean_sample_name(self._pad_path(p), p)
        hdr_lbl = _fit_text_line("P%d — %s" % (p + 1, pname), max(40.0, bx_sound - ix0 - 8.0), fam, fs)
        c.create_text(ix0 + 2, py0 + hdr_h / 2 + 1, anchor="w",
                      text=hdr_lbl,
                      fill=pad_col, font=(fam, fs, "bold"))
        self._add_btn(c, bx_sound, py0 + 4, bx_sound + bw_h, py0 + hdr_h - 3, "Sound",
                      pad_col if self.sample_popup_tab == 0 else "#1a1c24",
                      "#000000" if self.sample_popup_tab == 0 else "#a0a4b8",
                      fam, fsmall, "sample_popup_tab", 0, outline=pad_col if self.sample_popup_tab == 0 else "#3c3f50")
        self._add_btn(c, bx_tools, py0 + 4, bx_tools + bw_h, py0 + hdr_h - 3, "Tools",
                      pad_col if self.sample_popup_tab == 1 else "#1a1c24",
                      "#000000" if self.sample_popup_tab == 1 else "#a0a4b8",
                      fam, fsmall, "sample_popup_tab", 1, outline=pad_col if self.sample_popup_tab == 1 else "#3c3f50")
        self._add_btn(c, bx_play, py0 + 4, bx_play + bw_h, py0 + hdr_h - 3, "Play",
                      "#1f3d2b", "#63e6be", fam, fsmall, "sample_popup_play", p, outline="#40c057")
        self._add_btn(c, bx_load, py0 + 4, bx_load + bw_h, py0 + hdr_h - 3, "Load",
                      COL_ACCENT, "#000000", fam, fsmall, "sample_popup_load", p, outline=COL_ACCENT)
        self._add_btn(c, bx_fs, py0 + 4, bx_fs + bw_fs, py0 + hdr_h - 3, "FS",
                      "#1e453b", "#63e6be", fam, fsmall, "sample_popup_fs", p, outline="#38d9a9")
        self._add_btn(c, bx_close, py0 + 4, ix1, py0 + hdr_h - 3, "Close",
                      "#2a2a34", "#f0f0f5", fam, fsmall, "sample_popup_close", None, outline="#444452")

        body_y = py0 + hdr_h + 6
        body_h = max(150, py1 - body_y - 6)

        if self.sample_popup_tab == 1:
            self._draw_sample_tools_body(c, ix0, ix1, body_y, body_h, p, pinfo, pad_col, fam, fs, fsmall)
        else:
            # 7 clean rows: 6 rows of sliders (Row 2: Atk / Dec / Rel) + 1 bottom row of Mode & Choke
            gap = 4
            row_h = max(21.0, (body_h - 6 * gap) / 7.0)
            col_gap = 6

            def _fmt_rel(v):
                ms = 10.0 * (500.0 ** (max(0.0, min(100.0, v)) / 100.0))
                return ("%dms" % round(ms)) if ms < 1000.0 else ("%.1fs" % (ms / 1000.0))

            # (sym, pinfo_idx, label, vmin, vmax, step, default, bipolar, fmt_fn, col_hi, col_fill)
            slider_rows = (
                (
                    ("pad_pitch",  0, "Pitch",  -24.0,  24.0, 1.0,   0.0, True,  lambda v: "%+.0fst" % v, "#74c0fc", "#1e3a52"),
                    ("_pad_speed", 41, "Speed",  25.0, 200.0, 5.0, 100.0, False, lambda v: "%.2fx" % (v / 100.0), "#ffa94d", "#3d2b18"),
                    ("pad_level",  3, "Level",    0.0, 100.0, 2.0,  80.0, False, lambda v: "%d%%" % round(v), "#63e6be", "#1e453b"),
                ),
                (
                    ("_pad_attack",  36, "Atk",   0.0, 100.0, 2.0,   0.0, False, lambda v: "0ms" if v < 1 else ("%dms" % round(500.0 ** (v / 100.0))), "#a9e34b", "#2a3d1c"),
                    ("pad_decay",     1, "Dec",   0.0, 100.0, 2.0, 100.0, False, lambda v: "Full" if v >= 99.5 else ("%d%%" % round(v)), "#ffd43b", "#473b19"),
                    ("_pad_release", 40, "Rel",   0.0, 100.0, 2.0,  15.0, False, _fmt_rel, "#66d9e8", "#1c3d47"),
                ),
                (
                    ("pad_filter", 2, "Filter", -100.0, 100.0, 5.0,  0.0, True,  lambda v: "Open" if abs(v) < 2 else (("LP %d" % abs(round(v))) if v < 0 else ("HP %d" % round(v))), "#da77f2", "#3b1f47"),
                    ("_pad_reso", 37, "Reso",     0.0, 100.0, 5.0,  20.0, False, lambda v: "%d%%" % round(v), "#f783ac", "#4a1f32"),
                ),
                (
                    ("pad_start",  4, "Start",    0.0,  99.0, 1.0,   0.0, False, lambda v: "%d%%" % round(v), "#ffd43b", "#3d3318"),
                    ("pad_end",    5, "End",      1.0, 100.0, 1.0, 100.0, False, lambda v: "%d%%" % round(v), "#ffd43b", "#3d3318"),
                ),
                (
                    ("pad_punch",  7, "Punch", -100.0, 100.0, 5.0,   0.0, True,  lambda v: "%+d%%" % round(v), "#ff922b", "#4a2c14"),
                    ("pad_drive",  8, "Drive",    0.0, 100.0, 2.0,   0.0, False, lambda v: "%d%%" % round(v), "#ff6b6b", "#4a1e24"),
                ),
                (
                    ("pad_pan",    9, "Pan",   -100.0, 100.0, 5.0,   0.0, True,  lambda v: "C" if abs(v) < 2 else (("L%d" % abs(round(v))) if v < 0 else ("R%d" % round(v))), "#66d9e8", "#1c3d47"),
                    ("pad_width", 12, "Width", -100.0, 100.0, 5.0,   0.0, True,  lambda v: "%+d%%" % round(v), "#9775fa", "#2f224f"),
                ),
            )

            for r_i, row_items in enumerate(slider_rows):
                ry0 = body_y + r_i * (row_h + gap)
                ry1 = ry0 + row_h
                ncols = len(row_items)
                col_w = (iw - (ncols - 1) * col_gap) / float(ncols)
                for c_i, (sym, idx, lbl, vmin, vmax, step, dflt, bip, fmt_fn, col_hi, col_fill) in enumerate(row_items):
                    sx0 = ix0 + c_i * (col_w + col_gap)
                    sx1 = sx0 + col_w
                    v = _val(sym, idx, dflt)
                    active = (abs(v - dflt) > 0.5) if sym == "_pad_speed" else ((abs(v) > 0.5) if bip else (v > vmin + 0.5))
                    c.create_rectangle(sx0, ry0, sx1, ry1, fill="#1a1c24",
                                       outline=col_hi if active else "#383844", width=1)
                    if bip:
                        mid_x = (sx0 + sx1) * 0.5
                        c.create_line(mid_x, ry0 + 2, mid_x, ry1 - 2, fill="#3a3f50", width=1)
                        if abs(v) > 0.5:
                            frac = max(-1.0, min(1.0, v / max(1.0, vmax)))
                            fx = mid_x + frac * (max(1.0, sx1 - sx0 - 2) * 0.5)
                            xa, xb = (mid_x, fx) if fx >= mid_x else (fx, mid_x)
                            c.create_rectangle(xa, ry0 + 1, xb, ry1 - 1, fill=col_fill, outline="")
                            c.create_rectangle(xa, ry0 + 1, xb, ry0 + 4, fill=col_hi, width=0)
                    else:
                        frac = max(0.0, min(1.0, (v - vmin) / max(1.0, vmax - vmin)))
                        if frac > 0.005:
                            fx = sx0 + 1 + frac * max(1.0, sx1 - sx0 - 2)
                            c.create_rectangle(sx0 + 1, ry0 + 1, fx, ry1 - 1, fill=col_fill, outline="")
                            c.create_rectangle(sx0 + 1, ry0 + 1, fx, ry0 + 4, fill=col_hi, width=0)
                    c.create_text((sx0 + sx1) / 2, (ry0 + ry1) / 2 + 1,
                                  text="%s: %s" % (lbl, fmt_fn(v)),
                                  fill="#f0f6fc" if active else "#9a9aaa", font=(fam, fsmall, "bold"))
                    self.hit_boxes.append((sx0, ry0, sx1, ry1, "sample_slider", (sym, vmin, vmax, step, bip, sx0, sx1)))

            # Row 7: Mode (1-Shot | Rev | Loop) + Gate toggle + Choke (Off | 1 | 2 | 3 | 4)
            r7y0 = body_y + 6 * (row_h + gap)
            r7y1 = r7y0 + row_h
            mode_w = iw * 0.39
            gate_w = iw * 0.16
            mx0, mx1 = ix0, ix0 + mode_w
            mode_v = max(0, min(5, int(round(_val("pad_mode", 6, 0.0)))))
            base_m, gate_on = _decode_pad_mode(mode_v)
            mode_names = ("1-Shot", "Rev", "Loop")
            mw_seg = (mx1 - mx0) / 3.0
            c.create_rectangle(mx0, r7y0, mx1, r7y1, fill="#1a1c24", outline=pad_col, width=1)
            for mi, mname in enumerate(mode_names):
                ax0 = mx0 + mi * mw_seg
                ax1 = ax0 + mw_seg
                if mi == base_m:
                    c.create_rectangle(ax0 + 1, r7y0 + 1, ax1 - 1, r7y1 - 1, fill="#22384c", outline="")
                    c.create_rectangle(ax0 + 1, r7y0 + 1, ax1 - 1, r7y0 + 4, fill=pad_col, width=0)
                if mi > 0:
                    c.create_line(ax0, r7y0 + 3, ax0, r7y1 - 3, fill="#2e3240", width=1)
                c.create_text((ax0 + ax1) / 2, (r7y0 + r7y1) / 2 + 1, text=mname,
                              fill="#ffffff" if mi == base_m else "#8c92a4",
                              font=(fam, max(7, fsmall - 1), "bold" if mi == base_m else "normal"))
            self.hit_boxes.append((mx0, r7y0, mx1, r7y1, "sample_mode_slider", (mx0, mx1, gate_on)))

            gx0, gx1 = mx1 + col_gap, mx1 + col_gap + gate_w
            c.create_rectangle(gx0, r7y0, gx1, r7y1,
                               fill="#1d4436" if gate_on else "#1a1c24",
                               outline="#63e6be" if gate_on else "#383844", width=1)
            if gate_on:
                c.create_rectangle(gx0 + 1, r7y0 + 1, gx1 - 1, r7y0 + 4, fill="#63e6be", width=0)
            c.create_text((gx0 + gx1) / 2, (r7y0 + r7y1) / 2 + 1, text="Gate",
                          fill="#ffffff" if gate_on else "#8c92a4",
                          font=(fam, max(7, fsmall - 1), "bold" if gate_on else "normal"))
            self.hit_boxes.append((gx0, r7y0, gx1, r7y1, "sample_gate_toggle", (base_m, gate_on)))

            kx0, kx1 = gx1 + col_gap, ix1
            choke_v = max(0, min(4, int(round(_val("pad_choke", 11, 0.0)))))
            choke_names = ("Ch:Off", "1", "2", "3", "4")
            kw_seg = (kx1 - kx0) / 5.0
            ch_out = CHOKE_COLORS[choke_v - 1] if choke_v > 0 else "#383844"
            c.create_rectangle(kx0, r7y0, kx1, r7y1, fill="#1a1c24", outline=ch_out, width=1)
            for ki, kname in enumerate(choke_names):
                ax0 = kx0 + ki * kw_seg
                ax1 = ax0 + kw_seg
                kc = CHOKE_COLORS[ki - 1] if ki > 0 else "#8c92a4"
                kf = CHOKE_FILLS[ki - 1] if ki > 0 else "#282c38"
                if ki == choke_v:
                    c.create_rectangle(ax0 + 1, r7y0 + 1, ax1 - 1, r7y1 - 1, fill=kf, outline="")
                    c.create_rectangle(ax0 + 1, r7y0 + 1, ax1 - 1, r7y0 + 4, fill=kc, width=0)
                elif ki > 0:
                    c.create_rectangle(ax0 + 2, r7y0 + 1, ax1 - 2, r7y0 + 3, fill=kc, width=0)
                if ki > 0:
                    c.create_line(ax0, r7y0 + 3, ax0, r7y1 - 3, fill="#2e3240", width=1)
                txt_col = kc if (ki == choke_v and ki > 0) else ("#ffffff" if ki == choke_v else (kc if ki > 0 else "#8c92a4"))
                c.create_text((ax0 + ax1) / 2, (r7y0 + r7y1) / 2 + 1, text=kname,
                              fill=txt_col,
                              font=(fam, max(7, fsmall - 1), "bold" if ki == choke_v else "normal"))
            self.hit_boxes.append((kx0, r7y0, kx1, r7y1, "sample_choke_slider", (kx0, kx1)))

        # Absorb taps inside popup; tapping outside closes popup
        self.hit_boxes.append((px0, py0, px1, py1, "sample_popup_nop", None))
        self.hit_boxes.append((0, 0, w, h, "sample_popup_close", None))

    def _draw_sample_tools_body(self, c, ix0, ix1, body_y, body_h, p, pinfo, pad_col, fam, fs, fsmall):
        iw = max(120, ix1 - ix0)
        y = body_y + 4
        lbl_h = max(16, fs + 4)
        rh = max(32, int((body_h - 2 * lbl_h - 32) / 3.0))

        # 1. Pad Link (Layer / Round-Robin)
        c.create_text(ix0 + 2, y, anchor="nw", text="PAD LINK", fill="#9ea4b8", font=(fam, max(7, fsmall - 1), "bold"))
        y += lbl_h + 2
        lpad = int(pinfo[38]) if (pinfo and len(pinfo) > 39) else 0
        lmode = int(pinfo[39]) if (pinfo and len(pinfo) > 39) else 0
        lm_w = iw * 0.34
        self._add_btn(c, ix0, y, ix0 + lm_w, y + rh,
                      "Link: Round-Robin" if lmode else "Link: Layer",
                      "#2b2248" if lpad > 0 else COL_PANEL,
                      "#d0bfff" if lpad > 0 else "#b0b4c4", fam, fsmall, "pad_link_mode", (p, 1 - lmode),
                      outline="#9775fa" if lpad > 0 else "#3c3f50")
        lt_x0 = ix0 + lm_w + 6
        c.create_rectangle(lt_x0, y, ix1, y + rh, fill="#1a1c24", outline="#9775fa" if lpad > 0 else "#383844", width=1)
        if lpad > 0:
            fx = lt_x0 + 1 + (lpad / 16.0) * max(1.0, (ix1 - lt_x0 - 2))
            c.create_rectangle(lt_x0 + 1, y + 1, fx, y + rh - 1, fill="#2f224f", outline="")
            c.create_rectangle(lt_x0 + 1, y + 1, fx, y + 4, fill="#9775fa", width=0)
        lt_txt = ("Target: Pad %d (%s)" % (lpad, short_sample_name(self._pad_path(lpad - 1), lpad - 1))) if lpad > 0 else "Target: Off (drag to link pad)"
        c.create_text((lt_x0 + ix1) / 2, y + rh / 2 + 1, text=lt_txt,
                      fill="#e5dbff" if lpad > 0 else "#9090a4", font=(fam, fsmall, "bold"))
        self.hit_boxes.append((lt_x0, y, ix1, y + rh, "pad_link_target", (p, lt_x0, ix1)))
        y += rh + 14

        # 2. Copy / Swap Pad (toggle + 2x8 large pad buttons)
        c.create_text(ix0 + 2, y, anchor="nw", text="COPY / SWAP PAD", fill="#9ea4b8", font=(fam, max(7, fsmall - 1), "bold"))
        y += lbl_h + 2
        op_w = iw * 0.24
        grid_h = rh * 2 + 6
        self._add_btn(c, ix0, y, ix0 + op_w, y + grid_h,
                      "Copy\nP%d ->" % (p + 1) if self.pad_tool_op == 0 else "Swap\nP%d <->" % (p + 1),
                      "#1c3d47" if self.pad_tool_op == 0 else "#4a2c14",
                      "#66d9e8" if self.pad_tool_op == 0 else "#ffa94d",
                      fam, fs, "pad_tool_op_toggle", None,
                      outline="#66d9e8" if self.pad_tool_op == 0 else "#ffa94d")
        gx0 = ix0 + op_w + 8
        gw8 = max(80.0, ix1 - gx0)
        pw8 = gw8 / 8.0
        for dst in range(EP_PADS):
            col8 = dst % 8
            row2 = dst // 8
            bx0 = gx0 + col8 * pw8
            bx1 = bx0 + pw8 - 3
            by0 = y + row2 * (rh + 6)
            by1 = by0 + rh
            is_self = (dst == p)
            bg = pad_col if is_self else "#222634"
            fg = "#000000" if is_self else "#e0e4f0"
            self._add_btn(c, bx0, by0, bx1, by1, str(dst + 1), bg, fg, fam, fsmall,
                          "pad_copy_swap_dst", (p, dst), outline=pad_col if is_self else "#3a3f50")

    def _draw_slicer_popup(self, c, w, h, top_h, fam, fs):
        self.hit_boxes = []
        p = self.slicer_popup & 15
        pad_col = ROW_COLORS[(p // 4) & 3]
        fsmall = max(7, fs - 1)
        ftiny = max(6, fs - 2)

        path = self._pad_path(p)
        if path:
            self._ensure_peaks(path, p)
        peaks = self._get_pad_peaks(p, path) if path else None
        if path != self.slicer_path:
            self._slicer_recompute(p)
        elif path and peaks and not self.slicer_had_peaks and not self.slicer_edited:
            self._slicer_recompute(p)
        elif path and not self.slicer_points:
            self._slicer_recompute(p)
        slices = self._slicer_slices()
        n_sl = len(slices)
        if n_sl > 0:
            self.slicer_sel = max(0, min(n_sl - 1, self.slicer_sel))
        else:
            self.slicer_sel = 0

        margin = 4
        px0, py0 = margin, top_h + 3
        px1, py1 = w - margin, h - 3
        c.create_rectangle(px0, py0, px1, py1, fill="#161820", outline=COL_PEND, width=2)

        hdr_h = max(28, fs * 2 + 6)
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + hdr_h, fill="#1f2330", outline="")
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + 4, fill=COL_PEND, width=0)

        close_w = max(30, hdr_h + 2)
        play_w = max(48, int((px1 - px0) * 0.095))
        load_w = max(56, int((px1 - px0) * 0.115))
        zval_w = max(42, int((px1 - px0) * 0.085))
        nav_w = max(30, int((px1 - px0) * 0.06))
        cx_close = px1 - close_w - 3
        cx_play = cx_close - play_w - 4
        cx_load = cx_play - load_w - 4
        cx_zv = cx_load - zval_w - 6
        cx_nx = cx_zv - nav_w - 6
        cx_pr = cx_nx - nav_w - 3

        sname = short_sample_name(path, p) if path else "Empty"
        max_lbl_chars = max(8, int((cx_pr - (px0 + 10)) / max(6, fs * 0.65)))
        hdr_txt = "SLICER P%d: %s" % (p + 1, sname)
        if len(hdr_txt) > max_lbl_chars:
            hdr_txt = hdr_txt[:max_lbl_chars - 1] + "…"
        c.create_text(px0 + 10, py0 + hdr_h / 2 + 1, anchor="w",
                      text=hdr_txt, fill=pad_col, font=(fam, fs, "bold"))

        can_nav = bool(path and n_sl > 1)
        self._add_btn(c, cx_pr, py0 + 4, cx_pr + nav_w, py0 + hdr_h - 3, "<",
                      "#242836" if can_nav else COL_PANEL,
                      "#e0e4f0" if can_nav else "#585c6c", fam, fs, "slicer_nav", (p, -1))
        self._add_btn(c, cx_nx, py0 + 4, cx_nx + nav_w, py0 + hdr_h - 3, ">",
                      "#242836" if can_nav else COL_PANEL,
                      "#e0e4f0" if can_nav else "#585c6c", fam, fs, "slicer_nav", (p, 1))
        z_active = self.slicer_zoom > 1.05
        z_lbl = ("%.1fx" % self.slicer_zoom) if (z_active and self.slicer_zoom < 9.95) else ("%dx" % int(round(self.slicer_zoom)))
        self._add_btn(c, cx_zv, py0 + 4, cx_zv + zval_w, py0 + hdr_h - 3, z_lbl,
                      "#1e3a52" if z_active else "#1a1c24",
                      "#74c0fc" if z_active else "#9a9aaa", fam, fsmall, "slicer_zoom", 0,
                      outline="#4dabf7" if z_active else "#343848")
        self._add_btn(c, cx_load, py0 + 4, cx_load + load_w, py0 + hdr_h - 3, "Load",
                      COL_ACCENT, "#000000", fam, fsmall, "slicer_load", p)
        self._add_btn(c, cx_play, py0 + 4, cx_play + play_w, py0 + hdr_h - 3, "Play",
                      "#26422c" if n_sl else COL_PANEL,
                      "#69db7c" if n_sl else "#686c7c", fam, fsmall,
                      "slicer_play", p, outline="#40c057" if n_sl else "#383844")
        self._add_btn(c, cx_close, py0 + 4, px1 - 3, py0 + hdr_h - 3, "X",
                      "#38242a", "#ff8787", fam, fs, "slicer_close", None)

        ix0, ix1 = px0 + 6, px1 - 6
        iw = max(120, ix1 - ix0)
        body_y = py0 + hdr_h + 5
        body_h = max(120, py1 - body_y - 5)

        # 1. Interactive Zoomable Waveform + Overview Minimap Scrollbar
        v0, v1 = self._slicer_view_span()
        vspan = max(0.1, v1 - v0)
        zoomed = (self.slicer_zoom > 1.05 and bool(path))
        mini_h = 22 if zoomed else 0
        mini_gap = 4 if zoomed else 0
        wh = max(80, int(body_h * 0.50) - mini_h - mini_gap)
        wy0, wy1 = body_y, body_y + wh
        # Inner horizontal padding so 0% and 100% outer markers are easy to grab with a finger
        pad_x = 14
        wx0, wx1 = ix0 + pad_x, ix1 - pad_x
        ww = max(1.0, wx1 - wx0)
        c.create_rectangle(ix0, wy0, ix1, wy1, fill="#101218", outline="#383844", width=1)
        # Subtle top/bottom handle rails so marker grab zones vs middle zoom/pan zone are clear
        c.create_rectangle(ix0 + 1, wy0 + 1, ix1 - 1, wy0 + 22, fill="#151926", outline="")
        c.create_rectangle(ix0 + 1, wy1 - 18, ix1 - 1, wy1 - 1, fill="#151926", outline="")

        def _pct_to_x(pct):
            return wx0 + ((pct - v0) / vspan) * ww

        if path and slices:
            # Highlight currently selected slice clipped to visible window [v0, v1]
            sp_s, ep_s = slices[self.slicer_sel]
            cs0 = max(v0, min(v1, sp_s))
            cs1 = max(v0, min(v1, ep_s))
            if cs1 > cs0:
                sx0 = _pct_to_x(cs0)
                sx1 = _pct_to_x(cs1)
                c.create_rectangle(sx0, wy0 + 1, sx1, wy1 - 1, fill="#1f3142", outline="")
                c.create_rectangle(sx0, wy0 + 1, sx1, wy0 + 4, fill=COL_PEND, width=0)

        if path and peaks:
            n = len(peaks)
            mid = (wy0 + wy1) * 0.5
            amp = (wy1 - wy0) * 0.40
            f0 = (v0 / 100.0) * (n - 1)
            f1 = (v1 / 100.0) * (n - 1)
            i0 = max(0, int(math.floor(f0)))
            i1 = min(n - 1, int(math.ceil(f1)))
            top_pts = []
            bot_pts = []
            for i in range(i0, i1 + 1):
                pct_i = (i * 100.0) / float(max(1, n - 1))
                xx = round(max(wx0, min(wx1, _pct_to_x(pct_i))), 1)
                mn, mx = peaks[i]
                top_pts.append(xx)
                top_pts.append(round(mid - mx * amp - 0.5, 1))
                bot_pts.append(round(mid - mn * amp + 0.5, 1))
                bot_pts.append(xx)
            if len(top_pts) >= 4:
                bot_pts.reverse()
                c.create_polygon(tuple(top_pts + bot_pts), fill=COL_WAVE, outline="")
        elif path:
            c.create_text((ix0 + ix1) / 2, (wy0 + wy1) / 2, text="Reading waveform...",
                          fill=COL_DIM, font=(fam, fsmall))
        else:
            c.create_text((ix0 + ix1) / 2, (wy0 + wy1) / 2,
                          text="Tap here or Load to load a sample for slicing",
                          fill="#66d9e8", font=(fam, fs))

        if path and slices:
            # Shade trimmed-out regions before Slice 1 start and after last Slice end
            p_start = self.slicer_points[0]
            p_end = self.slicer_points[-1]
            if p_start > v0 + 0.05:
                tx = max(ix0 + 1, min(ix1 - 1, _pct_to_x(min(v1, p_start))))
                c.create_rectangle(ix0 + 1, wy0 + 1, tx, wy1 - 1, fill="#080a10", stipple="gray50", outline="")
            if p_end < v1 - 0.05:
                tx = max(ix0 + 1, min(ix1 - 1, _pct_to_x(max(v0, p_end))))
                c.create_rectangle(tx, wy0 + 1, ix1 - 1, wy1 - 1, fill="#080a10", stipple="gray50", outline="")

            # Playhead line if auditioning this pad
            ph = self._mon("out_pad_playhead", -1.0)
            if ph >= 0.0 and p == self.sel_pad:
                ph_pct = ph * 100.0
                if v0 <= ph_pct <= v1:
                    phx = _pct_to_x(ph_pct)
                    c.create_line(phx, wy0 + 1, phx, wy1 - 1, fill="#63e6be", width=2)
            # Draw slice numbers below top handles so they never collide with handles
            for si, (sp, ep) in enumerate(slices):
                if ep < v0 or sp > v1:
                    continue
                lx = _pct_to_x(max(v0, sp))
                rx = _pct_to_x(min(v1, ep))
                if (rx - lx) >= 16:
                    c.create_text(lx + 5, wy0 + 15, anchor="nw", text=str(si + 1),
                                  fill="#ffffff" if si == self.slicer_sel else "#a0a8be",
                                  font=(fam, ftiny, "bold" if si == self.slicer_sel else "normal"))
            npts = len(self.slicer_points)
            for mi in range(npts):
                mpct = self.slicer_points[mi]
                if mpct < v0 - 0.5 or mpct > v1 + 0.5:
                    continue
                mx = max(wx0, min(wx1, _pct_to_x(mpct)))
                is_drag = (self.slicer_drag_mi == mi)
                is_adj = (mi == self.slicer_sel or mi == self.slicer_sel + 1)
                is_outer = (mi == 0 or mi == npts - 1)
                if is_drag:
                    mcol = "#ffffff"
                elif is_outer:
                    mcol = "#74c0fc" if not is_adj else "#a5d8ff"
                else:
                    mcol = "#ffffff" if is_adj else COL_PEND
                lw = 3 if is_drag else (2 if (is_adj or is_outer) else 1)
                c.create_line(mx, wy0 + 1, mx, wy1 - 1, fill=mcol, width=lw)
                hw = 10 if (is_outer or is_drag) else 8
                hh = 14 if (is_outer or is_drag) else 12
                c.create_polygon(mx - hw, wy0 + 1, mx + hw, wy0 + 1, mx, wy0 + hh,
                                 fill=mcol, outline="")
                if is_outer or is_adj or is_drag:
                    c.create_polygon(mx - hw, wy1 - 1, mx + hw, wy1 - 1, mx, wy1 - hh,
                                     fill=mcol, outline="")

            # Live position badge while dragging a marker, or compact gesture hint
            if self.slicer_drag_mi is not None and 0 <= self.slicer_drag_mi < npts:
                dmi = self.slicer_drag_mi
                dpct = self.slicer_points[dmi]
                if dmi == 0:
                    btxt = "Start %.2f%%" % dpct
                elif dmi == npts - 1:
                    btxt = "End %.2f%%" % dpct
                else:
                    btxt = "S%d %.2f%%" % (dmi + 1, dpct)
                bx = max(ix0 + 52, min(ix1 - 52, _pct_to_x(dpct)))
                c.create_rectangle(bx - 46, wy1 - 22, bx + 46, wy1 - 4, fill="#1a2232", outline="#74c0fc", width=1)
                c.create_text(bx, wy1 - 13, text=btxt, fill="#ffffff", font=(fam, ftiny, "bold"))
            else:
                c.create_text(ix1 - 6, wy1 - 4, anchor="se",
                              text="Mid: ↕Zoom ↔Pan  ▲▼: Markers",
                              fill="#586074", font=(fam, max(6, ftiny - 1)))

            self.hit_boxes.append((ix0, wy0, ix1, wy1, "slicer_wave", (p, wx0, wx1, v0, v1, wy0, wy1)))
        elif not path:
            self.hit_boxes.append((ix0, wy0, ix1, wy1, "slicer_load", p))

        # Overview Minimap Scrollbar when zoomed (> 1x)
        if zoomed:
            my0 = wy1 + mini_gap
            my1 = my0 + mini_h
            c.create_rectangle(ix0, my0, ix1, my1, fill="#10121a", outline="#2e3240", width=1)
            if peaks:
                mn_n = len(peaks)
                mmid = (my0 + my1) * 0.5
                mamp = (my1 - my0) * 0.38
                step_m = max(1, mn_n // 128)
                mtop, mbot = [], []
                for i in range(0, mn_n, step_m):
                    xx = round(wx0 + (i / float(max(1, mn_n - 1))) * ww, 1)
                    mn, mx = peaks[i]
                    mtop.append(xx)
                    mtop.append(round(mmid - mx * mamp, 1))
                    mbot.append(round(mmid - mn * mamp, 1))
                    mbot.append(xx)
                if len(mtop) >= 4:
                    mbot.reverse()
                    c.create_polygon(tuple(mtop + mbot), fill="#2a4660", outline="")
            if self.slicer_points:
                ps0 = self.slicer_points[0]
                pe0 = self.slicer_points[-1]
                if ps0 > 0.1:
                    c.create_rectangle(ix0 + 1, my0 + 1, wx0 + (ps0 / 100.0) * ww, my1 - 1,
                                       fill="#080a10", stipple="gray50", outline="")
                if pe0 < 99.9:
                    c.create_rectangle(wx0 + (pe0 / 100.0) * ww, my0 + 1, ix1 - 1, my1 - 1,
                                       fill="#080a10", stipple="gray50", outline="")
            for mpct in self.slicer_points[1:-1]:
                tx = wx0 + (mpct / 100.0) * ww
                c.create_line(tx, my0 + 2, tx, my1 - 2, fill="#8a7432", width=1)
            vx0 = wx0 + (v0 / 100.0) * ww
            vx1 = wx0 + (v1 / 100.0) * ww
            c.create_rectangle(vx0, my0 + 1, vx1, my1 - 1, fill="", outline="#74c0fc", width=2)
            c.create_text((ix0 + ix1) / 2, (my0 + my1) / 2,
                          text="%d%%–%d%%" % (int(round(v0)), int(round(v1))),
                          fill="#cfe8ff", font=(fam, max(6, ftiny - 1), "bold"))
            self.hit_boxes.append((ix0, my0, ix1, my1, "slicer_pan", (wx0, wx1)))
            wave_bottom = my1
        else:
            wave_bottom = wy1

        # 3 compact control rows below waveform
        gap_y = 6
        rh = max(25, int((body_h - (wave_bottom - body_y) - 3 * gap_y) / 3.0))
        y = wave_bottom + gap_y

        # Row 1: Mode (4 | 8 | 16 | Trans) + [Sens slider in Trans] + [+ Add] + [- Del]
        sm_w = iw * 0.40
        sm_names = ("4", "8", "16", "Trans")
        seg_w = sm_w / 4.0
        c.create_rectangle(ix0, y, ix0 + sm_w, y + rh, fill="#1a1c24", outline=COL_PEND, width=1)
        for mi, mnm in enumerate(sm_names):
            ax0 = ix0 + mi * seg_w
            ax1 = ax0 + seg_w
            if mi == self.slice_mode:
                c.create_rectangle(ax0 + 1, y + 1, ax1 - 1, y + rh - 1, fill="#3d3318", outline="")
                c.create_rectangle(ax0 + 1, y + 1, ax1 - 1, y + 4, fill=COL_PEND, width=0)
            if mi > 0:
                c.create_line(ax0, y + 3, ax0, y + rh - 3, fill="#2e3240", width=1)
            c.create_text((ax0 + ax1) / 2, y + rh / 2 + 1, text=mnm,
                          fill="#ffffff" if mi == self.slice_mode else "#8c92a4",
                          font=(fam, fsmall, "bold" if mi == self.slice_mode else "normal"))
        self.hit_boxes.append((ix0, y, ix0 + sm_w, y + rh, "slicer_mode", (p, ix0, ix0 + sm_w)))

        rx = ix0 + sm_w + 5
        rem = ix1 - rx
        if self.slice_mode == 3:
            sens_w = rem * 0.44
            c.create_rectangle(rx, y, rx + sens_w, y + rh, fill="#1a1c24", outline=COL_PEND, width=1)
            fx = rx + 1 + (self.slice_sens / 100.0) * max(1.0, sens_w - 2)
            c.create_rectangle(rx + 1, y + 1, fx, y + rh - 1, fill="#3d3318", outline="")
            c.create_text(rx + sens_w / 2, y + rh / 2, text="Sens %d%%" % self.slice_sens,
                          fill="#fff3bf", font=(fam, fsmall, "bold"))
            self.hit_boxes.append((rx, y, rx + sens_w, y + rh, "slicer_sens", (p, rx, rx + sens_w)))
            rx += sens_w + 5
            rem = ix1 - rx
        btn_w = (rem - 5) * 0.5
        can_add = bool(path and 2 <= len(self.slicer_points) <= EP_PADS)
        can_del = bool(path and len(self.slicer_points) > 2)
        self._add_btn(c, rx, y, rx + btn_w, y + rh, "+ Add",
                      "#1f3530" if can_add else COL_PANEL,
                      "#63e6be" if can_add else "#585c6c", fam, fsmall,
                      "slicer_add", p, outline="#63e6be" if can_add else "#383844")
        self._add_btn(c, rx + btn_w + 5, y, ix1, y + rh, "- Del",
                      "#38242a" if can_del else COL_PANEL,
                      "#ff8787" if can_del else "#585c6c", fam, fsmall,
                      "slicer_del", p, outline="#fa5252" if can_del else "#383844")
        y += rh + gap_y

        # Row 2: Auto-Assign All -> From P1/Pn | Choke Off/C1..C4 | Apply All (N)
        from_w = iw * 0.24
        ch_w = iw * 0.24
        self._add_btn(c, ix0, y, ix0 + from_w, y + rh,
                      "From P1" if self.slice_from_p1 else ("From P%d" % (p + 1)),
                      "#232838", "#e0e4f0", fam, fsmall, "slicer_from_toggle", None)
        ch_x0 = ix0 + from_w + 5
        cg = self.slicer_choke_grp
        ch_bg = CHOKE_FILLS[cg - 1] if cg > 0 else COL_PANEL
        ch_fg = CHOKE_COLORS[cg - 1] if cg > 0 else "#8c92a4"
        ch_out = CHOKE_COLORS[cg - 1] if cg > 0 else "#383844"
        self._add_btn(c, ch_x0, y, ch_x0 + ch_w, y + rh,
                      ("Choke C%d" % cg) if cg > 0 else "No Choke",
                      ch_bg, ch_fg, fam, fsmall, "slicer_choke_cycle", None, outline=ch_out)
        app_x0 = ch_x0 + ch_w + 5
        self._add_btn(c, app_x0, y, ix1, y + rh,
                      "Apply All (%d slices -> Pads)" % n_sl if n_sl else "Apply All",
                      "#e67700" if n_sl else COL_PANEL,
                      "#000000" if n_sl else "#686c7c", fam, fsmall,
                      "slicer_apply_all", p, outline=COL_PEND if n_sl else "#383844")
        y += rh + gap_y

        # Row 3: Manual Assign Selected Slice -> Tap any Pad 1..16
        lbl_w = max(72, iw * 0.16)
        c.create_rectangle(ix0, y, ix0 + lbl_w, y + rh, fill="#1f2432", outline="#383e52", width=1)
        c.create_text(ix0 + lbl_w / 2, y + rh / 2,
                      text=("S%d -> Pad" % (self.slicer_sel + 1)) if n_sl else "Slice -> Pad",
                      fill=COL_PEND if n_sl else COL_DIM, font=(fam, fsmall, "bold"))
        gx0 = ix0 + lbl_w + 5
        gw16 = max(80.0, ix1 - gx0)
        pw16 = gw16 / 16.0
        for dst in range(EP_PADS):
            bx0 = gx0 + dst * pw16
            bx1 = bx0 + pw16 - 2
            assigned_si = self.slicer_assigned.get(dst)
            rcol = ROW_COLORS[(dst // 4) & 3]
            if assigned_si == self.slicer_sel and n_sl:
                bg, fg, out = COL_PEND, "#000000", "#ffffff"
            elif assigned_si is not None:
                bg, fg, out = "#263848", "#74c0fc", "#74c0fc"
            else:
                bg, fg, out = "#222634", "#e0e4f0", rcol if dst == p else "#3a3f50"
            self._add_btn(c, bx0, y, bx1, y + rh, str(dst + 1), bg, fg, fam, ftiny,
                          "slicer_assign_pad", (p, dst), outline=out)

        # Absorb all taps so accidental touches outside the popup never discard slicer edits;
        # close only via the X button or Apply All.
        self.hit_boxes.append((0, 0, w, h, "slicer_nop", None))

    def _draw_seq_tab(self, c, w, h, top_h, fam, fs):
        pad_m = 4
        y = top_h + pad_m
        bh = max(24, fs * 2 + 4)
        fsmall = max(7, fs - 2)

        scene = int(round(self._mon("out_seq_scene", 0)))
        pend = int(round(self._mon("out_seq_pend", -1)))
        cur_step = int(round(self._mon("out_seq_step", -1)))
        smode = self.shm_hdr[6] if self.shm_hdr else int(round(self._zval("seq_mode", 0)))
        bpm = int(round(self.shm_hdr[10])) if self.shm_hdr else int(round(self._zval("seq_bpm", 120)))
        quant = int(self.shm_hdr[12]) if self.shm_hdr else 100
        if quant < 0 or quant > 100:
            quant = 100
        ps, pe = self._pad_range_get(scene, self.sel_pad)

        # Row 1: 5 Large Scene buttons (A..E) + Vel + Quantize + Copy + Clear + ->ZSeq
        r1_h = max(40, fs * 3 + 12)
        scenes_w = (w - 2 * pad_m) * 0.46
        sc_w = scenes_w / float(EP_UI_SCENES)
        for s in range(EP_UI_SCENES):
            x0 = pad_m + s * sc_w
            x1 = x0 + sc_w - 3
            if self.copy_src == s:
                bg, fg = "#e64980", "#ffffff"
            elif s == scene:
                bg, fg = COL_ACCENT, "#000000"
            elif s == pend:
                bg, fg = COL_PEND, "#000000"
            else:
                bg, fg = COL_PANEL, "#f0f0f5"
            self._add_btn(c, x0, y, x1, y + r1_h, SCENE_NAMES[s], bg, fg, fam, fs + 1, "seq_scene", s)

        tools_x = pad_m + scenes_w + 2
        tw5 = (w - pad_m - tools_x) / 5.0
        # Horizontal Quantize strength slider (0..100%)
        qx0, qx1 = tools_x, tools_x + tw5 - 3
        c.create_rectangle(qx0, y, qx1, y + r1_h, fill="#1a1c24", outline="#3c4a46" if quant > 0 else "#383844", width=1)
        q_fill_x = (qx0 + 1 + (quant / 100.0) * max(1.0, (qx1 - qx0 - 2))) if quant > 0 else (qx0 + 2)
        qst = "normal" if quant > 0 else "hidden"
        c.create_rectangle(qx0 + 1, y + 1, q_fill_x, y + r1_h - 1, fill="#24483d", outline="", state=qst)
        c.create_rectangle(qx0 + 1, y + 1, q_fill_x, y + 4, fill="#63e6be", width=0, state=qst)
        q_lbl = "Q%d" % quant if quant > 0 else "Q Off"
        c.create_text((qx0 + qx1) / 2, y + r1_h / 2, text=q_lbl,
                      fill="#63e6be" if quant > 0 else "#9a9aaa", font=(fam, fsmall, "bold"))
        self.hit_boxes.append((qx0, y, qx1, y + r1_h, "quant_slider", (qx0, qx1)))
        tools_active = bool(self.shm_hdr and len(self.shm_hdr) >= 30 and (self.shm_hdr[20] or self.shm_hdr[21] or self.shm_hdr[25]))
        self._add_btn(c, tools_x + tw5, y, tools_x + 2 * tw5 - 3, y + r1_h,
                      "Tools", "#2b2248" if tools_active else COL_PANEL,
                      "#d0bfff" if tools_active else "#e0e0f0", fam, fsmall, "seq_tools_open", None,
                      outline="#9775fa" if tools_active else "#444450")
        self._add_btn(c, tools_x + 2 * tw5, y, tools_x + 3 * tw5 - 3, y + r1_h,
                      "Pick" if self.copy_src >= 0 else "Copy",
                      "#e64980" if self.copy_src >= 0 else COL_PANEL, "#ffffff", fam, fsmall, "seq_copy", scene)
        self._add_btn(c, tools_x + 3 * tw5, y, tools_x + 4 * tw5 - 3, y + r1_h,
                      "Clr", COL_PANEL, "#ff8787", fam, fsmall, "seq_clr_pad", (scene, self.sel_pad))
        self._add_btn(c, tools_x + 4 * tw5, y, w - pad_m, y + r1_h,
                      "->ZSeq", "#1d4034", "#63e6be", fam, fsmall, "export_zseq", scene, outline="#38d9a9")
        y += r1_h + 4

        # Row 2: Play/Stop + Overdub + BPM + Horizontal Steps Slider (Beg..End 1..32)
        r2_h = max(38, fs * 3 + 10)
        ctrl_w = (w - 2 * pad_m) * 0.44
        b3w = ctrl_w / 3.0
        self._add_btn(c, pad_m, y, pad_m + b3w - 3, y + r2_h,
                      "Stop" if smode >= 1 else "Play",
                      COL_PLAY if smode == 1 else COL_PANEL,
                      "#000000" if smode == 1 else "#e0e0e0", fam, fs, "seq_play", 0 if smode >= 1 else 1)
        self._add_btn(c, pad_m + b3w, y, pad_m + 2 * b3w - 3, y + r2_h,
                      "Rec" if smode == 2 else "Dub",
                      COL_REC if smode == 2 else COL_PANEL,
                      "#ffffff" if smode == 2 else "#e0e0e0", fam, fs, "seq_rec", 1 if smode == 2 else 2)
        self._add_btn(c, pad_m + 2 * b3w, y, pad_m + ctrl_w - 4, y + r2_h,
                      "%d BPM" % bpm, "#263040", "#ffffff", fam, fsmall, "bpm_drag", bpm)

        # Horizontal Steps Slider (Beg..End 1..32) on the right half of Row 2
        sl_x0 = pad_m + ctrl_w + 2
        sl_x1 = w - pad_m
        sl_w = max(40.0, sl_x1 - sl_x0)
        pad_col = ROW_COLORS[(self.sel_pad // 4) & 3]
        c.create_rectangle(sl_x0, y, sl_x1, y + r2_h, fill="#1a1c24", outline="#3c4252", width=1)
        # Quarter-note ticks at 4, 8, 12, 16, 20, 24, 28
        for tick in range(4, EP_STEPS, 4):
            tx = sl_x0 + (tick / float(EP_STEPS)) * sl_w
            c.create_line(tx, y + 2, tx, y + r2_h - 2, fill="#2b303e", width=1)
        # Highlighted active range [ps .. pe]
        rx_a = sl_x0 + (ps / float(EP_STEPS)) * sl_w
        rx_b = sl_x0 + (pe / float(EP_STEPS)) * sl_w
        c.create_rectangle(rx_a, y + 2, rx_b, y + r2_h - 2, fill="#22384c", outline="")
        c.create_rectangle(rx_a, y + 2, rx_b, y + 5, fill=pad_col, width=0)
        # Left (Beg) & Right (End) slider thumbs
        c.create_rectangle(rx_a, y + 1, min(sl_x1, rx_a + 4), y + r2_h - 1, fill="#ffd43b", width=0)
        c.create_rectangle(max(sl_x0, rx_b - 4), y + 1, rx_b, y + r2_h - 1, fill="#74c0fc", width=0)
        sl_txt = "P%d: %d..%d (%d st)" % (self.sel_pad + 1, ps + 1, pe, pe - ps)
        c.create_text((sl_x0 + sl_x1) / 2, y + r2_h / 2, text=sl_txt,
                      fill="#f0f6fc", font=(fam, fsmall, "bold"))
        self.hit_boxes.append((sl_x0, y, sl_x1, y + r2_h, "steps_slider", (scene, self.sel_pad, ps, pe, sl_x0, sl_x1)))
        y += r2_h + 6

        # Middle: 32 Styled LED Step Tiles (4 rows of 8, uniform spacing) for selected pad
        # Short tap = toggle on/off, Drag up/down = Velocity, Long tap = Velocity / Chance / Roll popup
        strip_h = max(24, fs * 2 + 4)
        grid_h = max(72, h - y - strip_h - pad_m - 6)
        sw = (w - 2 * pad_m) / 8.0
        sh = grid_h / 4.0

        for st in range(EP_STEPS):
            col_i = st % 8
            row_i = st // 8
            sx0 = pad_m + col_i * sw + 2
            sy0 = y + row_i * sh + 2
            sx1 = pad_m + (col_i + 1) * sw - 2
            sy1 = y + (row_i + 1) * sh - 2
            th = max(8.0, sy1 - sy0)

            in_len = (ps <= st < pe)
            vel, roll, chance, micro, po, fo = self._step_get_plock(scene, self.sel_pad, st)
            ex_spd, ex_a1, ex_a2, ex_a3, ex_a4, ex_bmask = self._step_get_ext(scene, self.sel_pad, st)
            has_plock = (vel > 0 and (po != 0 or fo != 0 or micro != 0 or ex_spd != 0 or ex_a1 != 0 or ex_a2 != 0 or ex_a3 != 0 or ex_a4 != 0 or ex_bmask != 0))
            is_dragging_step = bool(
                self.step_drag_override and self.step_drag_override[:3] == (scene, self.sel_pad, st)
            )
            if is_dragging_step:
                vel = self.step_drag_override[3]
                if vel == 0:
                    roll = 0
            is_cur = (in_len and st == cur_step)
            is_beat = ((st - ps) % 4 == 0)

            if not in_len:
                c.create_rectangle(sx0, sy0, sx1, sy1, fill="#15161c", outline="#242630", width=1)
                c.create_text(sx0 + 5, sy0 + 3, anchor="nw", text="%d" % (st + 1),
                              fill="#343744", font=(fam, max(7, fsmall - 1)))
                continue

            # Tile body with subtle beat shading & bright cursor highlight
            if is_dragging_step:
                bg = "#2b3648"
                out_c = "#ffffff"
                out_w = 2
            elif is_cur:
                bg = "#2d3a4d"
                out_c = "#ffffff"
                out_w = 2
            else:
                bg = "#282b36" if is_beat else "#1e2028"
                out_c = pad_col if vel > 0 else ("#43485a" if is_beat else "#303442")
                out_w = 1
            c.create_rectangle(sx0, sy0, sx1, sy1, fill=bg, outline=out_c, width=out_w)

            # Velocity fill bar + bright top cap (fixed slots so toggling velocity never shifts later items)
            step_col = "#ff922b" if vel >= 120 else pad_col
            has_vel = (vel > 0)
            bar_top = (sy1 - 2 - (vel / 127.0) * max(2.0, th - 8.0)) if has_vel else (sy1 - 3)
            vst = "normal" if has_vel else "hidden"
            c.create_rectangle(sx0 + 2, bar_top, sx1 - 2, sy1 - 2,
                               fill="#243242" if vel < 120 else "#4a2c14", width=0, state=vst)
            c.create_line(sx0 + 2, bar_top, sx1 - 2, bar_top, fill=step_col, width=2, state=vst)

            # Top LED indicator strip
            led_col = "#ffffff" if is_cur else (step_col if has_vel else ("#4a5064" if is_beat else "#2b2f3d"))
            c.create_rectangle(sx0 + 3, sy0 + 2, sx1 - 3, sy0 + 5, fill=led_col, width=0)

            # Step number (top-left) + drag readout + Chance/Ratchet/P-lock badges (fixed slots)
            c.create_text(sx0 + 5, sy0 + 7, anchor="nw", text="%d" % (st + 1),
                          fill="#ffffff" if (has_vel or is_cur) else "#8d94a6",
                          font=(fam, max(7, fsmall - 1), "bold" if (has_vel or is_cur) else "normal"))
            c.create_text((sx0 + sx1) / 2, (sy0 + sy1) / 2 + 2,
                          text=("%d" % vel if has_vel else "Off") if is_dragging_step else "",
                          fill="#ffffff", font=(fam, fs, "bold"),
                          state="normal" if is_dragging_step else "hidden")
            show_ch = (has_vel and chance < 100)
            c.create_text(sx0 + 4, sy1 - 3, anchor="sw", text=("%d%%" % chance) if show_ch else "",
                          fill="#63e6be", font=(fam, max(6, fsmall - 1), "bold"),
                          state="normal" if show_ch else "hidden")
            show_rl = (has_vel and roll > 0)
            c.create_text(sx1 - 4, sy1 - 3, anchor="se", text=("x%d" % (roll + 1)) if show_rl else "",
                          fill="#ffd43b", font=(fam, max(7, fsmall - 1), "bold"),
                          state="normal" if show_rl else "hidden")
            c.create_oval(sx1 - 9, sy0 + 8, sx1 - 3, sy0 + 14, fill="#da77f2", outline="",
                          state="normal" if has_plock else "hidden")

            self.hit_boxes.append((sx0, sy0, sx1, sy1, "step", (scene, self.sel_pad, st)))

        # Bottom: 16-Pad selector strip (tap = select lane, long-press = Mute/Unmute)
        py0 = h - pad_m - strip_h
        pw = (w - 2 * pad_m) / float(EP_PADS)
        hs_key = (id(self.scenes_data), scene)
        cached_hs = self._has_steps_cache
        if cached_hs is not None and cached_hs[0] == hs_key:
            pad_has_steps = cached_hs[1]
        else:
            sd = self.scenes_data
            if sd:
                sc_off = scene * EP_SCENE_SIZE
                pad_has_steps = []
                for p in range(EP_PADS):
                    p_s, p_e = self._pad_range_get(scene, p)
                    p_off = sc_off + p * EP_STEPS * 5
                    pad_has_steps.append(any(sd[p_off + st * 5] for st in range(p_s, p_e)))
            else:
                pad_has_steps = [False] * EP_PADS
            self._has_steps_cache = (hs_key, pad_has_steps)
        for p in range(EP_PADS):
            px0 = pad_m + p * pw
            px1 = px0 + pw - 2
            has_steps = pad_has_steps[p]
            pinfo = self.pads_data[p] if self.pads_data else None
            mute = pinfo[13] if pinfo else 0
            solo = pinfo[14] if pinfo else 0
            lvl = self._mon("out_pad_lvl%d" % (p + 1), 0.0)
            is_sel = (p == self.sel_pad)
            accent = ROW_COLORS[(p // 4) & 3]

            has_sample = bool(self._pad_path(p))
            if mute:
                bg = "#3b1d22" if not is_sel else "#5c2630"
            elif is_sel:
                bg = COL_PAD_SEL if has_sample else "#253478"
            elif lvl > 0.06:
                bg = "#3b4866"
            elif has_steps:
                bg = "#253445"
            else:
                bg = COL_PAD_LOADED if has_sample else COL_PAD_EMPTY

            out_c = "#ffffff" if is_sel else ("#ffd43b" if solo else ("#fa5252" if mute else ("#4a4a5a" if has_sample else "#272730")))
            c.create_rectangle(px0, py0, px1, py0 + strip_h, fill=bg, outline=out_c, width=2 if is_sel else 1)
            c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + 4,
                               fill="#555560" if mute else (accent if has_sample else "#2d2d38"), width=0)
            lbl = "M" if mute else ("S" if solo else str(p + 1))
            fg = "#ff8787" if mute else ("#ffd43b" if solo else ("#ffffff" if (is_sel or has_steps) else ("#c0c0d0" if has_sample else "#555564")))
            c.create_text((px0 + px1) / 2, py0 + strip_h / 2 + 2, text=lbl,
                          fill=fg, font=(fam, max(6, fsmall - 1), "bold" if (is_sel or mute or solo) else "normal"))
            self.hit_boxes.append((px0, py0, px1, py0 + strip_h, "seq_sel_pad", p))

        # Popup overlays when a step tile is long-pressed or Seq Tools is open
        if self.step_popup is not None:
            self._draw_step_popup(c, w, h, top_h, fam, fs)
        elif self.seq_tools_popup:
            self._draw_seq_tools_popup(c, w, h, top_h, fam, fs, scene, ps, pe)

    def _draw_step_popup(self, c, w, h, top_h, fam, fs):
        self.hit_boxes = []
        sc, p, st = self.step_popup
        if self.step_popup_vals is not None and len(self.step_popup_vals) >= 12:
            s_vel, s_chance, s_roll, s_micro, s_pitch, s_filt, s_spd, s_a1, s_a2, s_a3, s_a4, s_bmask = self.step_popup_vals[:12]
        else:
            s_vel, s_roll, s_chance, s_micro, s_pitch, s_filt = self._step_get_plock(sc, p, st)
            s_spd, s_a1, s_a2, s_a3, s_a4, s_bmask = self._step_get_ext(sc, p, st)
        pad_col = ROW_COLORS[(p // 4) & 3]
        fsmall = max(7, fs - 1)

        pw = max(300, min(int(w * 0.86), 620))
        ph = max(230, min(int((h - top_h) * 0.88), 360))
        px0 = (w - pw) // 2
        py0 = top_h + max(4, (h - top_h - ph) // 2)
        px1, py1 = px0 + pw, py0 + ph

        # Dimmed backdrop + compact Eka Pads modal panel
        c.create_rectangle(0, top_h, w, h, fill="#0b0b0f", stipple="gray50", outline="")
        c.create_rectangle(px0, py0, px1, py1, fill=COL_BG, outline=pad_col, width=2)

        pad_i = 8
        ix0, ix1 = px0 + pad_i, px1 - pad_i
        iw = max(80, ix1 - ix0)

        # Header bar
        hdr_h = max(24, fs * 2 + 4)
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + hdr_h, fill=COL_PANEL, outline="")
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + 4, fill=pad_col, width=0)
        pname = short_sample_name(self._pad_path(p), p)
        c.create_text(ix0 + 2, py0 + hdr_h / 2 + 1, anchor="w",
                      text="Step %d — P%d %s" % (st + 1, p + 1, pname),
                      fill=pad_col, font=(fam, fs, "bold"))
        cw = max(48, int(iw * 0.14))
        self._add_btn(c, ix1 - cw, py0 + 4, ix1, py0 + hdr_h - 3, "Close",
                      "#2a2a34", "#f0f0f5", fam, fsmall, "step_popup_close", None, outline="#444452")

        # 6 compact rows: Vel|Chance, Roll, Pitch|Filter|Speed, Microtiming, Aux1|Aux2, Aux3|Aux4
        body_y = py0 + hdr_h + 6
        body_h = max(150, py1 - body_y - 6)
        gap = 4
        sl_h = max(22.0, (body_h - 5 * gap) / 6.0)
        half_w = (iw - 6) / 2.0

        # Row 1: Velocity (0..127) | Chance (10..100%)
        y1 = body_y
        vx0, vx1 = ix0, ix0 + half_w
        v_col = "#ff922b" if s_vel >= 120 else pad_col
        c.create_rectangle(vx0, y1, vx1, y1 + sl_h, fill="#1a1c24",
                           outline=v_col if s_vel > 0 else "#4a5568", width=1)
        if s_vel > 0:
            vf_x = vx0 + 1 + (s_vel / 127.0) * max(1.0, (half_w - 2))
            c.create_rectangle(vx0 + 1, y1 + 1, vf_x, y1 + sl_h - 1,
                               fill="#4a2c14" if s_vel >= 120 else "#22384c", outline="")
            c.create_rectangle(vx0 + 1, y1 + 1, vf_x, y1 + 4, fill=v_col, width=0)
        v_txt = "Vel: %d" % s_vel if s_vel > 0 else "Vel: Off"
        c.create_text((vx0 + vx1) / 2, y1 + sl_h / 2 + 1, text=v_txt,
                      fill="#ffffff" if s_vel > 0 else "#9a9aaa", font=(fam, fsmall, "bold"))
        self.hit_boxes.append((vx0, y1, vx1, y1 + sl_h, "step_vel_slider", (sc, p, st, vx0, vx1)))

        cx0, cx1 = vx1 + 6, ix1
        c.create_rectangle(cx0, y1, cx1, y1 + sl_h, fill="#1a1c24", outline="#63e6be", width=1)
        cf_x = cx0 + 1 + (max(0.0, min(1.0, (s_chance - 10.0) / 90.0))) * max(1.0, (half_w - 2))
        c.create_rectangle(cx0 + 1, y1 + 1, cf_x, y1 + sl_h - 1, fill="#1e453b", outline="")
        c.create_rectangle(cx0 + 1, y1 + 1, cf_x, y1 + 4, fill="#63e6be", width=0)
        c.create_text((cx0 + cx1) / 2, y1 + sl_h / 2 + 1, text="Chance: %d%%" % s_chance,
                      fill="#e6fcf5", font=(fam, fsmall, "bold"))
        self.hit_boxes.append((cx0, y1, cx1, y1 + sl_h, "step_chance_slider", (sc, p, st, cx0, cx1)))

        # Row 2: Roll (1x | 2x | 3x | 4x) | 4-Bar Trig Mask (4 toggle rectangles: Bar 1..4)
        y2 = y1 + sl_h + gap
        rx0, rx1 = ix0, ix0 + half_w
        rw = max(1.0, half_w / 4.0)
        c.create_rectangle(rx0, y2, rx1, y2 + sl_h, fill="#1a1c24", outline="#4a5568", width=1)
        for ri in range(4):
            seg_x0 = rx0 + ri * rw
            seg_x1 = rx0 + (ri + 1) * rw
            is_r = (s_vel > 0 and s_roll == ri)
            if is_r:
                c.create_rectangle(seg_x0 + 1, y2 + 1, seg_x1 - 1, y2 + sl_h - 1, fill="#3b3218", outline="")
                c.create_rectangle(seg_x0 + 1, y2 + 1, seg_x1 - 1, y2 + 4, fill="#ffd43b", width=0)
            if ri > 0:
                c.create_line(seg_x0, y2 + 3, seg_x0, y2 + sl_h - 3, fill="#2e3240", width=1)
            c.create_text((seg_x0 + seg_x1) / 2, y2 + sl_h / 2 + 1,
                          text=("1x" if ri == 0 else "%dx" % (ri + 1)),
                          fill="#ffd43b" if is_r else "#8c92a4",
                          font=(fam, fsmall, "bold" if is_r else "normal"))
        self.hit_boxes.append((rx0, y2, rx1, y2 + sl_h, "step_roll_slider", (sc, p, st, rx0, rx1)))

        bx_bar0 = rx1 + 6
        bar_gap = 4
        bar_w = (half_w - 3 * bar_gap) / 4.0
        for bi in range(4):
            tx0 = bx_bar0 + bi * (bar_w + bar_gap)
            tx1 = tx0 + bar_w
            bar_on = not bool(s_bmask & (1 << bi))
            c.create_rectangle(tx0, y2, tx1, y2 + sl_h,
                               fill="#1e453b" if bar_on else "#16171e",
                               outline="#63e6be" if bar_on else "#2e3240", width=1)
            if bar_on:
                c.create_rectangle(tx0 + 1, y2 + 1, tx1 - 1, y2 + 4, fill="#63e6be", width=0)
            c.create_text((tx0 + tx1) / 2, y2 + sl_h / 2 + 1, text="B%d" % (bi + 1),
                          fill="#e6fcf5" if bar_on else "#555868",
                          font=(fam, fsmall, "bold" if bar_on else "normal"))
            self.hit_boxes.append((tx0, y2, tx1, y2 + sl_h, "step_bar_toggle", (sc, p, st, bi)))

        # Row 3: Pitch (-24..+24 st) | Filter (-100..+100%) | Speed (Def / 0.25x..2.00x)
        y3 = y2 + sl_h + gap
        col3_w = (iw - 12) / 3.0
        for ci, (lbl, val, vmax, act_name, col_hi, col_fill, fmt) in enumerate((
            ("Pitch", s_pitch, 24.0, "step_pitch_slider", "#74c0fc", "#1e3a52", "%+dst" % s_pitch if s_pitch else "0st"),
            ("Filt", s_filt, 100.0, "step_filt_slider", "#da77f2", "#3b1f47", "%+d%%" % s_filt if s_filt else "0%"),
        )):
            bx0 = ix0 + ci * (col3_w + 6)
            bx1 = bx0 + col3_w
            c.create_rectangle(bx0, y3, bx1, y3 + sl_h, fill="#1a1c24",
                               outline=col_hi if val != 0 else "#383844", width=1)
            mid_x = (bx0 + bx1) * 0.5
            c.create_line(mid_x, y3 + 2, mid_x, y3 + sl_h - 2, fill="#3a3f50", width=1)
            if val != 0:
                fx = mid_x + (max(-1.0, min(1.0, val / vmax))) * (max(1.0, col3_w - 2) * 0.5)
                xa, xb = (mid_x, fx) if fx >= mid_x else (fx, mid_x)
                c.create_rectangle(xa, y3 + 1, xb, y3 + sl_h - 1, fill=col_fill, outline="")
                c.create_rectangle(xa, y3 + 1, xb, y3 + 4, fill=col_hi, width=0)
            c.create_text((bx0 + bx1) / 2, y3 + sl_h / 2 + 1, text="%s: %s" % (lbl, fmt),
                          fill="#f0f6fc" if val != 0 else "#9a9aaa", font=(fam, fsmall, "bold"))
            self.hit_boxes.append((bx0, y3, bx1, y3 + sl_h, act_name, (sc, p, st, bx0, bx1)))

        sx0 = ix0 + 2 * (col3_w + 6)
        sx1 = ix1
        c.create_rectangle(sx0, y3, sx1, y3 + sl_h, fill="#1a1c24",
                           outline="#ffa94d" if s_spd >= 25 else "#383844", width=1)
        if s_spd >= 25:
            frac = max(0.0, min(1.0, (s_spd - 25.0) / 175.0))
            sfx = sx0 + 1 + frac * max(1.0, (sx1 - sx0 - 2))
            c.create_rectangle(sx0 + 1, y3 + 1, sfx, y3 + sl_h - 1, fill="#3d2b18", outline="")
            c.create_rectangle(sx0 + 1, y3 + 1, sfx, y3 + 4, fill="#ffa94d", width=0)
        spd_txt = "Spd: %.2fx" % (s_spd / 100.0) if s_spd >= 25 else "Spd: Def"
        c.create_text((sx0 + sx1) / 2, y3 + sl_h / 2 + 1, text=spd_txt,
                      fill="#fff4e6" if s_spd >= 25 else "#9a9aaa", font=(fam, fsmall, "bold"))
        self.hit_boxes.append((sx0, y3, sx1, y3 + sl_h, "step_speed_slider", (sc, p, st, sx0, sx1)))

        # Row 4: Microtiming (-30..+30 / 64 step)
        y4 = y3 + sl_h + gap
        c.create_rectangle(ix0, y4, ix1, y4 + sl_h, fill="#1a1c24",
                           outline="#66d9e8" if s_micro != 0 else "#383844", width=1)
        mid_x = (ix0 + ix1) * 0.5
        c.create_line(mid_x, y4 + 2, mid_x, y4 + sl_h - 2, fill="#3a3f50", width=1)
        if s_micro != 0:
            fx = mid_x + (max(-1.0, min(1.0, s_micro / 30.0))) * (max(1.0, iw - 2) * 0.5)
            xa, xb = (mid_x, fx) if fx >= mid_x else (fx, mid_x)
            c.create_rectangle(xa, y4 + 1, xb, y4 + sl_h - 1, fill="#1c3d47", outline="")
            c.create_rectangle(xa, y4 + 1, xb, y4 + 4, fill="#66d9e8", width=0)
        mpct = int(round(s_micro * 100.0 / 64.0))
        m_txt = "Microtiming: %+d%%" % mpct if s_micro != 0 else "Microtiming: On Grid"
        c.create_text((ix0 + ix1) / 2, y4 + sl_h / 2 + 1, text=m_txt,
                      fill="#e3fafc" if s_micro != 0 else "#9a9aaa", font=(fam, fsmall, "bold"))
        self.hit_boxes.append((ix0, y4, ix1, y4 + sl_h, "step_micro_slider", (sc, p, st, ix0, ix1)))

        # Rows 5 & 6: Per-step Aux 1..4 P-Locks (Def / 0..100%)
        aux_vals = (s_a1, s_a2, s_a3, s_a4)
        aux_cols = (("#74c0fc", "#1e3a52"), ("#63e6be", "#1e453b"), ("#ffd43b", "#473b19"), ("#da77f2", "#3b1f47"))
        for ai in range(4):
            row_a = ai // 2
            col_a = ai % 2
            ya = y4 + (row_a + 1) * (sl_h + gap)
            ax0 = ix0 + col_a * (half_w + 6)
            ax1 = ax0 + half_w
            av = aux_vals[ai]
            hi_c, fill_c = aux_cols[ai]
            locked = (av >= 1)
            c.create_rectangle(ax0, ya, ax1, ya + sl_h, fill="#1a1c24",
                               outline=hi_c if locked else "#383844", width=1)
            if locked:
                pct = max(0, min(100, av - 1))
                if pct > 0:
                    afx = ax0 + 1 + (pct / 100.0) * max(1.0, (half_w - 2))
                    c.create_rectangle(ax0 + 1, ya + 1, afx, ya + sl_h - 1, fill=fill_c, outline="")
                    c.create_rectangle(ax0 + 1, ya + 1, afx, ya + 4, fill=hi_c, width=0)
                atxt = "Aux %d: %d%%" % (ai + 1, pct)
            else:
                atxt = "Aux %d: Def" % (ai + 1)
            c.create_text((ax0 + ax1) / 2, ya + sl_h / 2 + 1, text=atxt,
                          fill="#f0f6fc" if locked else "#9a9aaa", font=(fam, fsmall, "bold"))
            self.hit_boxes.append((ax0, ya, ax1, ya + sl_h, "step_aux_slider", (sc, p, st, ai, ax0, ax1)))

        # Absorb taps inside popup background; tapping outside closes popup
        self.hit_boxes.append((px0, py0, px1, py1, "step_popup_nop", None))
        self.hit_boxes.append((0, 0, w, h, "step_popup_close", None))

    def _draw_seq_tools_popup(self, c, w, h, top_h, fam, fs, scene, ps, pe):
        self.hit_boxes = []
        p = self.sel_pad
        plen = max(1, pe - ps)
        pad_col = ROW_COLORS[(p // 4) & 3]
        fsmall = max(7, fs - 1)
        metro = int(self.shm_hdr[20]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
        countin = int(self.shm_hdr[21]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
        undo_av = int(self.shm_hdr[23]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
        ch_on = int(self.shm_hdr[25]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
        ch_len = max(1, min(8, int(self.shm_hdr[26]))) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 4
        ch_pos = int(self.shm_hdr[27]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
        ch_pack = int(self.shm_hdr[29]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0x32102100

        pw = max(300, min(int(w * 0.88), 680))
        ph = max(210, min(int((h - top_h) * 0.80), 310))
        px0 = (w - pw) // 2
        py0 = top_h + max(6, (h - top_h - ph) // 2)
        px1, py1 = px0 + pw, py0 + ph

        c.create_rectangle(0, top_h, w, h, fill="#0b0b0f", stipple="gray50", outline="")
        c.create_rectangle(px0, py0, px1, py1, fill=COL_BG, outline="#9775fa", width=2)

        pad_i = 8
        ix0, ix1 = px0 + pad_i, px1 - pad_i
        iw = max(120, ix1 - ix0)

        hdr_h = max(26, fs * 2 + 6)
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + hdr_h, fill=COL_PANEL, outline="")
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + 4, fill="#9775fa", width=0)
        c.create_text(ix0 + 2, py0 + hdr_h / 2 + 1, anchor="w",
                      text="Seq Tools — P%d (%d st)  Sc %s" % (p + 1, plen, SCENE_NAMES[scene & 7]),
                      fill="#d0bfff", font=(fam, fs, "bold"))
        bw_c = max(48, int(iw * 0.14))
        bw_u = max(68, int(iw * 0.18))
        self._add_btn(c, ix1 - bw_c - bw_u - 6, py0 + 4, ix1 - bw_c - 6, py0 + hdr_h - 3, "Undo Dub",
                      "#3b2d18" if undo_av else "#1d1e26",
                      "#ffd43b" if undo_av else "#606474", fam, fsmall, "seq_undo", None,
                      outline="#ffd43b" if undo_av else "#343644")
        self._add_btn(c, ix1 - bw_c, py0 + 4, ix1, py0 + hdr_h - 3, "Close",
                      "#2a2a34", "#f0f0f5", fam, fsmall, "seq_tools_close", None, outline="#444452")

        body_y = py0 + hdr_h + 7
        body_h = max(130, py1 - body_y - 7)
        gap = 7
        rh = max(26.0, (body_h - 3 * gap) / 4.0)

        # Row 1: Euclidean Rhythm Generator (Hits + Rot live sliders)
        y1 = body_y
        eh = min(self.euclid_hits, plen)
        er = self.euclid_rot % plen
        w_hits = iw * 0.58
        c.create_rectangle(ix0, y1, ix0 + w_hits, y1 + rh, fill="#1a1c24", outline=pad_col, width=1)
        if eh > 0:
            fx = ix0 + 1 + (eh / float(plen)) * max(1.0, w_hits - 2)
            c.create_rectangle(ix0 + 1, y1 + 1, fx, y1 + rh - 1, fill="#22384c", outline="")
            c.create_rectangle(ix0 + 1, y1 + 1, fx, y1 + 4, fill=pad_col, width=0)
        c.create_text(ix0 + w_hits / 2, y1 + rh / 2 + 1, text="Euclid Hits: %d / %d" % (eh, plen),
                      fill="#f0f6fc", font=(fam, fsmall, "bold"))
        self.hit_boxes.append((ix0, y1, ix0 + w_hits, y1 + rh, "euclid_hits", (p, plen, ix0, ix0 + w_hits)))

        rx0 = ix0 + w_hits + 6
        c.create_rectangle(rx0, y1, ix1, y1 + rh, fill="#1a1c24", outline="#66d9e8", width=1)
        if plen > 1 and er > 0:
            fx = rx0 + 1 + (er / float(plen - 1)) * max(1.0, (ix1 - rx0 - 2))
            c.create_rectangle(rx0 + 1, y1 + 1, fx, y1 + rh - 1, fill="#1c3d47", outline="")
            c.create_rectangle(rx0 + 1, y1 + 1, fx, y1 + 4, fill="#66d9e8", width=0)
        c.create_text((rx0 + ix1) / 2, y1 + rh / 2 + 1, text="Rot: %d" % er,
                      fill="#e3fafc", font=(fam, fsmall, "bold"))
        self.hit_boxes.append((rx0, y1, ix1, y1 + rh, "euclid_rot", (p, plen, rx0, ix1)))

        # Row 2: Shift Pattern Left/Right + Metronome + Count-in
        y2 = y1 + rh + gap
        bw4 = (iw - 15) / 4.0
        self._add_btn(c, ix0, y2, ix0 + bw4, y2 + rh, "< Shift", "#222a38", "#74c0fc", fam, fsmall, "seq_rotate", (p, -1), outline="#4dabf7")
        self._add_btn(c, ix0 + bw4 + 5, y2, ix0 + 2 * bw4 + 5, y2 + rh, "Shift >", "#222a38", "#74c0fc", fam, fsmall, "seq_rotate", (p, 1), outline="#4dabf7")
        self._add_btn(c, ix0 + 2 * bw4 + 10, y2, ix0 + 3 * bw4 + 10, y2 + rh,
                      "Metro: %s" % METRO_NAMES[metro % 3],
                      "#1e453b" if metro > 0 else COL_PANEL,
                      "#63e6be" if metro > 0 else "#b0b4c4", fam, fsmall, "seq_metro", (metro + 1) % 3,
                      outline="#63e6be" if metro > 0 else "#444450")
        self._add_btn(c, ix0 + 3 * bw4 + 15, y2, ix1, y2 + rh,
                      "Count-in: 1B" if countin else "Count-in: Off",
                      "#473b19" if countin else COL_PANEL,
                      "#ffd43b" if countin else "#b0b4c4", fam, fsmall, "seq_countin", 1 - countin,
                      outline="#ffd43b" if countin else "#444450")

        # Row 3: Scene Chain On/Off + Chain Length slider
        y3 = y2 + rh + gap
        cw_on = iw * 0.34
        self._add_btn(c, ix0, y3, ix0 + cw_on, y3 + rh,
                      "Scene Chain: ON" if ch_on else "Scene Chain: Off",
                      "#2f224f" if ch_on else COL_PANEL,
                      "#d0bfff" if ch_on else "#b0b4c4", fam, fsmall, "chain_toggle", 1 - ch_on,
                      outline="#9775fa" if ch_on else "#444450")
        cl_x0 = ix0 + cw_on + 6
        c.create_rectangle(cl_x0, y3, ix1, y3 + rh, fill="#1a1c24", outline="#9775fa" if ch_on else "#383844", width=1)
        fx = cl_x0 + 1 + (ch_len / 8.0) * max(1.0, (ix1 - cl_x0 - 2))
        c.create_rectangle(cl_x0 + 1, y3 + 1, fx, y3 + rh - 1, fill="#2f224f", outline="")
        c.create_rectangle(cl_x0 + 1, y3 + 1, fx, y3 + 4, fill="#9775fa", width=0)
        c.create_text((cl_x0 + ix1) / 2, y3 + rh / 2 + 1, text="Chain Length: %d bars  (long-press A..E = 1-bar Fill)" % ch_len,
                      fill="#e5dbff", font=(fam, max(7, fsmall - 1), "bold"))
        self.hit_boxes.append((cl_x0, y3, ix1, y3 + rh, "chain_len_slider", (cl_x0, ix1)))

        # Row 4: 8 clickable Scene Chain slots
        y4 = y3 + rh + gap
        sw8 = iw / 8.0
        for si in range(8):
            sx0 = ix0 + si * sw8
            sx1 = sx0 + sw8 - 3
            in_ch = (si < ch_len)
            sc_i = (ch_pack >> (si * 4)) & 0xF
            sc_i = sc_i % EP_UI_SCENES
            is_cur = (ch_on and si == ch_pos and in_ch)
            bg = COL_ACCENT if is_cur else ("#25283a" if in_ch else "#16171d")
            fg = "#000000" if is_cur else ("#f0f0f8" if in_ch else "#4a4d5c")
            out_c = "#ffffff" if is_cur else ("#9775fa" if in_ch else "#2a2c38")
            self._add_btn(c, sx0, y4, sx1, y4 + rh, "%d:%s" % (si + 1, SCENE_NAMES[sc_i]),
                          bg, fg, fam, fsmall, "chain_slot", (si, (sc_i + 1) % EP_UI_SCENES), outline=out_c)

        self.hit_boxes.append((px0, py0, px1, py1, "seq_tools_nop", None))
        self.hit_boxes.append((0, 0, w, h, "seq_tools_close", None))

    def _draw_mod_tab(self, c, w, h, top_h, fam, fs):
        pad_m = 4
        y = top_h + pad_m
        fsmall = max(7, fs - 2)
        p = self.sel_pad
        pinfo = self.pads_data[p] if (self.pads_data and len(self.pads_data[p]) >= 36) else None

        # Row 1: 2 Large LFO 1 & LFO 2 buttons (tap to open LFO popup settings)
        r1_h = max(34, fs * 2 + 12)
        half = (w - 3 * pad_m) / 2.0
        lfo_cols = (("#66d9e8", "#1c3d47"), ("#da77f2", "#3b1f47"))
        for li in range(2):
            lx0 = pad_m + li * (half + pad_m)
            lx1 = lx0 + half
            wf = int(pinfo[20 + li]) if pinfo else (0 if li == 0 else 1)
            wave_i = (wf & 7) % len(LFO_WAVES)
            is_sync = bool(wf & 16)
            rate_v = float(pinfo[22 + li]) if pinfo else (1.5 if li == 0 else 4.0)
            if p == self.last_synced_pad and self.drag_info is None:
                rate_v = self._zval("pad_lfo%d_rate" % (li + 1), rate_v)
            col_hi, col_fill = lfo_cols[li]
            if is_sync:
                t = max(0.0, min(1.0, math.log(max(0.05, rate_v) / 0.05) / math.log(400.0)))
                didx = max(0, min(len(LFO_SYNC_DIVS) - 1, int(round(t * (len(LFO_SYNC_DIVS) - 1)))))
                rlbl = LFO_SYNC_DIVS[didx]
            else:
                rlbl = "%.2fHz" % rate_v if rate_v < 1.0 else ("%.1fHz" % rate_v)
            lbl = "LFO %d: %s  %s" % (li + 1, LFO_WAVES[wave_i], rlbl)
            c.create_rectangle(lx0, y, lx1, y + r1_h, fill=col_fill, outline=col_hi, width=2)
            c.create_rectangle(lx0 + 1, y + 1, lx1 - 1, y + 5, fill=col_hi, width=0)
            c.create_text((lx0 + lx1) / 2, y + r1_h / 2 + 2, text=lbl,
                          fill="#f0f6fc", font=(fam, fs, "bold"))
            self.hit_boxes.append((lx0, y, lx1, y + r1_h, "lfo_open", li))
        y += r1_h + 6

        # Middle: 4 Modulation Matrix rows (Source | Dest | Bipolar Amount slider)
        strip_h = max(24, fs * 2 + 4)
        mat_h = max(84, h - y - strip_h - pad_m - 6)
        row_h = (mat_h - 9) / 4.0
        w_avail = w - 2 * pad_m
        src_w = w_avail * 0.23
        dst_w = w_avail * 0.25
        amt_x0 = pad_m + src_w + dst_w + 6
        amt_x1 = w - pad_m

        for sl in range(4):
            ry0 = y + sl * (row_h + 3)
            ry1 = ry0 + row_h
            src_i = int(pinfo[24 + sl]) if pinfo else 0
            dst_i = int(pinfo[28 + sl]) if pinfo else 0
            amt_v = float(pinfo[32 + sl]) if pinfo else 0.0
            if sl in (0, 1) and p == self.last_synced_pad and self.drag_info is None:
                amt_v = self._zval("pad_mod%d_amt" % (sl + 1), amt_v)
            active = (src_i > 0 and dst_i > 0 and abs(amt_v) > 0.5)

            s_col = "#74c0fc" if src_i in (1, 2) else ("#66d9e8" if src_i == 3 else ("#da77f2" if src_i == 4 else ("#ffd43b" if src_i == 5 else "#888896")))
            self._add_btn(c, pad_m, ry0, pad_m + src_w - 3, ry1,
                          "%d:%s" % (sl + 1, MOD_SRCS[src_i % len(MOD_SRCS)]),
                          "#232838" if src_i > 0 else COL_PANEL, s_col, fam, fsmall,
                          "mod_src", (sl, p, (src_i + 1) % len(MOD_SRCS), dst_i),
                          outline=s_col if src_i > 0 else "#383844")
            self._add_btn(c, pad_m + src_w, ry0, pad_m + src_w + dst_w - 3, ry1,
                          "->%s" % MOD_DSTS[dst_i % len(MOD_DSTS)],
                          "#232838" if dst_i > 0 else COL_PANEL,
                          "#e6fcf5" if dst_i > 0 else "#888896", fam, fsmall,
                          "mod_dst", (sl, p, src_i, (dst_i + 1) % len(MOD_DSTS)),
                          outline="#63e6be" if dst_i > 0 else "#383844")

            # Bipolar Amount slider (-100..+100%)
            c.create_rectangle(amt_x0, ry0, amt_x1, ry1, fill="#1a1c24",
                               outline="#63e6be" if active else "#383844", width=1)
            mid_x = (amt_x0 + amt_x1) * 0.5
            c.create_line(mid_x, ry0 + 2, mid_x, ry1 - 2, fill="#404558", width=1)
            show_amt = (abs(amt_v) > 0.5)
            fx = mid_x + (max(-100.0, min(100.0, amt_v)) / 100.0) * (max(1.0, amt_x1 - amt_x0 - 2) * 0.5) if show_amt else (mid_x + 1.0)
            x_a, x_b = (mid_x, fx) if fx >= mid_x else (fx, mid_x)
            fill_c = "#1e453b" if amt_v > 0 else "#4a2530"
            top_c = "#63e6be" if amt_v > 0 else "#ff8787"
            mst = "normal" if show_amt else "hidden"
            c.create_rectangle(x_a, ry0 + 1, x_b, ry1 - 1, fill=fill_c, outline="", state=mst)
            c.create_rectangle(x_a, ry0 + 1, x_b, ry0 + 4, fill=top_c, width=0, state=mst)
            c.create_text((amt_x0 + amt_x1) / 2, (ry0 + ry1) / 2,
                          text="%+d%%" % int(round(amt_v)),
                          fill="#f0f6fc" if active else "#9090a4", font=(fam, fsmall, "bold"))
            self.hit_boxes.append((amt_x0, ry0, amt_x1, ry1, "mod_amt", (sl, p, amt_x0, amt_x1)))

        # Bottom: 16-Pad selector strip (same as Seq tab)
        py0 = h - pad_m - strip_h
        pw = (w - 2 * pad_m) / float(EP_PADS)
        for pi in range(EP_PADS):
            px0 = pad_m + pi * pw
            px1 = px0 + pw - 2
            pi_info = self.pads_data[pi] if (self.pads_data and len(self.pads_data[pi]) >= 36) else None
            has_mod = bool(pi_info and any(pi_info[24 + s] > 0 and pi_info[28 + s] > 0 and abs(pi_info[32 + s]) > 0.5 for s in range(4)))
            mute = pi_info[13] if pi_info else 0
            solo = pi_info[14] if pi_info else 0
            is_sel = (pi == self.sel_pad)
            accent = ROW_COLORS[(pi // 4) & 3]
            bg = COL_PAD_SEL if is_sel else ("#243b38" if has_mod else COL_PANEL)
            out_c = "#ffffff" if is_sel else ("#63e6be" if has_mod else "#3a3a44")
            c.create_rectangle(px0, py0, px1, py0 + strip_h, fill=bg, outline=out_c, width=2 if is_sel else 1)
            c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + 4, fill="#555560" if mute else accent, width=0)
            lbl = "M" if mute else ("S" if solo else str(pi + 1))
            fg = "#ff8787" if mute else ("#ffd43b" if solo else ("#ffffff" if (is_sel or has_mod) else "#787888"))
            c.create_text((px0 + px1) / 2, py0 + strip_h / 2 + 2, text=lbl,
                          fill=fg, font=(fam, max(6, fsmall - 1), "bold" if (is_sel or has_mod) else "normal"))
            self.hit_boxes.append((px0, py0, px1, py0 + strip_h, "seq_sel_pad", pi))

        # Popup overlay when LFO 1 or LFO 2 button is tapped
        if self.lfo_popup in (0, 1):
            self._draw_lfo_popup(c, w, h, top_h, fam, fs, self.lfo_popup, p, pinfo)

    def _draw_lfo_popup(self, c, w, h, top_h, fam, fs, li, p, pinfo):
        # Modal overlay matching Eka Pads dark flat style
        self.hit_boxes = []
        col_hi, col_fill = ("#66d9e8", "#1c3d47") if li == 0 else ("#da77f2", "#3b1f47")
        wf = int(pinfo[20 + li]) if pinfo else (0 if li == 0 else 1)
        wave_i = (wf & 7) % len(LFO_WAVES)
        is_sync = bool(wf & 16)
        rate_v = float(pinfo[22 + li]) if pinfo else (1.5 if li == 0 else 4.0)
        if p == self.last_synced_pad and self.drag_info is None:
            rate_v = self._zval("pad_lfo%d_rate" % (li + 1), rate_v)

        mx = max(10, int(w * 0.05))
        my = max(top_h + 6, int(h * 0.12))
        px0, py0, px1, py1 = mx, my, w - mx, h - max(10, int(h * 0.06))
        ph = max(120, py1 - py0)

        # Dimmed backdrop + Eka Pads panel
        c.create_rectangle(0, top_h, w, h, fill="#0b0b0f", stipple="gray50", outline="")
        c.create_rectangle(px0, py0, px1, py1, fill=COL_BG, outline=col_hi, width=2)

        pad_i = 8
        ix0, ix1 = px0 + pad_i, px1 - pad_i
        iw = ix1 - ix0

        # Header bar
        hdr_h = max(26, fs * 2 + 6)
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + hdr_h, fill=COL_PANEL, outline="")
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + 4, fill=col_hi, width=0)
        c.create_text(ix0 + 2, py0 + hdr_h / 2 + 1, anchor="w",
                      text="LFO %d  —  Pad %d" % (li + 1, p + 1),
                      fill=col_hi, font=(fam, fs + 1, "bold"))
        cw = max(54, int(iw * 0.18))
        self._add_btn(c, ix1 - cw, py0 + 4, ix1, py0 + hdr_h - 3, "Close",
                      "#2a2a34", "#f0f0f5", fam, max(8, fs - 1), "lfo_close", None, outline="#444452")

        # Waveform preview box (same style as Pads tab waveform inspector)
        sl_h = max(28, min(36, int((ph - hdr_h) * 0.22)))
        wy0 = py0 + hdr_h + 6
        wy1 = max(wy0 + 36, py1 - sl_h * 2 - 22)
        c.create_rectangle(ix0, wy0, ix1, wy1, fill="#111116", outline="#383844", width=1)
        ymid = (wy0 + wy1) * 0.5
        yamp = (wy1 - wy0) * 0.38
        c.create_line(ix0 + 2, ymid, ix1 - 2, ymid, fill="#262834", width=1, dash=(3, 3))
        npts = 96
        pts = []
        sh_vals = (0.7, -0.4, 0.9, -0.8, 0.2, 0.6, -0.6, -0.1)
        for k in range(npts + 1):
            u = k / float(npts)  # 0..1 across 2 full LFO cycles
            ph_c = (u * 2.0) % 1.0
            if wave_i == 0:    # Sine
                v = math.sin(ph_c * 2.0 * math.pi)
            elif wave_i == 1:  # Tri
                v = 1.0 - 4.0 * abs(ph_c - 0.5)
            elif wave_i == 2:  # Saw
                v = 2.0 * ph_c - 1.0
            elif wave_i == 3:  # Square
                v = 1.0 if ph_c < 0.5 else -1.0
            else:              # S&H
                v = sh_vals[int(u * len(sh_vals)) % len(sh_vals)]
            pts.append(ix0 + 4 + u * (iw - 8))
            pts.append(ymid - v * yamp)
        c.create_line(*pts, fill=col_hi, width=2)

        # Row 1: Horizontal Mode slider (Free | Sync) + Horizontal Wave slider (Sine..S&H)
        r1y0 = wy1 + 7
        r1y1 = r1y0 + sl_h
        sync_w = max(84.0, iw * 0.30)
        sx0, sx1 = ix0, ix0 + sync_w
        c.create_rectangle(sx0, r1y0, sx1, r1y1, fill="#1a1c24", outline=col_hi, width=1)
        smid = (sx0 + sx1) * 0.5
        if not is_sync:
            c.create_rectangle(sx0 + 1, r1y0 + 1, smid, r1y1 - 1, fill=col_fill, outline="")
            c.create_rectangle(sx0 + 1, r1y0 + 1, smid, r1y0 + 4, fill=col_hi, width=0)
        else:
            c.create_rectangle(smid, r1y0 + 1, sx1 - 1, r1y1 - 1, fill=col_fill, outline="")
            c.create_rectangle(smid, r1y0 + 1, sx1 - 1, r1y0 + 4, fill=col_hi, width=0)
        c.create_line(smid, r1y0 + 2, smid, r1y1 - 2, fill="#383844", width=1)
        c.create_text((sx0 + smid) / 2, (r1y0 + r1y1) / 2 + 1, text="Free",
                      fill="#ffffff" if not is_sync else "#787888", font=(fam, fs, "bold" if not is_sync else "normal"))
        c.create_text((smid + sx1) / 2, (r1y0 + r1y1) / 2 + 1, text="Sync",
                      fill="#ffffff" if is_sync else "#787888", font=(fam, fs, "bold" if is_sync else "normal"))
        self.hit_boxes.append((sx0, r1y0, sx1, r1y1, "lfo_sync_slider", (li, p, sx0, sx1)))

        wx0, wx1 = sx1 + 6, ix1
        ww_tot = max(40.0, wx1 - wx0)
        nw = len(LFO_WAVES)
        seg_w = ww_tot / float(nw)
        c.create_rectangle(wx0, r1y0, wx1, r1y1, fill="#1a1c24", outline=col_hi, width=1)
        ax0 = wx0 + wave_i * seg_w
        ax1 = ax0 + seg_w
        c.create_rectangle(ax0 + 1, r1y0 + 1, ax1 - 1, r1y1 - 1, fill=col_fill, outline="")
        c.create_rectangle(ax0 + 1, r1y0 + 1, ax1 - 1, r1y0 + 4, fill=col_hi, width=0)
        for wi, wname in enumerate(LFO_WAVES):
            if wi > 0:
                tx = wx0 + wi * seg_w
                c.create_line(tx, r1y0 + 3, tx, r1y1 - 3, fill="#303240", width=1)
            c.create_text(wx0 + (wi + 0.5) * seg_w, (r1y0 + r1y1) / 2 + 1, text=wname,
                          fill="#ffffff" if wi == wave_i else "#888898",
                          font=(fam, max(7, fs - 1), "bold" if wi == wave_i else "normal"))
        self.hit_boxes.append((wx0, r1y0, wx1, r1y1, "lfo_wave_slider", (li, p, wx0, wx1)))

        # Row 2: Full-width horizontal Rate / Sync Division slider
        r2y0 = r1y1 + 7
        r2y1 = r2y0 + sl_h
        c.create_rectangle(ix0, r2y0, ix1, r2y1, fill="#1a1c24", outline=col_hi, width=1)
        t = max(0.0, min(1.0, math.log(max(0.05, rate_v) / 0.05) / math.log(400.0)))
        if is_sync:
            nd = len(LFO_SYNC_DIVS)
            didx = max(0, min(nd - 1, int(round(t * (nd - 1)))))
            for di in range(1, nd):
                tx = ix0 + (di / float(nd - 1)) * iw
                c.create_line(tx, r2y0 + 3, tx, r2y1 - 3, fill="#2b2e3c", width=1)
            fx = ix0 + 1 + (didx / float(nd - 1)) * max(1.0, iw - 2)
            rlbl = "Rate (Sync):  %s" % LFO_SYNC_DIVS[didx]
        else:
            fx = ix0 + 1 + t * max(1.0, iw - 2)
            rlbl = "Rate:  %.2f Hz" % rate_v if rate_v < 1.0 else ("Rate:  %.1f Hz" % rate_v)
        c.create_rectangle(ix0 + 1, r2y0 + 1, fx, r2y1 - 1, fill=col_fill, outline="")
        c.create_rectangle(ix0 + 1, r2y0 + 1, fx, r2y0 + 4, fill=col_hi, width=0)
        c.create_text((ix0 + ix1) / 2, (r2y0 + r2y1) / 2 + 1, text=rlbl,
                      fill="#f0f6fc", font=(fam, fs, "bold"))
        self.hit_boxes.append((ix0, r2y0, ix1, r2y1, "lfo_rate", (li, p, ix0, ix1, is_sync)))

        # Absorb taps inside popup background; tapping outside closes popup
        self.hit_boxes.append((px0, py0, px1, py1, "lfo_nop", None))
        self.hit_boxes.append((0, 0, w, h, "lfo_close", None))

    def _draw_kit_tab(self, c, w, h, top_h, fam, fs):
        pad_m = 8
        y = top_h + pad_m
        bh = max(30, fs * 2 + 10)
        fsmall = max(8, fs - 1)

        scene = int(round(self._mon("out_seq_scene", 0)))

        # Row 1: Factory Kit + Folder Kit + Freesound + Pad MIDI Notes (4-col grid aligned with Rows 2 & 3)
        half = (w - 3 * pad_m) / 2.0
        q_w = (w - 5 * pad_m) / 4.0
        self._add_btn(c, pad_m, y, pad_m + q_w, y + bh, "Factory Kit",
                      COL_ACCENT, "#000000", fam, fsmall, "factory_kit", None)
        self._add_btn(c, pad_m * 2 + q_w, y, pad_m * 2 + 2 * q_w, y + bh, "Folder Kit",
                      "#1e453b", "#63e6be", fam, fsmall, "open_folder_kit", None, outline="#38d9a9")
        self._add_btn(c, pad_m * 3 + 2 * q_w, y, pad_m * 3 + 3 * q_w, y + bh, "Freesound",
                      "#1b3340", "#66d9e8", fam, fsmall, "freesound_open", self.sel_pad, outline="#3bc9db")
        self._add_btn(c, pad_m * 4 + 3 * q_w, y, w - pad_m, y + bh,
                      "Pad Notes",
                      "#1c2a3a", "#74c0fc", fam, fsmall, "open_notes", None,
                      outline=COL_ACCENT)
        y += bh + 10

        # Row 2: Clear Scene + Unload Pad + MIDI Auto-Follow + Reset All (4-col grid aligned with Row 3)
        follow = int(self.shm_hdr[4]) if (self.shm_hdr and len(self.shm_hdr) > 4) else int(round(self._zval("follow", 1)))
        self._add_btn(c, pad_m, y, pad_m + q_w, y + bh,
                      "Clear Sc %s" % SCENE_NAMES[scene & 7], COL_PANEL, "#ff8787", fam, fsmall, "clr_scene", scene)
        self._add_btn(c, pad_m * 2 + q_w, y, pad_m * 2 + 2 * q_w, y + bh,
                      "Unload P%d" % (self.sel_pad + 1), COL_PANEL, "#ffd43b", fam, fsmall, "unload", self.sel_pad)
        self._add_btn(c, pad_m * 3 + 2 * q_w, y, pad_m * 3 + 3 * q_w, y + bh,
                      "Follow: On" if follow else "Follow: Off",
                      "#1e453b" if follow else COL_PANEL,
                      "#63e6be" if follow else "#9a9aaa", fam, fsmall,
                      "follow", 0 if follow else 1,
                      outline="#38d9a9" if follow else "#383844")
        confirming = time.monotonic() < self.reset_confirm_until
        self._add_btn(c, pad_m * 4 + 3 * q_w, y, w - pad_m, y + bh,
                      "Confirm?" if confirming else "Reset All",
                      COL_REC if confirming else "#3b1d22",
                      "#ffffff" if confirming else "#ff8787", fam, fsmall, "reset_all", None,
                      outline="#ff6b6b")
        y += bh + 10

        # Row 3: Hardware Pad Filter (Retrig, MinVel, XTalk) + Master Bus Glue Compressor
        retrig = int(self.shm_hdr[15]) if (self.shm_hdr and len(self.shm_hdr) > 17) else 25
        minvel = int(self.shm_hdr[16]) if (self.shm_hdr and len(self.shm_hdr) > 17) else 0
        xtalk  = int(self.shm_hdr[17]) if (self.shm_hdr and len(self.shm_hdr) > 17) else 0
        glue   = int(round(self.shm_hdr[28])) if (self.shm_hdr and len(self.shm_hdr) >= 30) else int(round(self._zval("bus_glue", 0.0)))
        sliders = (
            ("retrig", CMD_SET_RETRIG, retrig, 80, 5,
             "Retrig %dms" % retrig if retrig > 0 else "Retrig Off", "#74c0fc", "#1e3a52"),
            ("minvel", CMD_SET_MINVEL, minvel, 40, 2,
             "MinVel %d" % minvel if minvel > 0 else "MinVel Off", "#63e6be", "#1e453b"),
            ("xtalk",  CMD_SET_XTALK,  xtalk,  60, 5,
             "XTalk %d%%" % xtalk if xtalk > 0 else "XTalk Off", "#ffd43b", "#473b19"),
            ("glue",   None,           glue,  100, 5,
             "Glue %d%%" % glue if glue > 0 else "Glue Off", "#ff922b", "#4a2c14"),
        )
        for idx, (_key, cmd_op, val, vmax, step, lbl, col_hi, col_fill) in enumerate(sliders):
            sx0 = pad_m + idx * (q_w + pad_m)
            sx1 = sx0 + q_w
            c.create_rectangle(sx0, y, sx1, y + bh, fill="#1a1c24",
                               outline=col_hi if val > 0 else "#383844", width=1)
            show_v = (val > 0)
            fx = (sx0 + 1 + (min(val, vmax) / float(vmax)) * max(1.0, (sx1 - sx0 - 2))) if show_v else (sx0 + 2)
            fst = "normal" if show_v else "hidden"
            c.create_rectangle(sx0 + 1, y + 1, fx, y + bh - 1, fill=col_fill, outline="", state=fst)
            c.create_rectangle(sx0 + 1, y + 1, fx, y + 4, fill=col_hi, width=0, state=fst)
            c.create_text((sx0 + sx1) / 2, y + bh / 2, text=lbl,
                          fill=col_hi if val > 0 else "#9a9aaa", font=(fam, fsmall, "bold"))
            if cmd_op is None:
                self.hit_boxes.append((sx0, y, sx1, y + bh, "aux_slider", ("bus_glue", 0.0, 100.0, sx0, sx1)))
            else:
                self.hit_boxes.append((sx0, y, sx1, y + bh, "flt_slider", (cmd_op, vmax, step, sx0, sx1)))
        y += bh + 10

        # Row 4 & 5: Aux 1..4 -> Zynthian Mixbus routing buttons (2x2 grid, tap to cycle Mixbuses)
        aux_styles = (
            ("#66d9e8", "#22343d"),
            ("#da77f2", "#32203d"),
            ("#ffd43b", "#3d3318"),
            ("#63e6be", "#1c3b32"),
        )
        for row_i in range(2):
            for col_i in range(2):
                ai = row_i * 2 + col_i
                col_hi, col_bg = aux_styles[ai]
                bx0 = pad_m + col_i * (half + pad_m)
                bx1 = bx0 + half
                tgt = self.aux_targets[ai]
                lbl = "Aux %d -> %s" % (ai + 1, tgt[1] if tgt else "Off")
                self._add_btn(c, bx0, y, bx1, y + bh, lbl,
                              col_bg if tgt else COL_PANEL,
                              col_hi if tgt else "#b0b0c0", fam, fsmall, "aux_route", ai,
                              outline=col_hi if tgt else "#444450")
            y += bh + 8
        y += 4

        # Helpful M-VAVE SMC-PAD Pocket guide
        guide = (
            "M-VAVE SMC-PAD Pocket:\n"
            "  • Pads 1..16 = MIDI Notes 36..51 (configure in Pad MIDI Notes)\n"
            "  • Bank B Notes 52..56 = Quantized Scene Switch A..E\n"
            "  • Seq tab: long-press bottom pad 1..16 to Mute / Unmute"
        )
        c.create_text(pad_m, y, anchor="nw", text=guide, fill="#a0a0b4", font=(fam, fsmall))

        # Popup overlays on Kit tab
        if self.notes_popup:
            self._draw_notes_popup(c, w, h, top_h, fam, fs)
        elif self.folder_popup:
            self._draw_folder_popup(c, w, h, top_h, fam, fs)

    def _draw_folder_popup(self, c, w, h, top_h, fam, fs):
        self.hit_boxes = []
        fsmall = max(7, fs - 1)
        pw = max(300, min(int(w * 0.86), 660))
        ph = max(210, min(int((h - top_h) * 0.86), 340))
        px0 = (w - pw) // 2
        py0 = top_h + max(6, (h - top_h - ph) // 2)
        px1, py1 = px0 + pw, py0 + ph

        c.create_rectangle(0, top_h, w, h, fill="#0b0b0f", stipple="gray50", outline="")
        c.create_rectangle(px0, py0, px1, py1, fill=COL_BG, outline="#38d9a9", width=2)

        pad_i = 8
        ix0, ix1 = px0 + pad_i, px1 - pad_i
        iw = max(120, ix1 - ix0)

        hdr_h = max(26, fs * 2 + 6)
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + hdr_h, fill=COL_PANEL, outline="")
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + 4, fill="#38d9a9", width=0)
        per_page = 8
        total_pages = max(1, (len(self.folder_list) + per_page - 1) // per_page)
        page = max(0, min(total_pages - 1, self.folder_page))
        self.folder_page = page
        c.create_text(ix0 + 2, py0 + hdr_h / 2 + 1, anchor="w",
                      text="Load Folder as Kit (%d/%d)" % (page + 1, total_pages),
                      fill="#63e6be", font=(fam, fs, "bold"))
        bw_c = max(46, int(iw * 0.13))
        bx_cl = ix1 - bw_c
        if total_pages > 1:
            self._add_btn(c, bx_cl - 2 * bw_c - 8, py0 + 4, bx_cl - bw_c - 8, py0 + hdr_h - 3, "Prev",
                          COL_PANEL, "#e0e0f0", fam, fsmall, "folder_page", -1)
            self._add_btn(c, bx_cl - bw_c - 4, py0 + 4, bx_cl - 4, py0 + hdr_h - 3, "Next",
                          COL_PANEL, "#e0e0f0", fam, fsmall, "folder_page", 1)
        self._add_btn(c, bx_cl, py0 + 4, ix1, py0 + hdr_h - 3, "Close",
                      "#2a2a34", "#f0f0f5", fam, fsmall, "folder_close", None, outline="#444452")

        body_y = py0 + hdr_h + 8
        body_h = max(120, py1 - body_y - 8)
        items = self.folder_list[page * per_page:(page + 1) * per_page]
        if not items:
            c.create_text((ix0 + ix1) / 2, body_y + body_h / 2,
                          text="No sample folders found in Samples/", fill=COL_DIM, font=(fam, fs))
        else:
            cols = 2
            rows = 4
            cw = (iw - 6) / float(cols)
            rh = (body_h - (rows - 1) * 6) / float(rows)
            for idx, (dpath, label, cnt) in enumerate(items):
                r_i = idx // cols
                c_i = idx % cols
                bx0 = ix0 + c_i * (cw + 6)
                by0 = body_y + r_i * (rh + 6)
                self._add_btn(c, bx0, by0, bx0 + cw, by0 + rh,
                              "%s  (%d)" % (label, cnt),
                              "#1b2d2a", "#e6fcf5", fam, fsmall, "folder_pick", dpath, outline="#38d9a9")

        self.hit_boxes.append((px0, py0, px1, py1, "folder_nop", None))
        self.hit_boxes.append((0, 0, w, h, "folder_close", None))

    def _draw_freesound_popup(self, c, w, h, top_h, fam, fs):
        self.hit_boxes = []
        fsmall = max(7, fs - 1)
        ftiny = max(6, fs - 2)
        p = self.fs_pad & 15
        pad_col = ROW_COLORS[(p // 4) & 3]

        margin = 6
        px0, py0 = margin, top_h + 4
        px1, py1 = w - margin, h - 4
        c.create_rectangle(0, top_h, w, h, fill="#0b0b0f", stipple="gray50", outline="")
        c.create_rectangle(px0, py0, px1, py1, fill=COL_BG, outline="#38d9a9", width=2)

        pad_i = 8
        ix0, ix1 = px0 + pad_i, px1 - pad_i
        iw = max(120, ix1 - ix0)

        # Header: Freesound | < P# > | Revert | Saved | Key | Close
        hdr_h = max(26, fs * 2 + 6)
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + hdr_h, fill=COL_PANEL, outline="")
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + 4, fill="#38d9a9", width=0)

        bw_cl = max(42, int(iw * 0.10))
        bw_key = max(34, int(iw * 0.08))
        bw_sav = max(44, int(iw * 0.105))
        bw_rev = max(44, int(iw * 0.105))
        bw_arr = max(22, int(iw * 0.05))
        bw_pad = max(32, int(iw * 0.075))
        bx_cl = ix1 - bw_cl
        bx_key = bx_cl - bw_key - 4
        bx_sav = bx_key - bw_sav - 4
        has_key = bool(_freesound_load_key())
        can_rev = (p in self.fs_orig_samples and self._pad_path(p) != self.fs_orig_samples[p])
        bx_rev = bx_sav - bw_rev - 4
        bx_pr = bx_rev - bw_arr - 5
        bx_pl = bx_pr - bw_pad - 2
        bx_pp = bx_pl - bw_arr - 2

        mode_title = "Freesound"
        if self.fs_mode == "similar":
            mode_title = "FS: Similar"
        elif self.fs_mode == "pack":
            mode_title = "FS: Pack"
        elif self.fs_mode == "saved":
            mode_title = "FS: Saved"
        title_w = max(40.0, bx_pp - ix0 - 6.0)
        c.create_text(ix0 + 2, py0 + hdr_h / 2 + 1, anchor="w",
                      text=_fit_text_line(mode_title, title_w, fam, fs),
                      fill="#63e6be", font=(fam, fs, "bold"))
        self._add_btn(c, bx_pp, py0 + 4, bx_pp + bw_arr, py0 + hdr_h - 3, "<",
                      "#242836", "#e0e4f0", fam, fsmall, "freesound_pad", (p - 1) & 15)
        self._add_btn(c, bx_pl, py0 + 4, bx_pl + bw_pad, py0 + hdr_h - 3, "P%d" % (p + 1),
                      "#1e2330", pad_col, fam, fsmall, "freesound_audition_cur", p, outline=pad_col)
        self._add_btn(c, bx_pr, py0 + 4, bx_pr + bw_arr, py0 + hdr_h - 3, ">",
                      "#242836", "#e0e4f0", fam, fsmall, "freesound_pad", (p + 1) & 15)
        self._add_btn(c, bx_rev, py0 + 4, bx_rev + bw_rev, py0 + hdr_h - 3, "Revert",
                      "#3d2b18" if can_rev else "#1c1e26",
                      "#ffd43b" if can_rev else "#565a6a",
                      fam, fsmall, "freesound_revert" if can_rev else "freesound_nop", None,
                      outline="#ffd43b" if can_rev else "#323542")
        in_saved = (self.fs_mode == "saved")
        self._add_btn(c, bx_sav, py0 + 4, bx_sav + bw_sav, py0 + hdr_h - 3, "Saved",
                      "#1e3a4a" if in_saved else "#1c1e28",
                      "#74c0fc" if in_saved else "#a8aebf",
                      fam, fsmall, "freesound_saved", None,
                      outline="#4dabf7" if in_saved else "#343746")
        self._add_btn(c, bx_key, py0 + 4, bx_key + bw_key, py0 + hdr_h - 3, "Key",
                      "#1e453b" if has_key else "#4a2424",
                      "#63e6be" if has_key else "#ff8787",
                      fam, fsmall, "freesound_key", None,
                      outline="#38d9a9" if has_key else "#ff6b6b")
        self._add_btn(c, bx_cl, py0 + 4, ix1, py0 + hdr_h - 3, "Close",
                      "#2a2a34", "#f0f0f5", fam, fsmall, "freesound_close", None, outline="#444452")

        # Row 1: Search input box + Duration pill + Sort pill + Go + Clear
        y = py0 + hdr_h + 6
        s_h = max(24, fs * 2 + 4)
        bw_clr = max(34, int(iw * 0.08))
        bw_go = max(34, int(iw * 0.08))
        bw_sort = max(44, int(iw * 0.105))
        bw_dur = max(40, int(iw * 0.095))
        bx_clr = ix1 - bw_clr
        bx_go = bx_clr - bw_go - 4
        bx_sort = bx_go - bw_sort - 4
        bx_dur = bx_sort - bw_dur - 4
        sx1 = bx_dur - 4

        c.create_rectangle(ix0, y, sx1, y + s_h, fill="#12141c",
                           outline=COL_ACCENT if self.fs_query else "#3c4052", width=1)
        q_txt = self.fs_query if self.fs_query else ("Filter saved..." if in_saved else "Tap to search words...")
        q_col = "#f0f2f8" if self.fs_query else "#6c7084"
        c.create_text(ix0 + 8, y + s_h / 2, anchor="w",
                      text=_fit_text_line(q_txt, max(30.0, sx1 - ix0 - 14.0), fam, fsmall),
                      fill=q_col, font=(fam, fsmall))
        self.hit_boxes.append((ix0, y, sx1, y + s_h, "freesound_search_kb", None))

        dur_lbl = FREESOUND_DUR_FILTERS[self.fs_dur_idx % len(FREESOUND_DUR_FILTERS)][0]
        dur_on = (self.fs_dur_idx % len(FREESOUND_DUR_FILTERS)) != 0
        self._add_btn(c, bx_dur, y, bx_dur + bw_dur, y + s_h, dur_lbl,
                      "#1e3447" if dur_on else COL_PANEL,
                      "#74c0fc" if dur_on else "#a0a4b8", fam, fsmall, "freesound_dur", None,
                      outline="#4dabf7" if dur_on else "#3e4050")
        sort_lbl = FREESOUND_SORTS[self.fs_sort_idx % len(FREESOUND_SORTS)][0]
        sort_on = (self.fs_sort_idx % len(FREESOUND_SORTS)) != 0
        self._add_btn(c, bx_sort, y, bx_sort + bw_sort, y + s_h, sort_lbl,
                      "#2d2445" if sort_on else COL_PANEL,
                      "#d0bfff" if sort_on else "#a0a4b8", fam, fsmall, "freesound_sort", None,
                      outline="#b197fc" if sort_on else "#3e4050")
        self._add_btn(c, bx_go, y, bx_go + bw_go, y + s_h, "Go",
                      COL_ACCENT, "#000000", fam, fsmall, "freesound_go", None, outline=COL_ACCENT)
        self._add_btn(c, bx_clr, y, ix1, y + s_h, "Clr",
                      COL_PANEL, "#ff8787", fam, fsmall, "freesound_clear", None)
        y += s_h + 5

        # Row 2: Quick tag chips (2 rows x 6 chips)
        tag_rows = 2
        tag_cols = 6
        tag_h = max(18, ftiny + 10)
        tag_gap = 3
        tw = (iw - (tag_cols - 1) * tag_gap) / float(tag_cols)
        for ti, tag in enumerate(FREESOUND_TAGS[:tag_rows * tag_cols]):
            tr = ti // tag_cols
            tc = ti % tag_cols
            tx0 = ix0 + tc * (tw + tag_gap)
            ty0 = y + tr * (tag_h + tag_gap)
            sel_t = (tag in self.fs_tags)
            self._add_btn(c, tx0, ty0, tx0 + tw, ty0 + tag_h, tag,
                          "#1e453b" if sel_t else "#1c1e28",
                          "#63e6be" if sel_t else "#a8aebf",
                          fam, ftiny, "freesound_tag", tag,
                          outline="#38d9a9" if sel_t else "#343746")
        y += tag_rows * tag_h + (tag_rows - 1) * tag_gap + 6

        # Footer bar (reserved at bottom)
        ftr_h = max(22, fs * 2 + 2)
        ftr_y = py1 - ftr_h - 4
        list_h = max(60, ftr_y - y - 4)

        # Results list (up to FREESOUND_PAGE_SIZE rows)
        if not self.fs_results:
            msg = self.fs_status or ("Tap 'Key' to set API token, or 'Saved' for offline" if not has_key else "Tap Search or a Tag chip")
            c.create_rectangle(ix0, y, ix1, y + list_h, fill="#13151d", outline="#2b2e3c")
            show_rec = (bool(self.fs_recent) and has_key and not self.fs_busy and not in_saved and list_h >= 72)
            if show_rec:
                c.create_text((ix0 + ix1) / 2, y + max(16, list_h * 0.24), text=msg,
                              fill="#9ea4b8", font=(fam, fsmall))
                c.create_text(ix0 + 10, y + max(34, list_h * 0.44), anchor="w", text="Recent:",
                              fill="#74c0fc", font=(fam, ftiny, "bold"))
                rec_cols = 3
                rec_gap = 6
                rec_x0 = ix0 + 10
                rec_w = (iw - 20 - (rec_cols - 1) * rec_gap) / float(rec_cols)
                rec_h = max(20, min(28, int((list_h * 0.44) / 2) - 4))
                rec_y0 = y + max(44, list_h * 0.54)
                for rci, rq in enumerate(self.fs_recent[:6]):
                    rr = rci // rec_cols
                    rc_c = rci % rec_cols
                    rx0 = rec_x0 + rc_c * (rec_w + rec_gap)
                    ry0 = rec_y0 + rr * (rec_h + 4)
                    if ry0 + rec_h <= y + list_h - 4:
                        self._add_btn(c, rx0, ry0, rx0 + rec_w, ry0 + rec_h,
                                      _fit_text_line(rq, max(24.0, rec_w - 8.0), fam, ftiny),
                                      "#1d2332", "#a5d8ff", fam, ftiny, "freesound_recent", rq,
                                      outline="#339af0")
            else:
                c.create_text((ix0 + ix1) / 2, y + list_h / 2, text=msg,
                              fill="#ffd43b" if (not has_key and not in_saved) else "#9ea4b8", font=(fam, fsmall))
        else:
            n_rows = min(FREESOUND_PAGE_SIZE, len(self.fs_results))
            row_gap = 3
            rh = max(18.0, (list_h - (FREESOUND_PAGE_SIZE - 1) * row_gap) / float(FREESOUND_PAGE_SIZE))
            cur_loaded_id = self.fs_loaded_id.get(p)
            fdir = _freesound_dir()
            for ri in range(n_rows):
                item = self.fs_results[ri]
                ry0 = y + ri * (rh + row_gap)
                ry1 = ry0 + rh
                sid = item["id"]
                is_dl = (self.fs_dl_id == sid)
                is_cur = (cur_loaded_id == sid)
                is_sel = (ri == self.fs_sel)
                lp = item.get("local_path")
                if lp:
                    is_cached = os.path.isfile(lp)
                else:
                    fname = _freesound_sanitize_filename(sid, item.get("name"), item.get("ext", ".ogg"))
                    is_cached = os.path.isfile(os.path.join(fdir, fname))
                bg = "#1e3a32" if is_cur else ("#2a2840" if is_dl else ("#22293a" if is_sel else "#1c1e27"))
                out_c = "#38d9a9" if is_cur else ("#ffd43b" if is_dl else ("#66d9e8" if is_sel else "#343746"))
                c.create_rectangle(ix0, ry0, ix1, ry1, fill=bg, outline=out_c, width=2 if (is_sel or is_cur) else 1)

                badge_w = max(46, int(iw * 0.115))
                dur_w = max(32, int(iw * 0.075))
                bx_b = ix1 - badge_w - 4
                bx_d = bx_b - dur_w - 4

                # Left: sound name + rating/pack/tags metadata
                meta_parts = []
                rt = float(item.get("rating") or 0.0)
                if rt > 0.0:
                    meta_parts.append("★%.1f" % rt)
                if item.get("pack_id"):
                    meta_parts.append("[Pack]")
                tags_s = ", ".join(item.get("tags") or ())
                if tags_s:
                    meta_parts.append(tags_s)
                meta_line = "  ".join(meta_parts)
                dur_v = float(item.get("duration") or 0.0)
                dur_s = ("%.1fs" % dur_v) if dur_v > 0.0 else ""
                name_w = max(50.0, bx_d - ix0 - 12.0)
                pref = "▸ " if is_sel else ""
                if rh >= 28 and meta_line:
                    c.create_text(ix0 + 6, ry0 + rh * 0.34, anchor="w",
                                  text=_fit_text_line(pref + item["name"], name_w, fam, fsmall),
                                  fill="#ffffff" if (is_cur or is_sel) else "#edf0f7", font=(fam, fsmall, "bold"))
                    c.create_text(ix0 + 6, ry0 + rh * 0.74, anchor="w",
                                  text=_fit_text_line(meta_line, name_w, fam, ftiny),
                                  fill="#8c92a6", font=(fam, ftiny))
                else:
                    disp = ("%s%s  [%s]" % (pref, item["name"], meta_line)) if meta_line else (pref + item["name"])
                    c.create_text(ix0 + 6, (ry0 + ry1) * 0.5, anchor="w",
                                  text=_fit_text_line(disp, name_w, fam, fsmall),
                                  fill="#ffffff" if (is_cur or is_sel) else "#edf0f7", font=(fam, fsmall))

                if dur_s:
                    c.create_text(bx_d + dur_w, (ry0 + ry1) * 0.5, anchor="e", text=dur_s,
                                  fill="#9aa0b4", font=(fam, ftiny))
                b_txt = "DL..." if is_dl else ("Loaded" if is_cur else ("Cached" if is_cached else "Load"))
                b_col = "#ffd43b" if is_dl else ("#63e6be" if is_cur else ("#74c0fc" if is_cached else "#cfd4e2"))
                c.create_text(ix1 - 6, (ry0 + ry1) * 0.5, anchor="e", text=b_txt,
                              fill=b_col, font=(fam, ftiny, "bold"))
                self.hit_boxes.append((ix0, ry0, ix1, ry1, "freesound_pick", (ri, item)))

        # Footer: status + Sim / Pack / Rnd + Prev / Next
        bw_pg = max(32, int(iw * 0.085))
        bw_rnd = max(34, int(iw * 0.08))
        bw_pck = max(38, int(iw * 0.09))
        bw_sim = max(34, int(iw * 0.08))
        bx_nx = ix1 - bw_pg
        bx_pv = bx_nx - bw_pg - 4
        bx_rnd = bx_pv - bw_rnd - 4
        bx_pck = bx_rnd - bw_pck - 4
        bx_sim = bx_pck - bw_sim - 4
        st_w = max(40.0, bx_sim - ix0 - 6.0)
        st_txt = self.fs_status
        if self.fs_results and not self.fs_busy and self.fs_dl_id is None:
            st_txt = "%d sounds  •  P%d/%d" % (self.fs_total_count, self.fs_page, self.fs_total_pages)
        c.create_text(ix0 + 2, ftr_y + ftr_h / 2, anchor="w",
                      text=_fit_text_line(st_txt, st_w, fam, ftiny),
                      fill="#74c0fc" if self.fs_busy else "#a0a6ba", font=(fam, ftiny))

        sel_item = self.fs_results[self.fs_sel] if (0 <= self.fs_sel < len(self.fs_results)) else None
        can_sim = (sel_item is not None and int(sel_item.get("id") or 0) > 0 and has_key and not self.fs_busy)
        can_pck = (sel_item is not None and bool(sel_item.get("pack_id")) and has_key and not self.fs_busy)
        can_rnd = (self.fs_total_pages > 1 and not self.fs_busy)
        can_prev = (self.fs_page > 1 and not self.fs_busy)
        can_next = (self.fs_page < self.fs_total_pages and not self.fs_busy)

        self._add_btn(c, bx_sim, ftr_y, bx_sim + bw_sim, ftr_y + ftr_h, "Sim",
                      "#1e3d38" if can_sim else "#181a22",
                      "#63e6be" if can_sim else "#4e5260",
                      fam, ftiny, "freesound_similar" if can_sim else "freesound_nop", sel_item,
                      outline="#38d9a9" if can_sim else "#2b2e3a")
        self._add_btn(c, bx_pck, ftr_y, bx_pck + bw_pck, ftr_y + ftr_h, "Pack",
                      "#1e3447" if can_pck else "#181a22",
                      "#74c0fc" if can_pck else "#4e5260",
                      fam, ftiny, "freesound_pack" if can_pck else "freesound_nop", sel_item,
                      outline="#4dabf7" if can_pck else "#2b2e3a")
        self._add_btn(c, bx_rnd, ftr_y, bx_rnd + bw_rnd, ftr_y + ftr_h, "Rnd",
                      "#332844" if can_rnd else "#181a22",
                      "#d0bfff" if can_rnd else "#4e5260",
                      fam, ftiny, "freesound_random" if can_rnd else "freesound_nop", None,
                      outline="#b197fc" if can_rnd else "#2b2e3a")
        lbl_pv = "Prev" if bw_pg >= 44 else "<"
        lbl_nx = "Next" if bw_pg >= 44 else ">"
        self._add_btn(c, bx_pv, ftr_y, bx_pv + bw_pg, ftr_y + ftr_h, lbl_pv,
                      COL_PANEL if can_prev else "#181a22",
                      "#e0e4f0" if can_prev else "#4e5260",
                      fam, fsmall, "freesound_page" if can_prev else "freesound_nop", -1)
        self._add_btn(c, bx_nx, ftr_y, ix1, ftr_y + ftr_h, lbl_nx,
                      COL_PANEL if can_next else "#181a22",
                      "#e0e4f0" if can_next else "#4e5260",
                      fam, fsmall, "freesound_page" if can_next else "freesound_nop", 1)

        self.hit_boxes.append((px0, py0, px1, py1, "freesound_nop", None))
        self.hit_boxes.append((0, 0, w, h, "freesound_close", None))

    def _draw_notes_popup(self, c, w, h, top_h, fam, fs):
        self.hit_boxes = []
        sel_p = self.sel_pad
        active_row = (sel_p >> 2) & 3
        row_col = ROW_COLORS[active_row]
        learn = self.shm_hdr[5] if self.shm_hdr else int(round(self._zval("learn", 0)))
        sel_note = self._get_pad_note(sel_p)
        fsmall = max(7, fs - 1)
        ftiny = max(6, fs - 2)

        mx = max(6, int(w * 0.02))
        my = top_h + 4
        px0, py0, px1, py1 = mx, my, w - mx, h - 4

        # Dimmed backdrop + modal card
        c.create_rectangle(0, top_h, w, h, fill="#0b0b0f", stipple="gray50", outline="")
        c.create_rectangle(px0, py0, px1, py1, fill=COL_BG,
                           outline=COL_REC if learn else row_col, width=2)

        pad_i = 7
        ix0, ix1 = px0 + pad_i, px1 - pad_i
        iw = max(120, ix1 - ix0)

        # Header bar: status title + Learn + Reset (Def) + Close
        hdr_h = max(28, fs * 2 + 8)
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + hdr_h, fill=COL_PANEL, outline="")
        c.create_rectangle(px0 + 1, py0 + 1, px1 - 1, py0 + 4,
                           fill=COL_REC if learn else row_col, width=0)
        if learn:
            title_txt = "Hit MIDI pad for P%d..." % (sel_p + 1)
            title_col = "#ff8787"
        else:
            title_txt = "Pad Notes  •  P%d: %s" % (sel_p + 1, note_name(sel_note))
            title_col = row_col
        c.create_text(ix0 + 2, py0 + hdr_h / 2 + 1, anchor="w",
                      text=title_txt, fill=title_col, font=(fam, fs, "bold"))

        bw_close = max(46, int(iw * 0.12))
        bw_rst = max(44, int(iw * 0.11))
        bw_lrn = max(62, int(iw * 0.17))
        bx_close = ix1 - bw_close
        bx_rst = bx_close - bw_rst - 4
        bx_lrn = bx_rst - bw_lrn - 4

        self._add_btn(c, bx_lrn, py0 + 4, bx_lrn + bw_lrn, py0 + hdr_h - 3,
                      "Learn ON" if learn else "Learn",
                      COL_REC if learn else "#251c22",
                      "#ffffff" if learn else "#ff8787",
                      fam, fsmall, "notes_learn", 1 - learn,
                      outline="#ffffff" if learn else COL_REC)
        confirming = time.monotonic() < self.notes_reset_confirm_until
        self._add_btn(c, bx_rst, py0 + 4, bx_rst + bw_rst, py0 + hdr_h - 3,
                      "Sure?" if confirming else "Def",
                      "#e67700" if confirming else COL_PANEL,
                      "#000000" if confirming else "#ffd43b",
                      fam, fsmall, "notes_reset", None,
                      outline="#ffd43b" if confirming else "#444452")
        self._add_btn(c, bx_close, py0 + 4, ix1, py0 + hdr_h - 3, "Close",
                      "#2a2a34", "#f0f0f5", fam, fsmall, "notes_close", None,
                      outline="#444452")

        # Body: Row selector column (left) + 4x4 Pad Note grid (right)
        body_y = py0 + hdr_h + 5
        body_h = max(132, py1 - body_y - 5)
        row_w = max(36, int(iw * 0.105))
        grid_x0 = ix0 + row_w + 5
        grid_w = max(120, ix1 - grid_x0)
        cw = grid_w / 4.0
        ch = body_h / 4.0

        # Active row highlight frame spanning row selector + 4 pads (shows encoder mapping)
        ar_ui = 3 - active_row
        ary0 = body_y + ar_ui * ch
        ary1 = ary0 + ch
        c.create_rectangle(ix0 - 2, ary0, ix1 + 2, ary1,
                           fill="#1b2130", outline=row_col, width=1)

        # Left column: 4 Row buttons (R4 top .. R1 bottom)
        for row_hw in range(4):
            row_ui = 3 - row_hw
            ry0 = body_y + row_ui * ch + 2
            ry1 = body_y + (row_ui + 1) * ch - 2
            r_col = ROW_COLORS[row_hw]
            is_act = (row_hw == active_row)
            c.create_rectangle(ix0, ry0, ix0 + row_w, ry1,
                               fill=r_col if is_act else COL_PANEL,
                               outline="#ffffff" if is_act else "#3e3e4a",
                               width=2 if is_act else 1)
            if not is_act:
                c.create_rectangle(ix0 + 1, ry0 + 1, ix0 + 4, ry1 - 1, fill=r_col, width=0)
            rmid = (ry0 + ry1) / 2.0
            if ch >= 42:
                c.create_text(ix0 + row_w / 2, rmid - fs * 0.55,
                              text="R%d" % (row_hw + 1),
                              fill="#000000" if is_act else "#f0f0f5",
                              font=(fam, fsmall, "bold"))
                c.create_text(ix0 + row_w / 2, rmid + fs * 0.65,
                              text="%d-%d" % (row_hw * 4 + 1, row_hw * 4 + 4),
                              fill="#141418" if is_act else "#9090a4",
                              font=(fam, ftiny))
            else:
                c.create_text(ix0 + row_w / 2, rmid,
                              text="R%d" % (row_hw + 1),
                              fill="#000000" if is_act else "#f0f0f5",
                              font=(fam, fsmall, "bold"))
            self.hit_boxes.append((ix0, ry0, ix0 + row_w, ry1, "notes_row", row_hw))

        # Right 4x4 Grid: 16 Pads (bottom row = Pads 1..4, top row = Pads 13..16)
        for p in range(EP_PADS):
            col_i = p % 4
            row_hw = p // 4
            row_ui = 3 - row_hw
            gx0 = grid_x0 + col_i * cw + 2
            gy0 = body_y + row_ui * ch + 2
            gx1 = grid_x0 + (col_i + 1) * cw - 2
            gy1 = body_y + (row_ui + 1) * ch - 2

            is_sel = (p == sel_p)
            is_ar = (row_hw == active_row)
            mn = self._get_pad_note(p)
            lvl = self._mon("out_pad_lvl%d" % (p + 1), 0.0)
            accent = ROW_COLORS[row_hw]

            if is_sel and learn:
                bg = "#4a1c24"
                out_c = COL_REC
                out_w = 2
            elif is_sel:
                bg = COL_PAD_SEL
                out_c = "#ffffff"
                out_w = 2
            elif lvl > 0.05:
                bg = "#3b4866"
                out_c = accent if is_ar else "#6c7a9c"
                out_w = 1
            elif is_ar:
                bg = "#252b3b"
                out_c = accent
                out_w = 1
            else:
                bg = COL_PAD
                out_c = "#3a3a46"
                out_w = 1

            c.create_rectangle(gx0, gy0, gx1, gy1, fill=bg, outline=out_c, width=out_w)
            c.create_rectangle(gx0 + 1, gy0 + 1, gx1 - 1, gy0 + 4,
                               fill=COL_REC if (is_sel and learn) else accent, width=0)

            if lvl > 0.02:
                bar_w = max(2, int((gx1 - gx0 - 4) * min(lvl, 1.0)))
                c.create_rectangle(gx0 + 2, gy1 - 4, gx0 + 2 + bar_w, gy1 - 1, fill="#ffd43b", width=0)

            # Top-left: Pad number; Top-right: Encoder badge (E1..E4) or LRN
            c.create_text(gx0 + 4, gy0 + 6, anchor="nw", text="P%d" % (p + 1),
                          fill="#c0c4d4" if is_ar else "#88889a", font=(fam, ftiny))
            if is_sel and learn:
                c.create_text(gx1 - 4, gy0 + 6, anchor="ne", text="LRN",
                              fill="#ff8787", font=(fam, ftiny, "bold"))
            elif is_ar:
                c.create_text(gx1 - 4, gy0 + 6, anchor="ne", text="E%d" % (col_i + 1),
                              fill=accent, font=(fam, ftiny, "bold"))

            # Center: Note name + MIDI number
            note_txt = ("%s (%d)" % (note_short(mn), mn)) if cw >= 92 else ("%s %d" % (note_short(mn), mn))
            cy = (gy0 + gy1) / 2.0 + (0 if ch < 50 else -2)
            c.create_text((gx0 + gx1) / 2.0, cy, text=note_txt,
                          fill="#ffffff" if (is_sel or is_ar) else "#e0e0ea",
                          font=(fam, fs if cw >= 86 else fsmall, "bold"))

            # Bottom: fitted sample name
            if ch >= 48:
                sname, _ = _wrap_pad_label(self._pad_path(p), p, max(20.0, gx1 - gx0 - 8.0), fam, ftiny, max_lines=1)
                c.create_text((gx0 + gx1) / 2.0, gy1 - max(9, ftiny + 3),
                              text=sname,
                              fill="#b8c0d4" if is_sel else "#8c90a4",
                              font=(fam, ftiny))

            self.hit_boxes.append((gx0, gy0, gx1, gy1, "notes_pad", p))

        # Absorb taps inside popup background; tapping outside closes popup
        self.hit_boxes.append((px0, py0, px1, py1, "notes_nop", None))
        self.hit_boxes.append((0, 0, w, h, "notes_close", None))

    # ---------- Touch Interaction ----------

    def _on_press(self, event):
        if event is None:
            return
        x, y = event.x, event.y
        now = time.monotonic()

        for x0, y0, x1, y1, action, arg in self.hit_boxes:
            if not (x0 <= x <= x1 and y0 <= y <= y1):
                continue

            if action == "tab":
                prev_tab = self.tab
                self._release_momentary_fx()
                self._cancel_choke_hold()
                self.tab = arg
                self.copy_src = -1
                self.copy_from_dst = None
                self._close_slicer()
                self.lfo_popup = None
                self.seq_tools_popup = False
                self.folder_popup = False
                self._cancel_step_hold()
                self._cancel_wave_hold()
                self.step_popup = None
                self.step_popup_vals = None
                self.step_drag_override = None
                self.sample_popup = None
                self.sample_popup_vals = None
                self._close_notes_popup(restore_group=False)
                self.reset_confirm_until = 0.0
                if arg == 0 and prev_tab == 0:
                    cur_g = self.last_group if self.last_group is not None else PLAY_GROUPS[0]
                    nxt = (PLAY_GROUPS.index(cur_g) + 1) % len(PLAY_GROUPS) if cur_g in PLAY_GROUPS else 0
                    self._select_group(PLAY_GROUPS[nxt])
                else:
                    self._select_page(arg)
                self.refresh_gui()
                return

            if action == "play_group":
                self._select_group(arg)
                self.refresh_gui()
                return

            if action == "choke_grp":
                self._cancel_choke_hold()
                self.drag_info = ("choke_hold", arg, now, 0)
                try:
                    self._choke_hold_after = self.after(350, lambda g=arg: self._on_choke_hold_timeout(g))
                except Exception:
                    self._choke_hold_after = None
                return

            if action == "choke_all_on":
                self._cancel_choke_hold()
                self._set_choke_masks(mute_mask=0, solo_mask=0)
                self._toast("All Choke Groups On", secs=1.4)
                self.refresh_gui()
                return

            if action == "set_repeat_div":
                self._set_repeat_div_ctl(arg)
                self.refresh_gui()
                return

            if action == "set_play_mode":
                self._set_play_mode_ctl(arg)
                self.refresh_gui()
                return

            if action == "xy_mode_toggle":
                self.xy_hold_mode = not self.xy_hold_mode
                if not self.xy_hold_mode:
                    self._send_perf_xy(0, 20, persistent=False)
                self.refresh_gui()
                return

            if action == "perf_xy":
                px0, py0, px1, py1 = arg
                if self.xy_hold_mode and self.last_tap[0] == "perf_xy" and (now - self.last_tap[1]) < 0.35:
                    self.last_tap = (None, 0.0)
                    self._send_perf_xy(0, 20, persistent=False)
                    self.refresh_gui()
                    return
                self.last_tap = ("perf_xy", now)
                fv, rv = self._apply_perf_xy(px0, py0, px1, py1, x, y)
                self.drag_info = ("perf_xy", [px0, py0, px1, py1, fv, rv], y, 0)
                self.refresh_gui()
                return

            if action == "perf_fx_hold":
                self.perf_fx_local = arg
                self._set_perf_fx_ctl(arg)
                self.drag_info = ("perf_fx_hold", arg, now, 0)
                self.refresh_gui()
                return

            if action == "perf_break_hold":
                self._set_perf_break_ctl(True)
                self.drag_info = ("perf_break_hold", None, now, 0)
                self.refresh_gui()
                return

            if action == "perf_throw_hold":
                self._set_perf_throw_ctl(True)
                self.drag_info = ("perf_throw_hold", None, now, 0)
                self.refresh_gui()
                return

            if action == "cycle_play_mode":
                self._set_play_mode_ctl(arg)
                nm = ("Normal Pads", "Chromatic (P%d)" % (self.sel_pad + 1),
                      "16 Levels: Velocity", "16 Levels: Filter")[arg % 4]
                self._toast(nm, secs=1.8)
                self.refresh_gui()
                return

            if action == "cycle_repeat_div":
                self._set_repeat_div_ctl(arg)
                nm = ("Note Repeat Off", "Repeat 1/8", "Repeat 1/16", "Repeat 1/16T", "Repeat 1/32")[arg % 5]
                self._toast(nm, secs=1.8)
                self.refresh_gui()
                return

            if action == "pad":
                self._set_local_sel_pad(arg)
                self._send_cmd(CMD_TRIG_PAD, b=arg, val=110)
                self._send_cmd(CMD_SET_MOD_AMT, a=5, b=arg, c=9, val=110)
                self.last_synced_pad = -1
                self.drag_info = ("pad_hold", arg, now, 0)
                self.refresh_gui()
                return

            if action == "pad_16lvl":
                self._send_cmd(CMD_SET_MOD_AMT, a=6, b=arg, c=9, val=110)
                self.drag_info = ("pad_16lvl_hold", arg, now, 0)
                self.refresh_gui()
                return

            if action == "sample_step":
                p_i, delta = arg
                self._sample_step(p_i, delta)
                self.refresh_gui()
                return

            if action == "load":
                self.copy_from_dst = None
                self._open_file_selector(arg)
                return

            if action == "pad_copy_from_start":
                self.copy_from_dst = arg
                self._toast("Tap source pad to copy into P%d" % (arg + 1), secs=2.5)
                self.refresh_gui()
                return

            if action == "pad_copy_from_cancel":
                self.copy_from_dst = None
                self.refresh_gui()
                return

            if action == "pad_copy_from_pick":
                src_p, dst_p = arg
                self.copy_from_dst = None
                if src_p != dst_p:
                    src_path = self._pad_path(src_p)
                    self._send_cmd(CMD_SET_MOD_AMT, a=5, b=src_p, c=7, val=dst_p)
                    self._zset("sample%d" % (dst_p + 1), src_path if src_path else "_")
                    if self.pads_data and 0 <= src_p < len(self.pads_data) and 0 <= dst_p < len(self.pads_data):
                        keep_note = self.pads_data[dst_p][15]
                        copied = list(self.pads_data[src_p])
                        copied[15] = keep_note
                        self.pads_data[dst_p] = tuple(copied)
                    if self.pad_peaks[src_p] is not None:
                        self.pad_peaks[dst_p] = self.pad_peaks[src_p]
                    self.last_synced_pad = -1
                    self._toast("Copied P%d -> P%d" % (src_p + 1, dst_p + 1), secs=2.0)
                self.refresh_gui()
                return

            if action == "slicer_open":
                self._open_slicer(arg)
                self.refresh_gui()
                return

            if action == "slicer_nop":
                return

            if action == "slicer_close":
                self._close_slicer()
                self.refresh_gui()
                return

            if action == "slicer_load":
                self._open_file_selector(arg)
                return

            if action == "slicer_play":
                self._slicer_audition(arg, self.slicer_sel)
                return

            if action == "slicer_zoom":
                if arg == 0:
                    self._slicer_set_zoom(1.0)
                elif arg > 0:
                    self._slicer_set_zoom(self.slicer_zoom * 2.0)
                else:
                    self._slicer_set_zoom(self.slicer_zoom * 0.5)
                self.refresh_gui()
                return

            if action == "slicer_nav":
                p_i, delta = arg
                slices = self._slicer_slices()
                if slices:
                    self.slicer_sel = (self.slicer_sel + delta) % len(slices)
                    sp, ep = slices[self.slicer_sel]
                    self._slicer_ensure_visible(0.5 * (sp + ep))
                    self._slicer_audition(p_i, self.slicer_sel)
                self.refresh_gui()
                return

            if action == "slicer_pan":
                wx0, wx1 = arg
                ww = max(1.0, wx1 - wx0)
                pct = max(0.0, min(100.0, (x - wx0) * 100.0 / ww))
                span = 100.0 / max(1.0, float(self.slicer_zoom))
                self.slicer_view_start = max(0.0, min(100.0 - span, pct - 0.5 * span))
                self.drag_info = ("slicer_pan", [wx0, wx1], y, 0)
                self.refresh_gui()
                return

            if action == "slicer_wave":
                if len(arg) >= 7:
                    p_i, wx0, wx1, v0, v1, wy0, wy1 = arg[:7]
                    handle_zone = (y <= wy0 + 30) or (y >= wy1 - 26)
                else:
                    p_i, wx0, wx1, v0, v1 = arg[:5]
                    handle_zone = True
                ww = max(1.0, wx1 - wx0)
                vspan = max(0.1, v1 - v0)
                pts = self.slicer_points
                best_mi = -1
                if handle_zone:
                    best_dist = 26.0
                    for mi in range(len(pts)):
                        mpct = pts[mi]
                        if mpct < v0 - 1.0 or mpct > v1 + 1.0:
                            continue
                        mx = wx0 + ((mpct - v0) / vspan) * ww
                        d = abs(x - mx)
                        if d < best_dist:
                            best_dist = d
                            best_mi = mi
                if best_mi >= 0:
                    self.slicer_drag_mi = best_mi
                    self.slicer_sel = min(best_mi, max(0, len(pts) - 2))
                    self.drag_info = ("slicer_marker", [p_i, best_mi, wx0, wx1, v0, v1], y, 0)
                    self.refresh_gui()
                else:
                    anchor_frac = max(0.0, min(1.0, (x - wx0) / ww))
                    anchor_pct = max(0.0, min(100.0, v0 + anchor_frac * vspan))
                    self.drag_info = (
                        "slicer_gesture",
                        [p_i, wx0, wx1, x, y, float(self.slicer_zoom), anchor_pct, anchor_frac, False],
                        y,
                        now,
                    )
                return

            if action == "slicer_mode":
                p_i, sx0, sx1 = arg
                t = max(0.0, min(0.9999, (x - sx0) / max(1.0, sx1 - sx0)))
                self.slice_mode = int(t * 4)
                self._slicer_recompute(p_i)
                self.refresh_gui()
                return

            if action == "slicer_sens":
                p_i, sx0, sx1 = arg
                t = max(0.0, min(1.0, (x - sx0) / max(1.0, sx1 - sx0)))
                nv = int(round(t * 20.0)) * 5
                self.slice_sens = nv
                self._slicer_recompute(p_i)
                self.drag_info = ("slicer_sens", [p_i, sx0, sx1, nv], y, 0)
                self.refresh_gui()
                return

            if action == "slicer_add":
                self._slicer_add_marker()
                self.refresh_gui()
                return

            if action == "slicer_del":
                self._slicer_del_marker()
                self.refresh_gui()
                return

            if action == "slicer_from_toggle":
                self.slice_from_p1 = not self.slice_from_p1
                self.refresh_gui()
                return

            if action == "slicer_choke_cycle":
                self.slicer_choke_grp = (self.slicer_choke_grp + 1) % 5
                self.refresh_gui()
                return

            if action == "slicer_apply_all":
                self._slicer_apply_all(arg)
                self._close_slicer()
                self.refresh_gui()
                return

            if action == "slicer_assign_pad":
                src_p, dst_p = arg
                if self._slicer_write_slice_to_pad(src_p, self.slicer_sel, dst_p):
                    self._send_cmd(CMD_TRIG_PAD, b=dst_p, val=110)
                    self._toast("Slice %d -> Pad %d" % (self.slicer_sel + 1, dst_p + 1), secs=1.8)
                self.refresh_gui()
                return

            if action == "wave_trim_lock_toggle":
                self.wave_trim_locked = not self.wave_trim_locked
                self.wave_drag_which = None
                self.refresh_gui()
                return

            if action == "wave_zoom_reset":
                self.wave_zoom = 1.0
                self.wave_view_start = 0.0
                self.refresh_gui()
                return

            if action == "wave_trim":
                if len(arg) >= 9:
                    pad_i, st_pct, en_pct, wx0, wx1, v0, v1, wy0, wy1 = arg[:9]
                    handle_zone = (y <= wy0 + 26) or (y >= wy1 - 24)
                else:
                    pad_i, st_pct, en_pct, wx0, wx1 = arg[:5]
                    v0, v1 = 0.0, 100.0
                    handle_zone = True
                ww = max(1.0, wx1 - wx0)
                vspan = max(0.1, v1 - v0)
                self._cancel_wave_hold()
                grabbed = None
                if not self.wave_trim_locked and handle_zone:
                    sx = wx0 + ((st_pct - v0) / vspan) * ww
                    ex = wx0 + ((en_pct - v0) / vspan) * ww
                    ds = abs(x - sx) if (v0 - 1.0 <= st_pct <= v1 + 1.0) else 9999.0
                    de = abs(x - ex) if (v0 - 1.0 <= en_pct <= v1 + 1.0) else 9999.0
                    if min(ds, de) <= 26.0:
                        grabbed = "start" if ds <= de else "end"
                if grabbed is not None:
                    self.wave_drag_which = grabbed
                    cur_v = st_pct if grabbed == "start" else en_pct
                    self.drag_info = ("wave_trim", [pad_i, grabbed, wx0, wx1, v0, v1, cur_v], y, 0)
                    self.refresh_gui()
                else:
                    anchor_frac = max(0.0, min(1.0, (x - wx0) / ww))
                    anchor_pct = max(0.0, min(100.0, v0 + anchor_frac * vspan))
                    self.drag_info = (
                        "wave_hold",
                        [pad_i, wx0, wx1, x, y, float(self.wave_zoom), anchor_pct, anchor_frac, False],
                        now,
                        0,
                    )
                    try:
                        self._wave_hold_after = self.after(380, lambda pi=pad_i: self._on_wave_hold_timeout(pi))
                    except Exception:
                        self._wave_hold_after = None
                return

            if action == "sample_popup_tab":
                self.sample_popup_tab = arg
                self.refresh_gui()
                return

            if action == "sample_popup_nop":
                return

            if action == "sample_popup_close":
                self.sample_popup = None
                self.sample_popup_vals = None
                self.refresh_gui()
                return

            if action == "sample_popup_play":
                self._send_cmd(CMD_TRIG_PAD, b=arg, val=110)
                return

            if action == "sample_popup_load":
                self.sample_popup = None
                self.sample_popup_vals = None
                self._open_file_selector(arg)
                self.refresh_gui()
                return

            if action == "sample_popup_fs":
                self.sample_popup = None
                self.sample_popup_vals = None
                self._fs_open(arg)
                return

            if action == "sample_slider":
                sym, vmin, vmax, step, bip, sx0, sx1 = arg
                tap_key = ("sample_slider", sym)
                if bip and self.last_tap[0] == tap_key and (now - self.last_tap[1]) < 0.35:
                    self._apply_sample_val(sym, 0.0)
                    self.last_tap = (None, 0.0)
                    self.refresh_gui()
                    return
                self.last_tap = (tap_key, now)
                nv = self._apply_sample_slider(sym, vmin, vmax, step, sx0, sx1, x)
                self.drag_info = ("sample_slider", [sym, vmin, vmax, step, sx0, sx1, nv], y, 0)
                self.refresh_gui()
                return

            if action == "sample_mode_slider":
                mx0, mx1, gate_on = arg
                t = max(0.0, min(0.9999, (x - mx0) / max(1.0, mx1 - mx0)))
                bm = int(t * 3)
                nv = _encode_pad_mode(bm, gate_on)
                self._apply_sample_val("pad_mode", nv)
                self.drag_info = ("sample_mode_slider", [mx0, mx1, bm, gate_on], y, 0)
                self.refresh_gui()
                return

            if action == "sample_gate_toggle":
                base_m, gate_on = arg
                nv = _encode_pad_mode(base_m, not gate_on)
                self._apply_sample_val("pad_mode", nv)
                self.refresh_gui()
                return

            if action == "sample_choke_slider":
                kx0, kx1 = arg
                nv = self._apply_sample_seg("pad_choke", 5, kx0, kx1, x)
                self.drag_info = ("sample_choke_slider", [kx0, kx1, nv], y, 0)
                self.refresh_gui()
                return

            if action == "slice_mode":
                sx0, sx1 = arg
                t = max(0.0, min(0.9999, (x - sx0) / max(1.0, sx1 - sx0)))
                self.slice_mode = int(t * 4)
                self.refresh_gui()
                return

            if action == "slice_sens":
                sx0, sx1 = arg
                t = max(0.0, min(1.0, (x - sx0) / max(1.0, sx1 - sx0)))
                nv = int(round(t * 20.0)) * 5
                self.slice_sens = nv
                self.drag_info = ("slice_sens", [sx0, sx1, nv], y, 0)
                self.refresh_gui()
                return

            if action == "slice_from_toggle":
                self.slice_from_p1 = not self.slice_from_p1
                self.refresh_gui()
                return

            if action == "slice_choke_toggle":
                self.slice_choke = not self.slice_choke
                self.refresh_gui()
                return

            if action == "slice_apply":
                self._apply_auto_slice(arg)
                self.sample_popup = None
                self.sample_popup_vals = None
                self.refresh_gui()
                return

            if action == "pad_link_mode":
                p_i, nmode = arg
                self._send_cmd(CMD_SET_MOD_AMT, a=5, b=p_i, c=3, val=nmode)
                self._local_set_pad_field(p_i, 39, int(nmode))
                self.refresh_gui()
                return

            if action == "pad_link_target":
                p_i, lx0, lx1 = arg
                tgt = self._apply_pad_link_target(p_i, lx0, lx1, x)
                self.drag_info = ("pad_link_target", [p_i, lx0, lx1, tgt], y, 0)
                self.refresh_gui()
                return

            if action == "pad_tool_op_toggle":
                self.pad_tool_op = 1 - self.pad_tool_op
                self.refresh_gui()
                return

            if action == "pad_copy_swap_dst":
                src_p, dst_p = arg
                if dst_p != src_p:
                    src_path = self._pad_path(src_p)
                    dst_path = self._pad_path(dst_p)
                    if self.pad_tool_op == 0:
                        self._send_cmd(CMD_SET_MOD_AMT, a=5, b=src_p, c=7, val=dst_p)
                        self._zset("sample%d" % (dst_p + 1), src_path if src_path else "_")
                        self._toast("Copied P%d -> P%d" % (src_p + 1, dst_p + 1), secs=2.0)
                    else:
                        self._send_cmd(CMD_SET_MOD_AMT, a=5, b=src_p, c=8, val=dst_p)
                        self._zset("sample%d" % (src_p + 1), dst_path if dst_path else "_")
                        self._zset("sample%d" % (dst_p + 1), src_path if src_path else "_")
                        self._toast("Swapped P%d <-> P%d" % (src_p + 1, dst_p + 1), secs=2.0)
                    self.last_synced_pad = -1
                    self.sample_popup = None
                    self.sample_popup_vals = None
                    self.refresh_gui()
                return

            if action == "mute":
                mask = int(round(self._zval("mute_mask", 0)))
                self._zset("mute_mask", mask ^ (1 << arg))
                self.refresh_gui()
                return

            if action == "solo":
                mask = int(round(self._zval("solo_mask", 0)))
                self._zset("solo_mask", mask ^ (1 << arg))
                self.refresh_gui()
                return

            if action == "follow":
                fv = 1 if arg else 0
                self._zset("follow", fv)
                if self.shm_hdr and len(self.shm_hdr) > 4:
                    h = list(self.shm_hdr)
                    h[4] = fv
                    self.shm_hdr = tuple(h)
                self.refresh_gui()
                return

            if action == "scene":
                self.drag_info = ("scene_hold", arg, now, 0)
                return

            if action == "seq_scene":
                if self.copy_src >= 0:
                    if arg != self.copy_src:
                        self._send_cmd(CMD_COPY_SCENE, a=self.copy_src, b=arg)
                    self.copy_src = -1
                    self.refresh_gui()
                else:
                    self.drag_info = ("scene_hold", arg, now, 0)
                return

            if action == "seq_tools_open":
                self.seq_tools_popup = True
                self.refresh_gui()
                return

            if action == "seq_tools_nop":
                return

            if action == "seq_tools_close":
                self.seq_tools_popup = False
                self.refresh_gui()
                return

            if action == "seq_undo":
                self._send_cmd(CMD_SET_MOD_AMT, a=6, c=4, val=0)
                self._toast("Undo applied", secs=1.8)
                self.refresh_gui()
                return

            if action == "euclid_hits":
                p_i, plen, ex0, ex1 = arg
                self.drag_info = ("euclid_hits", [p_i, plen, ex0, ex1, -1], y, 0)
                self._apply_euclid_hits(p_i, plen, ex0, ex1, x)
                self.refresh_gui()
                return

            if action == "euclid_rot":
                p_i, plen, rx0, rx1 = arg
                self.drag_info = ("euclid_rot", [p_i, plen, rx0, rx1, -1], y, 0)
                self._apply_euclid_rot(p_i, plen, rx0, rx1, x)
                self.refresh_gui()
                return

            if action == "seq_rotate":
                p_i, direction = arg
                self._send_cmd(CMD_SET_MOD_AMT, a=7, b=p_i, c=0, val=0xFF if direction > 0 else 0xFE)
                self.refresh_gui()
                return

            if action == "seq_metro":
                self._send_cmd(CMD_SET_MOD_AMT, a=6, c=2, val=arg)
                self.refresh_gui()
                return

            if action == "seq_countin":
                self._send_cmd(CMD_SET_MOD_AMT, a=6, c=3, val=arg)
                self.refresh_gui()
                return

            if action == "chain_toggle":
                self._send_cmd(CMD_SET_MOD_AMT, a=6, c=6, val=arg)
                self.refresh_gui()
                return

            if action == "chain_len_slider":
                cx0, cx1 = arg
                self.drag_info = ("chain_len_slider", [cx0, cx1, -1], y, 0)
                self._apply_chain_len(cx0, cx1, x)
                self.refresh_gui()
                return

            if action == "chain_slot":
                slot_i, nsc = arg
                self._send_cmd(CMD_SET_MOD_AMT, a=6, b=slot_i, c=8, val=nsc)
                self.refresh_gui()
                return

            if action == "seq_play":
                self._send_cmd(CMD_SET_MOD_AMT, a=6, c=17, val=arg)
                self._zset("seq_mode", arg)
                self.refresh_gui()
                return

            if action == "seq_rec":
                self._send_cmd(CMD_SET_MOD_AMT, a=6, c=17, val=arg)
                self._zset("seq_mode", arg)
                self.refresh_gui()
                return

            if action == "seq_copy":
                self.copy_src = -1 if self.copy_src >= 0 else arg
                self.refresh_gui()
                return

            if action == "seq_clr_pad":
                self.drag_info = ("clr_hold", arg, now, 0)
                return

            if action == "export_zseq":
                self._export_to_zynseq(arg)
                self.refresh_gui()
                return

            if action == "quant_slider":
                qx0, qx1 = arg
                q = self._apply_quant_slider(qx0, qx1, x)
                self.drag_info = ("quant_slider", [qx0, qx1, q], y, 0)
                self.refresh_gui()
                return

            if action == "steps_slider":
                sc, p, ps, pe, sl_x0, sl_x1 = arg
                sl_w = max(1.0, sl_x1 - sl_x0)
                rx_a = sl_x0 + (ps / float(EP_STEPS)) * sl_w
                rx_b = sl_x0 + (pe / float(EP_STEPS)) * sl_w
                # Drag Beg if finger lands near left thumb; otherwise drag End (steps count)
                which = "beg" if (abs(x - rx_a) < 22 and abs(x - rx_a) < abs(x - rx_b)) else "end"
                cur_val = ps if which == "beg" else pe
                thumb_x = rx_a if which == "beg" else rx_b
                self._select_group("g_stereo")
                if abs(x - thumb_x) < 22:
                    # Grabbed thumb: relative fine drag from current step (no sudden jump!)
                    self.drag_info = ("steps_slider", [sc, p, which, sl_x0, sl_x1, x, cur_val, cur_val], y, 0)
                else:
                    # Tapped elsewhere on bar: jump there, then fine-drag from that point
                    nv = self._calc_steps_val(which, sl_x0, sl_x1, x)
                    self._commit_steps_val(sc, p, which, nv)
                    self.drag_info = ("steps_slider", [sc, p, which, sl_x0, sl_x1, x, nv, nv], y, 0)
                    self.refresh_gui()
                return

            if action == "bpm_drag":
                self.drag_info = ("bpm", [int(round(arg))], y, arg)
                return

            if action == "seq_sel_pad":
                self._set_local_sel_pad(arg)
                self.last_synced_pad = -1
                self.drag_info = ("seq_pad_hold", arg, now, 0)
                self.refresh_gui()
                return

            if action == "step_popup_nop":
                return

            if action == "step_popup_close":
                self.step_popup = None
                self.step_popup_vals = None
                self.refresh_gui()
                return

            if action == "step_vel_slider":
                sc, p, st, vx0, vx1 = arg
                nv = self._apply_seq_vel_slider(sc, p, st, vx0, vx1, x)
                self.drag_info = ("step_vel_slider", [sc, p, st, vx0, vx1, nv], y, 0)
                self.refresh_gui()
                return

            if action == "step_chance_slider":
                sc, p, st, cx0, cx1 = arg
                nc = self._apply_step_chance_slider(sc, p, st, cx0, cx1, x)
                self.drag_info = ("step_chance_slider", [sc, p, st, cx0, cx1, nc], y, 0)
                self.refresh_gui()
                return

            if action == "step_roll_slider":
                sc, p, st, rx0, rx1 = arg
                nr = self._apply_seq_roll_slider(sc, p, st, rx0, rx1, x)
                self.drag_info = ("step_roll_slider", [sc, p, st, rx0, rx1, nr], y, 0)
                self.refresh_gui()
                return

            if action == "step_pitch_slider":
                sc, p, st, bx0, bx1 = arg
                tk = ("step_pitch", sc, p, st)
                if self.last_tap[0] == tk and (now - self.last_tap[1]) < 0.35:
                    self._commit_step_pitch(sc, p, st, 0)
                    self.last_tap = (None, 0.0)
                    self.refresh_gui()
                    return
                self.last_tap = (tk, now)
                nv = self._apply_step_pitch_slider(sc, p, st, bx0, bx1, x)
                self.drag_info = ("step_pitch_slider", [sc, p, st, bx0, bx1, nv], y, 0)
                self.refresh_gui()
                return

            if action == "step_filt_slider":
                sc, p, st, bx0, bx1 = arg
                tk = ("step_filt", sc, p, st)
                if self.last_tap[0] == tk and (now - self.last_tap[1]) < 0.35:
                    self._commit_step_filt(sc, p, st, 0)
                    self.last_tap = (None, 0.0)
                    self.refresh_gui()
                    return
                self.last_tap = (tk, now)
                nv = self._apply_step_filt_slider(sc, p, st, bx0, bx1, x)
                self.drag_info = ("step_filt_slider", [sc, p, st, bx0, bx1, nv], y, 0)
                self.refresh_gui()
                return

            if action == "step_micro_slider":
                sc, p, st, mx0, mx1 = arg
                tk = ("step_micro", sc, p, st)
                if self.last_tap[0] == tk and (now - self.last_tap[1]) < 0.35:
                    self._commit_step_micro(sc, p, st, 0)
                    self.last_tap = (None, 0.0)
                    self.refresh_gui()
                    return
                self.last_tap = (tk, now)
                nv = self._apply_step_micro_slider(sc, p, st, mx0, mx1, x)
                self.drag_info = ("step_micro_slider", [sc, p, st, mx0, mx1, nv], y, 0)
                self.refresh_gui()
                return

            if action == "step_speed_slider":
                sc, p, st, sx0, sx1 = arg
                tk = ("step_speed", sc, p, st)
                if self.last_tap[0] == tk and (now - self.last_tap[1]) < 0.35:
                    self._commit_step_speed(sc, p, st, 0)
                    self.last_tap = (None, 0.0)
                    self.refresh_gui()
                    return
                self.last_tap = (tk, now)
                nv = self._apply_step_speed_slider(sc, p, st, sx0, sx1, x)
                self.drag_info = ("step_speed_slider", [sc, p, st, sx0, sx1, nv], y, 0)
                self.refresh_gui()
                return

            if action == "step_bar_toggle":
                sc, p, st, bi = arg
                if self.step_popup_vals is not None and len(self.step_popup_vals) >= 12:
                    cur_bm = int(self.step_popup_vals[11]) & 0x0F
                else:
                    cur_bm = self._step_get_ext(sc, p, st)[5]
                new_bm = cur_bm ^ (1 << (int(bi) & 3))
                self._send_cmd(CMD_SET_ROLL, a=sc, b=p, c=st, val=0xF0 | new_bm)
                self._local_set_step_ext(sc, p, st, bar_mask=new_bm)
                if self.step_popup_vals is not None and len(self.step_popup_vals) >= 12:
                    self.step_popup_vals[11] = new_bm
                self.refresh_gui()
                return

            if action == "step_aux_slider":
                sc, p, st, ai, ax0, ax1 = arg
                tk = ("step_aux", sc, p, st, ai)
                if self.last_tap[0] == tk and (now - self.last_tap[1]) < 0.35:
                    self._commit_step_aux(sc, p, st, ai, 0)
                    self.last_tap = (None, 0.0)
                    self.refresh_gui()
                    return
                self.last_tap = (tk, now)
                nv = self._apply_step_aux_slider(sc, p, st, ai, ax0, ax1, x)
                self.drag_info = ("step_aux_slider", [sc, p, st, ai, ax0, ax1, nv], y, 0)
                self.refresh_gui()
                return

            if action == "step":
                sc, p, st = arg
                self.sel_step = st
                self._cancel_step_hold()
                self.drag_info = ("step_hold", (sc, p, st, x, y), now, 0)
                try:
                    self._step_hold_after = self.after(380, lambda s=sc, pi=p, ti=st: self._on_step_hold_timeout(s, pi, ti))
                except Exception:
                    self._step_hold_after = None
                return

            if action == "factory_kit":
                self._load_factory_kit()
                self.refresh_gui()
                return

            if action == "open_folder_kit":
                self._scan_kit_folders()
                self.folder_popup = True
                self.refresh_gui()
                return

            if action == "folder_nop":
                return

            if action == "folder_close":
                self.folder_popup = False
                self.refresh_gui()
                return

            if action == "folder_page":
                self.folder_page = max(0, self.folder_page + arg)
                self.refresh_gui()
                return

            if action == "freesound_open":
                self.copy_from_dst = None
                self._fs_open(arg)
                return

            if action == "freesound_nop":
                return

            if action == "freesound_close":
                self._fs_close()
                return

            if action == "freesound_pad":
                self._fs_set_pad(arg)
                return

            if action == "freesound_audition_cur":
                self._send_cmd(CMD_TRIG_PAD, b=int(arg) & 15, val=115)
                return

            if action == "freesound_revert":
                self._fs_revert()
                return

            if action == "freesound_key":
                self._fs_open_keyboard("key")
                return

            if action == "freesound_search_kb":
                self._fs_open_keyboard("query")
                return

            if action == "freesound_dur":
                self.fs_dur_idx = (self.fs_dur_idx + 1) % len(FREESOUND_DUR_FILTERS)
                if self.fs_query or self.fs_tags:
                    self._fs_start_search(1)
                else:
                    self.refresh_gui()
                return

            if action == "freesound_sort":
                self.fs_sort_idx = (self.fs_sort_idx + 1) % len(FREESOUND_SORTS)
                if self.fs_query or self.fs_tags:
                    self._fs_start_search(1)
                else:
                    self.refresh_gui()
                return

            if action == "freesound_saved":
                if self.fs_mode == "saved":
                    self.fs_mode = "search"
                    self.fs_mode_arg = None
                    if self.fs_query or self.fs_tags:
                        self._fs_start_search(1)
                    else:
                        self.fs_results = []
                        self.fs_total_pages = 1
                        self.fs_total_count = 0
                        self.fs_sel = -1
                        self.fs_status = "Tap Search or a Tag chip to find sounds"
                        self.refresh_gui()
                else:
                    self._fs_load_saved(1)
                return

            if action == "freesound_go":
                if self.fs_mode == "saved":
                    self._fs_load_saved(1)
                else:
                    self._fs_start_search(1)
                return

            if action == "freesound_clear":
                self._fs_cancel_jobs()
                self.fs_query = ""
                self.fs_tags = []
                self.fs_mode = "search"
                self.fs_mode_arg = None
                self.fs_results = []
                self.fs_page = 1
                self.fs_total_pages = 1
                self.fs_total_count = 0
                self.fs_sel = -1
                self._fs_page_cache.clear()
                self.fs_status = "Tap Search or a Tag chip to find sounds"
                self.refresh_gui()
                return

            if action == "freesound_recent":
                self.fs_query = str(arg or "").strip()
                self.fs_mode = "search"
                self.fs_mode_arg = None
                self._fs_start_search(1)
                return

            if action == "freesound_tag":
                self._fs_toggle_tag(arg)
                return

            if action == "freesound_pick":
                ri, item = arg
                self.fs_sel = ri
                self._fs_download_and_load(item, cancel_active=True)
                return

            if action == "freesound_similar":
                self._fs_start_similar(arg, 1)
                return

            if action == "freesound_pack":
                self._fs_start_pack(arg, 1)
                return

            if action == "freesound_random":
                self._fs_random_page()
                return

            if action == "freesound_page":
                self._fs_go_page(self.fs_page + arg)
                return

            if action == "folder_pick":
                self._load_folder_kit(arg)
                self.folder_popup = False
                self.refresh_gui()
                return

            if action == "open_notes":
                self.notes_popup = True
                self.notes_reset_confirm_until = 0.0
                self.notes_drag_override = None
                self.last_synced_row_notes = None
                self._select_group("g_notes")
                self.refresh_gui()
                return

            if action == "notes_nop":
                return

            if action == "notes_close":
                self._close_notes_popup(restore_group=True)
                self.refresh_gui()
                return

            if action == "notes_learn":
                self._zset("learn", arg)
                self.refresh_gui()
                return

            if action == "notes_reset":
                if now < self.notes_reset_confirm_until:
                    self.notes_reset_confirm_until = 0.0
                    self._send_cmd(CMD_SET_MOD_AMT, a=4, c=1)
                    self.last_synced_row_notes = None
                    self._toast("Pad notes reset to 36..51", secs=2.5)
                else:
                    self.notes_reset_confirm_until = now + 3.0
                    self._toast("Tap Def again to reset notes (36..51)", secs=3.0)
                self.refresh_gui()
                return

            if action == "notes_row":
                row_hw = arg & 3
                new_pad = row_hw * 4 + (self.sel_pad % 4)
                self._set_local_sel_pad(new_pad)
                self.last_synced_pad = -1
                self.last_synced_row_notes = None
                self._select_group("g_notes")
                self.refresh_gui()
                return

            if action == "notes_pad":
                p = arg & 15
                cur_note = self._get_pad_note(p)
                self._set_local_sel_pad(p)
                self.last_synced_pad = -1
                self.last_synced_row_notes = None
                self._select_group("g_notes")
                self.drag_info = ("notes_pad_drag", [p, cur_note, False], y, cur_note)
                self.refresh_gui()
                return

            if action == "learn":
                self._zset("learn", arg)
                self.refresh_gui()
                return

            if action == "clr_scene":
                self._send_cmd(CMD_CLEAR_SCENE, a=arg)
                self.refresh_gui()
                return

            if action == "unload":
                self._send_cmd(CMD_CLEAR_PAD, b=arg, val=0xFF)
                self._zset("sample%d" % (arg + 1), "_")
                self.refresh_gui()
                return

            if action == "reset_all":
                if now < self.reset_confirm_until:
                    self.reset_confirm_until = 0.0
                    self._reset_all_defaults()
                else:
                    self.reset_confirm_until = now + 3.0
                    self._toast("Tap Reset All again to confirm", secs=3.0)
                self.refresh_gui()
                return

            if action == "flt_slider":
                cmd_op, vmax, step, sx0, sx1 = arg
                fv = self._apply_flt_slider(cmd_op, vmax, step, sx0, sx1, x)
                self.drag_info = ("flt_slider", [cmd_op, vmax, step, sx0, sx1, fv], y, 0)
                self.refresh_gui()
                return

            if action == "aux_slider":
                sym, vmin, vmax, ax0, ax1 = arg
                av = self._apply_aux_slider(sym, vmin, vmax, ax0, ax1, x)
                self.drag_info = ("aux_slider", [sym, vmin, vmax, ax0, ax1, av], y, 0)
                self.refresh_gui()
                return

            if action == "aux_route":
                self._cycle_aux_target(arg)
                self.refresh_gui()
                return

            if action == "lfo_open":
                self.lfo_popup = arg
                self.refresh_gui()
                return

            if action == "lfo_nop":
                return

            if action == "lfo_close":
                self.lfo_popup = None
                self.refresh_gui()
                return

            if action == "lfo_sync_slider":
                li, p_i, sx0, sx1 = arg
                sv = self._apply_lfo_sync_slider(li, p_i, sx0, sx1, x)
                self.drag_info = ("lfo_sync_slider", [li, p_i, sx0, sx1, sv], y, 0)
                self.refresh_gui()
                return

            if action == "lfo_wave_slider":
                li, p_i, wx0, wx1 = arg
                wv = self._apply_lfo_wave_slider(li, p_i, wx0, wx1, x)
                self.drag_info = ("lfo_wave_slider", [li, p_i, wx0, wx1, wv], y, 0)
                self.refresh_gui()
                return

            if action == "lfo_rate":
                li, p_i, rx0, rx1, is_sync = arg
                v200 = self._apply_lfo_rate(li, p_i, rx0, rx1, x, is_sync)
                self.drag_info = ("lfo_rate", [li, p_i, rx0, rx1, is_sync, v200], y, 0)
                self.refresh_gui()
                return

            if action == "mod_src":
                sl, p_i, nsrc, dst_i = arg
                if nsrc > 0 and dst_i == 0:
                    dst_i = 2  # default to Decay when turning on a fresh slot!
                self._send_cmd(CMD_SET_MOD_SD, a=sl, b=p_i, c=nsrc, val=dst_i)
                self._local_set_pad_field(p_i, 24 + sl, int(nsrc))
                self._local_set_pad_field(p_i, 28 + sl, int(dst_i))
                self.refresh_gui()
                return

            if action == "mod_dst":
                sl, p_i, src_i, ndst = arg
                if ndst > 0 and src_i == 0:
                    src_i = 1  # default to Vel when picking a destination on an Off slot!
                self._send_cmd(CMD_SET_MOD_SD, a=sl, b=p_i, c=src_i, val=ndst)
                self._local_set_pad_field(p_i, 24 + sl, int(src_i))
                self._local_set_pad_field(p_i, 28 + sl, int(ndst))
                self.refresh_gui()
                return

            if action == "mod_amt":
                sl, p_i, ax0, ax1 = arg
                tap_key = ("mod_amt", sl, p_i)
                if self.last_tap[0] == tap_key and (now - self.last_tap[1]) < 0.35:
                    self._local_set_pad_field(p_i, 32 + sl, 0.0)
                    if sl in (0, 1) and p_i == self.sel_pad and p_i == self.last_synced_pad:
                        if not self._zset("pad_mod%d_amt" % (sl + 1), 0.0):
                            self._send_cmd(CMD_SET_MOD_AMT, a=sl, b=p_i, val=100)
                    else:
                        self._send_cmd(CMD_SET_MOD_AMT, a=sl, b=p_i, val=100)
                        if sl in (0, 1):
                            self._zset("pad_mod%d_amt" % (sl + 1), 0.0)
                    self.last_tap = (None, 0.0)
                    self.refresh_gui()
                    return
                self.last_tap = (tap_key, now)
                amt = self._apply_mod_amt(sl, p_i, ax0, ax1, x)
                self.drag_info = ("mod_amt", [sl, p_i, ax0, ax1, amt], y, 0)
                self.refresh_gui()
                return

    def _apply_lfo_sync_slider(self, li, p_i, sx0, sx1, x):
        is_sync = 1 if x >= (sx0 + sx1) * 0.5 else 0
        self._send_cmd(CMD_SET_LFO, a=li, b=p_i, c=2, val=is_sync)
        cur_wf = int(self.pads_data[p_i][20 + li]) if (self.pads_data and 0 <= p_i < len(self.pads_data)) else (0 if li == 0 else 1)
        new_wf = (cur_wf | 16) if is_sync else (cur_wf & ~16)
        self._local_set_pad_field(p_i, 20 + li, new_wf)
        return is_sync

    def _apply_lfo_wave_slider(self, li, p_i, wx0, wx1, x):
        t = max(0.0, min(0.9999, (x - wx0) / max(1.0, wx1 - wx0)))
        wi = int(t * len(LFO_WAVES))
        self._send_cmd(CMD_SET_LFO, a=li, b=p_i, c=0, val=wi)
        cur_wf = int(self.pads_data[p_i][20 + li]) if (self.pads_data and 0 <= p_i < len(self.pads_data)) else (0 if li == 0 else 1)
        new_wf = (cur_wf & 16) | (wi & 7)
        self._local_set_pad_field(p_i, 20 + li, new_wf)
        return wi

    def _apply_lfo_rate(self, li, p_i, rx0, rx1, x, is_sync=False):
        t = max(0.0, min(1.0, (x - rx0) / max(1.0, rx1 - rx0)))
        if is_sync:
            nd = len(LFO_SYNC_DIVS) - 1
            t = round(t * nd) / float(nd)
        v200 = int(round(t * 200.0))
        hz = round(0.05 * (400.0 ** (v200 / 200.0)), 3)
        self._local_set_pad_field(p_i, 22 + li, float(hz))
        if p_i == self.sel_pad and p_i == self.last_synced_pad:
            if not self._zset("pad_lfo%d_rate" % (li + 1), hz):
                self._send_cmd(CMD_SET_LFO, a=li, b=p_i, c=1, val=v200)
        else:
            self._send_cmd(CMD_SET_LFO, a=li, b=p_i, c=1, val=v200)
            self._zset("pad_lfo%d_rate" % (li + 1), hz)
        return v200

    def _apply_mod_amt(self, sl, p_i, ax0, ax1, x):
        t = max(0.0, min(1.0, (x - ax0) / max(1.0, ax1 - ax0)))
        amt = int(round((t * 200.0 - 100.0) / 5.0)) * 5
        amt = max(-100, min(100, amt))
        self._local_set_pad_field(p_i, 32 + sl, float(amt))
        if sl in (0, 1) and p_i == self.sel_pad and p_i == self.last_synced_pad:
            if not self._zset("pad_mod%d_amt" % (sl + 1), float(amt)):
                self._send_cmd(CMD_SET_MOD_AMT, a=sl, b=p_i, val=amt + 100)
        else:
            self._send_cmd(CMD_SET_MOD_AMT, a=sl, b=p_i, val=amt + 100)
            if sl in (0, 1):
                self._zset("pad_mod%d_amt" % (sl + 1), float(amt))
        return amt

    def _apply_aux_slider(self, sym, vmin, vmax, ax0, ax1, x):
        t = max(0.0, min(1.0, (x - ax0) / max(1.0, ax1 - ax0)))
        step = 10.0 if (vmax - vmin) > 100.0 else 5.0
        raw = vmin + t * (vmax - vmin)
        val = float(round(raw / step) * step)
        val = max(vmin, min(vmax, val))
        if sym.startswith("pad_aux") and len(sym) == 8 and sym[7] in "1234":
            ai = int(sym[7]) - 1
            p_i = self.sel_pad & 15
            self._local_set_pad_field(p_i, 16 + ai, val)
            self._send_cmd(CMD_SET_MOD_AMT, a=5, b=p_i, c=11 + ai, val=int(round(val)))
            if p_i == self.last_synced_pad and self._sel_pad_lock is None:
                self._zset(sym, val)
        else:
            self._zset(sym, val)
        return val

    def _apply_flt_slider(self, cmd_op, vmax, step, sx0, sx1, x):
        t = max(0.0, min(1.0, (x - sx0) / max(1.0, sx1 - sx0)))
        nsteps = max(1, vmax // step)
        val = int(round(t * nsteps)) * step
        val = max(0, min(vmax, val))
        self._send_cmd(cmd_op, val=val)
        if cmd_op == CMD_SET_RETRIG:
            self._local_set_hdr_field(15, val)
        elif cmd_op == CMD_SET_MINVEL:
            self._local_set_hdr_field(16, val)
        elif cmd_op == CMD_SET_XTALK:
            self._local_set_hdr_field(17, val)
        return val

    def _calc_steps_val(self, which, sl_x0, sl_x1, x):
        t = max(0.0, min(1.0, (x - sl_x0) / max(1.0, sl_x1 - sl_x0)))
        if which == "beg":
            return max(0, min(EP_STEPS - 1, int(round(t * (EP_STEPS - 1)))))
        return max(1, min(EP_STEPS, 1 + int(round(t * (EP_STEPS - 1)))))

    def _commit_steps_val(self, sc, p, which, val):
        if which == "beg":
            self._send_cmd(CMD_SET_START, a=sc, b=p, val=val)
            self._zset("pad_beg", val + 1)
        else:
            self._send_cmd(CMD_SET_END, a=sc, b=p, val=val)
            self._zset("pad_steps", val)
        self._local_set_pad_range(sc, p, which, val)

    def _apply_wave_trim(self, which, wx0, wx1, x, v0=0.0, v1=100.0, pad_idx=None):
        ww = max(1.0, wx1 - wx0)
        vspan = max(0.1, v1 - v0)
        pct = max(0.0, min(100.0, v0 + ((x - wx0) / ww) * vspan))
        p = self.sel_pad if pad_idx is None else (int(pad_idx) & 15)
        pinfo = self.pads_data[p] if (self.pads_data and 0 <= p < len(self.pads_data)) else None
        cur_s = float(pinfo[4]) if pinfo else 0.0
        cur_e = float(pinfo[5]) if pinfo else 100.0
        if which == "start":
            val = round(max(0.0, min(min(99.9, cur_e - 0.1), pct)), 2)
            qs, _ = self._send_pad_range(p, val, cur_e)
            sc = round(qs, 1)
            self._zset("pad_start", sc)
            self._zset("pad_start_fine", round(max(-1.0, min(1.0, qs - sc)), 3))
            self._local_set_pad_field(p, 4, qs)
            return qs
        else:
            val = round(max(max(0.1, cur_s + 0.1), min(100.0, pct)), 2)
            _, qe = self._send_pad_range(p, cur_s, val)
            ec = round(qe, 1)
            self._zset("pad_end_ctrl", ec)
            self._zset("pad_end_fine", round(max(-1.0, min(1.0, qe - ec)), 3))
            self._zset("pad_end", int(round(qe)))
            self._local_set_pad_field(p, 5, qe)
            return qe

    def _cancel_wave_hold(self):
        if self._wave_hold_after is not None:
            try:
                self.after_cancel(self._wave_hold_after)
            except Exception:
                pass
            self._wave_hold_after = None

    def _open_sample_popup(self, pad_i):
        self._cancel_wave_hold()
        self._set_local_sel_pad(pad_i)
        self.sample_popup = pad_i
        self.sample_popup_tab = 0
        self.sample_popup_vals = {}
        self.drag_info = None
        self.refresh_gui()

    def _on_wave_hold_timeout(self, pad_i):
        self._wave_hold_after = None
        if self.drag_info and self.drag_info[0] == "wave_hold":
            if self.drag_info[1][0] == pad_i:
                self._open_sample_popup(pad_i)

    def _calc_sample_slider(self, vmin, vmax, step, sx0, sx1, x):
        t = max(0.0, min(1.0, (x - sx0) / max(1.0, sx1 - sx0)))
        raw = vmin + t * (vmax - vmin)
        val = round(raw / step) * step
        return max(vmin, min(vmax, val))

    def _apply_sample_val(self, sym, val):
        p = self.sample_popup if self.sample_popup is not None else self.sel_pad
        if sym == "_pad_attack":
            self._send_cmd(CMD_SET_MOD_AMT, a=5, b=p, c=0, val=int(round(val)))
            self._local_set_pad_field(p, 36, float(val))
            if p == self.sel_pad:
                self._zset("pad_attack", float(val))
        elif sym == "_pad_reso":
            self._send_cmd(CMD_SET_MOD_AMT, a=5, b=p, c=1, val=int(round(val)))
            self._local_set_pad_field(p, 37, float(val))
            if p == self.sel_pad:
                self._zset("pad_reso", float(val))
        elif sym == "_pad_release":
            self._send_cmd(CMD_SET_MOD_AMT, a=5, b=p, c=15, val=int(round(val)))
            self._local_set_pad_field(p, 40, float(val))
            if p == self.sel_pad:
                self._zset("pad_release", float(val))
        elif sym == "_pad_speed":
            sv = max(25, min(200, int(round(val))))
            self._send_cmd(CMD_SET_MOD_AMT, a=5, b=p, c=16, val=sv)
            self._local_set_pad_field(p, 41, float(sv))
            if p == self.sel_pad:
                self._zset("pad_speed", float(sv))
        else:
            if sym == "pad_end":
                val = int(round(val))
            self._zset(sym, val)
        if self.sample_popup_vals is not None:
            self.sample_popup_vals[sym] = val
        return val

    def _apply_sample_slider(self, sym, vmin, vmax, step, sx0, sx1, x):
        val = self._calc_sample_slider(vmin, vmax, step, sx0, sx1, x)
        return self._apply_sample_val(sym, val)

    def _apply_pad_link_target(self, p_i, lx0, lx1, x):
        t = max(0.0, min(1.0, (x - lx0) / max(1.0, lx1 - lx0)))
        tgt = int(round(t * 16.0))
        if tgt == p_i + 1:
            tgt = 0 if t < 0.08 else (tgt + 1 if tgt < 16 else tgt - 1)
        tgt = max(0, min(16, tgt))
        self._send_cmd(CMD_SET_MOD_AMT, a=5, b=p_i, c=2, val=tgt)
        self._local_set_pad_field(p_i, 38, tgt)
        return tgt

    def _apply_euclid_hits(self, p_i, plen, ex0, ex1, x):
        t = max(0.0, min(1.0, (x - ex0) / max(1.0, ex1 - ex0)))
        hits = max(0, min(plen, int(round(t * plen))))
        self.euclid_hits = hits
        self._send_cmd(CMD_SET_MOD_AMT, a=7, b=p_i, c=self.euclid_rot % max(1, plen), val=hits)
        return hits

    def _apply_euclid_rot(self, p_i, plen, rx0, rx1, x):
        t = max(0.0, min(1.0, (x - rx0) / max(1.0, rx1 - rx0)))
        rot = max(0, min(max(0, plen - 1), int(round(t * max(0, plen - 1)))))
        self.euclid_rot = rot
        hits = min(self.euclid_hits, plen)
        self._send_cmd(CMD_SET_MOD_AMT, a=7, b=p_i, c=rot, val=hits)
        return rot

    def _apply_chain_len(self, cx0, cx1, x):
        t = max(0.0, min(1.0, (x - cx0) / max(1.0, cx1 - cx0)))
        cl = max(1, min(8, 1 + int(round(t * 7.0))))
        self._send_cmd(CMD_SET_MOD_AMT, a=6, c=7, val=cl)
        self._local_set_hdr_field(26, cl)
        return cl

    def _apply_sample_seg(self, sym, count, sx0, sx1, x):
        t = max(0.0, min(0.9999, (x - sx0) / max(1.0, sx1 - sx0)))
        val = int(t * count)
        self._zset(sym, val)
        if self.sample_popup_vals is not None:
            self.sample_popup_vals[sym] = val
        return val

    def _apply_quant_slider(self, qx0, qx1, x):
        t = max(0.0, min(1.0, (x - qx0) / max(1.0, qx1 - qx0)))
        q = int(round(t * 20.0)) * 5  # clean 5% steps: 0, 5, 10 .. 100%
        self._send_cmd(CMD_SET_QUANT, val=q)
        self._local_set_hdr_field(12, q)
        return q

    def _cancel_step_hold(self):
        if self._step_hold_after is not None:
            try:
                self.after_cancel(self._step_hold_after)
            except Exception:
                pass
            self._step_hold_after = None

    def _open_step_popup(self, sc, p, st):
        self._cancel_step_hold()
        vel, roll, chance, micro, po, fo = self._step_get_plock(sc, p, st)
        spd, a1, a2, a3, a4, bmask = self._step_get_ext(sc, p, st)
        if vel == 0:
            vel = 100
            self._send_cmd(CMD_SET_VEL, a=sc, b=p, c=st, val=vel)
            self._local_set_step(sc, p, st, vel=vel)
        self.step_popup = (sc, p, st)
        self.step_popup_vals = [vel, chance, roll, micro, po, fo, spd, a1, a2, a3, a4, bmask]
        self.step_drag_override = None
        self.drag_info = None
        self.refresh_gui()

    def _on_step_hold_timeout(self, sc, p, st):
        self._step_hold_after = None
        if self.drag_info and self.drag_info[0] == "step_hold":
            d_sc, d_p, d_st, _x0, _y0 = self.drag_info[1]
            if (d_sc, d_p, d_st) == (sc, p, st):
                self._open_step_popup(sc, p, st)

    def _calc_seq_vel(self, vx0, vx1, x):
        t = max(0.0, min(1.0, (x - vx0) / max(1.0, vx1 - vx0)))
        v = int(round(t * 127.0))
        return 0 if v <= 2 else min(127, v)

    def _apply_seq_vel_slider(self, sc, p, st, vx0, vx1, x):
        v = self._calc_seq_vel(vx0, vx1, x)
        self._send_cmd(CMD_SET_VEL, a=sc, b=p, c=st, val=v)
        if v == 0:
            self._send_cmd(CMD_SET_ROLL, a=sc, b=p, c=st, val=0)
        self._local_set_step(sc, p, st, vel=v, roll=0 if v == 0 else None)
        if self.step_popup_vals is not None:
            self.step_popup_vals[0] = v
            if v == 0:
                self.step_popup_vals[2] = 0
        return v

    def _calc_step_chance(self, cx0, cx1, x):
        t = max(0.0, min(1.0, (x - cx0) / max(1.0, cx1 - cx0)))
        ch = 10 + int(round(t * 18.0)) * 5  # 10..100% in 5% steps
        return max(10, min(100, ch))

    def _apply_step_chance_slider(self, sc, p, st, cx0, cx1, x):
        ch = self._calc_step_chance(cx0, cx1, x)
        set_v = None
        if self.step_popup_vals is not None and self.step_popup_vals[0] == 0:
            self.step_popup_vals[0] = 100
            set_v = 100
            self._send_cmd(CMD_SET_VEL, a=sc, b=p, c=st, val=100)
        self._send_cmd(CMD_SET_ROLL, a=sc, b=p, c=st, val=0x80 | ch)
        self._local_set_step(sc, p, st, vel=set_v, chance=ch)
        if self.step_popup_vals is not None:
            self.step_popup_vals[1] = ch
        return ch

    def _calc_seq_roll(self, rx0, rx1, x):
        t = max(0.0, min(0.9999, (x - rx0) / max(1.0, rx1 - rx0)))
        return int(t * 4)

    def _apply_seq_roll_slider(self, sc, p, st, rx0, rx1, x):
        r = self._calc_seq_roll(rx0, rx1, x)
        vel = self.step_popup_vals[0] if self.step_popup_vals is not None else self._step_get(sc, p, st)[0]
        set_v = None
        if vel == 0:
            set_v = 100
            self._send_cmd(CMD_SET_VEL, a=sc, b=p, c=st, val=100)
            if self.step_popup_vals is not None:
                self.step_popup_vals[0] = 100
        self._send_cmd(CMD_SET_ROLL, a=sc, b=p, c=st, val=r)
        self._local_set_step(sc, p, st, vel=set_v, roll=r)
        if self.step_popup_vals is not None:
            self.step_popup_vals[2] = r
        return r

    def _commit_step_pitch(self, sc, p, st, po):
        po = max(-24, min(24, int(round(po))))
        self._send_cmd(CMD_SET_VEL, a=sc, b=p, c=st, val=0x80 | ((po + 24) & 0x3F))
        self._local_set_step(sc, p, st, pitch=po)
        if self.step_popup_vals is not None and len(self.step_popup_vals) >= 6:
            self.step_popup_vals[4] = po
        return po

    def _apply_step_pitch_slider(self, sc, p, st, bx0, bx1, x):
        t = max(0.0, min(1.0, (x - bx0) / max(1.0, bx1 - bx0)))
        po = int(round(t * 48.0 - 24.0))
        return self._commit_step_pitch(sc, p, st, po)

    def _commit_step_filt(self, sc, p, st, fo):
        fo = max(-100, min(100, int(round(fo / 2.0)) * 2))
        self._send_cmd(CMD_SET_ROLL, a=sc, b=p, c=st, val=60 + (fo // 2))
        self._local_set_step(sc, p, st, filt=fo)
        if self.step_popup_vals is not None and len(self.step_popup_vals) >= 6:
            self.step_popup_vals[5] = fo
        return fo

    def _apply_step_filt_slider(self, sc, p, st, bx0, bx1, x):
        t = max(0.0, min(1.0, (x - bx0) / max(1.0, bx1 - bx0)))
        fo = int(round((t * 200.0 - 100.0) / 4.0)) * 4
        return self._commit_step_filt(sc, p, st, fo)

    def _commit_step_micro(self, sc, p, st, m):
        m = max(-30, min(30, int(round(m))))
        self._send_cmd(CMD_SET_VEL, a=sc, b=p, c=st, val=0xC0 | ((m + 30) & 0x3F))
        self._local_set_step(sc, p, st, micro=m)
        if self.step_popup_vals is not None and len(self.step_popup_vals) >= 6:
            self.step_popup_vals[3] = m
        return m

    def _apply_step_micro_slider(self, sc, p, st, mx0, mx1, x):
        t = max(0.0, min(1.0, (x - mx0) / max(1.0, mx1 - mx0)))
        m = int(round(t * 60.0 - 30.0))
        return self._commit_step_micro(sc, p, st, m)

    def _calc_step_speed(self, sx0, sx1, x):
        t = max(0.0, min(1.0, (x - sx0) / max(1.0, sx1 - sx0)))
        if t < 0.06:
            return 0
        u = (t - 0.06) / 0.94
        return 25 + int(round(u * 35.0)) * 5

    def _commit_step_speed(self, sc, p, st, sv):
        sv = int(sv)
        if sv < 25:
            sv = 0
            enc = 1
        else:
            sv = max(25, min(200, 25 + int(round((sv - 25) / 5.0)) * 5))
            enc = 2 + (sv - 25) // 5
        self._send_cmd(CMD_CLEAR_PAD, a=sc, b=p, c=st, val=enc)
        self._local_set_step_ext(sc, p, st, speed=sv)
        if self.step_popup_vals is not None and len(self.step_popup_vals) >= 11:
            self.step_popup_vals[6] = sv
        return sv

    def _apply_step_speed_slider(self, sc, p, st, sx0, sx1, x):
        return self._commit_step_speed(sc, p, st, self._calc_step_speed(sx0, sx1, x))

    def _calc_step_aux(self, ax0, ax1, x):
        t = max(0.0, min(1.0, (x - ax0) / max(1.0, ax1 - ax0)))
        if t < 0.06:
            return 0
        u = (t - 0.06) / 0.94
        return 1 + int(round(u * 50.0)) * 2

    def _commit_step_aux(self, sc, p, st, ai, av):
        ai = max(0, min(3, int(ai)))
        av = int(av)
        if av < 1:
            av = 0
            enc = 0
        else:
            pct = max(0, min(100, int(round((av - 1) / 2.0)) * 2))
            av = 1 + pct
            enc = 1 + (pct // 2)
        self._send_cmd(CMD_CLEAR_PAD, a=sc, b=p, c=st, val=41 + ai * 52 + enc)
        self._local_set_step_ext(sc, p, st, aux_i=ai, aux_v=av)
        if self.step_popup_vals is not None and len(self.step_popup_vals) >= 11:
            self.step_popup_vals[7 + ai] = av
        return av

    def _apply_step_aux_slider(self, sc, p, st, ai, ax0, ax1, x):
        return self._commit_step_aux(sc, p, st, ai, self._calc_step_aux(ax0, ax1, x))

    def _refresh_drag(self):
        now = time.monotonic()
        self._last_param_ts = now
        if now - self._last_drag_draw < 0.033:
            return
        self._last_drag_draw = now
        self.refresh_gui()

    def _on_unmap(self, event=None):
        self._pending_drag = None
        self.drag_info = None
        self._cancel_all_holds()

    def _on_motion(self, event):
        if not self.drag_info or event is None:
            return
        kind = self.drag_info[0]
        if kind not in ("step_hold", "wave_hold", "choke_hold",
                        "perf_fx_hold", "perf_break_hold", "perf_throw_hold"):
            now = time.monotonic()
            if (now - self._last_drag_ts) < 0.033:
                self._pending_drag = event
                return
            self._last_drag_ts = now
            self._last_param_ts = now
            self._pending_drag = None
        self._apply_motion(event)

    def _apply_motion(self, event):
        if not self.drag_info or event is None:
            return
        kind, arg, y0, start_val = self.drag_info
        if kind == "slicer_marker":
            if len(arg) >= 6:
                p_i, mi, wx0, wx1, v0, v1 = arg[:6]
                if self.slicer_zoom > 1.05:
                    v0, v1 = self._slicer_view_span()
                    span = v1 - v0
                    if event.x < wx0 + 14 and v0 > 0.0:
                        self.slicer_view_start = max(0.0, v0 - span * 0.04)
                        v0, v1 = self._slicer_view_span()
                    elif event.x > wx1 - 14 and v1 < 100.0:
                        self.slicer_view_start = min(100.0 - span, v0 + span * 0.04)
                        v0, v1 = self._slicer_view_span()
                    arg[4], arg[5] = v0, v1
            else:
                p_i, mi, wx0, wx1 = arg[:4]
                v0, v1 = 0.0, 100.0
            pts = self.slicer_points
            if 0 <= mi < len(pts):
                ww = max(1.0, wx1 - wx0)
                vspan = max(0.1, v1 - v0)
                pct = max(0.0, min(100.0, v0 + ((event.x - wx0) / ww) * vspan))
                lo = 0.0 if mi == 0 else (pts[mi - 1] + 0.4)
                hi = 100.0 if mi == len(pts) - 1 else (pts[mi + 1] - 0.4)
                nv = round(max(lo, min(hi, pct)), 2)
                if nv != pts[mi]:
                    pts[mi] = nv
                    self.slicer_edited = True
                    self._refresh_drag()
            return
        if kind == "slicer_gesture":
            p_i, wx0, wx1, x0, y0_g, z0, anchor_pct, anchor_frac, moved = arg
            dx = event.x - x0
            dy = event.y - y0_g
            if not moved:
                if abs(dx) < 8 and abs(dy) < 8:
                    return
                arg[8] = True
            ww = max(1.0, wx1 - wx0)
            new_z = max(1.0, min(32.0, z0 * (2.0 ** (dy / 48.0))))
            cur_frac = max(0.0, min(1.0, (event.x - wx0) / ww))
            prev_z = self.slicer_zoom
            prev_v0 = self.slicer_view_start
            self._slicer_set_zoom(new_z, center_pct=anchor_pct, anchor_frac=cur_frac)
            if abs(self.slicer_zoom - prev_z) > 0.02 or abs(self.slicer_view_start - prev_v0) > 0.05:
                self._refresh_drag()
            return
        if kind == "slicer_pan":
            wx0, wx1 = arg
            ww = max(1.0, wx1 - wx0)
            pct = max(0.0, min(100.0, (event.x - wx0) * 100.0 / ww))
            span = 100.0 / max(1.0, float(self.slicer_zoom))
            nv0 = max(0.0, min(100.0 - span, pct - 0.5 * span))
            if abs(nv0 - self.slicer_view_start) > 0.1:
                self.slicer_view_start = nv0
                self._refresh_drag()
            return
        if kind == "slicer_sens":
            p_i, sx0, sx1, last_s = arg
            t = max(0.0, min(1.0, (event.x - sx0) / max(1.0, sx1 - sx0)))
            nv = int(round(t * 20.0)) * 5
            if nv != last_s:
                arg[3] = nv
                self.slice_sens = nv
                self._slicer_recompute(p_i)
                self._refresh_drag()
            return
        if kind == "notes_pad_drag":
            p, last_n, moved = arg
            dy = y0 - event.y
            if not moved and abs(dy) < 10:
                return
            arg[2] = True
            nn = max(0, min(127, int(round(start_val + dy / 8.0))))
            if nn != last_n:
                arg[1] = nn
                self.notes_drag_override = (p, nn)
                self._send_cmd(CMD_SET_MOD_AMT, a=4, b=p, c=0, val=nn)
                if self.shm_hdr and ((self.shm_hdr[3] >> 2) & 3) == ((p >> 2) & 3):
                    self._zset("pad_note%d" % ((p % 4) + 1), nn)
                self._refresh_drag()
            return
        if kind == "step_hold":
            sc, p, st, x0, hy0 = arg
            dx = abs(event.x - x0)
            dy = abs(event.y - hy0)
            if dy >= 10 and dy >= dx:
                self._cancel_step_hold()
                cur_vel, _r, _ch = self._step_get(sc, p, st)
                self.drag_info = ("step_vel_drag", [sc, p, st, cur_vel], event.y, cur_vel)
                self.step_drag_override = (sc, p, st, cur_vel)
                self.refresh_gui()
            elif dx > 18:
                self._cancel_step_hold()
                self.drag_info = None
            return
        if kind == "step_vel_drag":
            sc, p, st, last_v = arg
            dy = y0 - event.y
            nv = max(0, min(127, int(round(start_val + dy * 1.5))))
            if nv != last_v:
                arg[3] = nv
                self.step_drag_override = (sc, p, st, nv)
                self._send_cmd(CMD_SET_VEL, a=sc, b=p, c=st, val=nv)
                if nv == 0:
                    self._send_cmd(CMD_SET_ROLL, a=sc, b=p, c=st, val=0)
                self._local_set_step(sc, p, st, vel=nv, roll=0 if nv == 0 else None)
                self._refresh_drag()
            return
        if kind == "step_vel_slider":
            sc, p, st, vx0, vx1, last_v = arg
            nv = self._calc_seq_vel(vx0, vx1, event.x)
            if nv != last_v:
                arg[5] = nv
                self._apply_seq_vel_slider(sc, p, st, vx0, vx1, event.x)
                self._refresh_drag()
            return
        if kind == "step_chance_slider":
            sc, p, st, cx0, cx1, last_c = arg
            nc = self._calc_step_chance(cx0, cx1, event.x)
            if nc != last_c:
                arg[5] = nc
                self._apply_step_chance_slider(sc, p, st, cx0, cx1, event.x)
                self._refresh_drag()
            return
        if kind == "step_roll_slider":
            sc, p, st, rx0, rx1, last_r = arg
            nr = self._calc_seq_roll(rx0, rx1, event.x)
            if nr != last_r:
                arg[5] = nr
                self._apply_seq_roll_slider(sc, p, st, rx0, rx1, event.x)
                self._refresh_drag()
            return
        if kind == "step_pitch_slider":
            sc, p, st, bx0, bx1, last_v = arg
            t = max(0.0, min(1.0, (event.x - bx0) / max(1.0, bx1 - bx0)))
            nv = int(round(t * 48.0 - 24.0))
            if nv != last_v:
                arg[5] = nv
                self._commit_step_pitch(sc, p, st, nv)
                self._refresh_drag()
            return
        if kind == "step_filt_slider":
            sc, p, st, bx0, bx1, last_v = arg
            t = max(0.0, min(1.0, (event.x - bx0) / max(1.0, bx1 - bx0)))
            nv = int(round((t * 200.0 - 100.0) / 4.0)) * 4
            if nv != last_v:
                arg[5] = nv
                self._commit_step_filt(sc, p, st, nv)
                self._refresh_drag()
            return
        if kind == "step_micro_slider":
            sc, p, st, mx0, mx1, last_v = arg
            t = max(0.0, min(1.0, (event.x - mx0) / max(1.0, mx1 - mx0)))
            nv = int(round(t * 60.0 - 30.0))
            if nv != last_v:
                arg[5] = nv
                self._commit_step_micro(sc, p, st, nv)
                self._refresh_drag()
            return
        if kind == "step_speed_slider":
            sc, p, st, sx0, sx1, last_v = arg
            nv = self._calc_step_speed(sx0, sx1, event.x)
            if nv != last_v:
                arg[5] = nv
                self._commit_step_speed(sc, p, st, nv)
                self._refresh_drag()
            return
        if kind == "step_aux_slider":
            sc, p, st, ai, ax0, ax1, last_v = arg
            nv = self._calc_step_aux(ax0, ax1, event.x)
            if nv != last_v:
                arg[6] = nv
                self._commit_step_aux(sc, p, st, ai, nv)
                self._refresh_drag()
            return
        if kind == "slice_sens":
            sx0, sx1, last_s = arg
            t = max(0.0, min(1.0, (event.x - sx0) / max(1.0, sx1 - sx0)))
            nv = int(round(t * 20.0)) * 5
            if nv != last_s:
                arg[2] = nv
                self.slice_sens = nv
                self._refresh_drag()
            return
        if kind == "pad_link_target":
            p_i, lx0, lx1, last_t = arg
            t = max(0.0, min(1.0, (event.x - lx0) / max(1.0, lx1 - lx0)))
            tgt = int(round(t * 16.0))
            if tgt == p_i + 1:
                tgt = 0 if t < 0.08 else (tgt + 1 if tgt < 16 else tgt - 1)
            tgt = max(0, min(16, tgt))
            if tgt != last_t:
                arg[3] = tgt
                self._apply_pad_link_target(p_i, lx0, lx1, event.x)
                self._refresh_drag()
            return
        if kind == "euclid_hits":
            p_i, plen, ex0, ex1, last_h = arg
            t = max(0.0, min(1.0, (event.x - ex0) / max(1.0, ex1 - ex0)))
            nh = max(0, min(plen, int(round(t * plen))))
            if nh != last_h:
                arg[4] = nh
                self._apply_euclid_hits(p_i, plen, ex0, ex1, event.x)
                self._refresh_drag()
            return
        if kind == "euclid_rot":
            p_i, plen, rx0, rx1, last_r = arg
            t = max(0.0, min(1.0, (event.x - rx0) / max(1.0, rx1 - rx0)))
            nr = max(0, min(max(0, plen - 1), int(round(t * max(0, plen - 1)))))
            if nr != last_r:
                arg[4] = nr
                self._apply_euclid_rot(p_i, plen, rx0, rx1, event.x)
                self._refresh_drag()
            return
        if kind == "chain_len_slider":
            cx0, cx1, last_l = arg
            t = max(0.0, min(1.0, (event.x - cx0) / max(1.0, cx1 - cx0)))
            nl = max(1, min(8, 1 + int(round(t * 7.0))))
            if nl != last_l:
                arg[2] = nl
                self._apply_chain_len(cx0, cx1, event.x)
                self._refresh_drag()
            return
        if kind == "quant_slider":
            qx0, qx1, last_q = arg
            t = max(0.0, min(1.0, (event.x - qx0) / max(1.0, qx1 - qx0)))
            q = int(round(t * 20.0)) * 5
            if q != last_q:
                arg[2] = q
                self._apply_quant_slider(qx0, qx1, event.x)
                self._refresh_drag()
            return
        if kind == "flt_slider":
            cmd_op, vmax, step, sx0, sx1, last_v = arg
            t = max(0.0, min(1.0, (event.x - sx0) / max(1.0, sx1 - sx0)))
            nsteps = max(1, vmax // step)
            nv = max(0, min(vmax, int(round(t * nsteps)) * step))
            if nv != last_v:
                arg[5] = nv
                self._apply_flt_slider(cmd_op, vmax, step, sx0, sx1, event.x)
                self._refresh_drag()
            return
        if kind == "aux_slider":
            sym, vmin, vmax, ax0, ax1, last_v = arg
            t = max(0.0, min(1.0, (event.x - ax0) / max(1.0, ax1 - ax0)))
            step = 10.0 if (vmax - vmin) > 100.0 else 5.0
            nv = max(vmin, min(vmax, float(round((vmin + t * (vmax - vmin)) / step) * step)))
            if nv != last_v:
                arg[5] = nv
                self._apply_aux_slider(sym, vmin, vmax, ax0, ax1, event.x)
                self._refresh_drag()
            return
        if kind == "lfo_sync_slider":
            li, p_i, sx0, sx1, last_s = arg
            is_sync = 1 if event.x >= (sx0 + sx1) * 0.5 else 0
            if is_sync != last_s:
                arg[4] = is_sync
                self._apply_lfo_sync_slider(li, p_i, sx0, sx1, event.x)
                self._refresh_drag()
            return
        if kind == "lfo_wave_slider":
            li, p_i, wx0, wx1, last_w = arg
            t = max(0.0, min(0.9999, (event.x - wx0) / max(1.0, wx1 - wx0)))
            wi = int(t * len(LFO_WAVES))
            if wi != last_w:
                arg[4] = wi
                self._apply_lfo_wave_slider(li, p_i, wx0, wx1, event.x)
                self._refresh_drag()
            return
        if kind == "lfo_rate":
            li, p_i, rx0, rx1, is_sync, last_v = arg
            t = max(0.0, min(1.0, (event.x - rx0) / max(1.0, rx1 - rx0)))
            if is_sync:
                nd = len(LFO_SYNC_DIVS) - 1
                t = round(t * nd) / float(nd)
            v200 = int(round(t * 200.0))
            if v200 != last_v:
                arg[5] = v200
                self._apply_lfo_rate(li, p_i, rx0, rx1, event.x, is_sync)
                self._refresh_drag()
            return
        if kind == "mod_amt":
            sl, p_i, ax0, ax1, last_a = arg
            t = max(0.0, min(1.0, (event.x - ax0) / max(1.0, ax1 - ax0)))
            amt = max(-100, min(100, int(round((t * 200.0 - 100.0) / 5.0)) * 5))
            if amt != last_a:
                arg[4] = amt
                self._apply_mod_amt(sl, p_i, ax0, ax1, event.x)
                self._refresh_drag()
            return
        if kind == "steps_slider":
            sc, p, which, sl_x0, sl_x1, x0, start_st, last_st = arg
            px_per_step = max(8.0, (sl_x1 - sl_x0) / float(EP_STEPS - 1))
            delta = int(round((event.x - x0) / px_per_step))
            if which == "beg":
                nv = max(0, min(EP_STEPS - 1, start_st + delta))
            else:
                nv = max(1, min(EP_STEPS, start_st + delta))
            if nv != last_st:
                arg[7] = nv
                self._commit_steps_val(sc, p, which, nv)
                self._refresh_drag()
            return
        if kind == "wave_hold":
            pad_i, wx0, wx1, x0, y0_g, z0, anchor_pct, anchor_frac, moved = arg
            dx = event.x - x0
            dy = event.y - y0_g
            if not moved:
                if abs(dx) < 8 and abs(dy) < 8:
                    return
                self._cancel_wave_hold()
                arg[8] = True
            ww = max(1.0, wx1 - wx0)
            new_z = max(1.0, min(32.0, z0 * (2.0 ** (dy / 48.0))))
            cur_frac = max(0.0, min(1.0, (event.x - wx0) / ww))
            prev_z = self.wave_zoom
            prev_v0 = self.wave_view_start
            self._wave_set_zoom(new_z, center_pct=anchor_pct, anchor_frac=cur_frac)
            if abs(self.wave_zoom - prev_z) > 0.02 or abs(self.wave_view_start - prev_v0) > 0.05:
                self._refresh_drag()
            return
        if kind == "wave_trim":
            pad_i, which, wx0, wx1, v0, v1, last_v = arg
            if self.wave_zoom > 1.05:
                v0, v1 = self._wave_view_span()
                span = v1 - v0
                if event.x < wx0 + 12 and v0 > 0.0:
                    self.wave_view_start = max(0.0, v0 - span * 0.04)
                    v0, v1 = self._wave_view_span()
                elif event.x > wx1 - 12 and v1 < 100.0:
                    self.wave_view_start = min(100.0 - span, v0 + span * 0.04)
                    v0, v1 = self._wave_view_span()
                arg[4], arg[5] = v0, v1
            ww = max(1.0, wx1 - wx0)
            vspan = max(0.1, v1 - v0)
            pct = max(0.0, min(100.0, v0 + ((event.x - wx0) / ww) * vspan))
            nv = round(min(99.9, pct), 2) if which == "start" else round(max(0.1, pct), 2)
            if nv != last_v:
                arg[6] = nv
                self._apply_wave_trim(which, wx0, wx1, event.x, v0=v0, v1=v1, pad_idx=pad_i)
                self._refresh_drag()
            return
        if kind == "sample_slider":
            sym, vmin, vmax, step, sx0, sx1, last_v = arg
            nv = self._calc_sample_slider(vmin, vmax, step, sx0, sx1, event.x)
            if sym == "pad_end":
                nv = int(round(nv))
            if nv != last_v:
                arg[6] = nv
                self._apply_sample_slider(sym, vmin, vmax, step, sx0, sx1, event.x)
                self._refresh_drag()
            return
        if kind == "sample_mode_slider":
            mx0, mx1, last_bm, gate_on = arg
            t = max(0.0, min(0.9999, (event.x - mx0) / max(1.0, mx1 - mx0)))
            bm = int(t * 3)
            if bm != last_bm:
                arg[2] = bm
                self._apply_sample_val("pad_mode", _encode_pad_mode(bm, gate_on))
                self._refresh_drag()
            return
        if kind == "sample_choke_slider":
            kx0, kx1, last_v = arg
            t = max(0.0, min(0.9999, (event.x - kx0) / max(1.0, kx1 - kx0)))
            nv = int(t * 5)
            if nv != last_v:
                arg[2] = nv
                self._apply_sample_seg("pad_choke", 5, kx0, kx1, event.x)
                self._refresh_drag()
            return
        if kind == "perf_xy":
            px0, py0, px1, py1, last_f, last_r = arg
            tx = max(0.0, min(1.0, (event.x - px0) / max(1.0, px1 - px0)))
            ty = max(0.0, min(1.0, (event.y - py0) / max(1.0, py1 - py0)))
            nf = int(round((tx * 200.0 - 100.0) / 2.0)) * 2
            if abs(nf) <= 3:
                nf = 0
            nr = int(round(((1.0 - ty) * 100.0) / 2.0)) * 2
            if nf != last_f or nr != last_r:
                arg[4] = nf
                arg[5] = nr
                self._send_perf_xy(nf, nr, persistent=True)
                self._refresh_drag()
            return
        if kind in ("seq_pad_hold", "pad_hold", "pad_16lvl_hold", "scene_hold", "clr_hold",
                    "choke_hold", "perf_fx_hold", "perf_break_hold", "perf_throw_hold"):
            return
        dy = y0 - event.y
        if abs(dy) < 4:
            return
        self.last_tap = (None, 0.0)
        if kind == "bpm":
            nbpm = max(40, min(240, int(round(start_val + dy * 0.5))))
            if nbpm != arg[0]:
                arg[0] = nbpm
                self._zset("seq_bpm", nbpm)
                self._refresh_drag()

    def _on_release(self, event):
        if self._pending_drag is not None:
            pev = self._pending_drag
            self._pending_drag = None
            if self.drag_info:
                self._apply_motion(pev)
                self._last_drag_draw = 0.0
                self.refresh_gui()
        self._cancel_step_hold()
        self._cancel_wave_hold()
        self._cancel_choke_hold()
        if self.drag_info:
            kind = self.drag_info[0]
            if kind == "slicer_marker":
                p_i = self.drag_info[1][0]
                self.drag_info = None
                self.slicer_drag_mi = None
                self._slicer_audition(p_i, self.slicer_sel)
                self.refresh_gui()
                return
            if kind == "slicer_gesture":
                p_i, wx0, wx1, x0, y0_g, z0, anchor_pct, anchor_frac, moved = self.drag_info[1]
                press_t = self.drag_info[3]
                self.drag_info = None
                if not moved:
                    pts = self.slicer_points
                    tk = ("slicer_wave", p_i)
                    if self.last_tap[0] == tk and (press_t - self.last_tap[1]) < 0.35:
                        self._slicer_add_marker_at(anchor_pct)
                        self.last_tap = (None, 0.0)
                        self._slicer_audition(p_i, self.slicer_sel)
                    else:
                        self.last_tap = (tk, press_t)
                        if len(pts) >= 2:
                            if anchor_pct < pts[0]:
                                si = 0
                            elif anchor_pct > pts[-1]:
                                si = len(pts) - 2
                            else:
                                si = 0
                                for i in range(len(pts) - 1):
                                    if pts[i] <= anchor_pct <= pts[i + 1]:
                                        si = i
                                        break
                            self.slicer_sel = si
                            self._slicer_audition(p_i, si)
                self.refresh_gui()
                return
            if kind == "choke_hold":
                _, grp, t0, _ = self.drag_info
                self.drag_info = None
                cm, cs = self._get_choke_masks()
                if (time.monotonic() - t0) >= 0.35:
                    new_s = cs ^ (1 << grp)
                    self._set_choke_masks(solo_mask=new_s)
                    self._toast("Solo G%d" % (grp + 1) if (new_s & (1 << grp)) else "Solo G%d Off" % (grp + 1), secs=1.5)
                else:
                    new_m = cm ^ (1 << grp)
                    if cs & (1 << grp):
                        self._set_choke_masks(mute_mask=new_m, solo_mask=cs & ~(1 << grp))
                    else:
                        self._set_choke_masks(mute_mask=new_m)
                self.refresh_gui()
                return
            if kind == "perf_xy":
                _, (_px0, _py0, _px1, _py1, last_f, last_r), _y0, _ = self.drag_info
                self.drag_info = None
                if not self.xy_hold_mode:
                    self._send_perf_xy(0, 20, persistent=False)
                else:
                    self.perf_xy_override = (float(last_f), float(last_r), time.monotonic() + 0.30)
                self.refresh_gui()
                return
            if kind == "perf_fx_hold":
                prev = self.drag_info[1]
                self.drag_info = None
                self.perf_fx_local = 0
                self._set_perf_fx_ctl(0, prev_fx=prev)
                self.refresh_gui()
                return
            if kind == "perf_break_hold":
                self.drag_info = None
                self._set_perf_break_ctl(False)
                self.refresh_gui()
                return
            if kind == "perf_throw_hold":
                self.drag_info = None
                self._set_perf_throw_ctl(False)
                self.refresh_gui()
                return
            if kind == "notes_pad_drag":
                _, (p, _last_n, moved), _y0, _sv = self.drag_info
                self.drag_info = None
                self.notes_drag_override = None
                if not moved:
                    self._send_cmd(CMD_TRIG_PAD, b=p, val=110)
                self.refresh_gui()
                return
            if kind == "wave_hold":
                _, (_pad_i, _wx0, _wx1, _x0, _y0, _z0, _ap, _af, moved), t0, _ = self.drag_info
                self.drag_info = None
                if not moved and (time.monotonic() - t0) >= 0.38:
                    self._open_sample_popup(_pad_i)
                self.refresh_gui()
                return
            if kind == "wave_trim":
                self.drag_info = None
                self.wave_drag_which = None
                self.refresh_gui()
                return
            if kind == "step_vel_drag":
                self.drag_info = None
                self.step_drag_override = None
                self.refresh_gui()
                return
            if kind == "step_hold":
                _, (sc, p, st, _x0, _y0), t0, _ = self.drag_info
                self.drag_info = None
                if (time.monotonic() - t0) >= 0.38:
                    self._open_step_popup(sc, p, st)
                else:
                    vel, roll, ch, micro, po, fo = self._step_get_plock(sc, p, st)
                    new_vel = 100 if vel == 0 else 0
                    self._send_cmd(CMD_SET_VEL, a=sc, b=p, c=st, val=new_vel)
                    if new_vel == 0:
                        if roll != 0:
                            self._send_cmd(CMD_SET_ROLL, a=sc, b=p, c=st, val=0)
                        if ch != 100:
                            self._send_cmd(CMD_SET_ROLL, a=sc, b=p, c=st, val=0x80 | 100)
                        if po != 0:
                            self._send_cmd(CMD_SET_VEL, a=sc, b=p, c=st, val=0x80 | 24)  # pitch 0
                        if fo != 0:
                            self._send_cmd(CMD_SET_ROLL, a=sc, b=p, c=st, val=60)        # filter 0
                        if micro != 0:
                            self._send_cmd(CMD_SET_VEL, a=sc, b=p, c=st, val=0xC0 | 30)  # micro 0
                        self._local_set_step(sc, p, st, vel=0, roll=0, chance=100, micro=0, pitch=0, filt=0)
                    else:
                        self._local_set_step(sc, p, st, vel=new_vel)
                    self.refresh_gui()
                return
            if kind == "pad_16lvl_hold":
                _, slot_i, _t0, _ = self.drag_info
                self.drag_info = None
                self._send_cmd(CMD_SET_MOD_AMT, a=6, b=slot_i, c=10, val=0)
                return
            if kind == "scene_hold":
                _, sc_idx, t0, _ = self.drag_info
                self.drag_info = None
                smode = self.shm_hdr[6] if self.shm_hdr else int(round(self._zval("seq_mode", 0)))
                if (time.monotonic() - t0) >= 0.35 and smode >= 1:
                    self._send_cmd(CMD_SET_MOD_AMT, a=6, c=5, val=sc_idx)
                    self._toast("1-Bar Fill: Sc %s" % SCENE_NAMES[sc_idx & 7], secs=1.8)
                else:
                    self._zset("seq_scene", sc_idx + 1)
                self.refresh_gui()
                return
            if kind == "clr_hold":
                _, (sc, p), t0, _ = self.drag_info
                self.drag_info = None
                undo_av = int(self.shm_hdr[23]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
                if (time.monotonic() - t0) >= 0.40 and undo_av:
                    self._send_cmd(CMD_SET_MOD_AMT, a=6, c=4, val=0)
                    self._toast("Undo last dub", secs=1.8)
                else:
                    self._send_cmd(CMD_CLEAR_PAD, a=sc, b=p)
                    self._local_clear_pad(sc, p)
                self.refresh_gui()
                return
            if kind == "pad_hold":
                _, pad_i, t0, _ = self.drag_info
                self.drag_info = None
                self._send_cmd(CMD_SET_MOD_AMT, a=5, b=pad_i, c=10, val=0)
                rpt_div = int(self.shm_hdr[19]) if (self.shm_hdr and len(self.shm_hdr) >= 30) else 0
                pad_mode = int(self.pads_data[pad_i][6]) if (self.pads_data and 0 <= pad_i < len(self.pads_data)) else 0
                if rpt_div == 0 and pad_mode not in (1, 3, 4) and (time.monotonic() - t0) >= 0.40:
                    mask = int(round(self._zval("mute_mask", 0)))
                    self._zset("mute_mask", mask ^ (1 << pad_i))
                    self.refresh_gui()
                return
            if kind == "seq_pad_hold":
                _, pad_i, t0, _ = self.drag_info
                if (time.monotonic() - t0) >= 0.40:
                    mask = int(round(self._zval("mute_mask", 0)))
                    self._zset("mute_mask", mask ^ (1 << pad_i))
                    self.refresh_gui()
        self.drag_info = None
