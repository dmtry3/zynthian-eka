#include <lv2/core/lv2.h>
#include <lv2/atom/atom.h>
#include <lv2/atom/util.h>
#include <lv2/midi/midi.h>
#include <lv2/patch/patch.h>
#include <lv2/state/state.h>
#include <lv2/time/time.h>
#include <lv2/urid/urid.h>
#include <lv2/worker/worker.h>
#include <time.h>
#include <fcntl.h>
#include <math.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define LOOPER_URI "http://dmtry3.github.io/zynthian-eka/roll"
#define PPQN 960
#define MAX_LAYERS 8
#define MAX_EVENTS 4000
#define MAX_OFFS 1024
#define MAX_SEG 1024
#define MAX_PRE 64
#define MAX_CC 16384
#define CC_GAP_SEC 0.5     /* knob pause after which CC overwriting ends */
#define MAX_TOUCH 48
#define PREROLL 360.0
#define WRAP_SNAP 240          /* ticks: an overdubbed note pressed this close to the loop end is placed at the loop start */
#define N_IN 33
#define N_OUT 11
#define OUT_BASE 35
#define P_SHIFT 46         /* Shift knob: read by the widget only (it turns the knob into ticks, see UiIn) */
#define P_LVEL 47          /* Layer velocity scale (25..200 %) for the selected layer */
#define UNDO_DEBOUNCE 0.3  /* s: a second Undo/Redo this soon is a touch bounce */
#define UNDO_HOLD 0.5      /* s: Undo/Redo knob turned and back sooner = Undo, held this long = Redo */
#define VIZ_MAGIC 0x4D4C5A31u
#define VIZ_MAGIC2 0x4D4C5A32u

enum { ST_EMPTY = 0, ST_ARM_REC, ST_REC, ST_ARM_STOP, ST_PLAY, ST_OVERDUB, ST_STOP, ST_ARM_PLAY };
enum { C_REC = 0, C_PLAY, C_UNDO, C_CLEAR,
       I_LAYER, C_LMUTE, C_LDEL, C_REDO,
       I_LENGTH, I_LAUNCH, C_HALF, C_DOUBLE,
       I_QGRID, I_QSTR, I_QTARGET, C_QAPPLY,
       I_ELAYER, I_TRANSP, C_EAPPLY,
       I_SLOT, C_SAVE, C_LOAD, C_SDEL,
       I_QMASK, C_EXPORT, I_CCM0 };
enum { O_STATE = 0, O_POS, O_BARS, O_LAYERS, O_MUTE, O_CONFIRM, O_BPM, O_BEAT, O_RUN, O_SLOTS, O_MSG };

typedef struct { uint32_t tick, dur; uint8_t st, d1, d2, pad; } Ev;
typedef struct { Ev* ev; uint32_t n; uint8_t muted; int8_t transp; uint8_t vel; } Layer;
typedef struct {
  uint32_t len; int nlayers;
  uint8_t muted[MAX_LAYERS]; int8_t transp[MAX_LAYERS]; uint8_t vel[MAX_LAYERS];
  uint32_t n[MAX_LAYERS]; Ev* ev[MAX_LAYERS];
  Ev* cc; uint32_t ncc; uint8_t cc_muted;
} Snap;
/* history entry: an overdub layer (undo = hide it) or an edit with a snapshot of the other state */
enum { H_LAYER = 1, H_EDIT = 2 };
enum { E_QUANT = 0, E_HALF, E_DOUBLE, E_TRANSP, E_CC, E_SHIFT, E_NDEL, E_LDEL, E_CLEAR, E_CC_CLEAR,
       E_NADD, E_REV, E_TRIM };   /* E_CC: an overdub pass with only CC */
typedef struct { uint8_t kind, edit; int8_t snap; } HEnt;
#define HIST 32
#define NSNAP 8
typedef struct { double clk; uint8_t ch, p; } Off;
typedef struct { uint32_t frame; uint8_t prio, st, d1, d2, final; } Out;
typedef struct { uint8_t ch, p, vel, closed; double on_clk, dur; } Pre;
typedef struct { uint16_t key; uint8_t used, active, rec; uint64_t last_sample; double last_clk; uint32_t last_tick; } Touch;
typedef struct { uint16_t key; uint8_t val, used; uint64_t t; uint32_t tick; } CcIn;
typedef struct { LV2_Atom_Event ev; uint8_t msg[3]; } MidiOut;
/* widget snapshot header (112 bytes), followed by the layer events */
typedef struct {
  uint32_t magic, seq, ver, loop_len, nlayers, bpb, state, mute_mask;
  uint32_t n[MAX_LAYERS];
  int32_t transp[MAX_LAYERS];
  uint32_t ncc, pad;   /* pad: what the engine sees, for the widget's debug log (qmask | zbeat+16 << 8 | flags << 16) */
  uint8_t vel[MAX_LAYERS];
} VizHdr;
/* table of the controller values the loop has just played (read by the widget) */
typedef struct { uint32_t seq; uint8_t ch, cc, val, used; } VizCcEnt;
typedef struct { uint32_t seq; VizCcEnt e[32]; } VizCc;
#define VIZ_CC_OFF (sizeof(VizHdr) + (size_t)MAX_LAYERS * MAX_EVENTS * sizeof(Ev) + (size_t)MAX_CC * sizeof(Ev))

/* Private command state, set exclusively by transient LV2 patch parameters. */
typedef struct {
  uint32_t magic, seq;
  int32_t qmask, zbeat;
  uint32_t redo;            /* counter: +1 = Redo */
  uint32_t ccm[8];          /* CC numbers bound to the looper's own controls (never recorded) */
  int32_t shift;            /* Edit page: pending shift of the layer in ticks (applied with Apply) */
  uint32_t ndel_layer, ndel_tick, ndel_pitch;   /* note tapped on the Edit page: layer 0-7, start tick, pitch */
  uint32_t ndel;            /* counter: +1 = delete that note */
  uint32_t lmute_layer;     /* layer tapped on the strip to toggle mute (0-7, 8 = CC lane) */
  uint32_t lmute;           /* counter: +1 = toggle mute on lmute_layer */
  uint32_t cc_sel;          /* 1 = CC lane selected on strip (L Mute / L Delete act on CC) */
  int32_t qswing;           /* Quantize swing 50..75 % (0 or 50 = straight) */
  uint32_t nadd_layer, nadd_tick, nadd_dur, nadd_pitch, nadd;   /* Edit: tap empty grid to add note */
  uint32_t lrev_layer, lrev;                                    /* Edit: reverse selected layer */
  uint32_t trim_a, trim_b, trim;                                /* Edit: trim loop to [trim_a, trim_b) */
} UiIn;
#define UIIN_MAGIC 0x55494E31u
#define UIIN_OFF (VIZ_CC_OFF + sizeof(VizCc))
#define THUMB_COLS 24
#define THUMB_PAGE_BASE 4990
#define THUMB_PAGES 3

typedef struct {
  uint32_t ver;
  uint16_t mask;
  uint8_t pad[2];
  uint8_t beats[16];
  uint8_t cells[16][THUMB_COLS];
} SlotThumbs;

static const char* const ui_names[31] = {"qmask", "redo", "ccm1", "ccm2", "ccm3", "ccm4", "ccm5", "ccm6", "ccm7", "ccm8", "shift", "ndel_layer", "ndel_tick", "ndel_pitch", "ndel", "lmute_layer", "lmute", "cc_sel", "qswing", "nadd_layer", "nadd_tick", "nadd_dur", "nadd_pitch", "nadd", "lrev_layer", "lrev", "shift_step", "version", "trim_a", "trim_b", "trim"};
typedef struct {
  const LV2_Atom_Sequence* in;
  LV2_Atom_Sequence* out;
  uint32_t out_cap;
  const float* ctl[N_IN];
  const float* lvel_p;
  float* outp[N_OUT];
  LV2_URID_Map* map;
  LV2_URID midi_Event, atom_Object, atom_Float, atom_Double, atom_Long, atom_Int;
  LV2_URID time_Position, time_bar, time_barBeat, time_bpm, time_speed, time_bpb;
  LV2_URID patch_Set, patch_property, patch_value, atom_URID, par_sslot;
  LV2_URID par_sync, par_grid, par_rec_trig;
  LV2_URID atom_Chunk, st_loop;

  double sr, clk, bpm;
  int bpb;
  uint64_t samples;
  uint32_t nframes, cur_frame;
  int rolling, jack_rolling, stop_pending, stop_has_pos;
  int sync_mode, grid_mode, rec_trig;
  int undo_down;
  uint64_t undo_at;
  uint64_t stop_deadline;
  double stop_pos;

  int state;
  Layer layers[MAX_LAYERS];
  int nlayers;
  uint32_t loop_len;
  double loop_anchor, rec_start, arm_clk, auto_clk;
  int arm_kind;

  uint8_t lcnt[16][128];
  Off offs[MAX_OFFS];
  int noffs;
  Layer* open_L[16][128];
  uint32_t open_i[16][128];
  uint8_t held[16][128];
  double open_clk[16][128];
  uint8_t open_shift[16][128];
  Pre pre[MAX_PRE];
  int npre;
  Ev* cc; uint32_t ncc;
  uint8_t cc_muted;
  Touch touch[MAX_TOUCH];
  VizCc* ccout;
  volatile UiIn* uiin;
  uint32_t ui_redo; int ui_redo_seen;
  uint32_t ui_ndel; int ui_ndel_seen;
  uint32_t ui_lmute; int ui_lmute_seen;
  uint32_t ui_nadd; int ui_nadd_seen;
  uint32_t ui_lrev; int ui_lrev_seen;
  uint32_t ui_trim; int ui_trim_seen;
  int sel_slot;                       /* slot tapped on the Slots page (LV2 parameter sslot, kept in snapshots) */
  int autoloaded; uint64_t autoload_until;
  uint64_t cc_out_t[16][128];
  uint8_t cc_out_v[16][128];
  CcIn cc_ring[16];
  int cc_ring_i;
  uint8_t learned[16];

  float prev[N_IN];
  float prev_lvel; int have_lvel;
  uint64_t rise_at[N_IN];
  int have_prev;
  uint64_t settle_until;
  int restored_once;
  int confirm;
  uint64_t confirm_until;

  /* undo / redo history: overdub layers and edits, in the order they were done */
  HEnt und[HIST], red[HIST]; int nund, nred;
  Snap pool[NSNAP]; uint8_t pool_used[NSNAP];   /* snapshots for edits (state before / after) */
  Snap save_s, load_s;
  int pending_load, load_kind;
  double load_clk;
  int msg_seq, msg_code;

  VizHdr* viz; size_t viz_size;
  int viz_dirty; uint64_t viz_next; uint32_t viz_ver;

  LV2_Worker_Schedule* schedule;
  int scan_pending;
  LV2_URID view_page_urid, ui_urid[31];
  const float* shift_p;
  int shift_step, previous_shift, have_shift, shift_return;
  uint32_t ui_version, ui_fields;
  float* view_out[53];
  float view_last[51];
  uint8_t view_published, view_last_invalid;
  uint32_t out_interval, out_frames;
  float out_last[N_OUT];
  uint8_t out_published;
  UiIn ui;
  int view_request;
  uint32_t view_capture, view_sequence, source_version;
  size_t view_size, export_size;
  void* export_viz;
  uint32_t export_sequence;
  atomic_int export_status;
  double export_bpm; int export_bpb;
  atomic_int req, req_slot, quit, load_state, state_load, wmsg, slot_mask;
  SlotThumbs thumbs[2];
  atomic_int thumbs_idx;
  atomic_uint thumbs_ver;
  char dir[256];
} Looper;

static const int bars_tbl[6] = { 0, 1, 2, 4, 8, 16 };

/* ---------- utilities ---------- */
static double pmod(double a, double b) { double r = fmod(a, b); return r < 0 ? r + b : r; }
static void update_source_version(Looper* L) {
  if (L->viz_dirty) { L->source_version=L->source_version % 16777215u + 1; L->viz_dirty=0; }
}
static int ui_ok(const Looper* L) { return L->uiin && L->uiin->magic == UIIN_MAGIC; }
static int qmask_of(const Looper* L) { return L->ui_fields & 1u ? (int)L->uiin->qmask : (int)(*L->ctl[I_QMASK] + 0.5f); }
static int qswing_of(const Looper* L) {
  int sw = ui_ok(L) ? (int)L->uiin->qswing : 50;
  return (sw >= 50 && sw <= 75) ? sw : 50;
}
static int ccm_of(const Looper* L, int k) {
  return L->ui_fields & (1u << (2 + (k & 7))) ? (int)L->uiin->ccm[k & 7] : (int)(*L->ctl[I_CCM0 + (k & 7)] + 0.5f);
}
static double tps(const Looper* L) { return L->bpm * PPQN / (60.0 * L->sr); }
static double bar_ticks(const Looper* L) { return (double)L->bpb * PPQN; }
static int is_armed(const Looper* L) {
  return L->state == ST_ARM_REC || L->state == ST_ARM_STOP || L->state == ST_ARM_PLAY;
}
static int advancing(const Looper* L) { return L->sync_mode == 1 || (L->rolling && !L->stop_pending); }
static int free_launch(const Looper* L) { return L->grid_mode == 1 || (int)(*L->ctl[I_LAUNCH] + 0.5f) == 0; }
static int msg_len(uint8_t st) { uint8_t t = st & 0xF0; return (t == 0xC0 || t == 0xD0) ? 2 : 3; }
static void post_msg(Looper* L, int code) { L->msg_seq = (L->msg_seq + 1) % 1000; L->msg_code = code; }

static int emit(Looper* L, uint32_t frame, uint8_t st, uint8_t d1, uint8_t d2) {
  MidiOut e;
  memset(&e, 0, sizeof e);
  if (frame >= L->nframes) frame = L->nframes ? L->nframes - 1 : 0;
  e.ev.time.frames = frame;
  e.ev.body.type = L->midi_Event;
  e.ev.body.size = msg_len(st);
  e.msg[0] = st; e.msg[1] = d1; e.msg[2] = d2;
  return lv2_atom_sequence_append_event(L->out, L->out_cap, &e.ev) != NULL;
}

static void silence_loop(Looper* L) {
  for (int c = 0; c < 16; c++)
    for (int p = 0; p < 128; p++)
      if (L->lcnt[c][p] && emit(L, L->cur_frame, 0x80 | c, p, 0)) L->lcnt[c][p] = 0;
  L->noffs = 0;
}

static double next_boundary(const Looper* L, int kind, int inclusive) {
  if (kind == 3 && L->loop_len > 0) {
    double r = pmod(L->clk - L->loop_anchor, (double)L->loop_len);
    if (inclusive && r < 1e-6) return L->clk;
    return L->clk + ((double)L->loop_len - r);
  }
  double u = (kind == 1) ? (double)PPQN : bar_ticks(L);
  double r = pmod(L->clk, u);
  if (inclusive && r < 1e-6) return L->clk;
  return L->clk + (u - r);
}

/* ---------- widget snapshot (piano roll, compact v2 binary) ---------- */
static size_t put_u16(uint8_t* dst, size_t pos, size_t cap, uint16_t v) {
  if (pos + 2 <= cap) { dst[pos] = (uint8_t)(v & 0xFFu); dst[pos + 1] = (uint8_t)(v >> 8); }
  return pos + 2;
}
static size_t put_u32(uint8_t* dst, size_t pos, size_t cap, uint32_t v) {
  if (pos + 4 <= cap) {
    dst[pos] = (uint8_t)(v & 0xFFu); dst[pos + 1] = (uint8_t)((v >> 8) & 0xFFu);
    dst[pos + 2] = (uint8_t)((v >> 16) & 0xFFu); dst[pos + 3] = (uint8_t)((v >> 24) & 0xFFu);
  }
  return pos + 4;
}
static size_t put_uvarint(uint8_t* dst, size_t pos, size_t cap, uint32_t v) {
  while (v >= 0x80u) {
    if (pos < cap) dst[pos] = (uint8_t)((v & 0x7Fu) | 0x80u);
    pos++;
    v >>= 7;
  }
  if (pos < cap) dst[pos] = (uint8_t)v;
  return pos + 1;
}
static size_t put_svarint(uint8_t* dst, size_t pos, size_t cap, int32_t v) {
  uint32_t zz = ((uint32_t)v << 1) ^ (uint32_t)(v >> 31);
  return put_uvarint(dst, pos, cap, zz);
}

static void viz_export_ex(Looper* L, int for_export) {
  if (!L->viz) return;
  update_source_version(L);
  uint8_t* dst = (uint8_t*)L->viz;
  const size_t cap = VIZ_CC_OFF;
  uint16_t mask = 0;
  for (int i = 0; i < L->nlayers && i < MAX_LAYERS; i++)
    if (L->layers[i].muted) mask |= (uint16_t)(1u << i);
  if (L->cc_muted) mask |= (uint16_t)(1u << 8);
  size_t pos = 0;
  pos = put_u32(dst, pos, cap, VIZ_MAGIC2);
  pos = put_u32(dst, pos, cap, L->source_version);
  pos = put_u32(dst, pos, cap, L->loop_len);
  if (pos < cap) dst[pos] = (uint8_t)L->nlayers;
  pos++;
  if (pos < cap) dst[pos] = (uint8_t)L->bpb;
  pos++;
  pos = put_u16(dst, pos, cap, mask);
  for (int i = 0; i < L->nlayers && i < MAX_LAYERS; i++) {
    if (pos < cap) dst[pos] = (uint8_t)(int8_t)L->layers[i].transp;
    pos++;
    if (pos < cap) dst[pos] = L->layers[i].vel ? L->layers[i].vel : 100;
    pos++;
    pos = put_uvarint(dst, pos, cap, L->layers[i].n);
  }
  for (int i = 0; i < L->nlayers && i < MAX_LAYERS; i++) {
    uint32_t prev_tick = 0;
    const Layer* ly = &L->layers[i];
    for (uint32_t j = 0; j < ly->n; j++) {
      const Ev* e = &ly->ev[j];
      pos = put_svarint(dst, pos, cap, (int32_t)(e->tick - prev_tick));
      prev_tick = e->tick;
      pos = put_uvarint(dst, pos, cap, e->dur);
      if (pos + 3 <= cap) { dst[pos] = e->st; dst[pos + 1] = e->d1; dst[pos + 2] = e->d2; }
      pos += 3;
    }
  }
  const size_t ncc_pos = pos;
  pos += 2;
  uint32_t emitted = 0;
  uint32_t prev_tick = 0;
  if (for_export || L->ncc <= 256) {
    for (uint32_t j = 0; j < L->ncc; j++) {
      const Ev* e = &L->cc[j];
      pos = put_svarint(dst, pos, cap, (int32_t)(e->tick - prev_tick));
      prev_tick = e->tick;
      if (pos + 3 <= cap) { dst[pos] = e->st; dst[pos + 1] = e->d1; dst[pos + 2] = e->d2; }
      pos += 3;
      emitted++;
    }
  } else {
    struct { uint8_t st, key; uint32_t last_tick; } seen[16];
    int nseen = 0;
    uint32_t min_dt = L->loop_len > 128 ? L->loop_len / 128u : 1u;
    for (uint32_t j = 0; j < L->ncc && emitted < 512; j++) {
      const Ev* e = &L->cc[j];
      uint8_t typ = e->st & 0xF0;
      uint8_t k = (typ == 0xB0 || typ == 0xA0) ? e->d1 : 0;
      int idx = -1;
      for (int s = 0; s < nseen; s++)
        if (seen[s].st == e->st && seen[s].key == k) { idx = s; break; }
      int keep = 0;
      if (idx < 0) {
        keep = 1;
        if (nseen < 16) { seen[nseen].st = e->st; seen[nseen].key = k; seen[nseen].last_tick = e->tick; nseen++; }
      } else {
        uint32_t dt = e->tick >= seen[idx].last_tick ? e->tick - seen[idx].last_tick : seen[idx].last_tick - e->tick;
        if (dt >= min_dt || j + 1 == L->ncc) {
          keep = 1;
          seen[idx].last_tick = e->tick;
        }
      }
      if (keep) {
        pos = put_svarint(dst, pos, cap, (int32_t)(e->tick - prev_tick));
        prev_tick = e->tick;
        if (pos + 3 <= cap) { dst[pos] = e->st; dst[pos + 1] = e->d1; dst[pos + 2] = e->d2; }
        pos += 3;
        emitted++;
      }
    }
  }
  put_u16(dst, ncc_pos, cap, (uint16_t)emitted);
  L->view_size = (pos <= cap) ? pos : 0;
}

static void viz_export(Looper* L) { viz_export_ex(L, 0); }

static void prefault(void* data, size_t size) {
  volatile uint8_t* bytes=(volatile uint8_t*)data;
  for(size_t i=0;i<size;i+=1024) bytes[i]=0;
  if(size) bytes[size-1]=0;
}

/* ---------- data snapshots (backup, slots) ---------- */
static int snap_alloc(Snap* s) {
  for (int i = 0; i < MAX_LAYERS; i++) {
    s->ev[i] = (Ev*)calloc(MAX_EVENTS, sizeof(Ev));
    if (!s->ev[i]) return 0;
    prefault(s->ev[i], MAX_EVENTS * sizeof(Ev));
  }
  s->cc = (Ev*)calloc(MAX_CC, sizeof(Ev));
  if (s->cc) prefault(s->cc, MAX_CC * sizeof(Ev));
  return s->cc != NULL;
}
static void snap_free(Snap* s) {
  for (int i = 0; i < MAX_LAYERS; i++) { free(s->ev[i]); s->ev[i] = NULL; }
  free(s->cc); s->cc = NULL;
}

static void snap_from_layers(const Looper* L, Snap* s) {
  s->len = L->loop_len; s->nlayers = L->nlayers;
  s->ncc = L->ncc; s->cc_muted = L->cc_muted; memcpy(s->cc, L->cc, L->ncc * sizeof(Ev));
  for (int i = 0; i < L->nlayers; i++) {
    s->muted[i] = L->layers[i].muted; s->transp[i] = L->layers[i].transp;
    s->vel[i] = L->layers[i].vel ? L->layers[i].vel : 100;
    s->n[i] = L->layers[i].n;
    memcpy(s->ev[i], L->layers[i].ev, L->layers[i].n * sizeof(Ev));
  }
}
/* Restore layers 0..s->nlayers-1 (layers above, kept for Redo, are left alone). keep_mute: undo/redo
   doesn't bring back old mutes, they are a performance control. */
static void snap_to_layers(Looper* L, const Snap* s, int keep_mute) {
  for (int i = 0; i < s->nlayers; i++) {
    L->layers[i].n = s->n[i]; L->layers[i].transp = s->transp[i];
    L->layers[i].vel = (s->vel[i] >= 25 && s->vel[i] <= 200) ? s->vel[i] : 100;
    if (!keep_mute) L->layers[i].muted = s->muted[i];
    memcpy(L->layers[i].ev, s->ev[i], s->n[i] * sizeof(Ev));
  }
  L->nlayers = s->nlayers; L->loop_len = s->len;
  L->ncc = s->ncc; memcpy(L->cc, s->cc, s->ncc * sizeof(Ev));
  if (!keep_mute) L->cc_muted = s->cc_muted;
}

/* ---------- undo / redo history ---------- */
static void hist_free(Looper* L, const HEnt* e) {
  if (e->snap >= 0) L->pool_used[(int)e->snap] = 0;
}
/* Overdub layers and CC-only passes keep only the CC lane of the other state in their snapshot:
   undo / redo swap it with the current lane (no extra memory). */
static void cc_swap(Looper* L, Snap* s) {
  const uint32_t n = L->ncc > s->ncc ? L->ncc : s->ncc;
  for (uint32_t i = 0; i < n; i++) { Ev t = L->cc[i]; L->cc[i] = s->cc[i]; s->cc[i] = t; }
  const uint32_t t = L->ncc; L->ncc = s->ncc; s->ncc = t;
}
static int cc_lane_same(const Looper* L, const Snap* s) {
  return L->ncc == s->ncc && !memcmp(L->cc, s->cc, L->ncc * sizeof(Ev));
}
static void red_clear(Looper* L) {
  for (int i = 0; i < L->nred; i++) hist_free(L, &L->red[i]);
  L->nred = 0;
}
static void hist_clear(Looper* L) {
  red_clear(L);
  for (int i = 0; i < L->nund; i++) hist_free(L, &L->und[i]);
  L->nund = 0;
}
static void drop_bottom(Looper* L, HEnt* st, int* n) {         /* forget the oldest entry */
  if (*n <= 0) return;
  hist_free(L, &st[0]);
  memmove(st, st + 1, (size_t)(*n - 1) * sizeof(HEnt));
  (*n)--;
}
static void push(Looper* L, HEnt* st, int* n, HEnt e) {
  if (*n >= HIST) drop_bottom(L, st, n);
  st[(*n)++] = e;
}
static int has_snap(const HEnt* st, int n) {
  for (int i = 0; i < n; i++) if (st[i].snap >= 0) return 1;
  return 0;
}
/* a free snapshot; when all are taken, the oldest undo entry holding one (else the farthest redo one) is forgotten */
static int snap_get(Looper* L) {
  for (int tries = 0; tries < 2 * HIST + 2; tries++) {
    for (int i = 0; i < NSNAP; i++) if (!L->pool_used[i]) { L->pool_used[i] = 1; return i; }
    HEnt* st = has_snap(L->und, L->nund) ? L->und : L->red;
    int* n = (st == L->und) ? &L->nund : &L->nred;
    if (!has_snap(st, *n)) return -1;
    while (*n > 0) { const int had = st[0].snap >= 0; drop_bottom(L, st, n); if (had) break; }
  }
  return -1;
}
/* before an edit: remember the state for Undo; a new edit forgets what could be redone */
static void hist_edit(Looper* L, int kind) {
  red_clear(L);
  const int s = snap_get(L);
  if (s < 0) return;
  snap_from_layers(L, &L->pool[s]);
  push(L, L->und, &L->nund, (HEnt){ H_EDIT, (uint8_t)kind, (int8_t)s });
}

/* ---------- slot files (LV2 Worker only) ---------- */
static void slot_path(const Looper* L, int slot, char* out, size_t sz) {
  snprintf(out, sz, "%s/slot%02d.mlp", L->dir, slot);
}
static void scan_slot_thumb(const char* path, uint8_t* out_beats, uint8_t cells[THUMB_COLS]) {
  FILE* f = fopen(path, "rb");
  if (!f) return;
  uint32_t magic = 0, len = 0, nl = 0;
  if (fread(&magic, 4, 1, f) != 1 || fread(&len, 4, 1, f) != 1 || fread(&nl, 4, 1, f) != 1 ||
      (magic != 0x4D4C5032u && magic != 0x4D4C5033u) || len < 1 || nl < 1 || nl > MAX_LAYERS) {
    fclose(f);
    return;
  }
  uint32_t bt = (len + PPQN / 2) / PPQN;
  if (bt < 1) bt = 1;
  if (bt > 255) bt = 255;
  *out_beats = (uint8_t)bt;

  int min_p = 127, max_p = 0, any_unmuted = 0;
  int all_min = 127, all_max = 0, any_all = 0;
  for (uint32_t i = 0; i < nl; i++) {
    uint32_t mu = 0, n = 0;
    if (fread(&mu, 4, 1, f) != 1 || fread(&n, 4, 1, f) != 1 || n > MAX_EVENTS) { fclose(f); return; }
    int muted = (mu & 1) ? 1 : 0;
    int tr = (int)(int8_t)((mu >> 8) & 0xFF);
    for (uint32_t j = 0; j < n; j++) {
      Ev e;
      if (fread(&e, sizeof(Ev), 1, f) != 1) { fclose(f); return; }
      if ((e.st & 0xF0) == 0x90 && e.dur > 0) {
        int p = (int)e.d1 + tr;
        if (p < 0) p = 0;
        if (p > 127) p = 127;
        if (p < all_min) all_min = p;
        if (p > all_max) all_max = p;
        any_all = 1;
        if (!muted) {
          if (p < min_p) min_p = p;
          if (p > max_p) max_p = p;
          any_unmuted = 1;
        }
      }
    }
  }
  if (!any_all) { fclose(f); return; }
  int use_muted = !any_unmuted;
  if (use_muted) { min_p = all_min; max_p = all_max; }
  int span = max_p - min_p;
  if (fseek(f, 12, SEEK_SET) != 0) { fclose(f); return; }
  for (uint32_t i = 0; i < nl; i++) {
    uint32_t mu = 0, n = 0;
    if (fread(&mu, 4, 1, f) != 1 || fread(&n, 4, 1, f) != 1 || n > MAX_EVENTS) break;
    int muted = (mu & 1) ? 1 : 0;
    int tr = (int)(int8_t)((mu >> 8) & 0xFF);
    for (uint32_t j = 0; j < n; j++) {
      Ev e;
      if (fread(&e, sizeof(Ev), 1, f) != 1) { fclose(f); return; }
      if ((muted && !use_muted) || (e.st & 0xF0) != 0x90 || e.dur == 0) continue;
      int p = (int)e.d1 + tr;
      if (p < 0) p = 0;
      if (p > 127) p = 127;
      int row = span > 0 ? ((p - min_p) * 7 + span / 2) / span : 3;
      if (row < 0) row = 0;
      if (row > 7) row = 7;
      uint32_t t0 = e.tick % len;
      uint32_t c0 = (uint32_t)((uint64_t)t0 * THUMB_COLS / len);
      uint32_t c1 = (uint32_t)((uint64_t)(t0 + e.dur) * THUMB_COLS / len);
      if (c1 <= c0) c1 = c0 + 1;
      if (c1 - c0 > THUMB_COLS) c1 = c0 + THUMB_COLS;
      for (uint32_t c = c0; c < c1; c++) cells[c % THUMB_COLS] |= (uint8_t)(1u << row);
    }
  }
  fclose(f);
}

static void scan_slots(Looper* L) {
  int m = 0; char p[320];
  int nxt = atomic_load_explicit(&L->thumbs_idx, memory_order_relaxed) ^ 1;
  SlotThumbs* th = &L->thumbs[nxt];
  memset(th, 0, sizeof *th);
  for (int s = 1; s <= 16; s++) {
    slot_path(L, s, p, sizeof p);
    if (access(p, F_OK) == 0) {
      m |= 1 << (s - 1);
      scan_slot_thumb(p, &th->beats[s - 1], th->cells[s - 1]);
    }
  }
  th->mask = (uint16_t)m;
  uint32_t v = (atomic_load_explicit(&L->thumbs_ver, memory_order_relaxed) % 16777215u) + 1u;
  th->ver = v;
  atomic_store_explicit(&L->thumbs_idx, nxt, memory_order_release);
  atomic_store_explicit(&L->thumbs_ver, v, memory_order_release);
  atomic_store(&L->slot_mask, m);
}
static int file_save(Looper* L, int slot) {
  char p[320], tmp[340];
  mkdir(L->dir, 0755);
  slot_path(L, slot, p, sizeof p);
  snprintf(tmp, sizeof tmp, "%s.tmp", p);
  FILE* f = fopen(tmp, "wb");
  if (!f) return 0;
  Snap* s = &L->save_s;
  uint32_t magic = 0x4D4C5033u, len = s->len, nl = (uint32_t)s->nlayers;
  fwrite(&magic, 4, 1, f); fwrite(&len, 4, 1, f); fwrite(&nl, 4, 1, f);
  for (uint32_t i = 0; i < nl; i++) {
    uint8_t lv = (s->vel[i] >= 25 && s->vel[i] <= 200) ? s->vel[i] : 100;
    uint32_t mu = (s->muted[i] ? 1u : 0u) | ((i == 0 && s->cc_muted) ? 2u : 0u) |
                  ((uint32_t)(uint8_t)s->transp[i] << 8) | ((uint32_t)lv << 16);
    uint32_t n = s->n[i];
    fwrite(&mu, 4, 1, f); fwrite(&n, 4, 1, f);
    fwrite(s->ev[i], sizeof(Ev), n, f);
  }
  { uint32_t nc = s->ncc; fwrite(&nc, 4, 1, f); fwrite(s->cc, sizeof(Ev), nc, f); }
  int ok = (fclose(f) == 0);
  if (ok) ok = (rename(tmp, p) == 0); else remove(tmp);
  return ok;
}
static int file_load(Looper* L, int slot) {
  char p[320];
  slot_path(L, slot, p, sizeof p);
  FILE* f = fopen(p, "rb");
  if (!f) return 0;
  Snap* s = &L->load_s;
  uint32_t magic = 0, len = 0, nl = 0;
  int ok = (fread(&magic, 4, 1, f) == 1 && fread(&len, 4, 1, f) == 1 && fread(&nl, 4, 1, f) == 1);
  if (ok && ((magic != 0x4D4C5032u && magic != 0x4D4C5033u) || len < 1 || nl < 1 || nl > MAX_LAYERS)) ok = 0;
  s->cc_muted = 0;
  for (uint32_t i = 0; ok && i < nl; i++) {
    uint32_t mu = 0, n = 0;
    if (fread(&mu, 4, 1, f) != 1 || fread(&n, 4, 1, f) != 1 || n > MAX_EVENTS) { ok = 0; break; }
    if (fread(s->ev[i], sizeof(Ev), n, f) != n) { ok = 0; break; }
    s->muted[i] = (mu & 1) ? 1 : 0; s->transp[i] = (int8_t)((mu >> 8) & 0xFF); s->n[i] = n;
    uint8_t lv = (uint8_t)((mu >> 16) & 0xFF);
    s->vel[i] = (lv >= 25 && lv <= 200) ? lv : 100;
    if (i == 0) s->cc_muted = (mu & 2) ? 1 : 0;
  }
  s->ncc = 0;
  if (ok && magic == 0x4D4C5033u) {
    uint32_t nc = 0;
    if (fread(&nc, 4, 1, f) != 1 || nc > MAX_CC || fread(s->cc, sizeof(Ev), nc, f) != nc) ok = 0;
    else s->ncc = nc;
  }
  fclose(f);
  if (ok) { s->len = len; s->nlayers = (int)nl; }
  return ok;
}
static int clampi(int v, int lo, int hi);

/* Worker-only Standard MIDI File encoder. No file or allocation calls from run(). */
typedef struct { uint32_t tick; uint8_t st, a, b; } SmfEvent;
static int smf_order(const void* a, const void* b) {
  const SmfEvent* x=(const SmfEvent*)a; const SmfEvent* y=(const SmfEvent*)b;
  if (x->tick != y->tick) return x->tick < y->tick ? -1 : 1;
  return ((x->st & 0xF0) != 0x80) - ((y->st & 0xF0) != 0x80);
}
static void smf_be(FILE* f, uint32_t n, unsigned bytes) {
  while (bytes) fputc((int)((n >> (--bytes*8)) & 255), f);
}
static void smf_vlq(FILE* f, uint32_t n) {
  uint8_t b[5]; unsigned count=0; b[count++]=(uint8_t)(n & 127);
  while ((n >>= 7)) b[count++]=(uint8_t)((n & 127)|128);
  while (count) fputc(b[--count],f);
}
static int smf_save(Looper* L) {
  const Snap* s=&L->save_s;
  size_t capacity=s->ncc;
  for(int i=0;i<s->nlayers;++i) capacity += (size_t)s->n[i]*2;
  SmfEvent* events=(SmfEvent*)malloc((capacity ? capacity : 1)*sizeof(SmfEvent));
  if(!events) return 0;
  size_t count=0;
  for(int i=0;i<s->nlayers;++i) for(uint32_t j=0;j<s->n[i];++j) {
    const Ev* e=&s->ev[i][j];
    const unsigned type=e->st & 0xF0;
    if(type==0xA0 || type==0xB0 || type==0xD0 || type==0xE0) {
      if(!s->cc_muted) events[count++]=(SmfEvent){s->len ? e->tick % s->len : e->tick,e->st,e->d1,e->d2};
      continue;
    }
    if(s->muted[i] || type!=0x90 || !e->dur || !s->len) continue;
    const uint32_t t=e->tick % s->len;
    uint64_t end=(uint64_t)t+e->dur; if(end>s->len) end=s->len;
    int pitch=clampi((int)e->d1+s->transp[i],0,127);
    int velocity=clampi(((int)e->d2*s->vel[i]+50)/100,1,127);
    events[count++]=(SmfEvent){t,(uint8_t)(0x90|(e->st&15)),(uint8_t)pitch,(uint8_t)velocity};
    events[count++]=(SmfEvent){(uint32_t)end,(uint8_t)(0x80|(e->st&15)),(uint8_t)pitch,0};
  }
  if(!s->cc_muted) for(uint32_t j=0;j<s->ncc;++j) {
    const Ev* e=&s->cc[j];
    events[count++]=(SmfEvent){s->len ? e->tick % s->len : e->tick,e->st,e->d1,e->d2};
  }
  qsort(events,count,sizeof(SmfEvent),smf_order);
  const char* base=getenv("ZYNTHIAN_MY_DATA_DIR"); if(!base || !*base) base="/zynthian/zynthian-my-data";
  char folder[512],path[640]; snprintf(folder,sizeof folder,"%s/capture",base); mkdir(folder,0755);
  time_t now=time(NULL); struct tm tm; localtime_r(&now,&tm); char stamp[32]; strftime(stamp,sizeof stamp,"%Y%m%d_%H%M%S",&tm);
  snprintf(path,sizeof path,"%s/eka_roll_%s_%d_%lx_%u.mid",folder,stamp,(int)getpid(),(unsigned long)(uintptr_t)L,L->export_sequence);
  FILE* f=fopen(path,"wb"); if(!f) { free(events); return 0; }
  fwrite("MThd",1,4,f); smf_be(f,6,4); smf_be(f,0,2); smf_be(f,1,2); smf_be(f,PPQN,2);
  fwrite("MTrk",1,4,f); smf_be(f,0,4); const long start=ftell(f);
  const uint32_t tempo=(uint32_t)(60000000.0/fmax(20,L->export_bpm));
  fputc(0,f); fputc(255,f); fputc(0x51,f); fputc(3,f); smf_be(f,tempo,3);
  const uint8_t meter[]={0,255,0x58,4,(uint8_t)L->export_bpb,2,24,8}; fwrite(meter,1,sizeof meter,f);
  const uint8_t name[]={0,255,3,8,'E','k','a',' ','R','o','l','l'}; fwrite(name,1,sizeof name,f);
  uint32_t last=0;
  for(size_t i=0;i<count;++i) {
    const SmfEvent* e=&events[i]; smf_vlq(f,e->tick-last); last=e->tick;
    fputc(e->st,f); fputc(e->a,f);
    if((e->st&0xF0)!=0xC0 && (e->st&0xF0)!=0xD0) fputc(e->b,f);
  }
  smf_vlq(f,s->len>last?s->len-last:0); fputc(255,f); fputc(0x2F,f); fputc(0,f);
  const long end=ftell(f); int ok=!ferror(f) && start>=0 && end>=start;
  if(ok && fseek(f,18,SEEK_SET)==0) { smf_be(f,(uint32_t)(end-start),4); ok=!ferror(f); } else ok=0;
  if(fclose(f)!=0) ok=0;
  free(events); if(!ok) remove(path); return ok;
}

typedef struct { int req, slot; } WorkRequest;
static LV2_Worker_Status work(LV2_Handle handle, LV2_Worker_Respond_Function respond,
                             LV2_Worker_Respond_Handle rh, uint32_t size, const void* data) {
  (void)respond; (void)rh;
  if (size != sizeof(WorkRequest)) return LV2_WORKER_ERR_UNKNOWN;
  Looper* L = (Looper*)handle;
  const WorkRequest r = *(const WorkRequest*)data;
  if (r.req == 1) atomic_store(&L->wmsg, file_save(L, r.slot) ? 1 : 5);
  else if (r.req == 2) atomic_store(&L->load_state, file_load(L, r.slot) ? 1 : 2);
  else if (r.req == 3) { char p[320]; slot_path(L, r.slot, p, sizeof p); remove(p); atomic_store(&L->wmsg, 3); }
  else if (r.req == 5) atomic_store(&L->export_status, smf_save(L) ? 1 : 2);
  scan_slots(L);
  atomic_store(&L->req, 0);
  return LV2_WORKER_SUCCESS;
}
static void worker_request(Looper* L, int req, int slot) {
  WorkRequest r = {req, slot};
  atomic_store(&L->req, req);
  if (!L->schedule || L->schedule->schedule_work(L->schedule->handle, sizeof r, &r) != LV2_WORKER_SUCCESS) {
    atomic_store(&L->req, 0);
    if (req == 5) atomic_store(&L->export_status, 2);
    else atomic_store(&L->wmsg, 15);
  }
}

/* ---------- recording ---------- */
static uint32_t rec_tick(const Looper* L) {
  if (L->state == ST_REC || L->state == ST_ARM_STOP) {
    double d = L->clk - L->rec_start;
    return d < 0 ? 0 : (uint32_t)(d + 0.5);
  }
  if (L->loop_len > 0) return (uint32_t)pmod(L->clk - L->loop_anchor, (double)L->loop_len);
  return 0;
}
static Ev* push_ev(Looper* L, uint8_t st, uint8_t d1, uint8_t d2, uint32_t* idx) {
  if (L->nlayers < 1) return NULL;
  Layer* ly = &L->layers[L->nlayers - 1];
  if (ly->n >= MAX_EVENTS) return NULL;
  Ev* e = &ly->ev[ly->n];
  e->tick = rec_tick(L); e->dur = 0; e->st = st; e->d1 = d1; e->d2 = d2; e->pad = 0;
  if (idx) *idx = ly->n;
  ly->n++;
  L->viz_dirty = 1;
  return e;
}
static const double qgrid_units[7] = { 0, 960, 480, 240, 120, 320, 160 };

static double nearest_grid(double x, double u, double sw_off) {
  long base = (long)floor(x / u);
  double best = base * u + ((base & 1) ? sw_off : 0.0);
  double best_d = fabs(x - best);
  for (long k = base - 1; k <= base + 2; k++) {
    double g = k * u + ((k & 1) ? sw_off : 0.0);
    double d = fabs(x - g);
    if (d < best_d) { best = g; best_d = d; }
  }
  return best;
}

static void quantize_ev(Ev* e, double len, double u, double k, int tg, double sw_off) {
  if ((e->st & 0xF0) != 0x90 || e->dur == 0 || len <= 0) return;
  double s = e->tick, en = s + e->dur, s2 = s, e2;
  if (tg == 0 || tg == 2) { double nr = nearest_grid(s, u, sw_off); s2 = s + (nr - s) * k; }
  if (tg == 0) e2 = s2 + e->dur;
  else { double nr = nearest_grid(en, u, sw_off); e2 = en + (nr - en) * k; }
  double d = e2 - s2;
  if (d < 1) d = (tg == 0) ? 1 : u;
  if (len > 1 && d >= len) d = len - 1;
  double ns = floor(s2 + 0.5);
  if (ns >= len) ns -= len;
  if (ns < 0) ns = 0;
  e->tick = (uint32_t)ns; e->dur = (uint32_t)(d + 0.5);
}

static void auto_quantize_ev(const Looper* L, Ev* e) {
  int g = (int)(*L->ctl[I_QGRID] + 0.5f), str = (int)(*L->ctl[I_QSTR] + 0.5f);
  int tg = (int)(*L->ctl[I_QTARGET] + 0.5f);
  if (g < 1 || g > 6 || str <= 0 || L->loop_len == 0) return;
  double u = qgrid_units[g], k = str / 100.0;
  double sw_off = ((qswing_of(L) - 50) / 50.0) * u;
  quantize_ev(e, (double)L->loop_len, u, k, tg, sw_off);
}

static void close_note(Looper* L, int ch, int p) {
  Layer* ly = L->open_L[ch][p];
  if (!ly) return;
  Ev* e = &ly->ev[L->open_i[ch][p]];
  uint32_t now = rec_tick(L), dur;
  if (L->open_shift[ch][p]) {                      /* note moved to the loop start: use the real duration */
    double rd = L->clk - L->open_clk[ch][p];
    dur = rd < 1 ? 1 : (uint32_t)(rd + 0.5);
    L->open_shift[ch][p] = 0;
  } else if (now >= e->tick) dur = now - e->tick;
  else dur = now + L->loop_len - e->tick;
  if (dur < 1) dur = 1;
  if (L->loop_len > 1 && dur >= L->loop_len) dur = L->loop_len - 1;
  e->dur = dur;
  if (L->state == ST_OVERDUB && L->loop_len > 0) auto_quantize_ev(L, e);
  L->open_L[ch][p] = NULL;
  L->viz_dirty = 1;
}
static void close_all_open_at_end(Looper* L) {
  int closed = 0;
  for (int c = 0; c < 16; c++)
    for (int p = 0; p < 128; p++) {
      Layer* ly = L->open_L[c][p];
      if (!ly) continue;
      Ev* e = &ly->ev[L->open_i[c][p]];
      e->dur = (L->loop_len > e->tick) ? L->loop_len - e->tick : 1;
      L->open_L[c][p] = NULL;
      closed = 1;
    }
  if (closed) L->viz_dirty = 1;
}
static void drop_all_open(Looper* L) { memset(L->open_L, 0, sizeof L->open_L); }
static void rec_note_on(Looper* L, int ch, int p, int vel) {
  if (L->open_L[ch][p]) close_note(L, ch, p);
  uint32_t i;
  Ev* e = push_ev(L, 0x90 | ch, p, vel, &i);
  if (!e) return;
  L->open_L[ch][p] = &L->layers[L->nlayers - 1]; L->open_i[ch][p] = i;
  L->open_shift[ch][p] = 0;
  if (L->state == ST_OVERDUB && L->loop_len > 2 * WRAP_SNAP && e->tick + WRAP_SNAP >= L->loop_len) {
    e->tick = 0;                                   /* instead of a micro-note at the end: the note goes to the loop start */
    L->open_shift[ch][p] = 1; L->open_clk[ch][p] = L->clk;
  }
}

/* ---------- CC, pitch bend, aftertouch: shared lane (not per layer) ---------- */
static int cc_ignored(const Looper* L, uint8_t cc) {
  int mask = ccm_of(L, cc >> 4);
  if ((mask >> (cc & 15)) & 1) return 1;
  return (L->learned[cc >> 3] >> (cc & 7)) & 1;
}
static uint16_t cc_key(uint8_t st, uint8_t d1) {
  uint8_t type = st & 0xF0;
  return (uint16_t)(((uint16_t)st << 8) | ((type == 0xB0 || type == 0xA0) ? d1 : 0));
}
static Touch* touch_get(Looper* L, uint16_t key) {
  Touch* fr = NULL;
  Touch* oldest = &L->touch[0];
  for (int i = 0; i < MAX_TOUCH; i++) {
    Touch* t = &L->touch[i];
    if (t->used && t->key == key) return t;
    if (!t->used && !fr) fr = t;
    if (t->last_sample < oldest->last_sample) oldest = t;
  }
  Touch* t = fr ? fr : oldest;
  memset(t, 0, sizeof *t);
  t->used = 1; t->key = key;
  return t;
}
static int cc_touched(const Looper* L, const Ev* e) {
  uint16_t key = cc_key(e->st, e->d1);
  const int64_t gap = (int64_t)(CC_GAP_SEC * L->sr);
  for (int i = 0; i < MAX_TOUCH; i++) {
    const Touch* t = &L->touch[i];
    if (t->used && t->key == key) {
      int64_t d = (int64_t)L->samples - (int64_t)t->last_sample;
      return t->active && d <= gap;
    }
  }
  return 0;
}
static void cc_erase(Looper* L, uint16_t key, uint32_t start, uint32_t count) {
  if (L->loop_len == 0 || count == 0) return;
  if (count > L->loop_len) count = L->loop_len;
  start %= L->loop_len;
  uint32_t k = 0;
  for (uint32_t i = 0; i < L->ncc; i++) {
    const Ev* e = &L->cc[i];
    if (cc_key(e->st, e->d1) == key) {
      uint32_t rel = (e->tick + L->loop_len - start) % L->loop_len;
      if (rel < count) continue;
    }
    if (k != i) L->cc[k] = L->cc[i];
    k++;
  }
  L->ncc = k;
}
static void cc_put(Looper* L, uint16_t key, uint8_t st, uint8_t d1, uint8_t d2, uint32_t tick) {
  uint32_t lim = L->ncc > 64 ? L->ncc - 64 : 0;
  for (uint32_t i = L->ncc; i > lim; i--) {
    Ev* e = &L->cc[i - 1];
    if (e->tick == tick && cc_key(e->st, e->d1) == key) { e->d1 = d1; e->d2 = d2; return; }
  }
  if (L->ncc >= MAX_CC) return;
  Ev* e = &L->cc[L->ncc++];
  e->tick = tick; e->dur = 0; e->st = st; e->d1 = d1; e->d2 = d2; e->pad = 0;
}
/* A controller value arrived: touching the knob mutes its playback from the loop,
   and in REC/OVERDUB it also overwrites the lane; a pause > CC_GAP_SEC = the knob was released. */
static void cc_event(Looper* L, uint8_t st, uint8_t d1, uint8_t d2) {
  if ((st & 0xF0) == 0xB0 && cc_ignored(L, d1)) return;
  if ((st & 0xF0) == 0xB0) {                    /* remember recent CC (used to learn the looper's own button CC) */
    CcIn* r = &L->cc_ring[L->cc_ring_i++ & 15];
    r->key = cc_key(st, d1); r->val = d2; r->used = 1;
    r->t = L->samples + L->cur_frame; r->tick = rec_tick(L);
  }
  const uint16_t key = cc_key(st, d1);
  Touch* t = touch_get(L, key);
  const int64_t gap = (int64_t)(CC_GAP_SEC * L->sr);
  const uint64_t now = L->samples + L->cur_frame;
  if ((st & 0xF0) == 0xB0) {                    /* our own CC coming back through Zynthian: ignore */
    uint64_t ot = L->cc_out_t[st & 0x0F][d1];
    int dv = (int)d2 - (int)L->cc_out_v[st & 0x0F][d1];
    if (ot && (int64_t)(now - ot) < (int64_t)(0.15 * L->sr) && dv >= -2 && dv <= 2) return;
  }
  int fresh = !t->active || (int64_t)(now - t->last_sample) > gap;
  int recording = advancing(L) &&
                  (L->state == ST_REC || L->state == ST_ARM_STOP || L->state == ST_OVERDUB);
  if (fresh) t->rec = 0;
  t->active = 1;
  if (recording) {
    uint32_t pos = rec_tick(L);
    if (L->state == ST_OVERDUB && L->loop_len > 0) {
      if (!t->rec) cc_erase(L, key, pos, 1);
      else {
        double dt = L->clk - t->last_clk;
        uint32_t n = dt > 0 ? (uint32_t)(dt + 0.5) : 0;
        cc_erase(L, key, (t->last_tick + 1) % L->loop_len, n);
      }
    }
    cc_put(L, key, st, d1, d2, pos);
    t->rec = 1; t->last_tick = pos; t->last_clk = L->clk;
    L->viz_dirty = 1;
  } else {
    t->rec = 0;
  }
  t->last_sample = now;
}

/* ---------- states ---------- */
static void reset_layers(Looper* L) {
  for (int i = 0; i < MAX_LAYERS; i++) {
    L->layers[i].n = 0; L->layers[i].muted = 0; L->layers[i].transp = 0; L->layers[i].vel = 100;
  }
}

static void do_clear_ex(Looper* L, int keep_hist) {
  L->ui.shift = 0; L->shift_return = 1;
  silence_loop(L);
  reset_layers(L);
  L->nlayers = 0; L->loop_len = 0;
  if (!keep_hist) hist_clear(L);
  L->state = ST_EMPTY; L->arm_clk = -1; L->auto_clk = -1;
  L->confirm = 0; L->npre = 0;
  L->ncc = 0; L->cc_muted = 0; memset(L->touch, 0, sizeof L->touch);
  L->pending_load = 0; atomic_store(&L->load_state, 0);
  drop_all_open(L);
  L->viz_dirty = 1;
}
static void do_clear(Looper* L) { do_clear_ex(L, 0); }

static void begin_rec(Looper* L, double at) {
  reset_layers(L);
  L->nlayers = 1; L->loop_len = 0;
  hist_clear(L);
  L->ncc = 0; L->cc_muted = 0; memset(L->touch, 0, sizeof L->touch);
  L->pending_load = 0; atomic_store(&L->load_state, 0);
  L->rec_start = at; L->state = ST_REC; L->arm_clk = -1;
  int li = (int)(*L->ctl[I_LENGTH] + 0.5f);
  if (li < 0) li = 0;
  if (li > 5) li = 5;
  int nb = bars_tbl[li];
  L->auto_clk = nb > 0 ? at + nb * bar_ticks(L) : -1;
  drop_all_open(L);
  for (int k = 0; k < L->npre; k++) {
    Pre* q = &L->pre[k];
    uint32_t i;
    Ev* e = push_ev(L, 0x90 | q->ch, q->p, q->vel, &i);
    if (!e) break;
    e->tick = 0;
    if (q->closed) { e->dur = (q->dur < 1) ? 1 : (uint32_t)(q->dur + 0.5); }
    else { L->open_L[q->ch][q->p] = &L->layers[0]; L->open_i[q->ch][q->p] = i; }
  }
  L->npre = 0;
  for (int c = 0; c < 16; c++)
    for (int p = 0; p < 128; p++)
      if (L->held[c][p] && !L->open_L[c][p]) rec_note_on(L, c, p, L->held[c][p]);
  L->viz_dirty = 1;
}

static void finish_rec(Looper* L, double at) {
  uint32_t len = (uint32_t)(at - L->rec_start + 0.5);
  L->arm_clk = -1; L->auto_clk = -1;
  if (len < 1) { do_clear(L); return; }
  L->loop_len = len; L->loop_anchor = L->rec_start;
  Layer* ly = &L->layers[0];
  for (uint32_t j = 0; j < ly->n; j++)
    if (ly->ev[j].tick >= len) ly->ev[j].tick = len - 1;
  for (uint32_t j = 0; j < L->ncc; j++) if (L->cc[j].tick >= len) L->cc[j].tick = len - 1;
  close_all_open_at_end(L);
  for (uint32_t j = 0; j < ly->n; j++) auto_quantize_ev(L, &ly->ev[j]);
  L->state = ST_PLAY;
  L->viz_dirty = 1;
}

static void apply_load(Looper* L, double at) {
  L->ui.shift = 0; L->shift_return = 1;
  silence_loop(L);
  drop_all_open(L);
  for (int i = L->load_s.nlayers; i < MAX_LAYERS; i++) {
    L->layers[i].n = 0; L->layers[i].muted = 0; L->layers[i].transp = 0; L->layers[i].vel = 100;
  }
  snap_to_layers(L, &L->load_s, 0);
  hist_clear(L);
  L->loop_anchor = at; L->state = ST_PLAY;
  L->arm_clk = -1; L->auto_clk = -1;
  L->pending_load = 0; atomic_store(&L->load_state, 0);
  L->viz_dirty = 1;
  post_msg(L, 2);
}

static void fire_action(Looper* L, double at) {
  int s = L->state;
  L->arm_clk = -1;
  if (s == ST_ARM_REC) begin_rec(L, at);
  else if (s == ST_ARM_STOP || s == ST_REC) finish_rec(L, at);
  else if (s == ST_ARM_PLAY) {
    if (L->arm_kind == 0) L->loop_anchor = at;
    L->state = ST_PLAY;
  }
}

static void arm_or_fire(Looper* L, int armstate) {
  if (armstate == ST_ARM_REC && L->rec_trig == 1) {
    L->state = ST_ARM_REC;
    L->arm_kind = 0;
    L->arm_clk = -1;
    L->npre = 0;
    return;
  }
  if (free_launch(L)) {
    if (advancing(L)) {
      if (armstate == ST_ARM_REC) begin_rec(L, L->clk);
      else if (armstate == ST_ARM_STOP) finish_rec(L, L->clk);
      else if (armstate == ST_ARM_PLAY) { L->loop_anchor = L->clk; L->state = ST_PLAY; L->arm_clk = -1; }
      return;
    }
    L->state = armstate;
    L->arm_kind = 0;
    L->arm_clk = L->clk;
    if (armstate == ST_ARM_REC) L->npre = 0;
    return;
  }
  int kind = (int)(*L->ctl[I_LAUNCH] + 0.5f);
  if (kind < 1) kind = 2;
  if (kind > 3) kind = 3;
  L->state = armstate;
  L->arm_kind = kind;
  L->arm_clk = next_boundary(L, kind, !advancing(L));
  if (armstate == ST_ARM_REC) L->npre = 0;
}

/* ---------- loop edits ---------- */
static int editable(const Looper* L) {
  return (L->state == ST_PLAY || L->state == ST_STOP) && L->loop_len > 0 && L->nlayers > 0;
}

static void edit_half(Looper* L) {
  if (!editable(L) || L->loop_len < 120) { post_msg(L, 10); return; }
  hist_edit(L, E_HALF); silence_loop(L); drop_all_open(L);
  uint32_t nl = L->loop_len / 2;
  for (int i = 0; i < L->nlayers; i++) {
    Layer* ly = &L->layers[i];
    uint32_t k = 0;
    for (uint32_t j = 0; j < ly->n; j++) {
      Ev e = ly->ev[j];
      if (e.tick >= nl) continue;
      if ((e.st & 0xF0) == 0x90 && e.dur >= nl) e.dur = nl - 1;
      ly->ev[k++] = e;
    }
    ly->n = k;
  }
  { uint32_t k = 0; for (uint32_t j = 0; j < L->ncc; j++) if (L->cc[j].tick < nl) L->cc[k++] = L->cc[j]; L->ncc = k; }
  L->loop_len = nl;
  L->viz_dirty = 1;
  post_msg(L, 8);
}

static void edit_double(Looper* L) {
  if (!editable(L) || L->loop_len > (1u << 19)) { post_msg(L, 10); return; }
  for (int i = 0; i < L->nlayers; i++)
    if (L->layers[i].n * 2 > MAX_EVENTS) { post_msg(L, 10); return; }
  if (L->ncc * 2 > MAX_CC) { post_msg(L, 10); return; }
  hist_edit(L, E_DOUBLE); silence_loop(L); drop_all_open(L);
  for (int i = 0; i < L->nlayers; i++) {
    Layer* ly = &L->layers[i];
    for (uint32_t j = 0; j < ly->n; j++) {
      ly->ev[ly->n + j] = ly->ev[j];
      ly->ev[ly->n + j].tick += L->loop_len;
    }
    ly->n *= 2;
  }
  for (uint32_t j = 0; j < L->ncc; j++) { L->cc[L->ncc + j] = L->cc[j]; L->cc[L->ncc + j].tick += L->loop_len; }
  L->ncc *= 2;
  L->loop_len *= 2;
  L->viz_dirty = 1;
  post_msg(L, 9);
}

static void edit_quantize(Looper* L) {
  int g = (int)(*L->ctl[I_QGRID] + 0.5f), str = (int)(*L->ctl[I_QSTR] + 0.5f);
  int tg = (int)(*L->ctl[I_QTARGET] + 0.5f);
  if (g < 1 || g > 6 || str <= 0) { post_msg(L, 14); return; }
  if (!editable(L)) { post_msg(L, 6); return; }
  int qmask = qmask_of(L), qany = 0;
  for (int i = 0; i < L->nlayers; i++) if ((qmask >> i) & 1) qany = 1;
  if (!qany) { post_msg(L, 17); return; }
  hist_edit(L, E_QUANT); silence_loop(L); drop_all_open(L);
  const double u = qgrid_units[g], k = str / 100.0, len = (double)L->loop_len;
  const double sw_off = ((qswing_of(L) - 50) / 50.0) * u;
  for (int i = 0; i < L->nlayers; i++) {
    if (!((qmask >> i) & 1)) continue;
    Layer* ly = &L->layers[i];
    for (uint32_t j = 0; j < ly->n; j++)
      quantize_ev(&ly->ev[j], len, u, k, tg, sw_off);
  }
  L->viz_dirty = 1;
  post_msg(L, 7);
}

/* ---------- slots ---------- */
static int cur_slot(const Looper* L) { return L->sel_slot; }

static void request_save(Looper* L) {
  int slot = cur_slot(L);
  if (slot < 1 || slot > 16) { post_msg(L, 12); return; }
  if (L->loop_len == 0 || L->nlayers == 0 ||
      !(L->state == ST_PLAY || L->state == ST_STOP || L->state == ST_OVERDUB)) { post_msg(L, 6); return; }
  if (!L->schedule || atomic_load(&L->req) != 0) { post_msg(L, 15); return; }
  snap_from_layers(L, &L->save_s);
  worker_request(L, 1, slot);
}

static void request_load(Looper* L, int slot) {
  if (slot < 1 || slot > 16) { post_msg(L, 12); return; }
  if (!(L->state == ST_EMPTY || L->state == ST_PLAY || L->state == ST_STOP || L->state == ST_OVERDUB)) {
    post_msg(L, 15); return;
  }
  if (!(atomic_load(&L->slot_mask) & (1 << (slot - 1)))) { post_msg(L, 4); return; }
  if (!L->schedule || atomic_load(&L->req) != 0 || atomic_load(&L->load_state) != 0 || L->pending_load) {
    post_msg(L, 15); return;
  }
  worker_request(L, 2, slot);
}

static void request_delete(Looper* L, int slot) {
  if (!L->schedule || atomic_load(&L->req) != 0) { post_msg(L, 15); return; }
  worker_request(L, 3, slot);
}

static void poll_worker(Looper* L) {
  int wm = atomic_exchange(&L->wmsg, 0);
  if (wm) post_msg(L, wm);
  if (atomic_exchange(&L->state_load, 0)) {
    if (L->load_s.nlayers == 0 || L->load_s.len == 0) do_clear(L);
    else apply_load(L, L->clk);
    return;
  }
  int ls = atomic_load(&L->load_state);
  if (ls == 2) { atomic_store(&L->load_state, 0); post_msg(L, 4); }
  else if (ls == 1 && !L->pending_load) {
    if (free_launch(L) && advancing(L)) {
      apply_load(L, L->clk);
      return;
    }
    L->pending_load = 1;
    L->load_kind = free_launch(L) ? 0 : ((L->loop_len > 0 && (L->state == ST_PLAY || L->state == ST_OVERDUB || L->state == ST_STOP)) ? 3 : 2);
    L->load_clk = L->load_kind == 0 ? L->clk : next_boundary(L, L->load_kind, !advancing(L));
    post_msg(L, 13);
  }
}

/* ---------- Edit page: shift a layer, delete a note ---------- */
static int clampi(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

/* Move every event of layer s by sh ticks; what passes the loop end comes in at the start (and back). */
static void shift_layer(Looper* L, int s, int sh) {
  const int64_t len = L->loop_len;
  if (len <= 0) return;
  Layer* ly = &L->layers[s];
  for (uint32_t j = 0; j < ly->n; j++) {
    int64_t t = ((int64_t)ly->ev[j].tick + sh) % len;
    ly->ev[j].tick = (uint32_t)(t < 0 ? t + len : t);
  }
}

static int undo_msg(int edit) { return edit < 10 ? 30 + edit : 70 + (edit - 10); }
static int redo_msg(int edit) { return edit < 10 ? 40 + edit : 80 + (edit - 10); }

/* A note tapped on the widget: layer, start tick and pitch (without transposition) as the widget saw them. */
static void delete_note(Looper* L, int layer, uint32_t tick, int pitch) {
  if (!editable(L) || layer < 0 || layer >= L->nlayers) { post_msg(L, 10); return; }
  Layer* ly = &L->layers[layer];
  for (uint32_t j = 0; j < ly->n; j++) {
    const Ev* e = &ly->ev[j];
    if ((e->st & 0xF0) != 0x90 || e->dur == 0 || e->tick != tick || e->d1 != pitch) continue;
    hist_edit(L, E_NDEL);
    memmove(&ly->ev[j], &ly->ev[j + 1], (ly->n - j - 1) * sizeof(Ev));
    ly->n--;
    L->viz_dirty = 1;                  /* a note sounding now ends at its own note-off */
    post_msg(L, 23);
    return;
  }
  post_msg(L, 10);
}

static void add_note(Looper* L, int layer, uint32_t tick, uint32_t dur, int pitch) {
  if (!editable(L) || layer < 0 || layer >= L->nlayers || L->loop_len == 0) { post_msg(L, 10); return; }
  Layer* ly = &L->layers[layer];
  if (ly->n >= MAX_EVENTS) { post_msg(L, 10); return; }
  uint8_t ch = 0;
  for (uint32_t j = 0; j < ly->n; j++) {
    if ((ly->ev[j].st & 0xF0) == 0x90) { ch = ly->ev[j].st & 0x0F; break; }
  }
  tick %= L->loop_len;
  if (dur < 1) dur = 1;
  if (L->loop_len > 1 && dur >= L->loop_len) dur = L->loop_len - 1;
  pitch = clampi(pitch, 0, 127);
  hist_edit(L, E_NADD);
  Ev* e = &ly->ev[ly->n++];
  e->tick = tick; e->dur = dur; e->st = (uint8_t)(0x90 | ch); e->d1 = (uint8_t)pitch; e->d2 = 100; e->pad = 0;
  L->viz_dirty = 1;
  post_msg(L, 29);
}

static void reverse_layer(Looper* L, int layer) {
  if (!editable(L) || layer < 0 || layer >= L->nlayers || L->loop_len == 0) { post_msg(L, 10); return; }
  Layer* ly = &L->layers[layer];
  if (ly->n == 0) { post_msg(L, 10); return; }
  hist_edit(L, E_REV);
  silence_loop(L); drop_all_open(L);
  const uint32_t len = L->loop_len;
  for (uint32_t j = 0; j < ly->n; j++) {
    Ev* e = &ly->ev[j];
    if ((e->st & 0xF0) == 0x90 && e->dur > 0) {
      uint32_t end_mod = (e->tick + e->dur) % len;
      e->tick = (len - end_mod) % len;
    } else {
      e->tick = (len - (e->tick % len)) % len;
    }
  }
  L->viz_dirty = 1;
  post_msg(L, 69);
}

static void trim_loop(Looper* L, uint32_t start_t, uint32_t end_t) {
  if (!editable(L) || L->loop_len == 0) { post_msg(L, 10); return; }
  if (end_t > L->loop_len) end_t = L->loop_len;
  if (start_t >= end_t || end_t - start_t < 60) { post_msg(L, 10); return; }
  if (start_t == 0 && end_t == L->loop_len) { post_msg(L, 18); return; }
  hist_edit(L, E_TRIM);
  silence_loop(L); drop_all_open(L);
  const uint32_t new_len = end_t - start_t;
  for (int i = 0; i < L->nlayers; i++) {
    Layer* ly = &L->layers[i];
    uint32_t k = 0;
    for (uint32_t j = 0; j < ly->n; j++) {
      Ev e = ly->ev[j];
      if ((e.st & 0xF0) == 0x90 && e.dur > 0) {
        uint64_t a = e.tick, b = (uint64_t)e.tick + e.dur;
        if (b <= start_t || a >= end_t) continue;
        uint64_t na = a < start_t ? start_t : a;
        uint64_t nb = b > end_t ? end_t : b;
        if (nb <= na) continue;
        e.tick = (uint32_t)(na - start_t);
        uint32_t nd = (uint32_t)(nb - na);
        if (new_len > 1 && nd >= new_len) nd = new_len - 1;
        e.dur = nd ? nd : 1;
        ly->ev[k++] = e;
      } else {
        if (e.tick >= start_t && e.tick < end_t) {
          e.tick -= start_t;
          ly->ev[k++] = e;
        }
      }
    }
    ly->n = k;
  }
  {
    uint32_t k = 0;
    for (uint32_t j = 0; j < L->ncc; j++) {
      Ev e = L->cc[j];
      if (e.tick >= start_t && e.tick < end_t) {
        e.tick -= start_t;
        L->cc[k++] = e;
      }
    }
    L->ncc = k;
  }
  L->loop_len = new_len;
  L->loop_anchor = L->clk;
  L->viz_dirty = 1;
  post_msg(L, 68);
}

/* Snapshot restore: load the slot it selected (once, while the loop is still empty). */
static void try_autoload(Looper* L) {
  const int sl = L->sel_slot;
  if (L->autoloaded || L->samples >= L->autoload_until || L->state != ST_EMPTY) return;
  if (sl < 1 || sl > 16 || !(atomic_load(&L->slot_mask) & (1 << (sl - 1)))) return;
  L->autoloaded = 1;
  request_load(L, sl);
}

/* ---------- commands ---------- */
static int confirm_cmd(Looper* L, int code) {
  if (L->confirm == code && L->samples < L->confirm_until) { L->confirm = 0; return 1; }
  L->confirm = code;
  L->confirm_until = L->samples + (uint64_t)(3.0 * L->sr);
  return 0;
}

static int sel_from(const Looper* L, int ctl) {
  int s = (int)(*L->ctl[ctl] + 0.5f) - 1;
  if (s >= L->nlayers) s = L->nlayers - 1;
  if (s < 0) s = 0;
  return s;
}

static void cc_remove_near(Looper* L, uint16_t key, uint32_t tick) {
  uint32_t k = 0;
  for (uint32_t i = 0; i < L->ncc; i++) {
    const Ev* e = &L->cc[i];
    if (cc_key(e->st, e->d1) == key && e->tick + 2 >= tick && e->tick <= tick + 2) continue;
    if (k != i) L->cc[k] = L->cc[i];
    k++;
  }
  L->ncc = k;
}

/* A command fired right after an isolated 0/127 CC: that CC is one of the looper's own buttons.
   Learn it (never record/play it again) and erase the copy that may have been recorded. */
static void learn_button_cc(Looper* L) {
  const uint64_t now = L->samples + L->cur_frame;
  const uint64_t win = (uint64_t)(0.15 * L->sr);
  for (int i = 0; i < 16; i++) {
    CcIn* e = &L->cc_ring[i];
    if (!e->used || e->t > now || now - e->t > win) continue;
    if ((e->key >> 8 & 0xF0) != 0xB0) continue;
    uint8_t cc = (uint8_t)(e->key & 0xFF);
    if (cc >= 64 && cc <= 67) continue;                  /* pedals */
    if (e->val != 0 && e->val != 127) continue;
    int isolated = 1;
    for (int j = 0; j < 16; j++) {
      const CcIn* o = &L->cc_ring[j];
      if (j != i && o->used && o->key == e->key && o->t < e->t && e->t - o->t < (uint64_t)(0.15 * L->sr)) isolated = 0;
    }
    if (!isolated) continue;
    L->learned[(cc >> 3) & 15] |= (uint8_t)(1u << (cc & 7));
    cc_remove_near(L, e->key, e->tick);
    e->used = 0;
  }
}

/* leaving OVERDUB: a layer without any notes is not kept */
static void drop_empty_overdub_layer(Looper* L) {
  if (L->state == ST_OVERDUB && L->nlayers > 1 && L->layers[L->nlayers - 1].n == 0) {
    L->nlayers--;
    if (L->nund > 0 && L->und[L->nund - 1].kind == H_LAYER) {
      HEnt* e = &L->und[L->nund - 1];
      if (e->snap >= 0 && !cc_lane_same(L, &L->pool[(int)e->snap])) {
        e->kind = H_EDIT; e->edit = E_CC;              /* only CC were recorded: an undoable CC pass */
      } else {
        hist_free(L, e);
        L->nund--;
      }
    }
  }
}

/* Undo: the overdub being recorded, else the last history entry (a layer or an edit). Messages: 20 overdub,
   50+n layer n hidden, 30+edit, 25 nothing. Redo: 60+n layer n back, 40+edit, 26 nothing. */
static void do_undo(Looper* L) {
  if (L->state == ST_OVERDUB) {
    drop_all_open(L); silence_loop(L);
    L->nlayers--; L->state = ST_PLAY;
    HEnt e = { H_LAYER, 0, -1 };
    if (L->nund > 0 && L->und[L->nund - 1].kind == H_LAYER) e = L->und[--L->nund];
    if (e.snap >= 0) cc_swap(L, &L->pool[(int)e.snap]);   /* CC of this pass go too */
    push(L, L->red, &L->nred, e);
    L->viz_dirty = 1;
    post_msg(L, 20);
    return;
  }
  if (!(L->state == ST_PLAY || L->state == ST_STOP || L->state == ST_EMPTY) || L->nund == 0) { post_msg(L, 25); return; }
  const HEnt e = L->und[L->nund - 1];
  if (e.kind == H_LAYER && (L->state == ST_EMPTY || L->nlayers <= 1)) { post_msg(L, 25); return; }
  L->nund--;
  silence_loop(L); drop_all_open(L);
  if (e.kind == H_LAYER) {
    L->nlayers--;
    if (e.snap >= 0) cc_swap(L, &L->pool[(int)e.snap]);
    push(L, L->red, &L->nred, e);
    post_msg(L, 50 + L->nlayers + 1);
  } else if (e.edit == E_CC) {
    cc_swap(L, &L->pool[(int)e.snap]);
    push(L, L->red, &L->nred, e);
    post_msg(L, 30 + E_CC);
  } else {
    const int after = snap_get(L);                       /* the edited state, for Redo */
    if (after >= 0) snap_from_layers(L, &L->pool[after]);
    const int keep_mute = (e.edit != E_LDEL && e.edit != E_CLEAR && L->nlayers > 0);
    snap_to_layers(L, &L->pool[(int)e.snap], keep_mute);
    L->pool_used[(int)e.snap] = 0;
    if (L->state == ST_EMPTY && L->nlayers > 0 && L->loop_len > 0) L->state = ST_PLAY;
    if (after >= 0) push(L, L->red, &L->nred, (HEnt){ H_EDIT, e.edit, (int8_t)after });
    post_msg(L, undo_msg(e.edit));
  }
  L->viz_dirty = 1;
}
static void do_redo(Looper* L) {
  if (!(L->state == ST_PLAY || L->state == ST_STOP || L->state == ST_EMPTY) || L->nred == 0) { post_msg(L, 26); return; }
  const HEnt e = L->red[L->nred - 1];
  if (e.kind == H_LAYER && (L->state == ST_EMPTY || L->nlayers >= MAX_LAYERS)) { post_msg(L, 26); return; }
  L->nred--;
  silence_loop(L); drop_all_open(L);
  if (e.kind == H_LAYER) {
    L->nlayers++;
    if (e.snap >= 0) cc_swap(L, &L->pool[(int)e.snap]);
    push(L, L->und, &L->nund, e);
    post_msg(L, 60 + L->nlayers);
  } else if (e.edit == E_CC) {
    cc_swap(L, &L->pool[(int)e.snap]);
    push(L, L->und, &L->nund, e);
    post_msg(L, 40 + E_CC);
  } else {
    const int before = snap_get(L);                      /* the state now, for Undo again */
    if (before >= 0) snap_from_layers(L, &L->pool[before]);
    const int keep_mute = (e.edit != E_LDEL && e.edit != E_CLEAR && L->nlayers > 0);
    snap_to_layers(L, &L->pool[(int)e.snap], keep_mute);
    L->pool_used[(int)e.snap] = 0;
    if (L->nlayers == 0 || L->loop_len == 0) { L->state = ST_EMPTY; L->arm_clk = -1; L->auto_clk = -1; }
    else if (L->state == ST_EMPTY) L->state = ST_PLAY;
    if (before >= 0) push(L, L->und, &L->nund, (HEnt){ H_EDIT, e.edit, (int8_t)before });
    post_msg(L, redo_msg(e.edit));
  }
  L->viz_dirty = 1;
}

static void run_cmd(Looper* L, int cmd) {
  learn_button_cc(L);
  if (cmd != C_CLEAR && cmd != C_LDEL && cmd != C_SDEL) L->confirm = 0;
  switch (cmd) {
    case C_REC:
      switch (L->state) {
        case ST_EMPTY: arm_or_fire(L, ST_ARM_REC); break;
        case ST_ARM_REC: L->state = ST_EMPTY; L->arm_clk = -1; L->npre = 0; break;
        case ST_REC: if (L->auto_clk < 0) arm_or_fire(L, ST_ARM_STOP); break;
        case ST_PLAY:
          if (L->nlayers < MAX_LAYERS) {
            Layer* ly = &L->layers[L->nlayers];
            ly->n = 0; ly->muted = 0; ly->transp = 0; ly->vel = 100;
            L->nlayers++; L->state = ST_OVERDUB;
            red_clear(L);
            const int cs = snap_get(L);                  /* the CC lane before this pass */
            if (cs >= 0) { L->pool[cs].ncc = L->ncc; memcpy(L->pool[cs].cc, L->cc, L->ncc * sizeof(Ev)); }
            push(L, L->und, &L->nund, (HEnt){ H_LAYER, 0, (int8_t)cs });
          } else {
            post_msg(L, 27);
          }
          break;
        case ST_OVERDUB: drop_empty_overdub_layer(L); L->state = ST_PLAY; break;
        default: break;
      }
      break;
    case C_PLAY:
      if (L->state == ST_PLAY || L->state == ST_OVERDUB) { drop_empty_overdub_layer(L); silence_loop(L); L->state = ST_STOP; }
      else if (L->state == ST_STOP) arm_or_fire(L, ST_ARM_PLAY);
      else if (L->state == ST_ARM_PLAY) { L->state = ST_STOP; L->arm_clk = -1; }
      break;
    case C_UNDO: do_undo(L); break;
    case C_REDO: do_redo(L); break;
    case C_CLEAR:
      if (L->state != ST_EMPTY && confirm_cmd(L, 1)) {
        if (L->state == ST_OVERDUB) drop_empty_overdub_layer(L);
        if (L->loop_len > 0 && L->nlayers > 0 &&
            (L->state == ST_PLAY || L->state == ST_STOP || L->state == ST_OVERDUB)) {
          hist_edit(L, E_CLEAR);
          do_clear_ex(L, 1);
          post_msg(L, 24);
        } else {
          do_clear(L);
        }
      }
      break;
    case C_LMUTE:
      if (ui_ok(L) && L->uiin->cc_sel) {
        if (L->ncc > 0 && L->state != ST_REC && L->state != ST_ARM_STOP) L->cc_muted ^= 1;
      } else if (L->nlayers > 0 && L->state != ST_REC && L->state != ST_ARM_STOP) {
        int s = sel_from(L, I_LAYER);
        L->layers[s].muted ^= 1;
        silence_loop(L);
      }
      break;
    case C_LDEL:
      if (ui_ok(L) && L->uiin->cc_sel) {
        if (editable(L) && L->ncc > 0 && confirm_cmd(L, 4)) {
          hist_edit(L, E_CC_CLEAR);
          L->ncc = 0; L->cc_muted = 0;
          L->viz_dirty = 1;
          post_msg(L, 28);
        } else if (L->ncc == 0) {
          post_msg(L, 10);
        }
      } else if ((L->state == ST_PLAY || L->state == ST_STOP) && L->nlayers > 0 && confirm_cmd(L, 2)) {
        int s = sel_from(L, I_LAYER);
        hist_edit(L, E_LDEL);
        Layer tmp = L->layers[s];
        for (int k = s; k < MAX_LAYERS - 1; k++) L->layers[k] = L->layers[k + 1];
        tmp.n = 0; tmp.muted = 0; tmp.transp = 0; tmp.vel = 100;
        L->layers[MAX_LAYERS - 1] = tmp;
        L->nlayers--;
        drop_all_open(L); silence_loop(L);
        if (L->nlayers == 0) do_clear_ex(L, 1);
        else L->viz_dirty = 1;
      }
      break;
    case C_HALF:   edit_half(L); break;
    case C_DOUBLE: edit_double(L); break;
    case C_QAPPLY: edit_quantize(L); break;
    case C_EAPPLY:
      if (L->nlayers > 0 && (L->state == ST_PLAY || L->state == ST_STOP || L->state == ST_OVERDUB)) {
        int s = sel_from(L, I_ELAYER);
        int t = (int)floor(*L->ctl[I_TRANSP] + 0.5);
        const int sh = ui_ok(L) ? (int)L->uiin->shift : 0;
        if (t == 0 && sh == 0) { post_msg(L, 18); break; }
        if (sh != 0) {                                        /* shift moves notes: not while recording */
          if (!editable(L)) { post_msg(L, 10); break; }
          hist_edit(L, E_SHIFT);
          L->ui.shift = 0; L->shift_return = 1;
          shift_layer(L, s, sh);
          if (t) L->layers[s].transp = (int8_t)clampi(L->layers[s].transp + t, -48, 48);
          silence_loop(L);
          L->viz_dirty = 1;
          post_msg(L, t ? 22 : 21);
          break;
        }
        if (L->state != ST_OVERDUB) hist_edit(L, E_TRANSP);   /* during an overdub: not undoable on its own */
        int nv = L->layers[s].transp + t;
        if (nv < -48) nv = -48;
        if (nv > 48) nv = 48;
        L->layers[s].transp = (int8_t)nv;
        silence_loop(L);
        L->viz_dirty = 1;
        post_msg(L, 16);
      } else post_msg(L, 6);
      break;
    case C_EXPORT:
      if (L->loop_len > 0 && L->nlayers > 0 &&
          (L->state == ST_PLAY || L->state == ST_STOP || L->state == ST_OVERDUB)) {
        if (!L->schedule || atomic_load(&L->req)) { post_msg(L, 15); break; }
        snap_from_layers(L, &L->save_s);
        L->export_bpm = L->bpm; L->export_bpb = L->bpb;
        VizHdr* saved = L->viz; const size_t saved_size = L->view_size;
        L->viz = (VizHdr*)L->export_viz; viz_export_ex(L, 1); L->export_size = L->view_size;
        L->viz = saved; L->view_size = saved_size;
        L->export_sequence = L->export_sequence % 16777215u + 1;
        atomic_store(&L->export_status, 0); worker_request(L, 5, 0); post_msg(L, 19);
      }
      else post_msg(L, 6);
      break;
    case C_SAVE:   request_save(L); break;
    case C_LOAD:   request_load(L, cur_slot(L)); break;
    case C_SDEL: {
      int slot = cur_slot(L);
      if (slot < 1 || slot > 16) post_msg(L, 12);
      else if (confirm_cmd(L, 3)) request_delete(L, slot);
      break;
    }
  }
}

static int is_momentary(int i) { return i == C_HALF || i == C_DOUBLE || i == C_QAPPLY || i == C_EAPPLY || i == C_EXPORT; }

/* Undo/Redo, debounced: a second one this soon is a touch bounce */
static void fire_undo_redo(Looper* L, int cmd) {
  if (L->rise_at[cmd] && L->samples - L->rise_at[cmd] < (uint64_t)(UNDO_DEBOUNCE * L->sr)) return;
  L->rise_at[cmd] = L->samples ? L->samples : 1;
  run_cmd(L, cmd);
}

/* The Undo/Redo knob: turned (0 -> 1) and back within UNDO_HOLD = Undo, left there UNDO_HOLD = Redo.
   Going back after a Redo does nothing (the widget turns it back to 0 by itself). */
static void undo_knob(Looper* L, float was_f, float now_f, int restore) {
  const int was = was_f >= 0.5f, now = now_f >= 0.5f;
  if (was != now) {
    if (restore) L->undo_down = 0;
    else if (now) { L->undo_down = 1; L->undo_at = L->samples; }
    else if (L->undo_down) { L->undo_down = 0; fire_undo_redo(L, C_UNDO); }
  }
  if (L->undo_down && L->samples - L->undo_at >= (uint64_t)(UNDO_HOLD * L->sr)) {
    L->undo_down = 0;
    fire_undo_redo(L, C_REDO);
  }
}

static void process_controls(Looper* L) {
  float cur[N_IN];
  for (int i = 0; i < N_IN; i++) cur[i] = *L->ctl[i];
  if (!L->have_prev) { memcpy(L->prev, cur, sizeof cur); L->have_prev = 1; return; }
  int changed = 0;
  for (int i = 0; i < N_IN; i++) {
    if (i == I_QMASK || i >= I_CCM0) continue;
    if (cur[i] != L->prev[i]) changed++;
  }
  int restore = (changed >= 2) || (L->samples < L->settle_until);
  if (changed >= 2) L->settle_until = L->samples + (uint64_t)(0.2 * L->sr);
  if (restore && changed >= 2 && !L->restored_once) {   /* first parameter burst after start = snapshot restore */
    L->restored_once = 1;
    L->autoload_until = L->samples + (uint64_t)(3.0 * L->sr);   /* the slot parameter may come a bit later */
    try_autoload(L);
  }
  if (!restore && changed > 0) {
    int layer_ch = (int)(cur[I_LAYER] + 0.5f) != (int)(L->prev[I_LAYER] + 0.5f);
    if ((L->confirm == 2 || L->confirm == 4) && layer_ch) L->confirm = 0;
    static const int cmds[14] = { C_REC, C_PLAY, C_CLEAR, C_LMUTE, C_LDEL, C_REDO,
                                  C_HALF, C_DOUBLE, C_QAPPLY, C_EAPPLY, C_SAVE, C_LOAD, C_SDEL, C_EXPORT };
    for (int k = 0; k < 14; k++) {
      int i = cmds[k];
      int was = L->prev[i] >= 0.5f, now = cur[i] >= 0.5f;
      if (was == now) continue;
      int press;
      if (i == C_REDO) { fire_undo_redo(L, C_REDO); continue; }   /* hidden port, written by the widget */
      if (!is_momentary(i)) press = 1;
      else if (now) { press = 1; L->rise_at[i] = L->samples; }                       /* press */
      else press = (L->samples - L->rise_at[i]) > (uint64_t)(1.0 * L->sr);           /* ignore the release if < 1 s */
      if (press) run_cmd(L, i);
    }
  }
  undo_knob(L, L->prev[C_UNDO], cur[C_UNDO], restore);
  if (L->lvel_p) {
    float lv = *L->lvel_p;
    int layer_ch = (int)(cur[I_LAYER] + 0.5f) != (int)(L->prev[I_LAYER] + 0.5f);
    if (!L->have_lvel) { L->prev_lvel = lv; L->have_lvel = 1; }
    else if (!restore && !layer_ch && (int)lrint(lv) != (int)lrint(L->prev_lvel)) {
      if (L->nlayers > 0 && !(ui_ok(L) && L->uiin->cc_sel)) {
        int s = sel_from(L, I_LAYER);
        L->layers[s].vel = (uint8_t)clampi((int)lrint(lv), 25, 200);
      }
    }
    L->prev_lvel = lv;
  }
  memcpy(L->prev, cur, sizeof cur);
}

/* ---------- playback ---------- */
static void ccout_note(Looper* L, uint8_t ch, uint8_t cc, uint8_t val) {
  L->cc_out_t[ch & 15][cc & 127] = L->samples + L->cur_frame + 1;
  L->cc_out_v[ch & 15][cc & 127] = val;
  if (!L->ccout) return;
  VizCc* t = L->ccout;
  VizCcEnt* e = NULL;
  for (int i = 0; i < 32; i++)
    if (t->e[i].used && t->e[i].ch == ch && t->e[i].cc == cc) { e = &t->e[i]; break; }
  if (!e) for (int i = 0; i < 32; i++) if (!t->e[i].used) { e = &t->e[i]; break; }
  if (!e) {
    e = &t->e[0];
    for (int i = 1; i < 32; i++) if (t->e[i].seq < e->seq) e = &t->e[i];
  }
  e->ch = ch; e->cc = cc; e->val = val; e->used = 1;
  uint32_t sq = t->seq + 1;
  e->seq = sq;
  __atomic_store_n(&t->seq, sq, __ATOMIC_RELEASE);
}

static void play_segment(Looper* L, uint32_t from, uint32_t to) {
  if (to <= from) return;
  const double t = tps(L), span = (to - from) * t, clk0 = L->clk;
  Out buf[MAX_SEG];
  int nb = 0;
#define ADD(fr, pr, s, a, b) do { if (nb < MAX_SEG) { buf[nb].frame = (fr); buf[nb].prio = (pr); \
  buf[nb].st = (s); buf[nb].d1 = (a); buf[nb].d2 = (b); buf[nb].final = 0; nb++; } } while (0)

  if ((L->state == ST_PLAY || L->state == ST_OVERDUB) && L->loop_len > 0) {
    const double len = L->loop_len;
    const double rel = pmod(clk0 - L->loop_anchor, len);
    double wa[2], wb[2], wc[2];
    int nw;
    if (rel + span <= len) { wa[0] = rel; wb[0] = rel + span; wc[0] = 0; nw = 1; }
    else {
      wa[0] = rel; wb[0] = len; wc[0] = 0;
      wa[1] = 0; wb[1] = rel + span - len; wc[1] = len - rel; nw = 2;
    }
    for (int i = 0; i < L->nlayers; i++) {
      Layer* ly = &L->layers[i];
      if (ly->muted) continue;
      const int tr = ly->transp;
      for (uint32_t j = 0; j < ly->n; j++) {
        const Ev* e = &ly->ev[j];
        int isnote = ((e->st & 0xF0) == 0x90);
        if (isnote && e->dur == 0) continue;
        for (int w = 0; w < nw; w++) {
          if ((double)e->tick >= wa[w] && (double)e->tick < wb[w]) {
            double off = wc[w] + ((double)e->tick - wa[w]);
            uint32_t fr = from + (uint32_t)(off / t);
            if (fr >= to) fr = to - 1;
            if (isnote) {
              int c = e->st & 0x0F, p = e->d1 + tr;
              if (p < 0) p = 0;
              if (p > 127) p = 127;
              if (L->noffs < MAX_OFFS) {
                int lv = ly->vel ? ly->vel : 100;
                int vel = ((int)e->d2 * lv + 50) / 100;
                if (vel < 1) vel = 1;
                if (vel > 127) vel = 127;
                if (L->lcnt[c][p]) ADD(fr, 0, 0x80 | c, p, 0);
                if (L->lcnt[c][p] < 250) L->lcnt[c][p]++;
                ADD(fr, 1, e->st, p, (uint8_t)vel);
                L->offs[L->noffs].clk = clk0 + off + (double)(e->dur ? e->dur : 1);
                L->offs[L->noffs].ch = c; L->offs[L->noffs].p = p;
                L->noffs++;
              }
            } else {
              ADD(fr, 1, e->st, e->d1, e->d2);
            }
            break;
          }
        }
      }
    }
    if (!L->cc_muted) for (uint32_t j = 0; j < L->ncc; j++) {
      const Ev* e = &L->cc[j];
      for (int w = 0; w < nw; w++) {
        if ((double)e->tick >= wa[w] && (double)e->tick < wb[w]) {
          if (!cc_touched(L, e)) {
            double off = wc[w] + ((double)e->tick - wa[w]);
            uint32_t fr = from + (uint32_t)(off / t);
            if (fr >= to) fr = to - 1;
            ADD(fr, 1, e->st, e->d1, e->d2);
          }
          break;
        }
      }
    }
  }
  for (int i = 0; i < L->noffs;) {
    if (L->offs[i].clk < clk0 + span) {
      double d = (L->offs[i].clk - clk0) / t;
      uint32_t fr = from + (d > 0 ? (uint32_t)d : 0);
      if (fr >= to) fr = to - 1;
      uint8_t c = L->offs[i].ch, p = L->offs[i].p;
      if (L->lcnt[c][p]) {
        L->lcnt[c][p]--;
        if (!L->lcnt[c][p]) {
          int before = nb;
          ADD(fr, 0, 0x80 | c, p, 0);
          if (nb > before) buf[nb - 1].final = 1;
          else L->lcnt[c][p] = 1;                 /* retried by reconcile_notes() */
        }
      }
      L->offs[i] = L->offs[--L->noffs];
    } else i++;
  }
  for (int i = 1; i < nb; i++) {
    Out k = buf[i];
    int j = i - 1;
    while (j >= 0 && (buf[j].frame > k.frame || (buf[j].frame == k.frame && buf[j].prio > k.prio))) {
      buf[j + 1] = buf[j]; j--;
    }
    buf[j + 1] = k;
  }
  for (int i = 0; i < nb; i++) {
    int ok = emit(L, buf[i].frame, buf[i].st, buf[i].d1, buf[i].d2);
    if (ok && (buf[i].st & 0xF0) == 0xB0) ccout_note(L, buf[i].st & 0x0F, buf[i].d1, buf[i].d2);
    if (!ok && buf[i].final)
      L->lcnt[buf[i].st & 0x0F][buf[i].d1] = 1;   /* output buffer was full: the note-off is retried later */
  }
#undef ADD
}

static void advance_to(Looper* L, uint32_t target) {
  if (!advancing(L)) { if (L->cur_frame < target) L->cur_frame = target; return; }
  while (L->cur_frame < target) {
    const double t = tps(L);
    uint32_t seg_end = target;
    int fire = 0, ck = 0;
    double cand = -1;
    if (is_armed(L)) { cand = L->arm_clk; ck = 1; }
    if (L->state == ST_REC && L->auto_clk > 0 && (cand < 0 || L->auto_clk < cand)) { cand = L->auto_clk; ck = 1; }
    if (L->pending_load && (cand < 0 || L->load_clk < cand)) { cand = L->load_clk; ck = 2; }
    if (cand >= 0) {
      double d = (cand - L->clk) / t;
      if (d < 0) d = 0;
      uint32_t fr = L->cur_frame + (uint32_t)ceil(d);
      if (fr < target || (fr == target && target < L->nframes)) { seg_end = fr; fire = 1; }
    }
    play_segment(L, L->cur_frame, seg_end);
    L->clk += (double)(seg_end - L->cur_frame) * t;
    L->cur_frame = seg_end;
    if (fire) { if (ck == 2) apply_load(L, cand); else fire_action(L, cand); }
  }
}

static void recalc_targets(Looper* L);

/* ---------- LV2 parameter: the selected slot ---------- */
static void handle_patch_set(Looper* L, const LV2_Atom_Object* obj) {
  const LV2_Atom *prop = NULL, *val = NULL;
  lv2_atom_object_get(obj, L->patch_property, &prop, L->patch_value, &val, 0);
  if (!prop || prop->type != L->atom_URID || !val) return;
  const LV2_URID key = ((const LV2_Atom_URID*)prop)->body;
  double v;
  if (val->type == L->atom_Float) v = ((const LV2_Atom_Float*)val)->body;
  else if (val->type == L->atom_Double) v = ((const LV2_Atom_Double*)val)->body;
  else if (val->type == L->atom_Int) v = ((const LV2_Atom_Int*)val)->body;
  else if (val->type == L->atom_Long) v = (double)((const LV2_Atom_Long*)val)->body;
  else return;
  if (!isfinite(v) || v < -2147483647.0 || v > 2147483647.0) return;
  if (key == L->view_page_urid) {
    const int page = (int)lrint(v);
    if (page < -65538 || page > 5000) return;
    L->view_request = page;
    if (page <= -3) {
      viz_export(L); L->view_capture = L->view_capture % 16777215u + 1;
    } else if (page == -1 && L->export_size) {
      memcpy(L->viz, L->export_viz, L->export_size); L->view_size = L->export_size;
      L->view_capture = L->view_capture % 16777215u + 1;
    }
    return;
  }
  for (int i = 0; i < 31; ++i) if (key == L->ui_urid[i]) {
    const int32_t x = (int32_t)lrint(v);
    L->ui_fields |= 1u << i;
    // Explicit members keep command layout independent of C struct padding.
    switch (i) {
      case 0: L->ui.qmask = clampi(x,0,255); break;
      case 1: if (x > 0) L->ui.redo++; break;
      case 2: L->ui.ccm[0] = clampi(x,0,65535); break;
      case 3: L->ui.ccm[1] = clampi(x,0,65535); break;
      case 4: L->ui.ccm[2] = clampi(x,0,65535); break;
      case 5: L->ui.ccm[3] = clampi(x,0,65535); break;
      case 6: L->ui.ccm[4] = clampi(x,0,65535); break;
      case 7: L->ui.ccm[5] = clampi(x,0,65535); break;
      case 8: L->ui.ccm[6] = clampi(x,0,65535); break;
      case 9: L->ui.ccm[7] = clampi(x,0,65535); break;
      case 10: L->ui.shift = clampi(x,-8388607,8388607); L->shift_return = 1; break;
      case 11: L->ui.ndel_layer = clampi(x,0,7); break;
      case 12: L->ui.ndel_tick = x < 0 ? 0u : (uint32_t)x; break;
      case 13: L->ui.ndel_pitch = clampi(x,0,127); break;
      case 14: if (x > 0) L->ui.ndel++; break;
      case 15: L->ui.lmute_layer = clampi(x,0,8); break;
      case 16: if (x > 0) L->ui.lmute++; break;
      case 17: L->ui.cc_sel = x != 0; break;
      case 18: L->ui.qswing = clampi(x,50,75); break;
      case 19: L->ui.nadd_layer = clampi(x,0,7); break;
      case 20: L->ui.nadd_tick = x < 0 ? 0u : (uint32_t)x; break;
      case 21: L->ui.nadd_dur = x < 0 ? 0u : (uint32_t)x; break;
      case 22: L->ui.nadd_pitch = clampi(x,0,127); break;
      case 23: if (x > 0) L->ui.nadd++; break;
      case 24: L->ui.lrev_layer = clampi(x,0,7); break;
      case 25: if (x > 0) L->ui.lrev++; break;

      case 26: if (x==60 || x==120 || x==240 || x==480 || x==960) L->shift_step=x; break;
      case 27: L->ui_version=(uint32_t)clampi(x,0,16777215); break;
      case 28: L->ui.trim_a = x < 0 ? 0u : (uint32_t)x; break;
      case 29: L->ui.trim_b = x < 0 ? 0u : (uint32_t)x; break;
      case 30: if (x > 0) L->ui.trim++; break;
      default: break;
    }
    return;
  }
  if (key == L->par_sync) {
    int ns = clampi((int)lrint(v), 0, 1);
    if (ns != L->sync_mode) {
      L->sync_mode = ns;
      if (ns == 1) {
        L->stop_pending = 0;
      } else {
        L->rolling = L->jack_rolling;
        if (!L->rolling) {
          silence_loop(L);
          if (L->state == ST_REC || L->state == ST_ARM_STOP) do_clear(L);
          else recalc_targets(L);
        }
      }
    }
    return;
  }
  if (key == L->par_grid) {
    int ng = clampi((int)lrint(v), 0, 1);
    if (ng != L->grid_mode) L->grid_mode = ng;
    return;
  }
  if (key == L->par_rec_trig) {
    int nr = clampi((int)lrint(v), 0, 1);
    if (nr != L->rec_trig) L->rec_trig = nr;
    return;
  }
  if (key != L->par_sslot) return;
  int ns = clampi((int)lrint(v), 0, 16);
  if (L->confirm == 3 && ns != L->sel_slot) L->confirm = 0;
  L->sel_slot = ns;
  try_autoload(L);
}

/* ---------- MIDI and transport ---------- */
/* Common JACK/LV2 transport; independent of widget/scene state. */
static void recalc_targets(Looper* L);
/* Transport (re)started: the loop plays from its first bar, starting at the bar the transport starts in. */
static void loop_from_start(Looper* L) {
  if (L->loop_len == 0) return;
  const double bt = bar_ticks(L);
  L->loop_anchor = floor(L->clk / bt) * bt;
  silence_loop(L);
}
static double numv(const Looper* L, const LV2_Atom* a, double def) {
  if (!a) return def;
  if (a->type == L->atom_Float)  return ((const LV2_Atom_Float*)a)->body;
  if (a->type == L->atom_Double) return ((const LV2_Atom_Double*)a)->body;
  if (a->type == L->atom_Long)   return (double)((const LV2_Atom_Long*)a)->body;
  if (a->type == L->atom_Int)    return ((const LV2_Atom_Int*)a)->body;
  return def;
}

static void recalc_targets(Looper* L) {
  if (is_armed(L) && L->arm_clk >= 0) {
    L->arm_clk = L->arm_kind == 0 ? L->clk : next_boundary(L, L->arm_kind, 1);
    L->npre = 0;
  }
  if (L->pending_load)
    L->load_clk = L->load_kind == 0 ? L->clk : next_boundary(L, L->load_kind, 1);
}

static void set_clock(Looper* L, double ht) {
  double d = ht - L->clk;
  L->clk = ht;
  if (fabs(d) > 4.0) {
    silence_loop(L);
    if (L->state == ST_REC || L->state == ST_ARM_STOP) do_clear(L);
    else recalc_targets(L);
  }
}

static void handle_pos(Looper* L, const LV2_Atom_Object* obj) {
  const LV2_Atom *bpm = NULL, *speed = NULL, *bb = NULL, *bar = NULL, *bpb = NULL;
  lv2_atom_object_get(obj, L->time_bpm, &bpm, L->time_speed, &speed, L->time_barBeat, &bb,
                      L->time_bar, &bar, L->time_bpb, &bpb, 0);
  if (bpm) { double v = numv(L, bpm, L->bpm); if (v >= 20 && v <= 400) L->bpm = v; }
  if (bpb) { int v = (int)(numv(L, bpb, 4) + 0.5); if (v >= 1 && v <= 16) { if (v != L->bpb) L->viz_dirty = 1; L->bpb = v; } }
  int has_pos = (bar && bb);
  double ht = has_pos ? (numv(L, bar, 0) * L->bpb + numv(L, bb, 0)) * PPQN : 0;
  if (speed) {
    double s = numv(L, speed, 0);
    L->jack_rolling = (s != 0);
    if (L->sync_mode == 1) return;
    if (s == 0) {
      if (L->rolling && !L->stop_pending) {
        L->stop_pending = 1;
        L->stop_deadline = L->samples + (uint64_t)(0.1 * L->sr);
      }
      if (has_pos) { L->stop_pos = ht; L->stop_has_pos = 1; }
      if (!L->rolling && has_pos) set_clock(L, ht);
    } else {
      const int start = !L->rolling || L->stop_pending;   /* a real transport start (or a quick stop + start) */
      L->stop_pending = 0;
      L->rolling = 1;
      if (has_pos) set_clock(L, ht);
      if (start && L->state != ST_REC && L->state != ST_ARM_STOP) loop_from_start(L);
    }
  } else if (has_pos && L->sync_mode == 0) {
    set_clock(L, ht);
  }
}

static void handle_midi(Looper* L, const LV2_Atom_Event* ev, uint32_t f) {
  const uint8_t* b = (const uint8_t*)LV2_ATOM_BODY_CONST(&ev->body);
  uint32_t sz = ev->body.size;
  if (sz < 1) return;
  uint8_t st = b[0];
  if (st < 0x80 || st >= 0xF0 || sz > 3) {
    lv2_atom_sequence_append_event(L->out, L->out_cap, ev);
    return;
  }
  uint8_t type = st & 0xF0, ch = st & 0x0F;
  uint8_t d1 = sz > 1 ? b[1] : 0, d2 = sz > 2 ? b[2] : 0;
  int note_on = (type == 0x90 && d2 > 0);
  int note_off = (type == 0x80 || (type == 0x90 && d2 == 0));

  emit(L, f, st, d1, d2);                       /* live playing always passes through */

  if (note_on) L->held[ch][d1] = d2;
  else if (note_off) L->held[ch][d1] = 0;
  else if (type == 0xB0 && (d1 == 123 || d1 == 120)) memset(L->held[ch], 0, 128);

  int started_now = 0;
  if (L->state == ST_ARM_REC && L->arm_clk < 0 && advancing(L) && note_on) {
    begin_rec(L, L->clk);
    L->viz_dirty = 1;
    started_now = 1;
  }

  if (L->state == ST_ARM_REC && L->arm_clk >= 0 && advancing(L)) {
    if (note_on && (L->arm_clk - L->clk) <= PREROLL && L->npre < MAX_PRE) {
      Pre* q = &L->pre[L->npre++];
      q->ch = ch; q->p = d1; q->vel = d2; q->closed = 0; q->on_clk = L->clk; q->dur = 0;
    } else if (note_off) {
      for (int k = L->npre - 1; k >= 0; k--) {
        Pre* q = &L->pre[k];
        if (!q->closed && q->ch == ch && q->p == d1) { q->closed = 1; q->dur = L->clk - q->on_clk; break; }
      }
    }
  }

  int recording = advancing(L) &&
                  (L->state == ST_REC || L->state == ST_ARM_STOP || L->state == ST_OVERDUB);
  if (note_on) { if (recording && !started_now) rec_note_on(L, ch, d1, d2); }
  else if (note_off) close_note(L, ch, d1);
  else if (type == 0xA0 || type == 0xB0 || type == 0xD0 || type == 0xE0) {
    if (type == 0xB0 && (d1 == 123 || d1 == 120)) return;
    cc_event(L, st, d1, d2);
  }
}

static inline float quantize_step(float v, float inv_step, float step) {
  float q = roundf(v * inv_step) * step;
  return (q == 0.0f) ? 0.0f : q;
}

static inline void write_out(Looper* L, int idx, float val) {
  if (!L->out_published || val != L->out_last[idx]) {
    if (L->outp[idx]) *L->outp[idx] = val;
    L->out_last[idx] = val;
  }
}

static void update_outputs(Looper* L) {
  const float state_v   = (float)L->state;
  const float layers_v  = (float)L->nlayers;
  int mask = 0;
  for (int i = 0; i < L->nlayers && i < 8; i++) if (L->layers[i].muted) mask |= (1 << i);
  if (L->cc_muted) mask |= (1 << 8);
  const float mute_v    = (float)mask;
  const float confirm_v = (float)L->confirm;
  const float run_v     = advancing(L) ? 1.0f : 0.0f;
  const float slots_v   = (float)atomic_load(&L->slot_mask);
  const float msg_v     = (float)(L->msg_seq * 100 + L->msg_code);

  const int flush_cont = !L->out_published
                         || state_v != L->out_last[O_STATE]
                         || run_v   != L->out_last[O_RUN];

  /* Discrete state ports: responsive and diff-gated */
  write_out(L, O_STATE,   state_v);
  write_out(L, O_LAYERS,  layers_v);
  write_out(L, O_MUTE,    mute_v);
  write_out(L, O_CONFIRM, confirm_v);
  write_out(L, O_RUN,     run_v);
  write_out(L, O_SLOTS,   slots_v);
  write_out(L, O_MSG,     msg_v);

  /* Continuous ports: throttled to ~25 Hz, quantized, flushed on state/run transitions */
  L->out_frames += L->nframes;
  if (flush_cont || L->out_frames >= L->out_interval) {
    double bt = bar_ticks(L), pos = 0, bars = 0;
    if (L->state == ST_REC || L->state == ST_ARM_STOP) {
      double el = (L->clk - L->rec_start) / bt;
      if (el < 0) el = 0;
      bars = el;
      if (L->auto_clk > L->rec_start) pos = (L->clk - L->rec_start) / (L->auto_clk - L->rec_start);
      else pos = el - floor(el);
    } else if (L->loop_len > 0) {
      bars = L->loop_len / bt;
      if (L->state == ST_STOP && (L->sync_mode == 1 || free_launch(L))) pos = 0.0;
      else pos = pmod(L->clk - L->loop_anchor, (double)L->loop_len) / L->loop_len;
    }
    if (pos > 1) pos = 1;
    write_out(L, O_POS,  quantize_step((float)pos,  500.0f, 0.002f));
    write_out(L, O_BARS, quantize_step((float)bars, 100.0f, 0.01f));
    write_out(L, O_BEAT, quantize_step((float)(pmod(L->clk, bt) / PPQN), 100.0f, 0.01f));
    write_out(L, O_BPM,  quantize_step((float)L->bpm, 10.0f, 0.1f));
    L->out_frames = 0;
  }

  L->out_published = 1;
}

/* Safety net: a sounding loop note must always have a pending note-off; otherwise release it. */
static void reconcile_notes(Looper* L) {
  uint8_t cnt[16][128];
  memset(cnt, 0, sizeof cnt);
  for (int i = 0; i < L->noffs; i++) {
    uint8_t* q = &cnt[L->offs[i].ch & 15][L->offs[i].p & 127];
    if (*q < 255) (*q)++;
  }
  for (int c = 0; c < 16; c++)
    for (int p = 0; p < 128; p++) {
      if (L->lcnt[c][p] <= cnt[c][p]) continue;
      if (cnt[c][p] == 0) {
        if (emit(L, L->nframes ? L->nframes - 1 : 0, 0x80 | c, p, 0)) L->lcnt[c][p] = 0;
      } else {
        L->lcnt[c][p] = cnt[c][p];
      }
    }
}

static uint32_t view_checksum(const float* v) {
  uint32_t h = 2166136261u;
  for (unsigned i = 1; i < 52; ++i) {
    h ^= (uint32_t)(int32_t)lrintf(v[i]);
    h *= 16777619u;
  }
  return ((h >> 16) ^ h) & 65535u;
}

static void publish_view(Looper* L) {
  float v[53] = {0};
  uint8_t invalid = 0;
  v[1] = (float)L->view_request;
  v[2] = (float)L->view_capture; v[3] = (float)L->source_version; v[4] = (float)L->view_size;
  if (L->view_request == -2) {
    const VizCc* cc = L->ccout; uint32_t used = 0;
    v[2] = (float)(cc->seq & 16777215u);
    for (unsigned i = 0; i < 32; ++i) if (cc->e[i].used) {
      const VizCcEnt* e = &cc->e[i]; used |= 1u << i;
      uint32_t age = cc->seq - e->seq; if (age > 63) age = 63;
      v[7+i] = (float)(e->ch | ((unsigned)e->cc << 4) | ((unsigned)e->val << 11) | (age << 18));
    }
    v[5] = (float)(used & 65535u); v[6] = (float)(used >> 16);
    v[39] = (float)L->export_sequence; v[40] = (float)atomic_load(&L->export_status);
    v[41] = (float)(clampi(L->ui.shift, -8388607, 8388607) + 8388607);
    v[42] = (float)(atomic_load_explicit(&L->thumbs_ver, memory_order_acquire) & 16777215u);
    {
      uint8_t lv[8];
      for (int i = 0; i < 8; i++) lv[i] = L->layers[i].vel ? L->layers[i].vel : 100;
      v[43] = (float)((uint32_t)lv[0] | ((uint32_t)lv[1] << 8) | ((uint32_t)lv[2] << 16));
      v[44] = (float)((uint32_t)lv[3] | ((uint32_t)lv[4] << 8) | ((uint32_t)lv[5] << 16));
      v[45] = (float)((uint32_t)lv[6] | ((uint32_t)lv[7] << 8));
    }
  } else if (L->view_request >= THUMB_PAGE_BASE && L->view_request < THUMB_PAGE_BASE + THUMB_PAGES) {
    const SlotThumbs* th = &L->thumbs[atomic_load_explicit(&L->thumbs_idx, memory_order_acquire)];
    const unsigned page = (unsigned)(L->view_request - THUMB_PAGE_BASE);
    v[2] = (float)(th->ver & 16777215u);
    v[4] = (float)sizeof(SlotThumbs);
    for (unsigned i = 0; i < 47; ++i) {
      uint32_t packed = 0;
      for (unsigned j = 0; j < 3; ++j) {
        const size_t at = (size_t)page * 141 + i * 3 + j;
        if (at < sizeof(SlotThumbs)) packed |= (uint32_t)((const uint8_t*)th)[at] << (8 * j);
      }
      v[5 + i] = (float)packed;
    }
  } else {
    const unsigned page = L->view_request < 0 ? 0u : (unsigned)L->view_request;
    if (!L->view_capture || (size_t)page * 141 >= L->view_size) invalid = 1;
    for (unsigned i = 0; i < 47; ++i) {
      uint32_t packed = 0;
      for (unsigned j = 0; j < 3; ++j) {
        const size_t at = (size_t)page * 141 + i * 3 + j;
        if (at < L->view_size) packed |= (uint32_t)((const uint8_t*)L->viz)[at] << (8*j);
      }
      v[5+i] = (float)packed;
    }
  }
  if (L->view_published && invalid == L->view_last_invalid && !memcmp(L->view_last, v + 1, sizeof L->view_last))
    return;
  memcpy(L->view_last, v + 1, sizeof L->view_last);
  L->view_last_invalid = invalid;
  L->view_published = 1;
  v[0] = v[52] = invalid ? -1.0f : (float)view_checksum(v);
  if (L->view_out[0]) *L->view_out[0] = -1;
  if (L->view_out[52]) *L->view_out[52] = -1;
  atomic_thread_fence(memory_order_release);
  for (unsigned i = 1; i < 52; ++i) if (L->view_out[i]) *L->view_out[i] = v[i];
  atomic_thread_fence(memory_order_release);
  if (L->view_out[0]) *L->view_out[0] = v[0];
  if (L->view_out[52]) *L->view_out[52] = v[52];
}

/* ---------- LV2 ---------- */
static void free_all(Looper* L) {
  for (int i = 0; i < MAX_LAYERS; i++) free(L->layers[i].ev);
  for (int i = 0; i < NSNAP; i++) snap_free(&L->pool[i]);
  snap_free(&L->save_s); snap_free(&L->load_s);
  free(L->cc);
  free(L->viz); free(L->export_viz);
  free(L);
}

static LV2_Handle instantiate(const LV2_Descriptor* d, double rate, const char* path,
                              const LV2_Feature* const* f) {
  Looper* L = (Looper*)calloc(1, sizeof(Looper));
  if (!L) return NULL;
  for (int i = 0; f[i]; i++)
    if (!strcmp(f[i]->URI, LV2_URID__map)) L->map = (LV2_URID_Map*)f[i]->data;
    else if (!strcmp(f[i]->URI, LV2_WORKER__schedule)) L->schedule = (LV2_Worker_Schedule*)f[i]->data;
  if (!L->map) { free(L); return NULL; }
  int ok = 1;
  for (int i = 0; i < MAX_LAYERS; i++) {
    L->layers[i].ev = (Ev*)calloc(MAX_EVENTS, sizeof(Ev));
    if (!L->layers[i].ev) ok = 0;
    else prefault(L->layers[i].ev, MAX_EVENTS * sizeof(Ev));
  }
  if (!snap_alloc(&L->save_s) || !snap_alloc(&L->load_s)) ok = 0;
  for (int i = 0; i < NSNAP; i++) if (!snap_alloc(&L->pool[i])) ok = 0;
  L->cc = (Ev*)calloc(MAX_CC, sizeof(Ev));
  if (!L->cc) ok = 0;
  else prefault(L->cc, MAX_CC * sizeof(Ev));
  if (!ok) { free_all(L); return NULL; }

  LV2_URID_Map* m = L->map;
  L->midi_Event    = m->map(m->handle, LV2_MIDI__MidiEvent);
  L->atom_Object   = m->map(m->handle, LV2_ATOM__Object);
  L->atom_Float    = m->map(m->handle, LV2_ATOM__Float);
  L->atom_Double   = m->map(m->handle, LV2_ATOM__Double);
  L->atom_Long     = m->map(m->handle, LV2_ATOM__Long);
  L->atom_Int      = m->map(m->handle, LV2_ATOM__Int);
  L->time_Position = m->map(m->handle, LV2_TIME__Position);
  L->time_bar      = m->map(m->handle, LV2_TIME__bar);
  L->time_barBeat  = m->map(m->handle, LV2_TIME__barBeat);
  L->time_bpm      = m->map(m->handle, LV2_TIME__beatsPerMinute);
  L->time_speed    = m->map(m->handle, LV2_TIME__speed);
  L->time_bpb      = m->map(m->handle, LV2_TIME__beatsPerBar);
  L->patch_Set      = m->map(m->handle, LV2_PATCH__Set);
  L->patch_property = m->map(m->handle, LV2_PATCH__property);
  L->patch_value    = m->map(m->handle, LV2_PATCH__value);
  L->atom_URID      = m->map(m->handle, LV2_ATOM__URID);
  L->atom_Chunk     = m->map(m->handle, LV2_ATOM__Chunk);
  L->par_sslot      = m->map(m->handle, LOOPER_URI "#sslot");
  L->par_sync       = m->map(m->handle, LOOPER_URI "#sync");
  L->par_grid       = m->map(m->handle, LOOPER_URI "#grid");
  L->par_rec_trig   = m->map(m->handle, LOOPER_URI "#rec_trig");
  L->st_loop        = m->map(m->handle, LOOPER_URI "#loop");
  L->sr = rate; L->bpm = 120.0; L->bpb = 4;
  long interval = lround(rate * 0.04);
  L->out_interval = (interval > 1) ? (uint32_t)interval : 1u;
  L->out_frames = 0;
  L->out_published = 0;
  L->state = ST_EMPTY; L->arm_clk = -1; L->auto_clk = -1;
  reset_layers(L);

  L->viz_size = VIZ_CC_OFF + sizeof(VizCc);
  L->viz = (VizHdr*)calloc(1, L->viz_size);
  L->export_viz = calloc(1, L->viz_size);
  if (!L->viz || !L->export_viz) { free_all(L); return NULL; }
  // Prefault all private snapshot pages before entering run().
  for (size_t i = 0; i < L->viz_size; i += 1024) {
    ((volatile uint8_t*)L->viz)[i] = 0; ((volatile uint8_t*)L->export_viz)[i] = 0;
  }
  L->viz->magic = VIZ_MAGIC;
  L->ccout = (VizCc*)((uint8_t*)L->viz + VIZ_CC_OFF);
  L->uiin = &L->ui; L->ui.magic = UIIN_MAGIC; L->ui.qmask = 255; L->ui.qswing = 50;
  L->ui_redo_seen = L->ui_ndel_seen = L->ui_lmute_seen = L->ui_nadd_seen = L->ui_lrev_seen = L->ui_trim_seen = 1;
  L->view_page_urid = m->map(m->handle, LOOPER_URI "#view_page");
  for (int i = 0; i < 31; ++i) {
    char uri[128]; snprintf(uri, sizeof uri, LOOPER_URI "#ui_%s", ui_names[i]);
    L->ui_urid[i] = m->map(m->handle, uri);
  }
  L->shift_step = 240;
  L->scan_pending = 1;

  const char* base = getenv("ZYNTHIAN_MY_DATA_DIR");
  snprintf(L->dir, sizeof L->dir, "%s/eka-roll", (base && *base) ? base : "/zynthian/zynthian-my-data");

  return L;
}

static void connect_port(LV2_Handle h, uint32_t port, void* data) {
  Looper* L = (Looper*)h;
  if (port == 0) L->in = (const LV2_Atom_Sequence*)data;
  else if (port == 1) L->out = (LV2_Atom_Sequence*)data;
  else if (port >= 2 && port < 2 + N_IN) L->ctl[port - 2] = (const float*)data;
  else if (port >= OUT_BASE && port < OUT_BASE + N_OUT) { L->outp[port - OUT_BASE] = (float*)data; L->out_published = 0; }
  else if (port == P_SHIFT) L->shift_p = (const float*)data;
  else if (port == P_LVEL) L->lvel_p = (const float*)data;
  else if (port >= 48 && port < 101) { L->view_out[port - 48] = (float*)data; L->view_published = 0; }
}

static void activate(LV2_Handle h) {
  Looper* L = (Looper*)h;
  if (!L) return;
  L->out_frames = 0;
  L->out_published = 0;
  L->view_published = 0;
}
static void deactivate(LV2_Handle h) { (void)h; }

static void run(LV2_Handle h, uint32_t n) {
  Looper* L = (Looper*)h;
  L->out_cap = L->out->atom.size;
  lv2_atom_sequence_clear(L->out);
  L->out->atom.type = L->in->atom.type;
  L->nframes = n; L->cur_frame = 0;

  if (L->scan_pending) { L->scan_pending = 0; worker_request(L, 4, 0); }
  poll_worker(L);
  if (L->shift_p && isfinite(*L->shift_p)) {
    const int raw = clampi((int)lrintf(*L->shift_p), -64, 64);
    if (L->have_shift && raw != L->previous_shift) {
      if (!(L->shift_return && raw == 0))
        L->ui.shift = clampi(L->ui.shift + (raw - L->previous_shift) * L->shift_step, -8388607, 8388607);
      L->shift_return = 0;
    }
    L->previous_shift = raw; L->have_shift = 1;
  }
  process_controls(L);
  update_source_version(L);
  if (ui_ok(L)) {                                        /* Redo from the widget (touch / push) */
    const uint32_t r = L->uiin->redo;
    if (L->ui_redo_seen && r != L->ui_redo) fire_undo_redo(L, C_REDO);
    L->ui_redo = r; L->ui_redo_seen = 1;
    const uint32_t d = L->uiin->ndel;                    /* a note tapped on the Edit page */
    if (L->ui_ndel_seen && d != L->ui_ndel && L->ui_version == L->source_version)
      delete_note(L, (int)L->uiin->ndel_layer, L->uiin->ndel_tick, (int)L->uiin->ndel_pitch);
    L->ui_ndel = d; L->ui_ndel_seen = 1;
    const uint32_t lm = L->uiin->lmute;                  /* tap on selected layer in the strip -> toggle mute */
    if (L->ui_lmute_seen && lm != L->ui_lmute) {
      int s = (int)L->uiin->lmute_layer;
      if (s == 8 && L->ncc > 0 && L->state != ST_REC && L->state != ST_ARM_STOP) {
        L->cc_muted ^= 1;
      } else if (s >= 0 && s < L->nlayers && L->state != ST_REC && L->state != ST_ARM_STOP) {
        L->layers[s].muted ^= 1;
        silence_loop(L);
      }
    }
    L->ui_lmute = lm; L->ui_lmute_seen = 1;
    const uint32_t na = L->uiin->nadd;                   /* Edit: tap empty piano roll cell -> add note */
    if (L->ui_nadd_seen && na != L->ui_nadd && L->ui_version == L->source_version)
      add_note(L, (int)L->uiin->nadd_layer, L->uiin->nadd_tick, L->uiin->nadd_dur, (int)L->uiin->nadd_pitch);
    L->ui_nadd = na; L->ui_nadd_seen = 1;
    const uint32_t lr = L->uiin->lrev;                   /* Edit: Rev button -> reverse selected layer */
    if (L->ui_lrev_seen && lr != L->ui_lrev)
      reverse_layer(L, (int)L->uiin->lrev_layer);
    L->ui_lrev = lr; L->ui_lrev_seen = 1;
    const uint32_t tr = L->uiin->trim;                   /* Edit: Trim loop to [trim_a, trim_b) */
    if (L->ui_trim_seen && tr != L->ui_trim && L->ui_version == L->source_version)
      trim_loop(L, L->uiin->trim_a, L->uiin->trim_b);
    L->ui_trim = tr; L->ui_trim_seen = 1;
  }

  LV2_ATOM_SEQUENCE_FOREACH(L->in, ev) {
    uint32_t f = (uint32_t)ev->time.frames;
    if (f >= n) f = n - 1;
    if (f < L->cur_frame) f = L->cur_frame;
    advance_to(L, f);
    if (ev->body.type == L->midi_Event) handle_midi(L, ev, f);
    else if (ev->body.type == L->atom_Object) {
      const LV2_Atom_Object* o = (const LV2_Atom_Object*)&ev->body;
      if (o->body.otype == L->time_Position) handle_pos(L, o);
      else if (o->body.otype == L->patch_Set) handle_patch_set(L, o);
    }
  }
  advance_to(L, n);
  L->samples += n;

  if (L->sync_mode == 0 && L->stop_pending && L->samples >= L->stop_deadline) {
    L->stop_pending = 0; L->rolling = 0;
    if (L->stop_has_pos) { L->clk = L->stop_pos; L->stop_has_pos = 0; }
    silence_loop(L);
    if (L->state == ST_REC || L->state == ST_ARM_STOP) do_clear(L);
    else recalc_targets(L);
  }
  if (L->confirm && L->samples >= L->confirm_until) L->confirm = 0;
  reconcile_notes(L);
  update_outputs(L);
  update_source_version(L);
  publish_view(L);

}

static void cleanup(LV2_Handle h) { free_all((Looper*)h); }

/* ---------- LV2 State: save/restore the current loop directly in Zynthian snapshots ---------- */
static LV2_State_Status state_save(LV2_Handle h, LV2_State_Store_Function store, LV2_State_Handle handle,
                                   uint32_t flags, const LV2_Feature* const* features) {
  (void)flags; (void)features;
  Looper* L = (Looper*)h;
  const uint32_t magic = 0x4D4C5033u;
  const uint32_t len = L->loop_len;
  const uint32_t nl = (len > 0 && L->nlayers > 0) ? (uint32_t)L->nlayers : 0;
  const uint32_t nc = nl > 0 ? L->ncc : 0;
  size_t sz = 12 + (nl > 0 ? 4 + (size_t)nc * sizeof(Ev) : 0);
  for (uint32_t i = 0; i < nl; i++) sz += 8 + (size_t)L->layers[i].n * sizeof(Ev);
  uint8_t* buf = (uint8_t*)malloc(sz);
  if (!buf) return LV2_STATE_ERR_NO_SPACE;
  uint8_t* p = buf;
  memcpy(p, &magic, 4); p += 4;
  memcpy(p, &len, 4); p += 4;
  memcpy(p, &nl, 4); p += 4;
  for (uint32_t i = 0; i < nl; i++) {
    uint8_t lv = (L->layers[i].vel >= 25 && L->layers[i].vel <= 200) ? L->layers[i].vel : 100;
    uint32_t mu = (L->layers[i].muted ? 1u : 0u) | ((i == 0 && L->cc_muted) ? 2u : 0u) |
                  ((uint32_t)(uint8_t)L->layers[i].transp << 8) | ((uint32_t)lv << 16);
    uint32_t n = L->layers[i].n;
    memcpy(p, &mu, 4); p += 4;
    memcpy(p, &n, 4); p += 4;
    if (n) { memcpy(p, L->layers[i].ev, (size_t)n * sizeof(Ev)); p += (size_t)n * sizeof(Ev); }
  }
  if (nl > 0) {
    memcpy(p, &nc, 4); p += 4;
    if (nc) { memcpy(p, L->cc, (size_t)nc * sizeof(Ev)); p += (size_t)nc * sizeof(Ev); }
  }
  LV2_State_Status st = store(handle, L->st_loop, buf, sz, L->atom_Chunk,
                              LV2_STATE_IS_POD | LV2_STATE_IS_PORTABLE);
  free(buf);
  if (st == LV2_STATE_SUCCESS && L->sel_slot > 0) {
    int32_t sl = L->sel_slot;
    store(handle, L->par_sslot, &sl, sizeof sl, L->atom_Int, LV2_STATE_IS_POD | LV2_STATE_IS_PORTABLE);
  }
  if (st == LV2_STATE_SUCCESS) {
    int32_t sv = L->sync_mode, gv = L->grid_mode, rv = L->rec_trig;
    store(handle, L->par_sync, &sv, sizeof sv, L->atom_Int, LV2_STATE_IS_POD | LV2_STATE_IS_PORTABLE);
    store(handle, L->par_grid, &gv, sizeof gv, L->atom_Int, LV2_STATE_IS_POD | LV2_STATE_IS_PORTABLE);
    store(handle, L->par_rec_trig, &rv, sizeof rv, L->atom_Int, LV2_STATE_IS_POD | LV2_STATE_IS_PORTABLE);
  }
  return st;
}

static LV2_State_Status state_restore(LV2_Handle h, LV2_State_Retrieve_Function retrieve, LV2_State_Handle handle,
                                      uint32_t flags, const LV2_Feature* const* features) {
  (void)flags; (void)features;
  Looper* L = (Looper*)h;
  L->ui.shift = 0; L->have_shift = 0;
  size_t sz = 0; uint32_t type = 0, rflags = 0;
  const void* sptr = retrieve(handle, L->par_sslot, &sz, &type, &rflags);
  if (sptr && sz >= 4 && type == L->atom_Int) L->sel_slot = clampi(*(const int32_t*)sptr, 0, 16);
  const void* p_sync = retrieve(handle, L->par_sync, &sz, &type, &rflags);
  L->sync_mode = (p_sync && sz >= 4 && type == L->atom_Int) ? clampi(*(const int32_t*)p_sync, 0, 1) : 0;
  const void* p_grid = retrieve(handle, L->par_grid, &sz, &type, &rflags);
  L->grid_mode = (p_grid && sz >= 4 && type == L->atom_Int) ? clampi(*(const int32_t*)p_grid, 0, 1) : 0;
  const void* p_rt = retrieve(handle, L->par_rec_trig, &sz, &type, &rflags);
  L->rec_trig = (p_rt && sz >= 4 && type == L->atom_Int) ? clampi(*(const int32_t*)p_rt, 0, 1) : 0;

  const void* data = retrieve(handle, L->st_loop, &sz, &type, &rflags);
  if (!data || sz < 12) return LV2_STATE_SUCCESS;   /* older snapshot: let try_autoload load sel_slot */
  const uint8_t* p = (const uint8_t*)data;
  const uint8_t* end = p + sz;
  uint32_t magic = 0, len = 0, nl = 0;
  memcpy(&magic, p, 4); p += 4;
  memcpy(&len, p, 4); p += 4;
  memcpy(&nl, p, 4); p += 4;
  if (magic != 0x4D4C5033u || nl > MAX_LAYERS) return LV2_STATE_ERR_UNKNOWN;
  Snap* s = &L->load_s;
  s->len = len; s->nlayers = (int)nl; s->ncc = 0; s->cc_muted = 0;
  for (uint32_t i = 0; i < nl; i++) {
    if (p + 8 > end) return LV2_STATE_ERR_UNKNOWN;
    uint32_t mu = 0, n = 0;
    memcpy(&mu, p, 4); p += 4;
    memcpy(&n, p, 4); p += 4;
    if (n > MAX_EVENTS || p + (size_t)n * sizeof(Ev) > end) return LV2_STATE_ERR_UNKNOWN;
    if (n) { memcpy(s->ev[i], p, (size_t)n * sizeof(Ev)); p += (size_t)n * sizeof(Ev); }
    s->muted[i] = (mu & 1) ? 1 : 0;
    s->transp[i] = (int8_t)((mu >> 8) & 0xFF);
    uint8_t lv = (uint8_t)((mu >> 16) & 0xFF);
    s->vel[i] = (lv >= 25 && lv <= 200) ? lv : 100;
    s->n[i] = n;
    if (i == 0) s->cc_muted = (mu & 2) ? 1 : 0;
  }
  if (nl > 0 && p + 4 <= end) {
    uint32_t nc = 0;
    memcpy(&nc, p, 4); p += 4;
    if (nc > MAX_CC || p + (size_t)nc * sizeof(Ev) > end) return LV2_STATE_ERR_UNKNOWN;
    if (nc) memcpy(s->cc, p, (size_t)nc * sizeof(Ev));
    s->ncc = nc;
  }
  L->autoloaded = 1;                /* snapshot carries its own loop: don't overwrite with sel_slot */
  atomic_store(&L->state_load, 1);
  return LV2_STATE_SUCCESS;
}

static const LV2_Worker_Interface worker_iface = {work, NULL, NULL};

static const LV2_State_Interface state_iface = { state_save, state_restore };

static const void* extension_data(const char* uri) {
  if (!strcmp(uri, LV2_STATE__interface)) return &state_iface;
  if (!strcmp(uri, LV2_WORKER__interface)) return &worker_iface;
  return NULL;
}

static const LV2_Descriptor desc = { LOOPER_URI, instantiate, connect_port, activate,
                                     run, deactivate, cleanup, extension_data };
LV2_SYMBOL_EXPORT const LV2_Descriptor* lv2_descriptor(uint32_t i) { return i == 0 ? &desc : NULL; }
