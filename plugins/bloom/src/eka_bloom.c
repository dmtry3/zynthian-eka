/* Eka Bloom: LV2 wrapper around arp_core.
 * Transport rolling: ticks follow time:Position (steps on the song grid).
 * Transport stopped: silent once the transport has run since loading; before that, ticks come from an
 * internal clock at the host tempo (arpeggiate without the sequencer).
 * Every transport start plays the pattern from step 1 at the bar it starts in (origin), see start_here().
 * The note roll uses bounded LV2 output pages; no UI is needed for transport or MIDI. */
#include <lv2/core/lv2.h>
#include <lv2/atom/atom.h>
#include <lv2/atom/forge.h>
#include <lv2/atom/util.h>
#include <lv2/midi/midi.h>
#include <lv2/patch/patch.h>
#include <lv2/state/state.h>
#include <lv2/time/time.h>
#include <lv2/urid/urid.h>
#include <math.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "arp_core.h"

#define ARP_URI "http://dmtry3.github.io/zynthian-eka/bloom"
#define JUMP_TICKS 4.0   /* position difference treated as a relocation */
#define REPORT_PER_RUN 16 /* patch:Set replies per run() after patch:Get, not to overflow midi_out */

/* Control input ports come first (0..P_END-1): Zynthian numbers LV2 parameters from len(control ports)+1,
 * so a control port with a higher index would be overwritten by a parameter in its list. */
enum { P_RATE = 0, P_GATE, P_ORDER, P_OCTAVES, P_LATCH,
       P_LEN0, P_KEY = P_LEN0 + ARP_NLANES, P_SCALE,     /* row lengths: prob, shift, vel, gate */
       P_MUT_NOTES, P_LOOP_LEN, P_MUT_STEPS, P_RESET,     /* mutation; any change of reset = reset */
       P_TRANSPOSE,                                       /* -2..+2 octaves */
       P_RPT, P_RPT_MODE,                                 /* repeats 1..5 / Rnd 3 / Rnd 5, ARP_RPT_* mode */
       P_SWING, P_FEEL, P_DRUNK, P_ACCENT,                /* groove */
       P_PASSING, P_PASS_STYLE,                           /* passing notes */
       P_LEN_RATCH,                                       /* length of the Ratch row */
       P_RATCH_EVERY,                                     /* ratchets on every N-th pass of the Ratch row */
       P_FX, P_DENSITY, P_DYNAMICS,                       /* Play: effect held on the touch screen, XY pad */
       P_DEGREE,                                          /* Scale: the arpeggio moves N scale notes up */
       P_END, P_MIDI_IN = P_END, P_MIDI_OUT, P_STEP_COUNT,     /* step_count: output, for the widget */
       P_DEV0, P_ROLL_A = P_DEV0 + ARP_MAX_STEPS, P_ROLL_CLOCK, P_ROLL_HEAD, P_ROLL_META,
       P_ROLL_HELD0, P_ROLL_NOTE0 = P_ROLL_HELD0 + 10, P_ROLL_B = P_ROLL_NOTE0 + 32 };   /* dev1..dev16 outputs: drift of each step for the widget, see pack_dev() */

/* Pattern step values are LV2 parameters (patch:Set on midi_in), not ports: Zynthian's jalv does not
 * register notOnGUI ports, but it does register parameters. Order of fields per step: */
enum { F_PROB, F_SHIFT, F_VEL, F_GATE, F_RATCH, N_FIELDS };
static const char* const field_names[N_FIELDS] = { "prob", "shift", "vel", "gate", "ratch" };
static const int field_defaults[N_FIELDS] = { 100, 0, 100, ARP_GATE_GLOBAL, 1 };
#define N_CTL (P_END - P_RATE)

typedef struct { LV2_Atom_Event ev; uint8_t msg[3]; } MidiOut;

/* Private instance-local note history. The UI requests a frozen backfill and
 * alternates it with live tail pages; output controls remain bounded at 64. */
#define VIZ_NOTES 512
#define ROLL_NOTES 16
typedef struct { double on, off; uint8_t note, vel, ch; } VizNote;
typedef struct {
  uint32_t head, bpb, nheld, rolling;
  double clk;
  uint8_t held[ARP_MAX_NOTES];
  VizNote ring[VIZ_NOTES];
  uint64_t open_note[16][128];
} Viz;

typedef struct {
  const LV2_Atom_Sequence* in;
  LV2_Atom_Sequence* out;
  const float* ctl[N_CTL];
  float* step_count_out;
  float* dev_out[ARP_MAX_STEPS];
  uint32_t out_cap, nframes, cur_frame;
  LV2_URID_Map* map;
  LV2_URID map_urid_type;
  LV2_URID midi_Event, atom_Object, atom_Float, atom_Double, atom_Long, atom_Int;
  LV2_URID time_Position, time_bar, time_barBeat, time_bpm, time_speed, time_bpb;
  LV2_URID patch_Set, patch_Get, patch_property, patch_value;
  LV2_Atom_Forge forge;
  int report_next;       /* next parameter to report after patch:Get, -1 = nothing to report */
  LV2_URID param[ARP_MAX_STEPS][N_FIELDS];
  int stepv[ARP_MAX_STEPS][N_FIELDS];

  double sr, clk, bpm;   /* clk: current position in ticks (song time) */
  int bpb, rolling;
  int ran;               /* the transport has rolled since loading: stopped = silent */
  double origin;         /* song tick of the bar where the transport last started: the core counts from it */
  int latch_input, latch_stopped;
  unsigned roll_epoch, roll_seq;
  int roll_cursor, snapshot_valid;
  uint32_t snapshot_head;
  VizNote snapshot[VIZ_NOTES];
  float* roll_out[47];
  uint32_t roll_interval, roll_frames;
  uint32_t last_roll_first;
  float last_roll[47];
  float last_step_count;
  float last_dev[ARP_MAX_STEPS];
  int roll_published, roll_cursor_dirty;
  int step_published, dev_published;
  LV2_URID p_roll_cursor;
  int reset_prev;        /* last value of the reset port, -1 before the first run */
  ArpCore core;
  Viz* viz;

} Arp;

static double tps(const Arp* A) { return A->bpm * ARP_PPQN / (60.0 * A->sr); }

static void emit(Arp* A, uint32_t frame, uint8_t st, uint8_t d1, uint8_t d2) {
  MidiOut e;
  memset(&e, 0, sizeof e);
  if (frame >= A->nframes) frame = A->nframes ? A->nframes - 1 : 0;
  e.ev.time.frames = frame;
  e.ev.body.type = A->midi_Event;
  e.ev.body.size = 3;
  e.msg[0] = st; e.msg[1] = d1; e.msg[2] = d2;
  lv2_atom_sequence_append_event(A->out, A->out_cap, &e.ev);
}

/* A generated note for the widget: note-on opens a ring entry, note-off closes the latest open one. */
static void viz_note(Arp* A, double tick, uint8_t st, uint8_t d1, uint8_t d2) {
  Viz* v = A->viz;
  if (!v) return;
  const uint8_t type = st & 0xF0, ch = st & 0x0F;
  if (type == 0x90 && d2 > 0) {
    VizNote* e = &v->ring[v->head % VIZ_NOTES];
    e->on = tick; e->off = -1.0; e->note = d1; e->vel = d2; e->ch = ch;
    v->open_note[ch][d1 & 127] = (uint64_t)v->head + 1;
    v->head++;
    return;
  }
  const uint64_t open = v->open_note[ch][d1 & 127];
  if (open) {
    const uint32_t id = (uint32_t)(open - 1);
    const uint32_t age = v->head - id;
    if (age && age <= VIZ_NOTES) v->ring[id % VIZ_NOTES].off = tick;
    v->open_note[ch][d1 & 127] = 0;
  }
}

/* arp_core callback: convert tick to a frame of the current block */
static void core_emit(void* user, double tick, uint8_t st, uint8_t d1, uint8_t d2) {
  Arp* A = (Arp*)user;
  viz_note(A, tick, st, d1, d2);
  double d = (tick + A->origin - A->clk) / tps(A);       /* core time -> song time */
  uint32_t f = A->cur_frame + (d > 1e-6 ? (uint32_t)ceil(d - 1e-6) : 0);
  emit(A, f, st, d1, d2);
}

static int paused(const Arp* A) { return A->ran && !A->rolling; }

static void advance_to(Arp* A, uint32_t target) {
  if (target <= A->cur_frame) return;
  if (paused(A)) { A->cur_frame = target; return; }
  double end = A->clk + (double)(target - A->cur_frame) * tps(A);
  if (!paused(A)) arp_process(&A->core, A->clk - A->origin, end - A->origin, core_emit, A);
  A->clk = end;
  A->cur_frame = target;
}

static double numv(const Arp* A, const LV2_Atom* a, double def) {
  if (!a) return def;
  if (a->type == A->atom_Float)  return ((const LV2_Atom_Float*)a)->body;
  if (a->type == A->atom_Double) return ((const LV2_Atom_Double*)a)->body;
  if (a->type == A->atom_Long)   return (double)((const LV2_Atom_Long*)a)->body;
  if (a->type == A->atom_Int)    return ((const LV2_Atom_Int*)a)->body;
  return def;
}

static void go_silent(Arp* A) { arp_silence(&A->core, A->clk - A->origin, core_emit, A); }
/* the timeline of the notes changed (start, jump, beat fix): the widget's roll starts empty */
static void roll_new_epoch(Arp* A) {
  A->roll_epoch = A->roll_epoch % 15u + 1u;
  A->snapshot_valid = 0;
}
static void viz_forget(Arp* A) {
  if (A->viz) { A->viz->head = 0; memset(A->viz->open_note, 0, sizeof A->viz->open_note); }
  roll_new_epoch(A);
}

/* the transport (re)starts: the pattern plays from step 1 at the start of this bar */
static void start_here(Arp* A) {
  const double bt = (double)A->bpb * ARP_PPQN;
  A->origin = floor(A->clk / bt) * bt;
  arp_restart(&A->core);
  viz_forget(A);
  A->ran = 1;
}

static void handle_pos(Arp* A, const LV2_Atom_Object* obj) {
  const LV2_Atom *bpm = NULL, *speed = NULL, *bb = NULL, *bar = NULL, *bpb = NULL;
  lv2_atom_object_get(obj, A->time_bpm, &bpm, A->time_speed, &speed, A->time_barBeat, &bb,
                      A->time_bar, &bar, A->time_bpb, &bpb, 0);
  if (bpm) { double v = numv(A, bpm, A->bpm); if (v >= 20 && v <= 400) A->bpm = v; }
  if (bpb) { int v = (int)(numv(A, bpb, 4) + 0.5); if (v >= 1 && v <= 16) A->bpb = v; }
  const int was_rolling = A->rolling;
  if (speed) A->rolling = numv(A, speed, 0) != 0;
  arp_set_sync(&A->core, A->rolling);
  if (was_rolling && !A->rolling) {
    go_silent(A);
    arp_set_latch(&A->core, 0);
    A->latch_stopped = 1;
    roll_new_epoch(A);
    return;
  }       /* stop: silent until the next start */
  if (!A->rolling) return;                                         /* stopped: position frozen */
  const int start = !was_rolling;
  if (bar && bb) {
    double ht = (numv(A, bar, 0) * A->bpb + numv(A, bb, 0)) * ARP_PPQN;
    const int jump = fabs(ht - A->clk) > JUMP_TICKS;
    if (jump || start) go_silent(A);
    if (jump && !start) { arp_restart(&A->core); viz_forget(A); }   /* a jump plays the same as from there */
    A->clk = ht;
  }
  if (start) start_here(A);
}

static void apply_step(Arp* A, int i) {
  const int* v = A->stepv[i];
  arp_set_step(&A->core, i, v[F_PROB], v[F_SHIFT], v[F_VEL], v[F_GATE]);
  arp_set_ratch(&A->core, i, v[F_RATCH]);
}

static void handle_patch_set(Arp* A, const LV2_Atom_Object* obj) {
  const LV2_Atom *prop = NULL, *val = NULL;
  lv2_atom_object_get(obj, A->patch_property, &prop, A->patch_value, &val, 0);
  if (!prop || prop->type != A->map_urid_type || !val) return;
  const LV2_URID key = ((const LV2_Atom_URID*)prop)->body;
  if (key == A->p_roll_cursor) {
    const double value = numv(A, val, -1);
    const int next_cursor = !isfinite(value) ? -1 : value < -2 ? -2 : value > 65535 ? 65535 : (int)lrint(value);
    if (next_cursor != A->roll_cursor || next_cursor == -2) A->roll_cursor_dirty = 1;
    A->roll_cursor = next_cursor;
    if (A->roll_cursor == -2 && A->viz) {
      memcpy(A->snapshot, A->viz->ring, sizeof A->snapshot);
      A->snapshot_head = A->viz->head;
      A->snapshot_valid = 1;
    }
    return;
  }
  for (int i = 0; i < ARP_MAX_STEPS; i++)
    for (int f = 0; f < N_FIELDS; f++)
      if (A->param[i][f] == key) {
        A->stepv[i][f] = (int)lrint(numv(A, val, field_defaults[f]));
        apply_step(A, i);
        arp_clear_mutation(&A->core, i, f);   /* an edited step starts again from the drawn value (not Ratch) */
        return;
      }
}

static void handle_midi(Arp* A, const LV2_Atom_Event* ev) {
  const uint8_t* b = (const uint8_t*)LV2_ATOM_BODY_CONST(&ev->body);
  uint32_t sz = ev->body.size;
  if (sz < 1) return;
  uint8_t type = sz >= 3 ? (b[0] & 0xF0) : 0, ch = b[0] & 0x0F;
  if (type == 0x90 && b[2] > 0) {
    int first = arp_note_on(&A->core, ch, b[1], b[2]);
    if (first && !A->rolling) {
      /* Free-running: start on a step right now instead of waiting for the next one. */
      const double step = A->core.step_ticks;
      A->clk = ceil(A->clk / step) * step;
    }
    return;
  }
  if (type == 0x80 || type == 0x90) { arp_note_off(&A->core, ch, b[1]); return; }
  if (type == 0xB0 && (b[1] == 123 || b[1] == 120)) arp_release_all(&A->core);
  lv2_atom_sequence_append_event(A->out, A->out_cap, ev);   /* everything else passes through */
}

static LV2_Handle instantiate(const LV2_Descriptor* d, double rate, const char* path,
                              const LV2_Feature* const* f) {
  (void)d; (void)path;
  Arp* A = (Arp*)calloc(1, sizeof(Arp));
  if (!A) return NULL;
  for (int i = 0; f[i]; i++)
    if (!strcmp(f[i]->URI, LV2_URID__map)) A->map = (LV2_URID_Map*)f[i]->data;
  if (!A->map) { free(A); return NULL; }
  LV2_URID_Map* m = A->map;
  A->midi_Event    = m->map(m->handle, LV2_MIDI__MidiEvent);
  A->atom_Object   = m->map(m->handle, LV2_ATOM__Object);
  A->atom_Float    = m->map(m->handle, LV2_ATOM__Float);
  A->atom_Double   = m->map(m->handle, LV2_ATOM__Double);
  A->atom_Long     = m->map(m->handle, LV2_ATOM__Long);
  A->atom_Int      = m->map(m->handle, LV2_ATOM__Int);
  A->time_Position = m->map(m->handle, LV2_TIME__Position);
  A->time_bar      = m->map(m->handle, LV2_TIME__bar);
  A->time_barBeat  = m->map(m->handle, LV2_TIME__barBeat);
  A->time_bpm      = m->map(m->handle, LV2_TIME__beatsPerMinute);
  A->time_speed    = m->map(m->handle, LV2_TIME__speed);
  A->time_bpb      = m->map(m->handle, LV2_TIME__beatsPerBar);
  A->map_urid_type = m->map(m->handle, LV2_ATOM__URID);
  A->patch_Set      = m->map(m->handle, LV2_PATCH__Set);
  A->patch_Get      = m->map(m->handle, LV2_PATCH__Get);
  A->patch_property = m->map(m->handle, LV2_PATCH__property);
  A->patch_value    = m->map(m->handle, LV2_PATCH__value);
  for (int i = 0; i < ARP_MAX_STEPS; i++)
    for (int f = 0; f < N_FIELDS; f++) {
      char uri[64];
      snprintf(uri, sizeof uri, ARP_URI "#%s%d", field_names[f], i + 1);
      A->param[i][f] = m->map(m->handle, uri);
      A->stepv[i][f] = field_defaults[f];
    }
  A->sr = rate; A->bpm = 120.0; A->bpb = 4;
  arp_init(&A->core);
  arp_seed(&A->core, (uint32_t)(uintptr_t)A ^ 0xA5A5A5A5u);
  arp_seed_mutation(&A->core, (uint32_t)time(NULL) ^ ((uint32_t)(uintptr_t)A * 2654435761u));
  arp_reset_mutation(&A->core);   /* a different loop after every start */
  A->reset_prev = -1;
  A->report_next = -1;
  A->latch_input = -1;
  A->roll_cursor = -1;
  A->roll_epoch = 1;
  long interval = lround(rate * 0.08);
  A->roll_interval = (interval > 1) ? (uint32_t)interval : 1u;
  A->roll_frames = 0;
  A->roll_published = 0;
  A->roll_cursor_dirty = 0;
  A->step_published = 0;
  A->dev_published = 0;
  A->p_roll_cursor = m->map(m->handle, ARP_URI "#roll_cursor");
  lv2_atom_forge_init(&A->forge, m);
  A->viz = (Viz*)calloc(1, sizeof(Viz));
  if (!A->viz) { free(A); return NULL; }
  /* Fault in private history and snapshot pages before entering the audio callback. */
  volatile unsigned char* pages = (volatile unsigned char*)A->viz;
  for (size_t i = 0; i < sizeof(Viz); i += 1024) pages[i] = 0;
  pages[sizeof(Viz) - 1] = 0;
  pages = (volatile unsigned char*)A->snapshot;
  for (size_t i = 0; i < sizeof A->snapshot; i += 1024) pages[i] = 0;
  pages[sizeof A->snapshot - 1] = 0;
  A->viz->bpb = 4;
  return A;
}

static void connect_port(LV2_Handle h, uint32_t port, void* data) {
  Arp* A = (Arp*)h;
  if (port == P_MIDI_IN) A->in = (const LV2_Atom_Sequence*)data;
  else if (port == P_MIDI_OUT) A->out = (LV2_Atom_Sequence*)data;
  else if (port < P_END) A->ctl[port - P_RATE] = (const float*)data;
  else if (port == P_STEP_COUNT) A->step_count_out = (float*)data;
  else if (port >= P_DEV0 && port < P_DEV0 + ARP_MAX_STEPS) A->dev_out[port - P_DEV0] = (float*)data;
  else if (port >= P_ROLL_A && port <= P_ROLL_B) A->roll_out[port - P_ROLL_A] = (float*)data;
}

static int ctl_int(const Arp* A, int port, int def) {
  const float* p = A->ctl[port - P_RATE];
  return p ? (int)lrintf(*p) : def;
}

static void activate(LV2_Handle h) {
  Arp* A = (Arp*)h;
  if (!A) return;
  A->roll_frames = 0;
  A->roll_published = 0;
  A->roll_cursor_dirty = 0;
  A->step_published = 0;
  A->dev_published = 0;
}
static void deactivate(LV2_Handle h) { (void)h; }

/* After patch:Get: tell the host the step values as patch:Set on midi_out, a few per run.
 * jalv prints them, so Zynthian's controllers (and the widget) follow a loaded preset. */
static void report_params(Arp* A, uint32_t n) {
  for (int k = 0; k < REPORT_PER_RUN && A->report_next >= 0; k++) {
    const int i = A->report_next / N_FIELDS, f = A->report_next % N_FIELDS;
    union { LV2_Atom_Event ev; uint8_t raw[128]; } buf;
    buf.ev.time.frames = n ? n - 1 : 0;
    lv2_atom_forge_set_buffer(&A->forge, (uint8_t*)&buf.ev.body, sizeof buf - sizeof buf.ev.time);
    LV2_Atom_Forge_Frame fr;
    lv2_atom_forge_object(&A->forge, &fr, 0, A->patch_Set);
    lv2_atom_forge_key(&A->forge, A->patch_property);
    lv2_atom_forge_urid(&A->forge, A->param[i][f]);
    lv2_atom_forge_key(&A->forge, A->patch_value);
    lv2_atom_forge_float(&A->forge, (float)A->stepv[i][f]);
    lv2_atom_forge_pop(&A->forge, &fr);
    if (!lv2_atom_sequence_append_event(A->out, A->out_cap, &buf.ev)) return;   /* full: next run */
    if (++A->report_next >= ARP_MAX_STEPS * N_FIELDS) A->report_next = -1;
  }
}

/* All four drifts of a step in one number: (prob+3) + 7*(shift+3) + 49*(vel+3) + 343*(gate+4). */
static float pack_dev(const int8_t* d) {
  return (float)((d[ARP_LANE_PROB] + ARP_MUT_MAX) + 7 * (d[ARP_LANE_SHIFT] + ARP_MUT_MAX) +
                 49 * (d[ARP_LANE_VEL] + ARP_MUT_MAX) + 343 * (d[ARP_LANE_GATE] + ARP_MUT_MAX_GATE));
}

static void publish_roll_ex(Arp* A, int throttled) {
  const Viz* v = A->viz;
  const unsigned mode = A->roll_cursor == -1 ? 0u : A->roll_cursor == -2 ? 2u : 1u;
  if (mode && !A->snapshot_valid) {
    memcpy(A->snapshot, v->ring, sizeof A->snapshot);
    A->snapshot_head = v->head; A->snapshot_valid = 1;
  }
  const uint32_t head = mode ? A->snapshot_head : v->head;
  const uint32_t available = head < VIZ_NOTES ? head : VIZ_NOTES;
  uint32_t lag = mode == 2 ? available : mode == 0 ? (head < ROLL_NOTES ? head : ROLL_NOTES)
                     : (head - (unsigned)A->roll_cursor) & 65535u;
  if (lag > available) lag = available;
  const uint32_t first = head - lag;
  const unsigned count = lag < ROLL_NOTES ? lag : ROLL_NOTES;
  float values[47] = { 0 };
  const double window = (double)A->bpb * 4 * ARP_PPQN;
  const double wrap = window * 64;
  values[1] = floorf((float)fmod(fmod(v->clk, wrap) + wrap, wrap) + 0.5f);
  values[2] = (float)((head & 65535u) | (mode << 16) | (A->roll_epoch << 18)
                      | ((unsigned)A->latch_stopped << 22) | ((unsigned)A->core.latch << 23));
  const unsigned nh = v->nheld > 32 ? 32 : v->nheld;
  values[3] = (float)((A->bpb - 1) | (nh << 4)
                    | (nh > 30 ? (unsigned)v->held[30] << 10 : 0)
                    | (nh > 31 ? (unsigned)v->held[31] << 17 : 0));
  for (unsigned i = 0; i < 10; i++) {
    unsigned packed = 0;
    for (unsigned j = 0; j < 3; j++) if (i * 3 + j < nh) packed |= (unsigned)v->held[i * 3 + j] << (j * 7);
    values[4 + i] = (float)packed;
  }
  for (unsigned i = 0; i < count; i++) {
    const uint32_t id = first + i;
    const uint32_t age = v->head - id;
    const VizNote* note = mode ? &A->snapshot[id % VIZ_NOTES] : &v->ring[id % VIZ_NOTES];
    if (mode && age && age <= VIZ_NOTES) note = &v->ring[id % VIZ_NOTES];
    const double on = fmax(v->clk - window, fmin(v->clk, note->on));
    values[14 + i * 2] = (float)((on - v->clk) / window);
    const unsigned duration = note->off < 0 ? 1023u
      : (unsigned)lrint(fmax(0, fmin(1, (note->off - on) / window)) * 1022);
    values[15 + i * 2] = (float)(note->note | ((unsigned)note->vel << 7) | (duration << 14));
  }

  /* Flush immediately when page cursor, meta/latch flags or held notes change; throttle live note-roll updates. */
  const unsigned meta_bits = ((unsigned)values[2]) & ~65535u;
  const unsigned last_meta_bits = ((unsigned)A->last_roll[2]) & ~65535u;
  int urgent = !A->roll_published || A->roll_cursor_dirty || meta_bits != last_meta_bits
               || values[3] != A->last_roll[3];
  for (unsigned i = 4; i < 14 && !urgent; i++)
    if (values[i] != A->last_roll[i]) urgent = 1;

  if (throttled && !urgent && A->roll_frames < A->roll_interval)
    return;

  int changed = !A->roll_published || first != A->last_roll_first;
  for (unsigned i = 1; i < 46 && !changed; i++)
    if (values[i] != A->last_roll[i]) changed = 1;

  A->roll_cursor_dirty = 0;
  if (!changed) {
    if (throttled) A->roll_frames = 0;
    return;
  }

  const unsigned token = ((++A->roll_seq & 255u) << 16) | (first & 65535u);
  values[0] = values[46] = (float)token;
  if (A->roll_out[0]) *A->roll_out[0] = -1;
  if (A->roll_out[46]) *A->roll_out[46] = -1;
  atomic_thread_fence(memory_order_release);
  for (unsigned i = 1; i < 46; i++) {
    if (A->roll_out[i] && (!A->roll_published || values[i] != A->last_roll[i]))
      *A->roll_out[i] = values[i];
    A->last_roll[i] = values[i];
  }
  atomic_thread_fence(memory_order_release);
  if (A->roll_out[0]) *A->roll_out[0] = values[0];
  if (A->roll_out[46]) *A->roll_out[46] = values[46];
  A->last_roll_first = first;
  A->roll_published = 1;
  A->roll_frames = 0;
}

static inline void publish_roll(Arp* A) {
  publish_roll_ex(A, 0);
}

static void run(LV2_Handle h, uint32_t n) {
  Arp* A = (Arp*)h;
  A->out_cap = A->out->atom.size;
  lv2_atom_sequence_clear(A->out);
  A->out->atom.type = A->in->atom.type;
  A->nframes = n; A->cur_frame = 0;
  arp_set_params(&A->core, ctl_int(A, P_RATE, ARP_RATE_16), ctl_int(A, P_GATE, 50),
                 ctl_int(A, P_ORDER, ARP_UP), ctl_int(A, P_OCTAVES, 1));
  const int latch = ctl_int(A, P_LATCH, 0) != 0;
  if (latch != A->latch_input) A->latch_stopped = 0;
  A->latch_input = latch;
  arp_set_latch(&A->core, latch && !A->latch_stopped);
  for (int r = 0; r < ARP_NLANES; r++) arp_set_lane_length(&A->core, r, ctl_int(A, P_LEN0 + r, ARP_MAX_STEPS));
  arp_set_lane_length(&A->core, ARP_LANE_RATCH, ctl_int(A, P_LEN_RATCH, ARP_MAX_STEPS));
  arp_set_ratch_every(&A->core, ctl_int(A, P_RATCH_EVERY, 1));
  arp_set_play(&A->core, ctl_int(A, P_FX, ARP_FX_OFF), ctl_int(A, P_DENSITY, 50), ctl_int(A, P_DYNAMICS, 50));
  arp_set_scale(&A->core, ctl_int(A, P_KEY, 0), ctl_int(A, P_SCALE, ARP_SCALE_CHROMATIC));
  arp_set_degree(&A->core, ctl_int(A, P_DEGREE, 0));
  arp_set_loop(&A->core, ctl_int(A, P_MUT_NOTES, 0), ctl_int(A, P_LOOP_LEN, 8));
  arp_set_mut_steps(&A->core, ctl_int(A, P_MUT_STEPS, 0));
  arp_set_transpose(&A->core, ctl_int(A, P_TRANSPOSE, 0));
  arp_set_repeats(&A->core, ctl_int(A, P_RPT, 1), ctl_int(A, P_RPT_MODE, ARP_RPT_SAME));
  arp_set_passing(&A->core, ctl_int(A, P_PASSING, 0), ctl_int(A, P_PASS_STYLE, ARP_PASS_NEIGHBOR));
  arp_set_groove(&A->core, ctl_int(A, P_SWING, 50), ctl_int(A, P_FEEL, ARP_FEEL_PAIRS),
                 ctl_int(A, P_DRUNK, 0), ctl_int(A, P_ACCENT, 0));
  const int rs = ctl_int(A, P_RESET, 0) != 0;
  if (A->reset_prev >= 0 && rs != A->reset_prev) arp_reset_mutation(&A->core);
  A->reset_prev = rs;

  LV2_ATOM_SEQUENCE_FOREACH(A->in, ev) {
    uint32_t f = (uint32_t)ev->time.frames;
    if (f >= n) f = n ? n - 1 : 0;
    if (f < A->cur_frame) f = A->cur_frame;
    advance_to(A, f);
    if (ev->body.type == A->midi_Event) handle_midi(A, ev);
    else if (ev->body.type == A->atom_Object) {
      const LV2_Atom_Object* o = (const LV2_Atom_Object*)&ev->body;
      if (o->body.otype == A->time_Position) handle_pos(A, o);
      else if (o->body.otype == A->patch_Set) handle_patch_set(A, o);
      else if (o->body.otype == A->patch_Get) A->report_next = 0;   /* host asks for all parameters */
    }
  }
  advance_to(A, n);
  report_params(A, n);
  const float step_count_val = (float)(A->core.step_count & 0xFFFFFFu);
  if (A->step_count_out && (!A->step_published || step_count_val != A->last_step_count)) {
    *A->step_count_out = step_count_val;
    A->last_step_count = step_count_val;
    A->step_published = 1;
  }
  for (int i = 0; i < ARP_MAX_STEPS; i++) {
    const float dv = pack_dev(A->core.dev[i]);
    if (A->dev_out[i] && (!A->dev_published || dv != A->last_dev[i])) {
      *A->dev_out[i] = dv;
      A->last_dev[i] = dv;
    }
  }
  if (!A->dev_published) A->dev_published = 1;
  if (A->viz) {
    Viz* v = A->viz;
    v->clk = A->clk - A->origin; v->bpb = (uint32_t)A->bpb; v->rolling = (uint32_t)(A->rolling && !paused(A));
    v->nheld = (uint32_t)A->core.nheld;
    for (int i = 0; i < A->core.nheld; i++) v->held[i] = A->core.held[i].note;
  }
  A->roll_frames += n;
  publish_roll_ex(A, 1);
}

static void cleanup(LV2_Handle h) {
  Arp* A = (Arp*)h;
  free(A->viz);
  free(h);
}
/* LV2 State: the pattern steps (LV2 parameters) go into presets; control ports are saved by the host. */
static LV2_State_Status save(LV2_Handle h, LV2_State_Store_Function store, LV2_State_Handle sh,
                             uint32_t flags, const LV2_Feature* const* features) {
  (void)flags; (void)features;
  Arp* A = (Arp*)h;
  for (int i = 0; i < ARP_MAX_STEPS; i++)
    for (int f = 0; f < N_FIELDS; f++) {
      const int32_t v = A->stepv[i][f];
      store(sh, A->param[i][f], &v, sizeof v, A->atom_Int, LV2_STATE_IS_POD | LV2_STATE_IS_PORTABLE);
    }
  return LV2_STATE_SUCCESS;
}

static LV2_State_Status restore(LV2_Handle h, LV2_State_Retrieve_Function retrieve, LV2_State_Handle sh,
                                uint32_t flags, const LV2_Feature* const* features) {
  (void)flags; (void)features;
  Arp* A = (Arp*)h;
  for (int i = 0; i < ARP_MAX_STEPS; i++) {
    for (int f = 0; f < N_FIELDS; f++) {
      size_t size = 0; uint32_t type = 0, vflags = 0;
      const void* v = retrieve(sh, A->param[i][f], &size, &type, &vflags);
      int val = field_defaults[f];                       /* missing in the preset: default */
      if (v && type == A->atom_Int && size >= sizeof(int32_t)) val = *(const int32_t*)v;
      else if (v && type == A->atom_Float && size >= sizeof(float)) val = (int)lrintf(*(const float*)v);
      else if (v && type == A->atom_Long && size >= sizeof(int64_t)) val = (int)*(const int64_t*)v;
      else if (v && type == A->atom_Double && size >= sizeof(double)) val = (int)lrint(*(const double*)v);
      A->stepv[i][f] = val;
      arp_clear_mutation(&A->core, i, f);                /* a loaded pattern starts without drift */
    }
    apply_step(A, i);
  }
  A->report_next = 0;                                    /* tell the host the new values */
  return LV2_STATE_SUCCESS;
}

static const void* extension_data(const char* uri) {
  static const LV2_State_Interface state = { save, restore };
  return strcmp(uri, LV2_STATE__interface) ? NULL : &state;
}

static const LV2_Descriptor desc = { ARP_URI, instantiate, connect_port, activate,
                                     run, deactivate, cleanup, extension_data };
LV2_SYMBOL_EXPORT const LV2_Descriptor* lv2_descriptor(uint32_t i) { return i == 0 ? &desc : NULL; }
