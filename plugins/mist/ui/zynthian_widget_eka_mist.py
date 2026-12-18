#!/usr/bin/python3
# -*- coding: utf-8 -*-
# Eka Mist widget. Tabs (top left): Wave, Grain, Pitch, Filter, Mod.
# Wave:
# - The sample path is the "sample" LV2 parameter (atom:Path, notOnGUI): a tap opens Zynthian's file selector.
# - The worker prepares waveform extrema; host monitor pages deliver them for a cached image:
#   marks move over a plain image, which is cheap to redraw (a big filled polygon was not, on the Pi).
# - Zynthian owns monitor polling and refreshes; unchanged items send no Canvas commands.
# - The plugin's own state comes from its output ports: status (0 empty, 1 loading, 2 loaded, 3 error), seconds.
# - Window zone (from the Position and Window knobs), playhead and grain read positions (output ports
#   playhead, grain1..16: 0..1 of the sample, -1 = none). The marks are moved, not recreated, and only
#   when they changed.
# Grain:
# - The window shape of the Shape knob (same formula as grain_core.c, after Mutable Instruments Beads),
#   Size, Density and the mean overlap; the number of voices (LV2 parameter voices 0..8): 1 = mono,
#   a second tap on 1 makes it L = mono with legato (voices 0); Glide (mono portamento, ms): finger up/down.
# Pitch:
# - One octave: notes of the Quantize scale lit, the tonic filled, sounding notes (outputs note1..8) dotted;
#   a tap on a key sets the tonic (LV2 parameter key); scale buttons set the scale (LV2 parameter scale).
# Filter:
# - The response of the voice filter for the knobs (Cutoff, Resonance, Type, Key Track at C4): the TPT SVF of
#   grain_core.c is the bilinear transform of the analog prototype, so |H| is the analog formula at
#   w = tan(pi f / sr) / tan(pi fc / sr).
# Mod:
# - The 8 x 9 grid (LV2 parameters m_<source>_<destination>, -100..100): a finger up/down changes a cell,
#   a double tap resets it; colour = sign, brightness = depth; sources in use are lit.
#   Key = the note from C4, 100 at two octaves up (C6) or down (C2).
# - LFO 1/2: a tap changes the shape; the small button in its corner: +- (LFO -1..1) or + (0..1); the sync button: a tap = Free / Key / Tempo. It shows what the LFO Rate
#   knob (0..100) means in that mode: Hz in Free/Key, a cycle length (8 bars .. 1/32) in Tempo.
#   Env 1/2 shape and Mod Depth: finger up/down.
# X-Mod:
# - The same 8 sources onto the modulators (LV2 parameters x_<source>_<destination>, -100..100): LFO 1/2 Rate and
#   Env 1/2 Time (x 2^(+-3) at 100), LFO 1/2 Amount (the LFO times 0..1: a positive cell fades it in with the
#   source, only negative cells fade it out). Rate cells of a tempo LFO are greyed out (they do nothing).
# Tabs and knob pages go together: a tap on a tab selects its knob page (Wave -> Position, Grain, Pitch,
# Filter, Mod) through Zynthian's control screen; turning to such a page shows its tab.
# - At the top right, in a small font: the name of the current knob page (screen_title of Zynthian's control screen).
import difflib
import json
import logging
import os
import math
import random
import re
import subprocess
import tempfile
import time
import tkinter
import tkinter.font
import urllib.parse

from zyngui import zynthian_gui_config
from zyngui import zynthian_widget_base

MULTI_INSTANCE = True

REFRESH_SEC = 0.10
KNOB_ACTIVE_HOLD_SEC = 0.30
KNOB_MONITOR_SEC = 0.25
DRAG_INTERVAL = 0.033
WAVE_POLL_SEC = 0.025

NPEAKS = 1024                   # min/max pairs over the whole file
ST_EMPTY, ST_LOADING, ST_LOADED, ST_ERROR = range(4)
WAVE_COLOR = "#4dabf7"
CLIP_COLOR = "#ff6b6b"           # waveform columns past 0 dBFS after the sample gain
MARKER_COLOR = "#ffd43b"         # start and end markers
MARK_MAX = 10000                 # marker unit: 1/10000 of the sample
MARK_MIN_GAP = 10                # the markers keep at least 0.1 % apart
NORM_COLOR = "#51cf66"           # gain slider: the normalize point
GAIN_MAX = 240                   # sample gain, tenths of a dB, both ways
NORM_DB = -1.0                   # normalize: the sample peak goes here
GAIN_REBUILD = 0.15              # s: waveform redrawn at most this often while the gain is dragged
ZONE_COLOR = "#1d2a38"
PLAYHEAD_COLOR = "#ffffff"
GRAIN_COLOR = "#ffd43b"
NGRAIN_MARKS = 16
TABS = ["Wave", "Grain", "Pitch", "Filter", "Mod", "X-Mod"]
MOD_SRCS = [("lfo1", "LFO1"), ("lfo2", "LFO2"), ("env1", "Env1"), ("env2", "Env2"), ("vel", "Vel"),
            ("key", "Key"), ("wheel", "Wheel"), ("rnd", "Rnd")]
MOD_DSTS = [("position", "Pos"), ("scan", "Scan"), ("spray", "Spray"), ("size", "Size"), ("density", "Dens"),
            ("pitch", "Pitch"), ("pan", "Pan"), ("level", "Lvl"), ("cutoff", "Cut")]
LFO_SHAPES = ["Sine", "Tri", "Saw up", "Saw dn", "Square", "S&H", "Smooth"]
LFO_SYNCS = ["Free", "Key", "Tempo"]
LFO_DIVS = ["8 bars", "4 bars", "2 bars", "1 bar", "1/2", "1/4", "1/4T", "1/8", "1/8T", "1/16", "1/16T", "1/32"]  # gc_div_names
LFO_MIN, LFO_MAX = 0.01, 20.0   # Hz at Rate 0 and 100 (GC_LFO_MIN/MAX, gc_rate_hz)
TAB_GROUPS = ["g_position", "g_grain", "g_pitch", "g_filter", "g_mod", "g_mod"]   # knob page (port group) of each tab
MOD_DSTS_SHORT = ["Pos", "Scn", "Spr", "Siz", "Dns", "Pit", "Pan", "Lvl", "Cut"]   # when the full names do not fit
# X-Mod tab: the same sources onto the modulators (LV2 parameters x_<source>_<destination>, GC_XDST_*)
XMOD_DSTS = [("lfo1_rate", "L1 Rate"), ("lfo2_rate", "L2 Rate"), ("lfo1_amt", "L1 Amt"), ("lfo2_amt", "L2 Amt"),
             ("env1_time", "E1 Time"), ("env2_time", "E2 Time")]
XMOD_DSTS_SHORT = ["L1R", "L2R", "L1A", "L2A", "E1T", "E2T"]
MOD_POS = (77, 171, 247)        # positive cells: blue
MOD_NEG = (255, 146, 43)        # negative cells: orange
DOUBLE_TAP = 0.35               # s
DRAG_PX = 1.5                   # px of finger movement per step (1 %)
GLIDE_MAX = 2000
BEND_MAX = 24
BEND_DEFAULT = 2
ROOT_PER_PX = 0.125            # semitones of Root per px
TUNE_PER_PX = 0.5              # cents of Tune per px
FILTER_TYPES = ["LP", "HP", "BP", "Notch", "Comb", "Vowel"]   # the Type knob; 0..2 kept (snapshots)
FILTER_SLOPES = (12, 24)                          # LP / HP / BP slope switch in the widget (dB/oct)
# engine types (grain_core.h): 0 LP 1 HP 2 BP 3 LP24 4 HP24 5 Notch 6 Comb 7 Vowel 8 BP24
_FT12, _FT24 = (0, 1, 2, 5, 6, 7), (3, 4, 8, 5, 6, 7)


def engine_ftype(knob, slope24):
    """Type knob + slope switch -> the engine's filter type (gc_ftype)"""
    knob = min(max(int(knob), 0), len(FILTER_TYPES) - 1)
    return (_FT24 if slope24 else _FT12)[knob]
SR = 48000.0
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_name(n):
    """MIDI note number -> name with octave, C4 = 60."""
    n = int(n)
    return "%s%d" % (NOTE_NAMES[n % 12], n // 12 - 1)
# the same scales as gc_scale_names / scale_steps in grain_core.c
SCALES = [("Chromatic", list(range(12))), ("Major", [0, 2, 4, 5, 7, 9, 11]), ("Minor", [0, 2, 3, 5, 7, 8, 10]),
          ("Dorian", [0, 2, 3, 5, 7, 9, 10]), ("Phrygian", [0, 1, 3, 5, 7, 8, 10]),
          ("Lydian", [0, 2, 4, 6, 7, 9, 11]), ("Mixolydian", [0, 2, 4, 5, 7, 9, 10]),
          ("Harm. minor", [0, 2, 3, 5, 7, 8, 11]), ("Mel. minor", [0, 2, 3, 5, 7, 9, 11]),
          ("Major pent.", [0, 2, 4, 7, 9]), ("Minor pent.", [0, 3, 5, 7, 10]), ("Blues", [0, 3, 5, 6, 7, 10]),
          ("Octaves", [0]), ("Fifths", [0, 7])]
BLACK_KEYS = (1, 3, 6, 8, 10)
NOTE_COLOR = "#ffd43b"
TAB_COLOR = "#4dabf7"
BUTTON_ON = "#4dabf7"
BUTTON_OFF = "#2a2a2a"
MAX_VOICES = 8
ZONE_BAND = 5                   # px: the Window zone is a band above the waveform
GRAIN_STRIP = 9                 # px: grain marks are ticks in a strip between the band and the waveform

# ---------- Freesound Browser constants & helpers (shared with Eka Pads) ----------
FREESOUND_API_URL = "https://freesound.org/apiv2/search/text/"
FREESOUND_API_BASE = "https://freesound.org/apiv2"
FREESOUND_FIELDS = "id,name,duration,tags,previews,username,avg_rating,pack"
FREESOUND_TAGS = (
    "pad", "drone", "ambient", "texture", "vocal", "piano",
    "strings", "guitar", "synth", "bell", "field", "loop",
)
FREESOUND_DUR_FILTERS = (
    ("Any", None),
    ("<5s", 5.0),
    ("<15s", 15.0),
    ("<30s", 30.0),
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

FS_BG = "#161820"
FS_PANEL = "#20232e"
FS_ACCENT = "#38d9a9"
_FS_FONT_CACHE = {}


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
    "pad":     ("pad synth", "(tag:pad OR tag:pads)"),
    "drone":   ("drone", "tag:drone"),
    "ambient": ("ambient", "(tag:ambient OR tag:atmospheric OR tag:atmosphere)"),
    "texture": ("texture", "(tag:texture OR tag:soundscape)"),
    "vocal":   ("vocal", "(tag:vocal OR tag:voice OR tag:choir)"),
    "piano":   ("piano", "(tag:piano OR tag:keys)"),
    "strings": ("strings", "(tag:strings OR tag:string OR tag:violin OR tag:cello)"),
    "guitar":  ("guitar", "tag:guitar"),
    "synth":   ("synth", "(tag:synth OR tag:synthesizer)"),
    "bell":    ("bell", "(tag:bell OR tag:chime OR tag:kalimba OR tag:marimba)"),
    "field":   ("field recording", "(tag:field-recording OR tag:field OR tag:nature)"),
    "loop":    ("loop", "tag:loop"),
}

FREESOUND_VOCAB = (
    "acoustic", "african", "ambient", "analog", "arp", "atmosphere", "atmospheric",
    "bass", "beat", "bell", "birds", "bongo", "boom", "brass", "break", "brush",
    "cello", "chime", "choir", "chord", "cinematic", "clap", "clarinet", "conga",
    "crisp", "cymbal", "dark", "deep", "delay", "dirty", "distorted", "drone",
    "drum", "drums", "dub", "electric", "electro", "electronic", "epic", "ethereal",
    "ethnic", "field", "flute", "forest", "funk", "glass", "glitch", "gong",
    "granular", "groove", "guitar", "harp", "heavy", "hihat", "hit", "horn",
    "huge", "impact", "indian", "industrial", "jazz", "kalimba", "keys", "kick",
    "koto", "latin", "lead", "lofi", "loop", "marimba", "metal", "metallic",
    "minimal", "modular", "nature", "noise", "ocean", "orchestral", "organ",
    "oriental", "pad", "pads", "percussion", "piano", "pluck", "rain", "reverb",
    "rhodes", "riser", "rock", "sample", "sax", "shaker", "short", "sitar",
    "snare", "soft", "sound", "soundscape", "space", "stab", "steel", "string",
    "strings", "sub", "sweep", "synth", "tabla", "taiko", "tape", "techno",
    "texture", "thunder", "tribal", "trumpet", "vintage", "vinyl", "violin",
    "vocal", "voice", "warm", "water", "wind", "wood", "world",
)


def _freesound_fix_typos(query):
    """Auto-correct obvious touchscreen typos against common audio/instrument terms."""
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


def _fs_measure_text(text, fam, fsize):
    if not text:
        return 0.0
    key = (fam, int(fsize))
    fobj = _FS_FONT_CACHE.get(key)
    if fobj is None:
        try:
            fobj = tkinter.font.Font(family=fam, size=int(fsize))
        except Exception:
            fobj = False
        _FS_FONT_CACHE[key] = fobj
    if fobj:
        try:
            return float(fobj.measure(text))
        except Exception:
            pass
    return float(len(text)) * max(5.0, float(fsize) * 0.78)


def _fs_fit_text_line(text, max_w, fam, fsize, ellipsis="\u2026"):
    if not text or _fs_measure_text(text, fam, fsize) <= max_w:
        return text
    lo, hi = 1, len(text)
    best = ellipsis
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = text[:mid].rstrip(" _-") + ellipsis
        if _fs_measure_text(cand, fam, fsize) <= max_w:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def window_value(x, shape):
    """Grain window at x in 0..1 for Shape 0..1: square, decay (1/3), bell (2/3), reverse (1).
    The same formula as envelope_shape()/window_value() in grain_core.c."""
    sustain = max(1.0 - 3.0 * shape, 0.0)
    t = (shape - 1.0 / 3.0) * 1.5
    t = 0.0 if t < 0.0 else (t * t * t * 4.0 if t < 0.5 else t)
    attack = t
    release = (1.0 - attack) * (1.0 - sustain)
    smooth = 2.0 * attack if attack < 0.5 else 2.0 - 2.0 * attack
    a, u, r = max(attack, 0.02), sustain, max(release, 0.04)
    extra = a + u + r - 1.0
    if extra > 0.0:
        if u >= extra:
            u -= extra
        else:
            over = extra - u
            u = 0.0
            if a > r:
                a -= over
            else:
                r -= over
    r = 1.0 - a - u
    if x <= 0.0 or x >= 1.0:
        return 0.0
    if x < a:
        q = x / a
        return q + (q * q * (3 - 2 * q) - q) * smooth
    if x < a + u:
        return 1.0
    q = (1.0 - x) / r
    base = q ** 4
    return base + (q * q * (3 - 2 * q) - base) * smooth


def rate_hz(units):
    """LFO Rate knob (0..100) in Free/Key: Hz, logarithmic (gc_rate_hz)"""
    x = min(max(units, 0.0), 100.0) / 100.0
    return LFO_MIN * (LFO_MAX / LFO_MIN) ** x


def rate_div(units):
    """LFO Rate knob (0..100) in Tempo: index into LFO_DIVS (gc_rate_div; C lrintf rounds half to even too)"""
    return int(round(min(max(units, 0.0), 100.0) * (len(LFO_DIVS) - 1) / 100.0))


def hz_text(hz):
    return "%.2f Hz" % hz if hz < 0.995 else ("%.1f Hz" % hz if hz < 9.95 else "%.0f Hz" % hz)


def lfo_value(shape, ph, a=0.6, b=-0.4):
    """LFO shapes of grain_core.c (gc_lfo_value); a, b: example random steps for S&H and smooth."""
    import math
    if shape == 1:
        return 4 * ph - 1 if ph < 0.5 else 3 - 4 * ph
    if shape == 2:
        return 2 * ph - 1
    if shape == 3:
        return 1 - 2 * ph
    if shape == 4:
        return 1.0 if ph < 0.5 else -1.0
    if shape == 5:
        return a if ph < 0.5 else b
    if shape == 6:
        q = (ph * 2) % 1.0
        x, y = (a, b) if ph < 0.5 else (b, -a)
        return x + (y - x) * q * q * (3 - 2 * q)
    return math.sin(2 * math.pi * ph)


def env_value(shape, t, time=1.0):
    """Env 1/2 of grain_core.c (gc_env_value)."""
    att, dec = shape * time, (1.0 - shape) * time
    if t < att:
        return t / att
    if dec < 0.001:
        return 1.0
    u = (t - att) / dec
    return 0.0 if u >= 1.0 else (1.0 - u) ** 2


def mix(rgb, f, bg=(42, 42, 42)):
    """Colour between the cell background and rgb, f in 0..1."""
    return "#%02x%02x%02x" % tuple(int(bg[k] + (rgb[k] - bg[k]) * f) for k in range(3))


VOWEL_F = [(650, 1080, 2650, 3500, 4500), (400, 1700, 2600, 3500, 4500), (290, 1870, 2800, 3600, 4600),
           (400, 800, 2600, 3300, 4300), (350, 600, 2700, 3300, 4300)]
VOWEL_A = [(1, 0.70, 0.50, 0.35, 0.25), (1, 0.55, 0.45, 0.35, 0.25), (1, 0.50, 0.35, 0.35, 0.25),
           (1, 0.60, 0.30, 0.30, 0.20), (1, 0.40, 0.25, 0.25, 0.20)]
VOWEL_GAIN = 3.0
VOWEL_BW = (80, 90, 120, 150, 200)
VOWEL_AIR_HZ, VOWEL_AIR = 6000.0, 0.5             # the input's top added back: the voice is not dull
VOWEL_LOW_HZ, VOWEL_LOW = 200.0, 0.25             # and its bottom, quieter (-12 dB): the body


def cutoff_hz(u):
    """Cutoff knob units 0..100 -> Hz: 20 * 1000^(u / 100), a tenth of an octave per step (gc_cutoff_hz)"""
    return 20.0 * 1000.0 ** (min(max(u, 0.0), 100.0) / 100.0)


def vowel_pos(fc):
    """Vowel filter: 0..4 = A E I O U, evenly over the Cutoff knob (gc_vowel_pos)"""
    import math
    fc = min(max(fc, 20.0), 20000.0)
    return 4.0 * math.log(fc / 20.0) / math.log(1000.0)


def filter_gain(f, fc, res, ftype, sr=SR, mix=1.0, lows=None, highs=None):
    """|H| of the voice filter at f Hz, as grain_core.c computes it: the TPT SVF is the bilinear transform of
    the analog prototype, so H is the analog formula at w = tan(pi f / sr) / tan(pi fc / sr).
    mix: the dry/wet Mix 0..1, |dry + mix (H - dry)|."""
    return abs(1.0 + mix * (filter_resp(f, fc, res, ftype, sr, lows, highs) - 1.0))


def filter_resp(f, fc, res, ftype, sr=SR, lows=None, highs=None):
    """Complex H of the voice filter at f Hz (see filter_gain); lows/highs: Vowel Lows/Highs 0..1."""
    import cmath
    import math
    top = 0.45 * sr
    fc = min(max(fc, 20.0), top)
    fw = math.tan(math.pi * min(f, 0.499 * sr) / sr)

    def svf(fcut, k):
        s = 1j * fw / math.tan(math.pi * fcut / sr)
        d = s * s + k * s + 1.0
        return 1.0 / d, s / d, s * s / d          # low, band, high

    k = 1.4142136 * (1.0 - res) + 0.05 * res
    if ftype in (3, 4):                           # 24 dB: two Butterworth stages, Resonance on the second
        a, b = svf(fc, 1.847759), svf(fc, 0.765367 * (1.0 - res) + 0.05 * res)
        return a[0] * b[0] if ftype == 3 else a[2] * b[2]
    if ftype == 6:                                # comb: y = x + fb y[n - sr/fc], scaled by sqrt(1 - fb^2)
        fb = 0.3 + 0.67 * res
        return math.sqrt(1.0 - fb * fb) / (1.0 - fb * cmath.exp(-2j * math.pi * f / fc))
    if ftype == 7:                                # five formants, two band-passes each, gliding; plus the air and the body
        pos = vowel_pos(fc)
        i0 = min(int(pos), 3)
        t = pos - i0
        bw = 1.6 - 1.2 * res
        h = 0j
        for n in range(5):
            ff = min(VOWEL_F[i0][n] + t * (VOWEL_F[i0 + 1][n] - VOWEL_F[i0][n]), top)
            kk = min(max(VOWEL_BW[n] * bw / ff, 0.02), 2.0)
            amp = VOWEL_GAIN * kk * kk * (VOWEL_A[i0][n] + t * (VOWEL_A[i0 + 1][n] - VOWEL_A[i0][n]))
            h += amp * svf(ff, kk)[1] ** 2
        lows = VOWEL_LOW if lows is None else lows
        highs = VOWEL_AIR if highs is None else highs
        return h + highs * svf(min(VOWEL_AIR_HZ, top), 1.4142136)[2] + lows * svf(VOWEL_LOW_HZ, 1.4142136)[0]
    lo, band, hi = svf(fc, k)
    if ftype == 8:
        return k * band * band                    # BP 24: two band-passes, the peak of one
    if ftype == 1:
        return hi
    if ftype == 2:
        return band
    if ftype == 5:
        return lo + hi                       # notch = low + high
    return lo


class zynthian_widget_eka_mist(zynthian_widget_base.zynthian_widget_base):

    def __init__(self, parent):
        super().__init__(parent)
        self._item_coords = {}
        self._item_options = {}
        self._layers = {}
        self._building = {}
        self._reorder = {}
        self._layer_order = {}
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None
        self.peaks = None            # peaks of the file in peaks_path
        self.peaks_path = None
        self._wave_gen = None
        self._wave_path = None
        self._wave_request = 0
        self._wave_wait = 0
        self._wave_parts = {}
        self._wave_ready = False
        self._wave_scale = 1.0
        self.wave_size = None        # (width, height, gain) the waveform was drawn for
        self.wave_built = 0.0        # when it was drawn
        self.gain_view = None        # values the gain slider was drawn for
        self.mark_view = None        # values the start and end markers were drawn for
        self.info = None             # text shown now, to redraw it only when it changes
        self.title = None            # knob page name shown now
        self.zone = None             # (position, window, size) the zone was drawn for
        self.marks = None            # canvas items: [playhead] + grain marks
        self.mark_state = []         # last (x, shown) of each mark
        self.wave_img = None         # PhotoImage of the waveform (kept: Tk drops images without a reference)
        self.header_h = {}           # font size -> line height
        self.tab = 0
        self.tabs_drawn = None       # (tab, size) the tab bar was drawn for
        self.tab_boxes = []          # (x0, x1) of each tab
        self.wave_shown = False      # the waveform image is on the canvas
        self.grain_view = None       # values the Grain tab was drawn for
        self.buttons = []            # Grain and Pitch tabs: (x0, y0, x1, y1, symbol, value)
        self.pitch_view = None       # values the Pitch tab was drawn for
        self.filter_view = None      # values the Filter tab was drawn for
        self.filter_live = object()      # live filter cutoff marker on the Filter tab
        self.mod_items = None        # Mod tab: {(s, d): (rect, text)} and side controls
        self.mod_vals = {}           # values the cells were drawn with
        self.mod_side = None         # values the side controls were drawn for
        self.drag = None             # (symbol, start value, start y or x, lo, hi, per px[, "x"]) while a finger is down
        self._last_drag_ts = 0.0
        self._pending_drag = None
        self.last_tap = (None, 0.0)  # (symbol, time) for a double tap
        self.last_group = None       # knob page (port group symbol) seen on the previous refresh
        self.pitch_notes = None      # sounding pitch classes drawn
        # Freesound browser state
        self.fs_popup = False
        self.fs_orig_sample = None   # original sample path when popup opened
        self.fs_session_files = set()  # paths freshly downloaded in this session (auto-cleaned if unused)
        self.fs_query = ""
        self.fs_tags = []
        self.fs_dur_idx = 2          # default <15s (great for granular textures/pads/loops)
        self.fs_sort_idx = 0         # 0=Auto, 1=Pop, 2=Top*, 3=New, 4=Short
        self.fs_mode = "search"      # "search" | "similar" | "pack" | "saved"
        self.fs_mode_arg = None      # (id, label) for similar/pack
        self.fs_recent = []          # recent search queries (loaded on open)
        self.fs_page = 1
        self.fs_total_pages = 1
        self.fs_total_count = 0
        self.fs_results = []
        self.fs_status = ""
        self.fs_busy = False
        self.fs_dl_id = None
        self.fs_req_gen = 0
        self.fs_loaded_id = None     # sound_id currently loaded via Freesound
        self.fs_sel = -1             # highlighted result row index (for ALT arrow cursor)
        self._fs_auto_pick = None    # None | "first" | "last" after page turn via arrow keys
        self._fs_nav_queue = []      # thread-safe queue of arrow/back actions drained on Tk main thread
        self._fs_pending_query = None
        self._fs_pending_key = None
        self._fs_fb_level = 0        # 0=exact, 1=wider duration, 2=OR multi-word broad match
        self._fs_eff_query = ""
        self._fs_page_cache = {}     # cache_key -> (items, count, total_pages, status_note)
        self._fs_search_job = None   # (proc, tmp_path, gen, cache_key)
        self._fs_dl_job = None       # (proc, tmp_path, dst_path, sid, sname)
        self._fs_prefetch_job = None  # (proc, tmp_path, dst_path, sid)
        self._fs_view_key = None     # cached render key for zero-idle-cost redraws
        self.fs_hit_boxes = []       # [(x0, y0, x1, y1, action, arg), ...]
        self.widget_canvas = tkinter.Canvas(
            self, highlightthickness=0, relief='flat',
            bg=zynthian_gui_config.color_bg)
        self.widget_canvas.grid(sticky='news')
        self.widget_canvas.bind("<ButtonPress-1>", self._on_press)
        self.widget_canvas.bind("<B1-Motion>", self._on_motion)
        self.widget_canvas.bind("<ButtonRelease-1>", self._on_release)
        self.widget_canvas.bind("<Unmap>", self._on_unmap)

    def _coords(self, item, *coords):
        if self._item_coords.get(item) != coords:
            self.widget_canvas.coords(item, *coords)
            self._item_coords[item] = coords

    def _configure(self, item, **options):
        previous = self._item_options.setdefault(item, {})
        changed = {key: value for key, value in options.items()
                   if key not in previous or previous[key] != value}
        if changed:
            self.widget_canvas.itemconfigure(item, **changed)
            previous.update(changed)

    def _begin_layer(self, tag):
        self._building[tag] = []
        self._reorder[tag] = False

    def _create(self, kind, *coords, **options):
        tags = options.get("tags", ())
        tag = tags if isinstance(tags, str) else tags[0]
        if tag not in self._building:
            # Items outside a rebuilt layer are created once by their view.
            item = getattr(self.widget_canvas, "create_" + kind)(*coords, **options)
            self._item_coords[item] = coords
            self._item_options[item] = dict(options)
            return item
        index = len(self._building[tag])
        key = (tag, index, kind, tuple(sorted(options)))
        previous = self._layer_order.get(tag, ())
        if index >= len(previous) or previous[index] != key:
            self._reorder[tag] = True
        self._building[tag].append(key)
        item = self._layers.get(key)
        options.setdefault("state", "normal")
        if item is None:
            item = getattr(self.widget_canvas, "create_" + kind)(*coords, **options)
            self._layers[key] = item
            self._item_coords[item] = coords
            self._item_options[item] = dict(options)
        else:
            self._coords(item, *coords)
            self._configure(item, **options)
            if self._reorder[tag]:
                self.widget_canvas.tag_raise(item)
        return item

    def _finish_layers(self):
        if not self._building:
            return
        used = {tag: set(keys) for tag, keys in self._building.items()}
        for key, item in self._layers.items():
            if key[0] in used and key not in used[key[0]]:
                self._configure(item, state="hidden")
        self._layer_order.update(self._building)
        self._building.clear()

    def _read_param_snapshot(self):
        proc = self.processor
        if proc is None:
            return None
        ctrls = getattr(proc, "controllers_dict", None)
        if not ctrls:
            return None
        return (
            self._current_group(),
            self._page_title(),
            tuple((sym, ctrl.value) for sym, ctrl in ctrls.items() if sym != "wave_page"),
        )

    def _wave_paging(self):
        monitors = self.monitors
        if not monitors or "wave_a" not in monitors:
            return False
        status = monitors.get("status", ST_EMPTY)
        return status == ST_LOADING or (status == ST_LOADED and not self._wave_ready)

    def update(self):
        if not getattr(self, "shown", True):
            return
        zc = getattr(self, "zyngui_control", None)
        if zc is not None and not getattr(zc, "shown", True):
            return
        if self.processor is None:
            return

        now = time.monotonic()
        fs_changed = False
        if self.fs_popup:
            self._fs_poll_jobs()
            fs_changed = (self._fs_view_key != self._fs_current_view_key())
        snap = self._read_param_snapshot()
        if self._last_update_params is None:
            self._last_update_params = snap
            params_changed = False
        else:
            params_changed = (snap != self._last_update_params)
            if params_changed:
                self._last_update_params = snap
                self._last_param_ts = now

        if self._wave_paging():
            interval = WAVE_POLL_SEC
        elif (now - self._last_param_ts) < KNOB_ACTIVE_HOLD_SEC:
            interval = KNOB_MONITOR_SEC
        else:
            interval = REFRESH_SEC

        if self._last_monitor_ts <= 0.0 or (now - self._last_monitor_ts) >= interval:
            self._last_monitor_ts = now
            super().update()
        elif params_changed or fs_changed:
            # Fast incremental redraw without blocking on Jalv monitor IPC
            self.refresh_gui()

    def show(self):
        self._last_monitor_ts = 0.0
        super().show()

    def hide(self):
        self.drag = None
        self.last_tap = (None, 0.0)
        if self.fs_popup:
            self._fs_close(redraw=False)
        super().hide()

    def destroy(self):
        self.hide()
        super().destroy()

    def set_processor(self, processor):
        if self.processor is not processor:
            if self.fs_popup:
                self._fs_close(redraw=False)
            self.monitors = None
            self.peaks = None
            self.peaks_path = None
            self.wave_size = None
            self._wave_gen = None
            self._wave_ready = False
            self._wave_parts.clear()
            self.drag = None
            self.last_tap = (None, 0.0)
        self._last_monitor_ts = 0.0
        self._last_param_ts = 0.0
        self._last_update_params = None
        super().set_processor(processor)

    def on_size(self, event):
        if not super().on_size(event):
            return
        self.widget_canvas.grid(row=0, column=0, sticky='news')
        self.wave_size = None
        self._clear()
        self.refresh_gui()

    def _clear(self):
        """Empty canvas: everything is drawn again on the next refresh (tab switch, resize)."""
        self.widget_canvas.delete("all")
        self._item_coords.clear()
        self._item_options.clear()
        self._layers.clear()
        self._building.clear()
        self._layer_order.clear()
        self._reorder.clear()
        self.info = None
        self.title = None
        self.zone = None
        self.marks = None
        self.mark_state = []
        self.tabs_drawn = None
        self.wave_shown = False
        self.grain_view = None
        self.pitch_view = None
        self.pitch_notes = None
        self.filter_view = None
        self.filter_live = object()
        self.mod_items = None
        self.mod_vals = {}
        self.mod_side = None
        self.drag = None
        self.glide_box = None
        self.mix_box = None
        self.lows_box = self.highs_box = None
        self.slope_boxes = []
        self.bend_box = None
        self.wave_boxes = {}
        self.wave_ctl = None
        self.gain_view = None
        self.mark_view = None
        self.buttons = []
        self._fs_view_key = None
        self.fs_hit_boxes = []

    # ---------- plugin access ----------
    def _sample_ctrl(self):
        try:
            return self.processor.controllers_dict["sample"]
        except Exception:
            return None

    def _path(self):
        z = self._sample_ctrl()
        p = str(z.value) if z is not None and z.value else ""
        return "" if p == "_" else p

    def _page_title(self):
        try:
            return str(self.zyngui_control.screen_title or "")
        except Exception:
            return ""

    def _fit_font(self, text, room, size=None):
        """The largest font from `size` (default: the normal one) down to 7 in which text is at most room wide."""
        fam = zynthian_gui_config.font_family
        top = size or self._font_size()
        key = (text, int(room), top)
        cache = self.__dict__.setdefault("fit_cache", {})
        if key in cache:
            return cache[key]
        if len(cache) > 500:
            cache.clear()
        fonts = self.__dict__.setdefault("fit_fonts", {})
        out = (fam, 7)
        for fs in range(top, 6, -1):
            try:
                if fs not in fonts:
                    fonts[fs] = tkinter.font.Font(family=fam, size=fs)
                if fonts[fs].measure(text) <= room:
                    out = (fam, fs)
                    break
            except Exception:
                out = (fam, fs)
                break
        cache[key] = out
        return out

    def _btn_h(self):
        """Height of a row of touch buttons or sliders, sized for fingers."""
        fs = self._font_size()
        h = max(int(self.height), 60)
        return max(2 * fs + 6, min(60, int(h * 0.135)))

    def _btn_font_size(self):
        fs = self._font_size()
        return min(15, fs + 2) if self._btn_h() >= 46 else fs

    def _line_h(self):
        """Height reserved for a single-line status caption at the bottom."""
        fs = self._font_size()
        return max(20, fs + 12)

    def _header_h(self):
        """Height of the tab bar, sized for fingers."""
        fs = self._font_size()
        if fs not in self.header_h:
            try:
                f = tkinter.font.Font(family=zynthian_gui_config.font_family, size=fs)
                self.header_h[fs] = f.metrics("linespace") + 4
            except Exception:
                self.header_h[fs] = 2 * fs
        h = max(int(self.height), 60)
        return max(self.header_h[fs], min(54, int(h * 0.12)))

    def _font_size(self):
        return max(8, min(max(self.height, 20) // 14, 13))

    @staticmethod
    def _hit(x0, y0, x1, y1, x, y, pad=2):
        return x0 - pad <= x <= x1 + pad and y0 - pad <= y <= y1 + pad

    @staticmethod
    def _stretch_tabs(widths, target):
        """Grow the narrowest tabs first until the row fills target, giving every tab a wide touch target."""
        extra = target - sum(widths)
        if extra <= 0:
            return widths
        ws = [float(x) for x in widths]
        while extra > 0.5:
            lo = min(ws)
            lows = [i for i, x in enumerate(ws) if x <= lo + 0.5]
            higher = [x for x in ws if x > lo + 0.5]
            step = min(extra / len(lows), (min(higher) - lo) if higher else extra / len(lows))
            for i in lows:
                ws[i] += step
            extra -= step * len(lows)
        return [int(x) for x in ws]

    # ---------- tab <-> knob page ----------
    def _page_rows(self):
        """Zynthian's list of control pages: (index, group symbol) of this processor's pages."""
        try:
            rows = self.zyngui_control.list_data
        except Exception:
            return []
        out = []
        for i, row in enumerate(rows):
            if len(row) >= 5 and row[0] and row[3] is self.processor:
                out.append((i, row[0]))
        return out

    def _select_page(self, tab):
        """A tab shows its knob page: Wave -> Position, Grain, Pitch, Filter, Mod."""
        for i, group in self._page_rows():
            if group == TAB_GROUPS[tab]:
                try:
                    self.zyngui_control.select(i)
                except Exception as e:
                    logging.debug("Eka Mist widget: can't select page %s => %s", group, e)
                return

    def _current_group(self):
        try:
            info = self.zyngui_control.screen_info
            if info and len(info) >= 5 and info[3] is self.processor:
                return info[0]
        except Exception:
            pass
        return None

    def _follow_page(self):
        """The knob page changed (a knob or the menu): show its tab. Pages without a tab keep the tab."""
        group = self._current_group()
        if group == self.last_group:
            return
        self.last_group = group
        if group in TAB_GROUPS and TAB_GROUPS.index(group) != self.tab:
            self.tab = TAB_GROUPS.index(group)
            self._clear()

    def _zval(self, sym, default):
        try:
            return float(self.processor.controllers_dict[sym].value)
        except Exception:
            return default

    def _zset(self, sym, value):
        try:
            z = self.processor.controllers_dict[sym]
            if z.value != value:
                z.set_value(value)
            return True
        except Exception as e:
            logging.debug("Eka Mist widget: can't set %s => %s", sym, e)
            return False

    def _area(self):
        """Top and bottom of the waveform area (zone band and grain strip are just above it).
        Below it one row: the file info and the sample controls (Root, Tune, Auto)."""
        h = max(self.height, 20)
        return self._header_h() + ZONE_BAND + GRAIN_STRIP + 4, h - self._button_h() - 6

    def _gain_w(self):
        """Width of the gain slider at the right of the waveform, sized for fingers."""
        return max(24, min(38, int(max(int(self.width), 80) * 0.065)))

    def _wave_w(self):
        return max(int(self.width), 40) - self._gain_w() - 4

    def _gain(self):
        return min(max(int(round(self._zval("gain", 0))), -GAIN_MAX), GAIN_MAX)

    def _norm_gain(self):
        """Gain (tenths of a dB) that puts the sample peak (between markers if moved) at NORM_DB, or None."""
        ma, mb = self._markers()
        if self.peaks and (ma > 0.0 or mb < 1.0):
            import math
            n = len(self.peaks)
            i0 = min(max(int(ma * n), 0), n - 1)
            i1 = min(max(int(mb * n), i0 + 1), n)
            amp = max(max(abs(lo), abs(hi)) for lo, hi in self.peaks[i0:i1])
            if amp <= 1e-5:
                return None
            pk = 20.0 * math.log10(amp)
        else:
            pk = self._mon("peak", -100.0)
            if pk <= -99.0:
                return None
        return min(max(int(round((NORM_DB - pk) * 10)), -GAIN_MAX), GAIN_MAX)

    def _strip(self):
        top = self._area()[0]
        return top - GRAIN_STRIP - 1, top - 1

    def _mon(self, key, default=0.0):
        try:
            return float((self.monitors or {}).get(key, default))
        except Exception:
            return default

    # ---------- touch ----------
    def _on_press(self, event):
        if not self.shown or not self.zyngui_control.shown:
            return
        if self.fs_popup:
            if event is not None:
                self._fs_on_press(event)
            return
        if event is not None and event.y < self._header_h():          # tab bar
            for i, (x0, x1) in enumerate(self.tab_boxes):
                if x0 <= event.x < x1 and i != self.tab:
                    self.tab = i
                    self.last_group = TAB_GROUPS[i]
                    self._clear()
                    self._select_page(i)
                    self.refresh_gui()
            return
        if self.tab in (1, 2, 3) and self._slider_press(event):
            return
        if self.tab == 3:
            self._slope_press(event)
            return
        if self.tab in (1, 2):
            self._button_press(event)
            return
        if self.tab in (4, 5):
            self._mod_press(event)
            return
        if self.tab != 0:
            return
        if self._wave_press(event):
            return
        z = self._sample_ctrl()
        if z is None:
            return
        try:
            z.nudge(0)                    # a path controller opens Zynthian's file selector
        except Exception as e:
            logging.warning("Eka Mist widget: can't open file selector => %s", e)

    # ---------- waveform reading (background thread) ----------
    def _request_wave_page(self, page, force=False):
        self._wave_request = page
        self._wave_wait = 0
        try:
            controller = self.processor.controllers_dict["wave_page"]
            if force and controller.value == page:
                controller.send_value()
            else:
                controller.set_value(page)
        except Exception as error:
            logging.debug("Eka Mist waveform request: %s", error)

    def _sync_waveform(self, path):
        monitors = dict(self.monitors or {})  # Copy the asynchronously updated jalv reply before validating guards.
        if "wave_a" not in monitors:
            return  # Old engine: no file-reader fallback; reload for waveform monitors.
        if monitors.get("status", ST_EMPTY) != ST_LOADED:
            if self.peaks:
                self.peaks = None
                self.wave_size = None
            self._wave_gen = None
            self._wave_parts.clear()
            self._wave_ready = False
            return
        try:
            first, last = float(monitors["wave_a"]), float(monitors["wave_b"])
            if not math.isfinite(first) or first != last or first != int(first) or not 64 <= first < 16777216:
                return
            generation, page = int(first) >> 6, int(first) & 63
            if page >= 35:
                return
            scale = float(monitors["wave_scale"])
            if not math.isfinite(scale) or scale < 1:
                return
        except (KeyError, ValueError, TypeError, OverflowError):
            return
        if generation != self._wave_gen or path != self._wave_path:
            self._wave_gen, self._wave_path = generation, path
            self._wave_parts.clear()
            self._wave_ready = False
            self.peaks = None
            self.wave_size = None
            self._wave_scale = scale
            self._request_wave_page(0, force=True)
        if self._wave_ready or scale != self._wave_scale:
            return
        if page != self._wave_request:
            self._wave_wait += 1
            if self._wave_wait >= 8:
                self._request_wave_page(self._wave_request, force=True)
            return
        points = []
        try:
            for i in range(min(30, NPEAKS - page * 30)):
                value = float(monitors["wave%d" % (i + 1)])
                if not math.isfinite(value) or value != int(value) or not 0 <= value < 16777216:
                    return
                value = int(value)
                low, high = value & 4095, value >> 12
                if low > high or high > 4094:
                    return
                points.append(((low - 2047) / 2047 * scale, (high - 2047) / 2047 * scale))
        except (KeyError, ValueError, TypeError, OverflowError):
            return
        self._wave_parts[page] = points
        if page == 34:
            self.peaks = [point for part in range(35) for point in self._wave_parts[part]]
            self.peaks_path = path
            self.wave_size = None
            self._wave_ready = True
        else:
            self._request_wave_page(page + 1)

    # ---------- drawing ----------
    def refresh_gui(self):
        self._refresh_gui()
        self._finish_layers()

    def _refresh_gui(self):
        if not self.processor:
            return
        path = self._path()
        self._sync_waveform(path)
        if not self.fs_popup:
            self._follow_page()
        self._draw_tabs()
        self._draw_title()
        if self.fs_popup:
            self._draw_freesound_popup()
            return
        if self.tab == 1:
            self._draw_grain()
            return
        if self.tab == 2:
            self._draw_pitch()
            return
        if self.tab == 3:
            self._draw_filter()
            return
        if self.tab in (4, 5):
            self._draw_mod()
            return
        size = (self.width, self.height, self._gain())
        dragging = bool(self.drag) and self.drag[0] == "gain"
        if self.wave_size != size and (not dragging or self.wave_size is None or
                                       time.monotonic() - self.wave_built >= GAIN_REBUILD):
            self.wave_built = time.monotonic()
            self._build_wave()
            self.wave_size = size
            self.wave_shown = False
        if not self.wave_shown:
            self._begin_layer("wave")
            self._create("image", 0, self._area()[0], anchor="nw", image=self.wave_img, tags="wave")
            self.wave_shown = True
            self.widget_canvas.tag_raise("zone")
            self.widget_canvas.tag_raise("marks")
            self.widget_canvas.tag_raise("info")
        self._draw_zone()
        self._draw_marks()
        self._draw_markers()
        self._draw_wave_ctl()
        self._draw_gain()
        self._draw_info(path)

    def _markers(self):
        """Start and end markers, 0..1 of the sample, start <= end."""
        a = min(max(self._zval("mark_start", 0) / MARK_MAX, 0.0), 1.0)
        b = min(max(self._zval("mark_end", MARK_MAX) / MARK_MAX, 0.0), 1.0)
        return (a, b) if a <= b else (b, a)

    def _draw_markers(self):
        """Yellow lines with a grab tab in the zone band; what is cut away is shaded."""
        a, b = self._markers()
        view = (a, b, self.width, self.height, bool(self.peaks))
        if view == self.mark_view:
            return
        self.mark_view = view
        c = self.widget_canvas
        self._begin_layer("markers")
        if not self.peaks:
            return
        w = self._wave_w()
        top, bottom = self._area()
        s0 = self._strip()[0] - ZONE_BAND - 1
        for x0, x1 in ((0, a * w), (b * w, w)):
            if x1 - x0 >= 1:
                self._create("rectangle", x0, top, x1, bottom, fill=zynthian_gui_config.color_bg, stipple="gray50",
                                   width=0, tags="markers")
        tab = max(8, self._font_size() // 2 + 4)
        for x, d in ((a * w, 1), (b * w, -1)):
            x = min(max(x, 1), w - 1)
            self._create("line", x, s0, x, bottom, fill=MARKER_COLOR, width=2, tags="markers")
            self._create("polygon", x, s0, x + d * tab, s0, x, s0 + tab, fill=MARKER_COLOR, outline="", tags="markers")
        c.tag_raise("marks")
        c.tag_raise("info")

    def _marker_press(self, event):
        """A press near a marker drags it (finger left/right); a double tap puts it back at the file's edge."""
        if not self.peaks:
            return False
        top, bottom = self._area()
        if not (self._strip()[0] - ZONE_BAND - 1 <= event.y <= bottom):
            return False
        w = self._wave_w()
        a, b = self._markers()
        grab = max(16, int(self._btn_h() * 0.45))
        da, db = abs(event.x - a * w), abs(event.x - b * w)
        if min(da, db) > grab:
            return False
        if da < db or (da == db and event.x <= a * w):
            sym, dflt = "mark_start", 0
            lo, hi = 0, int(round(b * MARK_MAX)) - MARK_MIN_GAP
        else:
            sym, dflt = "mark_end", MARK_MAX
            lo, hi = int(round(a * MARK_MAX)) + MARK_MIN_GAP, MARK_MAX
        now = time.monotonic()
        if self.last_tap[0] == sym and now - self.last_tap[1] < DOUBLE_TAP:
            self._zset(sym, dflt)
            self.last_tap = (None, 0.0)
            self.drag = None
            self.refresh_gui()
            return True
        self.last_tap = (sym, now)
        cur = int(round(self._zval(sym, dflt)))
        self.drag = (sym, cur, event.x, max(lo, 0), min(max(hi, 0), MARK_MAX), MARK_MAX / float(max(w, 20)), "x")
        return True

    def _gain_box(self):
        top, bottom = self._area()
        x1 = max(int(self.width), 40) - 2
        return (x1 - self._gain_w(), self._strip()[0], x1, bottom)

    def _gain_y(self, gain, box):
        return box[1] + (GAIN_MAX - gain) / (2.0 * GAIN_MAX) * (box[3] - box[1])

    def _draw_gain(self):
        """Sample gain: a vertical bar at the right of the waveform, 0 dB in the middle; the normalize
        point is a green tick. Finger up/down, double tap = normalize."""
        gain, norm = self._gain(), self._norm_gain()
        view = (gain, norm, self.width, self.height)
        if view == self.gain_view:
            return
        self.gain_view = view
        self._begin_layer("gain")
        box = self._gain_box()
        x0, y0, x1, y1 = box
        self._create("rectangle", x0, y0, x1, y1, fill=BUTTON_OFF, outline="#505050", tags="gain")
        yz, yg = self._gain_y(0, box), self._gain_y(gain, box)
        self._create("line", x0, yz, x1, yz, fill="#606060", tags="gain")              # 0 dB
        if gain:
            self._create("rectangle", x0 + 2, min(yz, yg), x1 - 2, max(yz, yg), fill="#2d6c99", width=0, tags="gain")
        if norm is not None:
            yn = self._gain_y(norm, box)
            self._create("line", x0, yn, x1, yn, fill=NORM_COLOR, width=2, tags="gain")
        self._create("line", x0, yg, x1, yg, fill=zynthian_gui_config.color_tx, width=3, tags="gain")

    def _draw_wave_ctl(self):
        """Root, Tune and Auto at the right of the bottom row; redrawn only when their values change."""
        root = int(round(self._zval("root", 60)))
        tune = int(round(self._zval("tune", 0)))
        det = self._mon("detected", -1.0)
        det_r = round(det, 2) if det >= 0 else -1
        view = (root, tune, det_r, self.width, self.height)
        if view == self.wave_ctl:
            return
        self.wave_ctl = view
        self._begin_layer("wctl")
        w = max(self.width, 80)
        fam, bfs = zynthian_gui_config.font_family, self._btn_font_size()
        tx = zynthian_gui_config.color_tx
        bh = self._button_h()
        y0 = self._area()[1] + 3
        y1 = y0 + bh
        try:
            f = tkinter.font.Font(family=fam, size=bfs)
            tw = lambda t: f.measure(t)
        except Exception:
            tw = lambda t: len(t) * bfs * 0.6
        if det >= 0:
            dn = int(round(det))
            auto_t = "Auto %s" % note_name(dn)
        else:
            auto_t = "Auto -"
        items = [("fs", "FS", max(tw("FS") + 16, int(w * 0.13))),
                 ("root", "Root %s" % note_name(root), max(tw("Root C#4") + 16, int(w * 0.24))),
                 ("tune", "%+dc" % tune, max(tw("+50c") + 16, int(w * 0.16))),
                 ("auto", auto_t, max(tw("Auto C#4") + 16, int(w * 0.24)))]
        total = sum(bw for _, _, bw in items) + 16
        if total > w - 8:
            scale = (w - 8 - 16) / float(max(total - 16, 1))
            items = [(s, t, max(32, int(bw * scale))) for s, t, bw in items]
        x = w - 4
        self.wave_boxes = {}
        for sym, text, bw in reversed(items):
            x0 = x - bw
            if sym == "fs":
                fill, tcol, out = "#1b3340", "#66d9e8", "#3bc9db"
            elif sym == "auto":
                on = det >= 0 and root == int(round(det)) and tune == int(round((det - round(det)) * 100))
                fill = BUTTON_ON if on else BUTTON_OFF
                tcol = "#000000" if on else (tx if det >= 0 else "#505050")
                out = "#505050"
            else:
                fill, tcol, out = BUTTON_OFF, tx, "#505050"
            self._create("rectangle", x0, y0, x, y1, fill=fill, outline=out, tags="wctl")
            self._create("text", (x0 + x) / 2, (y0 + y1) / 2, text=text, fill=tcol,
                          font=self._fit_font(text, bw - 8, bfs), tags="wctl")
            self.wave_boxes[sym] = (x0, y0, x, y1)
            x = x0 - 4
        self.wave_ctl_left = x

    def _build_wave(self):
        """The waveform image, built once per file and size (kept across tab switches)."""
        self.wave_img = None
        w = self._wave_w()
        top, bottom = self._area()
        hgt = max(int(bottom - top), 2)
        g = 10.0 ** (self._gain() / 200.0)            # the waveform as it sounds: with the sample gain
        img = tkinter.PhotoImage(width=w, height=hgt)
        img.put(zynthian_gui_config.color_bg, to=(0, 0, w, hgt))
        mid, half = hgt / 2.0, hgt / 2.0
        img.put("#303030", to=(0, int(mid), w, int(mid) + 1))
        p = self.peaks
        if p:
            # one min/max pair per screen column; columns with the same extent go in one put()
            n = len(p)
            run = None                                    # [x0, y0, y1]
            for x in range(w + 1):
                if x < w:
                    seg = p[x * n // w:max(x * n // w + 1, (x + 1) * n // w)]
                    mx = max(s[1] for s in seg) * g
                    mn = min(s[0] for s in seg) * g
                    y0 = int(mid - max(min(mx, 1.0), 0.0) * half)
                    y1 = max(int(mid - min(max(mn, -1.0), 0.0) * half), y0) + 1
                    clip = mx > 1.0 or mn < -1.0
                if run and (x == w or (y0, y1, clip) != (run[1], run[2], run[3])):
                    img.put(CLIP_COLOR if run[3] else WAVE_COLOR, to=(run[0], run[1], x, min(run[2], hgt)))
                    run = None
                if x < w and run is None:
                    run = [x, y0, y1, clip]
        self.wave_img = img

    def _draw_zone(self):
        """Where the playhead loops: from Position, Window wide; wraps past the end like the engine.
        A band above the waveform and a line at Position (on top of the image: drawn once per change)."""
        pos = min(max(self._zval("position", 0.0) / 100.0, 0.0), 1.0)
        win = min(max(self._zval("window", 100.0) / 100.0, 0.001), 1.0)
        ma, mb = self._markers()
        key = (pos, win, ma, mb, self.width, self.height, bool(self.peaks))
        if key == self.zone:
            return
        self.zone = key
        c = self.widget_canvas
        self._begin_layer("zone")
        if not self.peaks:
            return
        w = self._wave_w()
        top, bottom = self._area()
        b1 = self._strip()[0] - 1
        b0 = b1 - ZONE_BAND
        ra, rl = ma * w, max(mb - ma, 0.0002) * w          # Position and Window live between the markers
        x0, x1 = ra + pos * rl, ra + (pos + win) * rl
        self._create("rectangle", x0, b0, min(x1, ra + rl), b1, fill=ZONE_COLOR, width=0, tags="zone")
        if x1 > ra + rl:
            self._create("rectangle", ra, b0, x1 - rl, b1, fill=ZONE_COLOR, width=0, tags="zone")
        self._create("line", x0, b0, x0, bottom, fill="#5c7a99", tags="zone")      # Position
        c.tag_raise("marks")

    def _draw_marks(self):
        if self.marks is None:
            self.marks = [self._create("line", 0, 0, 0, 0, fill=PLAYHEAD_COLOR, width=2, state="hidden", tags="marks")]
            for _ in range(NGRAIN_MARKS):
                self.marks.append(self._create("line", 0, 0, 0, 0, fill=GRAIN_COLOR, width=1, state="hidden", tags="marks"))
            self.mark_state = [None] * len(self.marks)
        w = self._wave_w()
        top, bottom = self._area()
        s0, s1 = self._strip()
        ym = (s0 + s1) // 2
        secs = self._mon("seconds", 0.0)
        size_s = self._zval("size", 100.0) / 1000.0
        span = int(round((size_s / secs) * w)) if secs > 0.0 else 0
        vals = [self._mon("playhead", -1.0)] + [self._mon("grain%d" % (i + 1), -1.0) for i in range(NGRAIN_MARKS)]
        show = bool(self.peaks)
        # Retained playhead/grain marks send only changed geometry and visibility.
        for k in list(range(1, len(self.marks))) + [0]:
            item, v = self.marks[k], vals[k]
            x = int(v * w) if show and 0.0 <= v <= 1.0 else None
            st = (x, top, bottom, 0 if k == 0 else span) if x is not None else None
            if st == self.mark_state[k]:
                continue                                  # unchanged: no canvas work at all
            prev = self.mark_state[k]
            self.mark_state[k] = st
            if st is None:
                self._configure(item, state="hidden")
                continue
            if k == 0:
                self._coords(item, x, s0, x, bottom)
            elif span >= 2:
                self._coords(item, x, s0, x, s1, x, ym, min(w, x + span), ym)
            else:
                self._coords(item, x, s0, x, s1)
            if prev is None:
                self._configure(item, state="normal")

    def _tab_metrics(self, title):
        """(font size, padding, widths, title shown): the tabs and the page title share the top line. Narrow tabs
        grow to fill all available width so every tab stays wide and in a fixed place across pages."""
        fam, fs = zynthian_gui_config.font_family, self._font_size()
        title_fs = max(7, fs - 2)
        gap = 3
        fonts = self.__dict__.setdefault("fit_fonts", {})
        known = self.__dict__.setdefault("tab_widths", {})

        def measure(size, text):
            px = known.get((size, text))
            if px is not None:
                return px
            try:
                if size not in fonts:
                    fonts[size] = tkinter.font.Font(family=fam, size=size)
                px = fonts[size].measure(text)
            except Exception:
                px = len(text) * size
            known[(size, text)] = px
            return px
        w = max(self.width, 80)
        title_w = max(measure(title_fs, "Position"), measure(title_fs, title)) if title else 0
        for show in ((True, False) if title else (False,)):
            avail = w - 4 - (title_w + 12 if show else 0)
            target = avail - gap * len(TABS)
            for size in range(fs, max(7, fs - 4) - 1, -1):
                for pad in (size, size // 2, 4):
                    widths = [measure(size, t) + pad for t in TABS]
                    if sum(widths) <= target:
                        return size, pad, self._stretch_tabs(widths, target), show
        size = max(7, fs - 4)
        return size, 4, [measure(size, t) + 4 for t in TABS], False

    def _draw_tabs(self):
        title = self._page_title()
        key = (self.tab, self.width, self.height, title)
        if key == self.tabs_drawn:
            return
        self.tabs_drawn = key
        self._begin_layer("tabs")
        hh = self._header_h()
        size, pad, widths, show = self._tab_metrics(title)
        self.title_shown = show
        self.title = None                                 # the title follows (shown or not)
        font = (zynthian_gui_config.font_family, size)
        x = 2
        self.tab_boxes = []
        for i, (t, tw) in enumerate(zip(TABS, widths)):
            sel = i == self.tab
            self._create("rectangle", x, 1, x + tw, hh - 2, outline=TAB_COLOR, fill=(TAB_COLOR if sel else ""), tags="tabs")
            self._create("text", x + tw / 2, hh / 2, text=t, font=font, tags="tabs",
                          fill=("#000000" if sel else TAB_COLOR))
            self.tab_boxes.append((max(0, x - 2), x + tw + 1))
            x += tw + 3

    # ---------- Grain tab ----------
    def _grain_layout(self):
        w, h = max(self.width, 80), max(self.height, 60)
        top = self._header_h() + 6
        pad = 8
        plot = (pad, top, int(w * 0.5) - pad, h - pad - self._line_h())
        right = int(w * 0.5) + pad
        return w, h, top, pad, plot, right

    def _draw_grain(self):
        shape = min(max(self._zval("shape", 67.0) / 100.0, 0.0), 1.0)
        size = self._zval("size", 100.0)
        dens = self._zval("density", 20.0)
        voices = int(round(self._zval("voices", MAX_VOICES)))
        glide = int(round(self._zval("glide", 0)))
        key = (round(shape * 30), round(size, 1), round(dens, 2), voices, glide, self.width, self.height)
        if key == self.grain_view:
            return
        self.grain_view = key
        self._begin_layer("grain")
        w, h, top, pad, (px0, py0, px1, py1), right = self._grain_layout()
        fam, fs = zynthian_gui_config.font_family, self._font_size()
        tx, tx_off = zynthian_gui_config.color_tx, zynthian_gui_config.color_tx_off
        # window shape (as the engine quantizes it: 1/30 steps)
        q = round(shape * 30) / 30.0
        self._create("rectangle", px0, py0, px1, py1, outline="#303030", tags="grain")
        n = 64
        pts = []
        for i in range(n + 1):
            x = i / float(n)
            pts.extend((px0 + x * (px1 - px0), py1 - window_value(x, q) * (py1 - py0 - 4) - 2))
        self._create("line", pts, fill=WAVE_COLOR, width=2, tags="grain")
        names = {0: "square", 10: "decay", 20: "bell", 30: "reverse"}
        label = names.get(round(q * 30), "")
        self._create("text", px0, py1 + 3, anchor="nw", text="Shape %d %%  %s" % (round(shape * 100), label),
                      fill=tx_off, font=(fam, fs), tags="grain")
        # size, density, overlap
        overlap = dens * size / 1000.0
        self._create("text", right, py1 + 3, anchor="nw", tags="grain", fill=tx_off, font=(fam, fs),
                      text="%d ms  %.1f /s  overlap %.1f" % (round(size), dens, overlap))
        # voices 1..8; the first button toggles 1 (mono) <-> L (mono with legato, voices = 0)
        self.buttons = []
        bh = self._button_h()
        y = py0
        self._create("text", right, y, anchor="nw", text="Voices   (tap 1 again: L = legato)", fill=tx_off,
                      font=(fam, fs), tags="grain")
        y += fs * 2
        bw = (w - pad - right) / float(MAX_VOICES)
        for i in range(MAX_VOICES):
            x0 = right + i * bw
            if i == 0:
                text, value = ("L", 1) if voices == 0 else ("1", 0 if voices == 1 else 1)
            else:
                text, value = str(i + 1), i + 1
            self._button(x0, y, x0 + bw - 3, y + bh, text, (i + 1) <= max(voices, 1), True, "voices", value)
        # Glide: mono portamento, finger up/down; only with 1 voice (1 or L)
        y += bh + fs
        mono = voices <= 1
        gx0, gx1 = right, w - pad
        self.glide_box = (gx0, y, gx1, y + bh) if mono else None
        self._create("rectangle", gx0, y, gx1, y + bh, fill=BUTTON_OFF, outline=("#505050" if mono else "#303030"),
                           tags="grain")
        glide = int(round(self._zval("glide", 0)))
        frac = min(glide, GLIDE_MAX) / float(GLIDE_MAX)
        if mono and frac > 0:
            self._create("rectangle", gx0 + 1, y + 1, gx0 + 1 + frac * (gx1 - gx0 - 2), y + bh - 1, fill="#2d6c99", width=0,
                               tags="grain")
        gtext = ("Glide %d ms" % glide) if glide else "Glide off"
        self._create("text", gx0 + 8, y + bh / 2, anchor="w", tags="grain",
                      font=self._fit_font(gtext, gx1 - gx0 - 14, self._btn_font_size()),
                      fill=(tx if mono else "#505050"),
                      text=gtext)

    def _button_h(self):
        """Height of touch buttons and sliders, sized for fingers."""
        return self._btn_h()

    def _button(self, x0, y0, x1, y1, text, on, enabled, sym, value, tag="grain"):
        fill = BUTTON_ON if on else BUTTON_OFF
        self._create("rectangle", x0, y0, x1, y1, fill=fill, outline=("#505050" if enabled else "#303030"), tags=tag)
        self._create("text", (x0 + x1) / 2, (y0 + y1) / 2, text=text, tags=tag,
                      fill=("#000000" if on else (zynthian_gui_config.color_tx if enabled else "#505050")),
                      font=self._fit_font(text, x1 - x0 - 6, self._btn_font_size()))
        if enabled:
            self.buttons.append((x0, y0, x1, y1, sym, value))

    def _slider_press(self, event):
        """Glide (Grain tab), Bend range (Pitch tab), Mix and Vowel Lows/Highs (Filter tab), Root and Tune (Wave tab): finger right/left
        (easier with a stylus than up/down), double tap back to the default.
        Glide, Bend and Mix: one swipe across the bar covers the whole range."""
        wb = self.wave_boxes if self.tab == 0 else {}

        def across(box, hi):
            return hi / float(max(box[2] - box[0], 20)) if box else 1.0
        gb = self.glide_box if self.tab == 1 else None
        bb = self.bend_box if self.tab == 2 else None
        mb = self.mix_box if self.tab == 3 else None
        lb = self.lows_box if self.tab == 3 else None
        hb = self.highs_box if self.tab == 3 else None
        for box, sym, lo, hi, per_px, dflt in (
                (gb, "glide", 0, GLIDE_MAX, across(gb, GLIDE_MAX), 0),
                (mb, "filter_mix", 0, 100, across(mb, 100), 100),
                (lb, "vowel_lows", 0, 100, across(lb, 100), 25),
                (hb, "vowel_highs", 0, 100, across(hb, 100), 50),
                (bb, "bend_range", 0, BEND_MAX, across(bb, BEND_MAX), BEND_DEFAULT),
                (wb.get("root"), "root", 0, 127, ROOT_PER_PX, 60),
                (wb.get("tune"), "tune", -50, 50, TUNE_PER_PX, 0)):
            if not box or not self._hit(box[0], box[1], box[2], box[3], event.x, event.y):
                continue
            now = time.monotonic()
            if self.last_tap[0] == sym and now - self.last_tap[1] < DOUBLE_TAP:
                self._zset(sym, dflt)
                self.last_tap = (None, 0.0)
                self.drag = None
                self.pitch_view = None
                self.refresh_gui()
                return True
            self.last_tap = (sym, now)
            self.drag = (sym, int(round(self._zval(sym, dflt))), event.x, lo, hi, per_px, "x")
            return True
        return False

    def _wave_press(self, event):
        """Wave tab controls row: Root and Tune sliders, Auto takes the detected pitch."""
        if event is None:                              # a press without a position: the file selector
            return False
        if self._marker_press(event):                  # markers first: the end one sits next to the gain bar
            return True
        gb = self._gain_box()
        if gb[0] - 1 <= event.x <= gb[2] + 2 and gb[1] <= event.y <= gb[3]:
            now = time.monotonic()
            if self.last_tap[0] == "gain" and now - self.last_tap[1] < DOUBLE_TAP:
                norm = self._norm_gain()                  # double tap: normalize
                if norm is not None:
                    self._zset("gain", norm)
                self.last_tap = (None, 0.0)
                self.drag = None
                self.refresh_gui()
                return True
            self.last_tap = ("gain", now)
            self.drag = ("gain", self._gain(), event.y, -GAIN_MAX, GAIN_MAX,
                         2.0 * GAIN_MAX / float(max(gb[3] - gb[1], 20)))
            return True
        if self._slider_press(event):
            return True
        b_fs = self.wave_boxes.get("fs")
        if b_fs and self._hit(b_fs[0], b_fs[1], b_fs[2], b_fs[3], event.x, event.y):
            self._fs_open()
            return True
        b = self.wave_boxes.get("auto")
        if b and self._hit(b[0], b[1], b[2], b[3], event.x, event.y):
            det = self._mon("detected", -1.0)
            if det >= 0:
                root = int(round(det))
                self._zset("root", root)
                self._zset("tune", int(round((det - root) * 100)))
                self.refresh_gui()
            return True
        # the whole row is controls: a miss there does not open the file selector
        return event.y >= self._area()[1]

    def _button_press(self, event):
        for pad in (0, 1, 2):
            for x0, y0, x1, y1, sym, value in self.buttons:
                if self._hit(x0, y0, x1, y1, event.x, event.y, pad):
                    self._zset(sym, value)
                    self.grain_view = None
                    self.pitch_view = None
                    self.refresh_gui()
                    return

    # ---------- Mod tab ----------
    def _mod_label_font(self, cw):
        """Largest small font (and names) whose column labels fit the cell width: no overlapping text."""
        fam, fs = zynthian_gui_config.font_family, self._font_size()
        dsts, short = self._grid_dsts()
        for names in ([d[1] for d in dsts], short):
            for size in range(max(6, fs - 4), 5, -1):
                try:
                    f = tkinter.font.Font(family=fam, size=size)
                    if max(f.measure(n) for n in names) <= cw - 3:
                        return size, names
                except Exception:
                    return max(6, fs - 4), names
        return 6, short

    def _mod_row_label_w(self):
        """Width of the source names at the grid's small font (measured once per font size)."""
        fs = max(6, self._font_size() - 4)
        if getattr(self, "row_label_w", (None,))[0] != fs:
            try:
                f = tkinter.font.Font(family=zynthian_gui_config.font_family, size=fs)
                self.row_label_w = (fs, max(f.measure(n) for _, n in MOD_SRCS) + 6)
            except Exception:
                self.row_label_w = (fs, fs * 4)
        return self.row_label_w[1]

    def _mod_layout(self):
        w, h = max(self.width, 80), max(self.height, 60)
        pad = 6
        top = self._header_h() + 4
        fs = self._font_size()
        gx1 = int(w * 0.66) if self.tab == 4 else w - pad   # Mod: grid on the left two thirds; X-Mod: all
        label_w = self._mod_row_label_w()                # as wide as the source names, no more
        head_h = fs * 2
        gx0 = pad + label_w
        gy0 = top + head_h
        gy1 = h - pad
        cw = (gx1 - gx0) / float(len(self._grid_dsts()[0]))
        ch = (gy1 - gy0) / float(len(MOD_SRCS))
        return w, h, pad, top, gx0, gy0, gx1, gy1, cw, ch

    def _grid_dsts(self):
        """(destinations, short names) of the grid on this tab: Mod or X-Mod"""
        return (XMOD_DSTS, XMOD_DSTS_SHORT) if self.tab == 5 else (MOD_DSTS, MOD_DSTS_SHORT)

    def _cell_sym(self, si, di):
        if self.tab == 5:
            return "x_%s_%s" % (MOD_SRCS[si][0], XMOD_DSTS[di][0])
        return "m_%s_%s" % (MOD_SRCS[si][0], MOD_DSTS[di][0])

    def _xmod_idle(self, di):
        """X-Mod: a Rate column does nothing while its LFO follows the tempo"""
        return self.tab == 5 and di < 2 and int(round(self._zval("lfo%d_sync" % (di + 1), 0))) == 2

    def _side_boxes(self):
        """Right column: (symbol, kind, x0, y0, x1, y1, label); kind: pol, shape, sync, drag. The polarity
        buttons (+- / +) sit in the top right corner of the shape boxes, so they come first (hit test)."""
        w, h, pad, top, gx0, gy0, gx1, gy1, cw, ch = self._mod_layout()
        x0, x1 = gx1 + pad * 2, w - pad
        rows = [("lfo1_shape", "shape", "LFO 1"), ("lfo1_sync", "sync", ""),
                ("lfo2_shape", "shape", "LFO 2"), ("lfo2_sync", "sync", ""),
                ("env1_shape", "drag", "Env 1"), ("env2_shape", "drag", "Env 2"), ("mod_depth", "drag", "Depth")]
        rh = (h - pad - top) / 5.0
        out = []
        xm = x0 + (x1 - x0) * 0.62
        pw = self._pol_w()                               # polarity button: a small square
        for k in range(2):
            y = top + k * rh
            out.append(("lfo%d_uni" % (k + 1), "pol", xm - 3 - pw, y, xm - 3, y + pw, ""))
        out.append((rows[0][0], "shape", x0, top, xm - 3, top + rh - 4, rows[0][2]))
        out.append((rows[1][0], "sync", xm, top, x1, top + rh - 4, ""))
        out.append((rows[2][0], "shape", x0, top + rh, xm - 3, top + 2 * rh - 4, rows[2][2]))
        out.append((rows[3][0], "sync", xm, top + rh, x1, top + 2 * rh - 4, ""))
        for k, r in enumerate(rows[4:]):
            y = top + (2 + k) * rh
            out.append((r[0], "drag", x0, y, x1, y + rh - 4, r[2]))
        return out

    def _draw_mod(self):
        w, h, pad, top, gx0, gy0, gx1, gy1, cw, ch = self._mod_layout()
        fam, fs = zynthian_gui_config.font_family, self._font_size()
        if self.mod_items is None:                        # static part: once per size / tab switch
            self._begin_layer("mod")
            self.mod_items = {}
            self.mod_vals = {}
            self.mod_side = None
            fsmall, names = self._mod_label_font(cw)
            self.mod_fsmall = fsmall
            for di, name in enumerate(names):
                self._create("text", gx0 + (di + 0.5) * cw, gy0 - 3, anchor="s", text=name, fill=zynthian_gui_config.color_tx_off,
                              font=(fam, fsmall), tags="mod")
            self.mod_labels = []
            for si, (_, name) in enumerate(MOD_SRCS):
                self.mod_labels.append(self._create("text", gx0 - 4, gy0 + (si + 0.5) * ch, anchor="e", text=name,
                                                     font=(fam, fsmall), tags="mod", fill="#606060"))
                for di in range(len(self._grid_dsts()[0])):
                    x0, y0 = gx0 + di * cw + 1, gy0 + si * ch + 1
                    r = self._create("rectangle", x0, y0, x0 + cw - 2, y0 + ch - 2, fill=mix(MOD_POS, 0), width=0, tags="mod")
                    t = self._create("text", x0 + cw / 2 - 1, y0 + ch / 2 - 1, text="", font=(fam, self.mod_fsmall), tags="mod",
                                      fill="#000000")
                    self.mod_items[(si, di)] = (r, t)
        # cells: only the changed ones are touched
        used = [False] * len(MOD_SRCS)
        for (si, di), (r, t) in self.mod_items.items():
            v = int(round(self._zval(self._cell_sym(si, di), 0)))
            if v:
                used[si] = True
            idle = self._xmod_idle(di)
            if self.mod_vals.get((si, di)) == (v, idle):
                continue
            self.mod_vals[(si, di)] = (v, idle)
            f = min(abs(v), 100) / 100.0
            if idle:                                      # tempo LFO: its Rate cells are greyed out
                self._configure(r, fill=mix((90, 90, 90), 0.35 * f + 0.1))
            else:
                self._configure(r, fill=mix(MOD_POS if v >= 0 else MOD_NEG, 0.25 + 0.75 * f if v else 0))
            self._configure(t, text=("%+d" % v) if v else "", fill=("#000000" if f > 0.5 else "#e0e0e0"))
        for si, item in enumerate(self.mod_labels):
            want = zynthian_gui_config.color_tx if used[si] else "#606060"
            self._configure(item, fill=want)
        if self.tab == 4:
            self._draw_mod_side()

    def _pol_w(self):
        """Polarity button: a finger-sized square as tall as the LFO box allows."""
        w, h, pad, top = self._mod_layout()[:4]
        rh = (h - pad - top) / 5.0
        return int(max(24, min(rh - 6, self._btn_h() * 0.8)))

    def _draw_mod_side(self):
        vals = tuple(int(round(self._zval(b[0], 0))) for b in self._side_boxes())
        rates = (self._zval("lfo1_rate", 61), self._zval("lfo2_rate", 42))
        key = (vals, rates, self.width, self.height)
        if key == self.mod_side:
            return
        self.mod_side = key
        self._begin_layer("modside")
        fam, fs = zynthian_gui_config.font_family, self._font_size()
        fsmall = max(7, fs - 2)
        tx, tx_off = zynthian_gui_config.color_tx, zynthian_gui_config.color_tx_off
        items = sorted(zip(self._side_boxes(), vals), key=lambda bv: bv[0][1] == "pol")   # pol on top
        for (sym, kind, x0, y0, x1, y1, label), v in items:
            if kind == "pol":                             # +- (both ways) or + (0..1): what the LFO puts out
                on = v == 1
                self._create("rectangle", x0, y0, x1, y1, outline="#707070", fill=(BUTTON_ON if on else BUTTON_OFF),
                                   tags="modside")
                self._create("text", (x0 + x1) / 2, (y0 + y1) / 2, text=("+" if on else "\u00b1"), tags="modside",
                              fill=("#000000" if on else tx), font=(fam, max(fs + 2, int((y1 - y0) * 0.5)), "bold"))
                continue
            self._create("rectangle", x0, y0, x1, y1, outline="#505050", fill=BUTTON_OFF, tags="modside")
            if kind == "sync":
                on = v >= 1
                rate = rates[0 if sym == "lfo1_sync" else 1]
                if v == 2:
                    text = "\u2669 " + LFO_DIVS[rate_div(rate)]
                else:
                    text = "%s\n%s" % (LFO_SYNCS[min(max(v, 0), 1)], hz_text(rate_hz(rate)))
                self._create("rectangle", x0, y0, x1, y1, outline="#505050", fill=(BUTTON_ON if on else BUTTON_OFF),
                                   tags="modside")
                self._create("text", (x0 + x1) / 2, (y0 + y1) / 2, text=text, tags="modside",
                              fill=("#000000" if on else tx), font=(fam, fsmall))
                continue
            # label and value on top, a picture of the shape below
            if kind == "shape":                           # the shape's name if it fits beside the +- button
                text = "%s %s" % (label, LFO_SHAPES[min(max(v, 0), len(LFO_SHAPES) - 1)])
                room = x1 - x0 - 8 - self._pol_w()
                try:
                    f = tkinter.font.Font(family=fam, size=fsmall)
                    for t in (text, label, label.replace("LFO ", "L")):
                        text = t
                        if f.measure(t) <= room:
                            break
                except Exception:
                    pass
            else:
                text = "%s %d %%" % (label, v)
            self._create("text", x0 + 3, y0 + 2, anchor="nw", text=text, fill=tx, font=(fam, fsmall), tags="modside")
            py0, py1 = y0 + fsmall * 2 + 2, y1 - 3
            if py1 - py0 < 4:
                continue
            if kind == "shape":                           # zero reference line: middle for +-, bottom for +
                uni = int(round(self._zval("lfo%d_uni" % (1 if sym == "lfo1_shape" else 2), 0)))
                zy = py1 if uni else (py0 + py1) / 2.0
                self._create("line", x0 + 4, zy, x1 - 4, zy, fill="#454545", tags="modside")
            n = 32
            pts = []
            for i in range(n + 1):
                x = i / float(n)
                if kind == "shape":
                    yv = (lfo_value(v, x) + 1) / 2.0
                elif sym == "mod_depth":
                    yv = v / 100.0
                else:
                    yv = env_value(v / 100.0, x)
                pts.extend((x0 + 4 + x * (x1 - x0 - 8), py1 - yv * (py1 - py0)))
            self._create("line", pts, fill=WAVE_COLOR, width=2, tags="modside")

    def _mod_press(self, event):
        w, h, pad, top, gx0, gy0, gx1, gy1, cw, ch = self._mod_layout()
        now = time.monotonic()
        sym, lo, hi = None, 0, 100
        if gx0 <= event.x < gx1 and gy0 <= event.y < gy1:
            di = min(int((event.x - gx0) / cw), len(self._grid_dsts()[0]) - 1)
            si = min(int((event.y - gy0) / ch), len(MOD_SRCS) - 1)
            sym, lo, hi = self._cell_sym(si, di), -100, 100
        elif self.tab == 4:
            for bsym, kind, x0, y0, x1, y1, _ in self._side_boxes():
                if self._hit(x0, y0, x1, y1, event.x, event.y):
                    if kind == "pol":
                        self._zset(bsym, 1 - int(round(self._zval(bsym, 0))))
                    elif kind == "shape":
                        self._zset(bsym, (int(round(self._zval(bsym, 0))) + 1) % len(LFO_SHAPES))
                    elif kind == "sync":
                        # a tap (no movement, see _on_release) cycles Free/Key/Tempo; the rate is on the knob
                        self.sync_press = (bsym, event.y)
                        return
                    else:
                        sym = bsym
                    break
            if sym is None:
                self.refresh_gui()
                return
        else:
            return
        if self.last_tap[0] == sym and now - self.last_tap[1] < DOUBLE_TAP:
            default = 100 if sym == "mod_depth" else (10 if sym == "env1_shape" else (50 if sym == "env2_shape" else 0))
            self._zset(sym, default)                      # double tap: back to the default
            self.last_tap = (None, 0.0)
            self.drag = None
            self.refresh_gui()
            return
        self.last_tap = (sym, now)
        if sym in ("env1_shape", "env2_shape", "mod_depth"):
            self.drag = (sym, int(round(self._zval(sym, 0))), (event.x, event.y), lo, hi, 1.0 / DRAG_PX, "xy")
        else:
            self.drag = (sym, int(round(self._zval(sym, 0))), event.y, lo, hi, 1.0 / DRAG_PX)

    def _apply_drag(self, x, y):
        if not self.drag:
            return
        sym, start, p0, lo, hi, per_px = self.drag[:6]
        mode = self.drag[6:]
        if mode == ("xy",):
            dx, dy = x - p0[0], p0[1] - y
            d = dx if abs(dx) >= abs(dy) else dy          # either right/left or up/down works
        elif mode == ("x",):
            d = x - p0
        else:
            d = p0 - y                                    # up = more
        v = int(min(max(start + d * per_px, lo), hi))
        if abs(d) > 6:
            self.last_tap = (None, 0.0)                   # a drag is not a tap
        if int(round(self._zval(sym, v + 1))) != v:
            self._zset(sym, v)
            self.refresh_gui()

    def _on_motion(self, event):
        if not self.shown or not self.zyngui_control.shown:
            return
        if not self.drag:
            return
        now = time.monotonic()
        if (now - self._last_drag_ts) < DRAG_INTERVAL:
            self._pending_drag = (event.x, event.y)
            return
        self._last_drag_ts = now
        self._last_param_ts = now
        self._pending_drag = None
        self._apply_drag(event.x, event.y)

    def _on_unmap(self, event=None):
        self._pending_drag = None
        self.drag = None

    def _on_release(self, event):
        if not self.shown or not self.zyngui_control.shown:
            return
        if self._pending_drag is not None:
            px, py = self._pending_drag
            self._pending_drag = None
            self._apply_drag(px, py)
        self.drag = None
        sp = getattr(self, "sync_press", None)
        self.sync_press = None
        if sp and (event is None or abs(event.y - sp[1]) < 6):      # a tap on a sync button: next mode
            self._zset(sp[0], (int(round(self._zval(sp[0], 0))) + 1) % len(LFO_SYNCS))
            self._last_param_ts = time.monotonic()
            self.refresh_gui()

    # ---------- Filter tab ----------
    DB_TOP, DB_BOTTOM = 30.0, -42.0

    def _filter_layout(self):
        """Plot box; below it one line for the frequency labels and one for the info."""
        w, h = max(self.width, 80), max(self.height, 60)
        pad = 8
        top = self._header_h() + 6
        line = self._line_h()
        return (pad + 30, top, w - pad, h - 2 * line - 2)

    def _fx(self, f, x0, x1):
        import math
        return x0 + (math.log10(f) - math.log10(20.0)) / 3.0 * (x1 - x0)

    def _dby(self, db, y0, y1):
        db = min(max(db, self.DB_BOTTOM), self.DB_TOP)
        return y0 + (self.DB_TOP - db) / (self.DB_TOP - self.DB_BOTTOM) * (y1 - y0)

    def _draw_filter(self):
        import math
        fc = cutoff_hz(self._zval("cutoff", 100.0))       # the knob is in units
        res = min(max(self._zval("resonance", 0.0) / 100.0, 0.0), 1.0)
        knob = min(max(int(round(self._zval("ftype", 0))), 0), len(FILTER_TYPES) - 1)
        slope = 1 if int(round(self._zval("filter_slope", 0))) else 0
        ftype = engine_ftype(knob, slope)                 # what the engine runs
        kt = self._zval("keytrack", 0.0)
        mix = min(max(int(round(self._zval("filter_mix", 100))), 0), 100)
        lows = min(max(int(round(self._zval("vowel_lows", 25))), 0), 100)
        highs = min(max(int(round(self._zval("vowel_highs", 50))), 0), 100)
        view = (round(fc), round(res * 100), ftype, round(kt), mix, lows, highs, self.width, self.height)
        sloped = knob < 3                                 # LP, HP, BP: 12 or 24 dB/oct
        open_lp = ftype in (0, 3) and fc >= 20000 * 0.97 and res < 0.01
        open_hp = ftype in (1, 4) and fc <= 21.0 and res < 0.01
        if view != self.filter_view:
            self.filter_view = view
            self.filter_live = object()
            self._begin_layer("filter")
            x0, y0, x1, y1 = self._filter_layout()
            fam, fs = zynthian_gui_config.font_family, self._font_size()
            tx_off = zynthian_gui_config.color_tx_off
            self._create("rectangle", x0, y0, x1, y1, outline="#303030", tags="filter")
            for f in (100, 1000, 10000):                      # grid
                x = self._fx(f, x0, x1)
                self._create("line", x, y0, x, y1, fill="#262626", tags="filter")
                self._create("text", x, y1 + 2, anchor="n", text=("%dk" % (f // 1000)) if f >= 1000 else str(f),
                              fill=tx_off, font=(fam, fs), tags="filter")
            for db in (24, 12, 0, -12, -24, -36):
                y = self._dby(db, y0, y1)
                self._create("line", x0, y, x1, y, fill=("#404040" if db == 0 else "#262626"), tags="filter")
                self._create("text", x0 - 3, y, anchor="e", text="%+d" % db if db else "0", fill=tx_off,
                              font=(fam, max(7, fs - 2)), tags="filter")
            pts = []
            n = max(64, int(x1 - x0) // 3)
            for i in range(n + 1):
                f = 20.0 * 10 ** (3.0 * i / n)
                g = 1.0 if (open_lp or open_hp or mix == 0) else filter_gain(f, fc, res, ftype, mix=mix / 100.0,
                                                                                    lows=lows / 100.0, highs=highs / 100.0)
                pts.extend((self._fx(f, x0, x1), self._dby(20 * math.log10(max(g, 1e-9)), y0, y1)))
            self._create("line", pts, fill=WAVE_COLOR, width=2, tags="filter")
            fct = ("%.1f kHz" % (fc / 1000.0)) if fc >= 1000 else ("%d Hz" % round(fc))
            if ftype == 7:                                    # Vowel: the cutoff picks the vowel, not a frequency
                pos = vowel_pos(fc)
                a = int(min(pos, 3.999))
                t = pos - a
                fct = "AEIOU"[a + (t >= 0.5)] if abs(t - 0.5) > 0.2 else "%s-%s" % ("AEIOU"[a], "AEIOU"[a + 1])
            else:
                xc = self._fx(min(max(fc, 20.0), 20000.0), x0, x1)
                self._create("line", xc, y0, xc, y1, fill="#5c7a99", dash=(3, 3), tags="filter")
            name = "%s %d" % (FILTER_TYPES[knob], FILTER_SLOPES[slope]) if sloped else FILTER_TYPES[knob]
            info = "%s  %s  Res %d %%  Key %d %%%s" % (name, fct, round(res * 100), round(kt),
                                                     "  (off)" if (open_lp or open_hp or mix == 0) else "")
            self._create("text", x0, max(self.height, 60) - 1, anchor="sw", text=info, fill=tx_off,
                          font=(fam, fs), tags="filter")
            # Mix (dry/wet): a bar in the top right corner of the plot, finger left/right, double tap = 100 %
            self.mix_box = self._mix_box()
            self._filter_bar(self.mix_box, mix, ("Mix %d %%" % mix) if mix else "Mix 0 % (dry)")
            # Vowel: Lows (top left, over the low end) and Highs (under Mix): the input's bottom and top added back
            self.lows_box = self.highs_box = None
            if ftype == 7:
                self.lows_box, self.highs_box = self._vowel_boxes()
                self._filter_bar(self.lows_box, lows, "Lows " + self._pct_db(lows))
                self._filter_bar(self.highs_box, highs, "Highs " + self._pct_db(highs))
            # LP / HP / BP: the slope switch, 12 | 24 dB, in the top left
            self.slope_boxes = []
            if sloped:
                bx0, by0, bx1, by1 = self._vowel_boxes()[0]
                half = (bx1 - bx0) / 2.0
                for i, db in enumerate(FILTER_SLOPES):
                    b = (bx0 + i * half, by0, bx0 + (i + 1) * half - (2 if i == 0 else 0), by1)
                    on = i == slope
                    self._create("rectangle", *b, fill=(BUTTON_ON if on else BUTTON_OFF), outline="#505050", tags="filter")
                    stext = "%d dB" % db
                    self._create("text", (b[0] + b[2]) / 2, (b[1] + b[3]) / 2, text=stext, tags="filter",
                                  fill=("#000000" if on else zynthian_gui_config.color_tx),
                                  font=self._fit_font(stext, b[2] - b[0] - 6, self._btn_font_size()))
                    self.slope_boxes.append((b, i))
        self._draw_filter_live(ftype, open_lp or open_hp or mix == 0)

    def _draw_filter_live(self, ftype, bypassed):
        """Live modulated / key-tracked cutoff marker for the newest voice (filter_fc monitor)."""
        x0, y0, x1, y1 = self._filter_layout()
        live_fc = self._mon("filter_fc", -1.0)
        xl = int(round(self._fx(min(max(live_fc, 20.0), 20000.0), x0, x1))) if (not bypassed and ftype != 7 and live_fc > 0) else None
        if xl == self.filter_live:
            return
        self.filter_live = xl
        self._begin_layer("flive")
        if xl is not None:
            self._create("line", xl, y0, xl, y1, fill=GRAIN_COLOR, width=1, tags=("flive", "filter"))

    def _slope_press(self, event):
        """Filter tab: a tap on 12 or 24 dB (LP, HP, BP)."""
        for (x0, y0, x1, y1), i in self.slope_boxes:
            if self._hit(x0, y0, x1, y1, event.x, event.y):
                self._zset("filter_slope", i)
                self.refresh_gui()
                return True
        return False

    @staticmethod
    def _pct_db(v):
        """Gain in % as dB: 50 -> -6 dB, 0 -> off"""
        import math
        return "%d dB" % round(20 * math.log10(v / 100.0)) if v else "off"

    def _filter_bar(self, box, value, text):
        """A finger slider on the Filter tab: filled to value %, text on it."""
        x0, y0, x1, y1 = box
        self._create("rectangle", x0, y0, x1, y1, fill=BUTTON_OFF, outline="#505050", tags="filter")
        if value > 0:
            self._create("rectangle", x0 + 1, y0 + 1, x0 + 1 + value / 100.0 * (x1 - x0 - 2), y1 - 1, fill="#2d6c99",
                               width=0, tags="filter")
        self._create("text", x0 + 8, (y0 + y1) / 2, anchor="w", text=text, fill=zynthian_gui_config.color_tx,
                      font=self._fit_font(text, x1 - x0 - 12, self._btn_font_size()), tags="filter")

    def _vowel_boxes(self):
        """Lows: the Mix bar's size in the top left of the plot; Highs: right under Mix."""
        x0, y0 = self._filter_layout()[:2]
        mx0, my0, mx1, my1 = self._mix_box()
        bh = my1 - my0
        return (x0 + 3, my0, x0 + 3 + (mx1 - mx0), my1), (mx0, my1 + 4, mx1, my1 + 4 + bh)

    def _mix_box(self):
        """Filter Mix bar: top right inside the plot, sized for fingers."""
        x0, y0, x1, y1 = self._filter_layout()
        fs = self._font_size()
        bfs = self._btn_font_size()
        try:
            f = tkinter.font.Font(family=zynthian_gui_config.font_family, size=bfs)
            tw = max(f.measure(t) for t in ("Mix 0 % (dry)", "Highs -40 dB", "Lows -40 dB")) + 16
        except Exception:
            tw = bfs * 9
        bw = min(max(int((x1 - x0) * 0.36), tw), int((x1 - x0) / 2) - 6)   # Lows fits beside it
        bh = min(self._button_h(), max(2 * fs + 4, int((y1 - y0) * 0.25)))
        return (x1 - 3 - bw, y0 + 3, x1 - 3, y0 + 3 + bh)

    # ---------- Pitch tab ----------
    PITCH_ROWS = 4    # below the keys: 3 rows of scale buttons, then Bend range and the info

    def _pitch_btn_h(self):
        h = max(self.height, 60)
        fs = self._font_size()
        top = self._header_h() + 4
        max_bh = int((h - top - 4 - 44 - fs // 2) / self.PITCH_ROWS) - 4
        return max(2 * fs + 4, min(self._button_h(), max_bh))

    def _pitch_layout(self):
        """Keys on top; their height is what the button rows below leave (at most 38 %)."""
        w, h = max(self.width, 80), max(self.height, 60)
        pad = 4
        top = self._header_h() + 4
        rows_h = self.PITCH_ROWS * (self._pitch_btn_h() + 4) + self._font_size() // 2
        kh = min(int((h - top) * 0.38), h - pad - top - rows_h)
        kb = (pad, top, w - pad, top + max(kh, 12))
        return w, h, pad, kb

    def _draw_pitch(self):
        scale = min(max(int(round(self._zval("scale", 0))), 0), len(SCALES) - 1)
        key = min(max(int(round(self._zval("key", 0))), 0), 11)
        quant = self._zval("quantize", 0.0)
        pitch = self._zval("pitch", 0.0)
        spray = self._zval("pitch_spray", 0.0)
        bend = int(round(self._zval("bend_range", BEND_DEFAULT)))
        view = (scale, key, round(quant), round(pitch, 1), round(spray, 1), bend, self.width, self.height)
        w, h, pad, (kx0, ky0, kx1, ky1) = self._pitch_layout()
        kw = (kx1 - kx0) / 12.0
        if view != self.pitch_view:
            self.pitch_view = view
            self.pitch_notes = None
            self._begin_layer("pitch")
            self.buttons = []
            fam, fs = zynthian_gui_config.font_family, self._font_size()
            steps = SCALES[scale][1]
            for pc in range(12):                       # keys: in the scale lit, tonic filled; tap = tonic
                deg = (pc - key) % 12
                in_scale = deg in steps
                x0 = kx0 + pc * kw
                black = pc in BLACK_KEYS
                if deg == 0:
                    fill = BUTTON_ON
                elif in_scale:
                    fill = "#1f4a6b" if black else "#2d6c99"
                else:
                    fill = "#151515" if black else "#303030"
                self._create("rectangle", x0 + 1, ky0, x0 + kw - 2, ky1, fill=fill, outline="#505050", tags="pitch")
                self._create("text", x0 + kw / 2, ky1 - 3, anchor="s", text=NOTE_NAMES[pc], tags="pitch",
                              fill=("#000000" if deg == 0 else (zynthian_gui_config.color_tx if in_scale else "#606060")),
                              font=(fam, fs))
                self.buttons.append((x0 + 1, ky0, x0 + kw - 2, ky1, "key", pc))
            # scale buttons: 3 rows of 5 (14 scales)
            bh = self._pitch_btn_h()
            y = ky1 + fs // 2 + 4
            cols = 5
            bw = (w - 2 * pad) / float(cols)
            for i, (name, _) in enumerate(SCALES):
                bx = pad + (i % cols) * bw
                by = y + (i // cols) * (bh + 4)
                self._button(bx, by, bx + bw - 4, by + bh, name, i == scale, True, "scale", i, tag="pitch")
            # Pitch Bend range: finger left/right, double tap back to +-2
            rows = (len(SCALES) + cols - 1) // cols
            by = y + rows * (bh + 4)
            bx0, bx1 = pad, pad + 2 * bw - 4
            self.bend_box = (bx0, by, bx1, by + bh)
            self._create("rectangle", bx0, by, bx1, by + bh, fill=BUTTON_OFF, outline="#505050", tags="pitch")
            if bend > 0:
                self._create("rectangle", bx0 + 1, by + 1, bx0 + 1 + bend / float(BEND_MAX) * (bx1 - bx0 - 2), by + bh - 1,
                                   fill="#2d6c99", width=0, tags="pitch")
            btext = ("Bend \u00b1%d" % bend) if bend else "Bend off"
            self._create("text", bx0 + 8, by + bh / 2, anchor="w", tags="pitch",
                          font=self._fit_font(btext, bx1 - bx0 - 14, self._btn_font_size()),
                          fill=zynthian_gui_config.color_tx,
                          text=btext)
            info = "Quantize %d %%   Pitch %+.1f   Spray %.1f" % (round(quant), pitch, spray)
            try:                                       # narrow screen: the short form
                if tkinter.font.Font(family=fam, size=fs).measure(info) > w - pad - bx1 - 8:
                    info = "Q %d%%  P %+.1f  S %.1f" % (round(quant), pitch, spray)
            except Exception:
                pass
            self._create("text", bx1 + 8, by + bh / 2, anchor="w", text=info, fill=zynthian_gui_config.color_tx_off,
                          font=(fam, fs), tags="pitch")
        # sounding notes (yellow dots) and newest grain pitch (blue ring), redrawn only when they change
        notes = set()
        for i in range(MAX_VOICES):
            v = self._mon("note%d" % (i + 1), -1.0)
            if v >= 0:
                notes.add(int(round(v)) % 12)
        notes = frozenset(notes)
        lp = self._mon("last_pitch", -1.0)
        gpc = int(round(lp)) % 12 if lp >= 0 else None
        state = (notes, gpc)
        if state == self.pitch_notes:
            return
        self.pitch_notes = state
        self._begin_layer("pnotes")
        r = max(3, int(min(kw, ky1 - ky0) * 0.12))
        for pc in notes:
            cx = kx0 + (pc + 0.5) * kw
            cy = ky0 + (ky1 - ky0) * 0.3
            self._create("oval", cx - r, cy - r, cx + r, cy + r, fill=NOTE_COLOR, outline="", tags="pnotes")
        if gpc is not None:
            cx = kx0 + (gpc + 0.5) * kw
            cy = ky0 + (ky1 - ky0) * 0.56
            self._create("oval", cx - r, cy - r, cx + r, cy + r, fill="", outline=WAVE_COLOR, width=2, tags="pnotes")

    def _draw_title(self):
        title = self._page_title()
        if not getattr(self, "title_shown", True):
            title = ""                                    # no room beside the tabs
        if title == self.title:
            return
        self.title = title
        self._begin_layer("title")
        self._create("text", max(self.width, 20) - 6, self._header_h() / 2, anchor="e", text=title, tags="title",
                      fill=zynthian_gui_config.color_tx_off,
                      font=(zynthian_gui_config.font_family, max(7, self._font_size() - 2)))

    def _draw_info(self, path):
        status = int(self._mon("status", 0))
        name = os.path.splitext(os.path.basename(path))[0] if path else ""
        if not path:
            text = "No file, tap to load"
        elif status == ST_LOADING:
            text = "%s  loading..." % name
        elif status == ST_ERROR:
            text = "%s  can't load" % name
        elif status == ST_LOADED:
            secs = self._mon("seconds", 0.0)
            ma, mb = self._markers()
            if ma > 0.0 or mb < 1.0:                  # markers moved: the part in use
                text = "%s  %.2f-%.2f of %.1f s" % (name, ma * secs, mb * secs, secs)
            else:
                text = "%s  %.1f s" % (name, secs)
        else:
            text = name
        if self.peaks_path != path and path:
            text += "  (reading wave)"
        if path and self._gain():
            text += "  %+.1f dB" % (self._gain() / 10.0)
        room = max(self.width, 80) - 16
        if (text, room) == self.info:
            return
        self.info = (text, room)
        try:                                           # long names: cut, the controls stay readable
            f = tkinter.font.Font(family=zynthian_gui_config.font_family, size=self._font_size())
            while len(text) > 4 and f.measure(text) > room:
                text = text[:-2] + "\u2026" if not text.endswith("\u2026") else text[:-2] + "\u2026"
        except Exception:
            pass
        c = self.widget_canvas
        self._begin_layer("info")
        fs = self._font_size()
        y = self._area()[0] + 2                        # over the top left of the waveform, on a dark plate
        t = self._create("text", 6, y, anchor="nw", text=text, tags="info",
                          fill=("#ff6b6b" if status == ST_ERROR else zynthian_gui_config.color_tx),
                          font=(zynthian_gui_config.font_family, fs))
        b = c.bbox(t)
        if b:
            plate = self._create("rectangle", b[0] - 3, b[1] - 1, b[2] + 3, b[3] + 1, fill=zynthian_gui_config.color_bg,
                                       outline="", tags="info")
            c.tag_lower(plate, t)
        c.tag_raise("info")

    # ---------- Freesound Browser & Auto-Cleanup Cache ----------

    def _get_zyngui(self):
        zg = getattr(self, "zyngui", None)
        if zg is not None:
            return zg
        return getattr(zynthian_gui_config, "zyngui", None)

    def _hook_arrow_nav(self):
        """Intercept Zynthian ALT/arrow & BACK CUIA on zyngui_control while Freesound popup is open."""
        ctl = getattr(self, "zyngui_control", None)
        if ctl is None:
            return
        for method in ("arrow_up", "arrow_down", "arrow_left", "arrow_right", "back_action"):
            cur = ctl.__dict__.get(method)
            if getattr(cur, "_eka_mist_fs_hook", False):
                cur._eka_mist_widget = self
                continue
            orig = getattr(ctl, method, None)
            def _make_wrapper(mname, orig_fn):
                def _wrapped(*a, **kw):
                    w = getattr(_wrapped, "_eka_mist_widget", None)
                    if w is not None and getattr(w, "shown", True) and getattr(w, "fs_popup", False):
                        fn = getattr(w, mname, None)
                        if callable(fn) and fn():
                            return True
                    return orig_fn(*a, **kw) if callable(orig_fn) else False
                _wrapped._eka_mist_fs_hook = True
                _wrapped._eka_mist_widget = self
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

    def _fs_open(self):
        self._hook_arrow_nav()
        self.drag = None
        self.fs_popup = True
        self.fs_orig_sample = self._path()
        self.fs_loaded_id = None
        self.fs_dl_id = None
        self.fs_recent = _freesound_load_recent()
        self._fs_view_key = None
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

    def _fs_close(self, redraw=True):
        if not self.fs_popup:
            return
        self._fs_cancel_jobs()
        self.fs_popup = False
        self._fs_cleanup_unused()
        self.fs_session_files.clear()
        self.fs_orig_sample = None
        self._fs_view_key = None
        self.fs_hit_boxes = []
        if redraw:
            self._clear()
            self.refresh_gui()

    def _fs_revert(self):
        if self.fs_orig_sample is None:
            return
        orig = self.fs_orig_sample
        self._zset("sample", orig if orig else "_")
        self.fs_loaded_id = None
        self._fs_cleanup_unused()
        self.fs_status = "Reverted to original sample"
        self.refresh_gui()

    def _fs_cleanup_unused(self):
        """Remove session-downloaded audition files not currently loaded."""
        if not self.fs_session_files:
            return
        used = set()
        cur = self._path()
        if cur:
            try:
                used.add(os.path.realpath(cur))
            except Exception:
                used.add(cur)
        if self.fs_orig_sample:
            try:
                used.add(os.path.realpath(self.fs_orig_sample))
            except Exception:
                used.add(self.fs_orig_sample)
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

    def _fs_open_keyboard(self, mode):
        zg = self._get_zyngui()
        if zg and hasattr(zg, "show_keyboard"):
            if mode == "key":
                zg.show_keyboard(self._fs_on_key_entered, _freesound_load_key())
            else:
                zg.show_keyboard(self._fs_on_query_entered, self.fs_query)
        else:
            if mode == "key":
                self.fs_status = "Set FREESOUND_API_KEY or .freesound_api_key"
            else:
                self.fs_status = "Keyboard unavailable — use Tag chips"
            self.refresh_gui()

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
                                if self._fs_fb_level == 0 and dur_cur is not None and dur_cur < 30.0:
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
                                note = " (<30s)"
                            if cache_key is not None and items:
                                if len(self._fs_page_cache) >= 24:
                                    self._fs_page_cache.pop(next(iter(self._fs_page_cache)))
                                self._fs_page_cache[cache_key] = (items, cnt, total_pages, note)
                            self._fs_apply_page_results(items, cnt, total_pages, note)
                        except Exception as e:
                            self.fs_status = "Parse error: %s" % str(e)[:30]

        djob = self._fs_dl_job
        if djob is not None:
            proc, tmp_path, dst_path, sid, sname = djob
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
                        self._fs_assign_path(dst_path, sid, sname)
                        self.fs_status = "Loaded: %s" % str(sname or "")[:28]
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
        tmp_path = os.path.join(tempfile.gettempdir(), "eka_mist_fs_search_%d_%d.json" % (os.getpid(), gen))
        try:
            proc = subprocess.Popen(
                ["curl", "-sS", "-L", "--max-time", "12", "-A", "EkaMist-Zynthian/1.0",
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
        if fallback == 1 and dur_val is not None and dur_val < 30.0:
            dur_val = 30.0
        elif fallback >= 2:
            dur_val = None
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
                ["curl", "-sS", "-L", "-f", "--max-time", "20", "-A", "EkaMist-Zynthian/1.0",
                 "-o", tmp, dl_url],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            self._fs_prefetch_job = (proc, tmp, dst, sid)
        except Exception:
            pass

    def _fs_assign_path(self, full_path, sound_id, name):
        self._zset("sample", full_path)
        self.fs_loaded_id = sound_id
        self._fs_cleanup_unused()
        self.fs_status = "Loaded: %s" % str(name or os.path.basename(full_path))[:28]

    def _fs_download_and_load(self, item, cancel_active=False, redraw=True):
        if not item:
            return
        sid = int(item["id"])
        local_path = item.get("local_path")
        if local_path and os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
            self._fs_assign_path(local_path, sid, item.get("name"))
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
            self._fs_assign_path(dst, sid, item.get("name"))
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
                self._fs_dl_job = (pp, ptmp, pdst, sid, item.get("name") or "sound")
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
                ["curl", "-sS", "-L", "-f", "--max-time", "25", "-A", "EkaMist-Zynthian/1.0",
                 "-o", tmp, dl_url],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            )
            self._fs_dl_job = (proc, tmp, dst, sid, sname)
        except Exception as e:
            self.fs_dl_id = None
            self.fs_status = "Download failed: %s" % str(e)[:28]
        if redraw:
            self.refresh_gui()

    def _fs_current_view_key(self):
        return (
            self.width, self.height, self.fs_mode, self.fs_mode_arg,
            self.fs_query, tuple(self.fs_tags), self.fs_dur_idx, self.fs_sort_idx,
            self.fs_page, self.fs_total_pages, self.fs_total_count,
            self.fs_status, self.fs_busy, self.fs_dl_id, self.fs_loaded_id,
            self.fs_sel, self._path(), self.fs_orig_sample,
            bool(_freesound_load_key()), tuple(self.fs_recent),
            tuple(r["id"] for r in self.fs_results),
        )

    def _fs_add_btn(self, x0, y0, x1, y1, text, bg, fg, fam, fsize, action, arg=None, outline="#3e4050"):
        self._create("rectangle", x0, y0, x1, y1, fill=bg, outline=outline, width=1, tags="fs")
        self._create("text", (x0 + x1) / 2, (y0 + y1) / 2, text=text, fill=fg,
                     font=(fam, fsize, "bold"), tags="fs")
        self.fs_hit_boxes.append((x0, y0, x1, y1, action, arg))

    def _draw_freesound_popup(self):
        view = self._fs_current_view_key()
        if view == self._fs_view_key:
            return
        self._fs_view_key = view
        self.fs_hit_boxes = []
        self._begin_layer("fs")

        w = max(int(self.width), 200)
        h = max(int(self.height), 160)
        top_h = self._header_h()
        fam = zynthian_gui_config.font_family
        fs = self._font_size()
        fsmall = max(7, fs - 1)
        ftiny = max(6, fs - 2)

        margin = 6
        px0, py0 = margin, top_h + 4
        px1, py1 = w - margin, h - 4
        self._create("rectangle", 0, top_h, w, h, fill="#0b0b0f", stipple="gray50", outline="", tags="fs")
        self._create("rectangle", px0, py0, px1, py1, fill=FS_BG, outline=FS_ACCENT, width=2, tags="fs")

        pad_i = 8
        ix0, ix1 = px0 + pad_i, px1 - pad_i
        iw = max(120, ix1 - ix0)

        # Header: Freesound | Revert | Saved | Key | Close
        hdr_h = max(24, fs * 2 + 4)
        self._create("rectangle", px0 + 1, py0 + 1, px1 - 1, py0 + hdr_h, fill=FS_PANEL, outline="", tags="fs")
        self._create("rectangle", px0 + 1, py0 + 1, px1 - 1, py0 + 4, fill=FS_ACCENT, width=0, tags="fs")

        bw_cl = max(42, int(iw * 0.11))
        bw_key = max(34, int(iw * 0.085))
        bw_sav = max(44, int(iw * 0.115))
        bw_rev = max(46, int(iw * 0.12))
        bx_cl = ix1 - bw_cl
        bx_key = bx_cl - bw_key - 4
        bx_sav = bx_key - bw_sav - 4
        bx_rev = bx_sav - bw_rev - 4

        has_key = bool(_freesound_load_key())
        can_rev = (self.fs_orig_sample is not None and self._path() != self.fs_orig_sample)

        mode_title = "Freesound"
        if self.fs_mode == "similar":
            mode_title = "FS: Similar"
        elif self.fs_mode == "pack":
            mode_title = "FS: Pack"
        elif self.fs_mode == "saved":
            mode_title = "FS: Saved"
        title_w = max(40.0, bx_rev - ix0 - 6.0)
        self._create("text", ix0 + 2, py0 + hdr_h / 2 + 1, anchor="w",
                     text=_fs_fit_text_line(mode_title, title_w, fam, fs),
                     fill="#63e6be", font=(fam, fs, "bold"), tags="fs")

        self._fs_add_btn(bx_rev, py0 + 4, bx_rev + bw_rev, py0 + hdr_h - 3, "Revert",
                         "#3d2b18" if can_rev else "#1c1e26",
                         "#ffd43b" if can_rev else "#565a6a",
                         fam, fsmall, "freesound_revert" if can_rev else "freesound_nop", None,
                         outline="#ffd43b" if can_rev else "#323542")
        in_saved = (self.fs_mode == "saved")
        self._fs_add_btn(bx_sav, py0 + 4, bx_sav + bw_sav, py0 + hdr_h - 3, "Saved",
                         "#1e3a4a" if in_saved else "#1c1e28",
                         "#74c0fc" if in_saved else "#a8aebf",
                         fam, fsmall, "freesound_saved", None,
                         outline="#4dabf7" if in_saved else "#343746")
        self._fs_add_btn(bx_key, py0 + 4, bx_key + bw_key, py0 + hdr_h - 3, "Key",
                         "#1e453b" if has_key else "#4a2424",
                         "#63e6be" if has_key else "#ff8787",
                         fam, fsmall, "freesound_key", None,
                         outline="#38d9a9" if has_key else "#ff6b6b")
        self._fs_add_btn(bx_cl, py0 + 4, ix1, py0 + hdr_h - 3, "Close",
                         "#2a2a34", "#f0f0f5", fam, fsmall, "freesound_close", None, outline="#444452")

        # Row 1: Search input box + Duration pill + Sort pill + Go + Clear
        y = py0 + hdr_h + 5
        s_h = max(22, fs * 2 + 2)
        bw_clr = max(32, int(iw * 0.08))
        bw_go = max(32, int(iw * 0.08))
        bw_sort = max(42, int(iw * 0.105))
        bw_dur = max(40, int(iw * 0.10))
        bx_clr = ix1 - bw_clr
        bx_go = bx_clr - bw_go - 4
        bx_sort = bx_go - bw_sort - 4
        bx_dur = bx_sort - bw_dur - 4
        sx1 = bx_dur - 4

        self._create("rectangle", ix0, y, sx1, y + s_h, fill="#12141c",
                     outline=FS_ACCENT if self.fs_query else "#3c4052", width=1, tags="fs")
        q_txt = self.fs_query if self.fs_query else ("Filter saved..." if in_saved else "Tap to search words...")
        q_col = "#f0f2f8" if self.fs_query else "#6c7084"
        self._create("text", ix0 + 8, y + s_h / 2, anchor="w",
                     text=_fs_fit_text_line(q_txt, max(30.0, sx1 - ix0 - 14.0), fam, fsmall),
                     fill=q_col, font=(fam, fsmall), tags="fs")
        self.fs_hit_boxes.append((ix0, y, sx1, y + s_h, "freesound_search_kb", None))

        dur_lbl = FREESOUND_DUR_FILTERS[self.fs_dur_idx % len(FREESOUND_DUR_FILTERS)][0]
        dur_on = (self.fs_dur_idx % len(FREESOUND_DUR_FILTERS)) != 0
        self._fs_add_btn(bx_dur, y, bx_dur + bw_dur, y + s_h, dur_lbl,
                         "#1e3447" if dur_on else FS_PANEL,
                         "#74c0fc" if dur_on else "#a0a4b8", fam, fsmall, "freesound_dur", None,
                         outline="#4dabf7" if dur_on else "#3e4050")
        sort_lbl = FREESOUND_SORTS[self.fs_sort_idx % len(FREESOUND_SORTS)][0]
        sort_on = (self.fs_sort_idx % len(FREESOUND_SORTS)) != 0
        self._fs_add_btn(bx_sort, y, bx_sort + bw_sort, y + s_h, sort_lbl,
                         "#2d2445" if sort_on else FS_PANEL,
                         "#d0bfff" if sort_on else "#a0a4b8", fam, fsmall, "freesound_sort", None,
                         outline="#b197fc" if sort_on else "#3e4050")
        self._fs_add_btn(bx_go, y, bx_go + bw_go, y + s_h, "Go",
                         FS_ACCENT, "#000000", fam, fsmall, "freesound_go", None, outline=FS_ACCENT)
        self._fs_add_btn(bx_clr, y, ix1, y + s_h, "Clr",
                         FS_PANEL, "#ff8787", fam, fsmall, "freesound_clear", None)
        y += s_h + 4

        # Row 2: Quick tag chips (2 rows x 6 chips)
        tag_rows = 2
        tag_cols = 6
        tag_h = max(16, ftiny + 9)
        tag_gap = 3
        tw = (iw - (tag_cols - 1) * tag_gap) / float(tag_cols)
        for ti, tag in enumerate(FREESOUND_TAGS[:tag_rows * tag_cols]):
            tr = ti // tag_cols
            tc = ti % tag_cols
            tx0 = ix0 + tc * (tw + tag_gap)
            ty0 = y + tr * (tag_h + tag_gap)
            sel_t = (tag in self.fs_tags)
            self._fs_add_btn(tx0, ty0, tx0 + tw, ty0 + tag_h, tag,
                             "#1e453b" if sel_t else "#1c1e28",
                             "#63e6be" if sel_t else "#a8aebf",
                             fam, ftiny, "freesound_tag", tag,
                             outline="#38d9a9" if sel_t else "#343746")
        y += tag_rows * tag_h + (tag_rows - 1) * tag_gap + 5

        # Footer bar (reserved at bottom)
        ftr_h = max(20, fs * 2)
        ftr_y = py1 - ftr_h - 4
        list_h = max(50, ftr_y - y - 4)

        # Results list (up to FREESOUND_PAGE_SIZE rows)
        if not self.fs_results:
            msg = self.fs_status or ("Tap 'Key' to set API token, or 'Saved' for offline" if not has_key else "Tap Search or a Tag chip")
            self._create("rectangle", ix0, y, ix1, y + list_h, fill="#13151d", outline="#2b2e3c", tags="fs")
            show_rec = (bool(self.fs_recent) and has_key and not self.fs_busy and not in_saved and list_h >= 68)
            if show_rec:
                self._create("text", (ix0 + ix1) / 2, y + max(14, list_h * 0.24), text=msg,
                             fill="#9ea4b8", font=(fam, fsmall), tags="fs")
                self._create("text", ix0 + 10, y + max(30, list_h * 0.44), anchor="w", text="Recent:",
                             fill="#74c0fc", font=(fam, ftiny, "bold"), tags="fs")
                rec_cols = 3
                rec_gap = 6
                rec_x0 = ix0 + 10
                rec_w = (iw - 20 - (rec_cols - 1) * rec_gap) / float(rec_cols)
                rec_h = max(18, min(26, int((list_h * 0.44) / 2) - 4))
                rec_y0 = y + max(40, list_h * 0.54)
                for rci, rq in enumerate(self.fs_recent[:6]):
                    rr = rci // rec_cols
                    rc_c = rci % rec_cols
                    rx0 = rec_x0 + rc_c * (rec_w + rec_gap)
                    ry0 = rec_y0 + rr * (rec_h + 4)
                    if ry0 + rec_h <= y + list_h - 4:
                        self._fs_add_btn(rx0, ry0, rx0 + rec_w, ry0 + rec_h,
                                         _fs_fit_text_line(rq, max(24.0, rec_w - 8.0), fam, ftiny),
                                         "#1d2332", "#a5d8ff", fam, ftiny, "freesound_recent", rq,
                                         outline="#339af0")
            else:
                self._create("text", (ix0 + ix1) / 2, y + list_h / 2, text=msg,
                             fill="#ffd43b" if (not has_key and not in_saved) else "#9ea4b8",
                             font=(fam, fsmall), tags="fs")
        else:
            n_rows = min(FREESOUND_PAGE_SIZE, len(self.fs_results))
            row_gap = 3
            rh = max(16.0, (list_h - (FREESOUND_PAGE_SIZE - 1) * row_gap) / float(FREESOUND_PAGE_SIZE))
            cur_loaded_id = self.fs_loaded_id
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
                self._create("rectangle", ix0, ry0, ix1, ry1, fill=bg, outline=out_c,
                             width=2 if (is_sel or is_cur) else 1, tags="fs")

                badge_w = max(46, int(iw * 0.115))
                dur_w = max(32, int(iw * 0.075))
                bx_b = ix1 - badge_w - 4
                bx_d = bx_b - dur_w - 4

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
                    self._create("text", ix0 + 6, ry0 + rh * 0.34, anchor="w",
                                 text=_fs_fit_text_line(pref + item["name"], name_w, fam, fsmall),
                                 fill="#ffffff" if (is_cur or is_sel) else "#edf0f7",
                                 font=(fam, fsmall, "bold"), tags="fs")
                    self._create("text", ix0 + 6, ry0 + rh * 0.74, anchor="w",
                                 text=_fs_fit_text_line(meta_line, name_w, fam, ftiny),
                                 fill="#8c92a6", font=(fam, ftiny), tags="fs")
                else:
                    disp = ("%s%s  [%s]" % (pref, item["name"], meta_line)) if meta_line else (pref + item["name"])
                    self._create("text", ix0 + 6, (ry0 + ry1) * 0.5, anchor="w",
                                 text=_fs_fit_text_line(disp, name_w, fam, fsmall),
                                 fill="#ffffff" if (is_cur or is_sel) else "#edf0f7",
                                 font=(fam, fsmall), tags="fs")

                if dur_s:
                    self._create("text", bx_d + dur_w, (ry0 + ry1) * 0.5, anchor="e", text=dur_s,
                                 fill="#9aa0b4", font=(fam, ftiny), tags="fs")
                b_txt = "DL..." if is_dl else ("Loaded" if is_cur else ("Cached" if is_cached else "Load"))
                b_col = "#ffd43b" if is_dl else ("#63e6be" if is_cur else ("#74c0fc" if is_cached else "#cfd4e2"))
                self._create("text", ix1 - 6, (ry0 + ry1) * 0.5, anchor="e", text=b_txt,
                             fill=b_col, font=(fam, ftiny, "bold"), tags="fs")
                self.fs_hit_boxes.append((ix0, ry0, ix1, ry1, "freesound_pick", (ri, item)))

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
        if self.fs_results and not self.fs_busy and self.fs_dl_id is None and not st_txt.startswith("Loaded:"):
            st_txt = "%d sounds  •  P%d/%d" % (self.fs_total_count, self.fs_page, self.fs_total_pages)
        self._create("text", ix0 + 2, ftr_y + ftr_h / 2, anchor="w",
                     text=_fs_fit_text_line(st_txt, st_w, fam, ftiny),
                     fill="#74c0fc" if self.fs_busy else "#a0a6ba", font=(fam, ftiny), tags="fs")

        sel_item = self.fs_results[self.fs_sel] if (0 <= self.fs_sel < len(self.fs_results)) else None
        can_sim = (sel_item is not None and int(sel_item.get("id") or 0) > 0 and has_key and not self.fs_busy)
        can_pck = (sel_item is not None and bool(sel_item.get("pack_id")) and has_key and not self.fs_busy)
        can_rnd = (self.fs_total_pages > 1 and not self.fs_busy)
        can_prev = (self.fs_page > 1 and not self.fs_busy)
        can_next = (self.fs_page < self.fs_total_pages and not self.fs_busy)

        self._fs_add_btn(bx_sim, ftr_y, bx_sim + bw_sim, ftr_y + ftr_h, "Sim",
                         "#1e3d38" if can_sim else "#181a22",
                         "#63e6be" if can_sim else "#4e5260",
                         fam, ftiny, "freesound_similar" if can_sim else "freesound_nop", sel_item,
                         outline="#38d9a9" if can_sim else "#2b2e3a")
        self._fs_add_btn(bx_pck, ftr_y, bx_pck + bw_pck, ftr_y + ftr_h, "Pack",
                         "#1e3447" if can_pck else "#181a22",
                         "#74c0fc" if can_pck else "#4e5260",
                         fam, ftiny, "freesound_pack" if can_pck else "freesound_nop", sel_item,
                         outline="#4dabf7" if can_pck else "#2b2e3a")
        self._fs_add_btn(bx_rnd, ftr_y, bx_rnd + bw_rnd, ftr_y + ftr_h, "Rnd",
                         "#332844" if can_rnd else "#181a22",
                         "#d0bfff" if can_rnd else "#4e5260",
                         fam, ftiny, "freesound_random" if can_rnd else "freesound_nop", None,
                         outline="#b197fc" if can_rnd else "#2b2e3a")
        lbl_pv = "Prev" if bw_pg >= 44 else "<"
        lbl_nx = "Next" if bw_pg >= 44 else ">"
        self._fs_add_btn(bx_pv, ftr_y, bx_pv + bw_pg, ftr_y + ftr_h, lbl_pv,
                         FS_PANEL if can_prev else "#181a22",
                         "#e0e4f0" if can_prev else "#4e5260",
                         fam, fsmall, "freesound_page" if can_prev else "freesound_nop", -1)
        self._fs_add_btn(bx_nx, ftr_y, ix1, ftr_y + ftr_h, lbl_nx,
                         FS_PANEL if can_next else "#181a22",
                         "#e0e4f0" if can_next else "#4e5260",
                         fam, fsmall, "freesound_page" if can_next else "freesound_nop", 1)

        self.fs_hit_boxes.append((px0, py0, px1, py1, "freesound_nop", None))
        self.fs_hit_boxes.append((0, 0, w, h, "freesound_close", None))
        self.widget_canvas.tag_raise("fs")

    def _fs_on_press(self, event):
        x, y = event.x, event.y
        for x0, y0, x1, y1, action, arg in self.fs_hit_boxes:
            if x0 <= x <= x1 and y0 <= y <= y1:
                if action == "freesound_nop":
                    return
                if action == "freesound_close":
                    self._fs_close()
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
                return
