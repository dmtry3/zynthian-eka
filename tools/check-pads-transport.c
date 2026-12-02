/* Native LV2 transport, worker peaks, state exclusion, and RT heap check for Eka Pads. */
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <glob.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <lv2/atom/atom.h>
#include <lv2/atom/forge.h>
#include <lv2/core/lv2.h>
#include <lv2/patch/patch.h>
#include <lv2/state/state.h>
#include <lv2/urid/urid.h>
#include <lv2/worker/worker.h>

#include "../plugins/pads/src/pads_core.h"
#include "../plugins/pads/src/sample.h"

/* Optional RT heap counter (enabled when compiled with -DWRAP_RT_ALLOC and -Wl,--wrap=...) */
#ifdef WRAP_RT_ALLOC
extern void* __real_malloc(size_t);
extern void* __real_calloc(size_t, size_t);
extern void* __real_realloc(void*, size_t);
extern void  __real_free(void*);
static int g_rt_section = 0;
static int g_rt_allocs = 0;
void* __wrap_malloc(size_t n) { if (g_rt_section) g_rt_allocs++; return __real_malloc(n); }
void* __wrap_calloc(size_t a, size_t b) { if (g_rt_section) g_rt_allocs++; return __real_calloc(a, b); }
void* __wrap_realloc(void* p, size_t n) { if (g_rt_section) g_rt_allocs++; return __real_realloc(p, n); }
void  __wrap_free(void* p) { if (g_rt_section) g_rt_allocs++; __real_free(p); }
#else
static int g_rt_section = 0;
static int g_rt_allocs = 0;
#endif

/* Include plugin directly to test real LV2 descriptor */
extern const LV2_Descriptor* lv2_descriptor(uint32_t index);

/* Simple URID mapper */
static char g_uris[256][128];
static uint32_t g_nuris = 0;
static LV2_URID map_uri(LV2_URID_Map_Handle h, const char* uri) {
  (void)h;
  for (uint32_t i = 0; i < g_nuris; i++) {
    if (!strcmp(g_uris[i], uri)) return i + 1;
  }
  assert(g_nuris < 256);
  snprintf(g_uris[g_nuris], sizeof g_uris[0], "%s", uri);
  return ++g_nuris;
}

typedef struct {
  LV2_Handle h;
  const LV2_Worker_Interface* wi;
  uint8_t resp_buf[4096];
  uint32_t resp_sz;
  int has_resp;
} WorkCtx;

static LV2_Worker_Status work_respond(LV2_Worker_Respond_Handle handle, uint32_t size, const void* data) {
  WorkCtx* wc = (WorkCtx*)handle;
  assert(size <= sizeof wc->resp_buf);
  memcpy(wc->resp_buf, data, size);
  wc->resp_sz = size;
  wc->has_resp = 1;
  return LV2_WORKER_SUCCESS;
}

static LV2_Worker_Status work_schedule(LV2_Worker_Schedule_Handle handle, uint32_t size, const void* data) {
  WorkCtx* wc = (WorkCtx*)handle;
  return wc->wi->work(wc->h, work_respond, wc, size, data);
}

typedef struct {
  const LV2_Descriptor* desc;
  LV2_Handle h;
  WorkCtx wc;
  LV2_URID_Map map;
  LV2_Worker_Schedule sched;
  LV2_Feature f_map;
  LV2_Feature f_work;
  const LV2_Feature* feats[3];
  LV2_Atom_Forge forge;
  float ctl[44];
  float out_l[128], out_r[128];
  float aux_l[4][128], aux_r[4][128];
  float mon[64]; /* ports 56..119 */
  uint8_t in_buf[4096];
  uint8_t notify_buf[16384];
  int connect_optional;
} Host;

static void host_init(Host* H, int connect_optional) {
  memset(H, 0, sizeof *H);
  H->desc = lv2_descriptor(0);
  assert(H->desc != NULL);
  H->map.handle = NULL;
  H->map.map = map_uri;
  H->sched.handle = &H->wc;
  H->sched.schedule_work = work_schedule;
  H->f_map.URI = LV2_URID__map;
  H->f_map.data = &H->map;
  H->f_work.URI = LV2_WORKER__schedule;
  H->f_work.data = &H->sched;
  H->feats[0] = &H->f_map;
  H->feats[1] = &H->f_work;
  H->feats[2] = NULL;
  H->connect_optional = connect_optional;

  H->h = H->desc->instantiate(H->desc, 48000.0, "/tmp", H->feats);
  assert(H->h != NULL);
  H->wc.h = H->h;
  H->wc.wi = (const LV2_Worker_Interface*)H->desc->extension_data(LV2_WORKER__interface);
  assert(H->wc.wi != NULL);
  lv2_atom_forge_init(&H->forge, &H->map);

  /* Defaults for control ports */
  H->ctl[1] = 100.0f; /* decay */
  H->ctl[3] = 80.0f;  /* level */
  H->ctl[9] = 75.0f;  /* vel */
  H->ctl[14] = 50.0f; /* swing */
  H->ctl[15] = 85.0f; /* master */
  H->ctl[20] = 100.0f;/* stereo_width */
  H->ctl[21] = 16.0f; /* pad_steps */
  H->ctl[22] = 1.0f;  /* pad_beg */
  H->ctl[23] = 1.5f;  /* lfo1 */
  H->ctl[24] = 4.0f;  /* lfo2 */
  H->ctl[27] = 36.0f; H->ctl[28] = 37.0f; H->ctl[29] = 38.0f; H->ctl[30] = 39.0f;
  H->ctl[33] = 20.0f; /* perf_reso */

  for (uint32_t i = 0; i < 44; i++) H->desc->connect_port(H->h, i, &H->ctl[i]);
  H->desc->connect_port(H->h, 44, H->in_buf);
  H->desc->connect_port(H->h, 45, H->out_l);
  H->desc->connect_port(H->h, 46, H->out_r);
  for (int a = 0; a < 4; a++) {
    H->desc->connect_port(H->h, (uint32_t)(47 + a * 2), H->aux_l[a]);
    H->desc->connect_port(H->h, (uint32_t)(48 + a * 2), H->aux_r[a]);
  }
  H->desc->connect_port(H->h, 55, H->notify_buf);
  for (uint32_t i = 0; i < 21; i++) H->desc->connect_port(H->h, 56 + i, &H->mon[i]);
  for (uint32_t i = 21; i < 64; i++) {
    H->desc->connect_port(H->h, 56 + i, connect_optional ? &H->mon[i] : NULL);
  }
  H->desc->activate(H->h);
}

static void host_reset_atoms(Host* H) {
  LV2_Atom_Sequence* in = (LV2_Atom_Sequence*)H->in_buf;
  in->atom.type = map_uri(NULL, LV2_ATOM__Sequence);
  in->atom.size = sizeof(LV2_Atom_Sequence_Body);
  in->body.unit = 0;
  in->body.pad = 0;
  LV2_Atom_Sequence* no = (LV2_Atom_Sequence*)H->notify_buf;
  no->atom.type = map_uri(NULL, LV2_ATOM__Sequence);
  no->atom.size = sizeof(H->notify_buf) - sizeof(LV2_Atom);
}

static void host_run_block(Host* H) {
  H->desc->run(H->h, 64);
  if (H->wc.has_resp) {
    H->wc.has_resp = 0;
    H->wc.wi->work_response(H->h, H->wc.resp_sz, H->wc.resp_buf);
    host_reset_atoms(H);
    H->desc->run(H->h, 64);
  }
}

static void host_patch_int(Host* H, const char* prop_uri, int32_t val) {
  lv2_atom_forge_set_buffer(&H->forge, H->in_buf, sizeof H->in_buf);
  LV2_Atom_Forge_Frame sf, of;
  lv2_atom_forge_sequence_head(&H->forge, &sf, 0);
  lv2_atom_forge_frame_time(&H->forge, 0);
  lv2_atom_forge_object(&H->forge, &of, 0, map_uri(NULL, LV2_PATCH__Set));
  lv2_atom_forge_key(&H->forge, map_uri(NULL, LV2_PATCH__property));
  lv2_atom_forge_urid(&H->forge, map_uri(NULL, prop_uri));
  lv2_atom_forge_key(&H->forge, map_uri(NULL, LV2_PATCH__value));
  lv2_atom_forge_int(&H->forge, val);
  lv2_atom_forge_pop(&H->forge, &of);
  lv2_atom_forge_pop(&H->forge, &sf);
  LV2_Atom_Sequence* no = (LV2_Atom_Sequence*)H->notify_buf;
  no->atom.type = map_uri(NULL, LV2_ATOM__Sequence);
  no->atom.size = sizeof(H->notify_buf) - sizeof(LV2_Atom);
  host_run_block(H);
}

static void host_patch_path(Host* H, const char* prop_uri, const char* path) {
  lv2_atom_forge_set_buffer(&H->forge, H->in_buf, sizeof H->in_buf);
  LV2_Atom_Forge_Frame sf, of;
  lv2_atom_forge_sequence_head(&H->forge, &sf, 0);
  lv2_atom_forge_frame_time(&H->forge, 0);
  lv2_atom_forge_object(&H->forge, &of, 0, map_uri(NULL, LV2_PATCH__Set));
  lv2_atom_forge_key(&H->forge, map_uri(NULL, LV2_PATCH__property));
  lv2_atom_forge_urid(&H->forge, map_uri(NULL, prop_uri));
  lv2_atom_forge_key(&H->forge, map_uri(NULL, LV2_PATCH__value));
  lv2_atom_forge_path(&H->forge, path, (uint32_t)strlen(path));
  lv2_atom_forge_pop(&H->forge, &of);
  lv2_atom_forge_pop(&H->forge, &sf);
  LV2_Atom_Sequence* no = (LV2_Atom_Sequence*)H->notify_buf;
  no->atom.type = map_uri(NULL, LV2_ATOM__Sequence);
  no->atom.size = sizeof(H->notify_buf) - sizeof(LV2_Atom);
  host_run_block(H);
}

static void read_page(Host* H, int page, uint8_t out[96], uint32_t* meta_out) {
  host_patch_int(H, "http://dmtry3.github.io/zynthian-eka/pads#view_page", page);
  int va = (int)lrintf(H->mon[21]);
  int vb = (int)lrintf(H->mon[22]);
  int rq = (int)lrintf(H->mon[23]);
  assert(va > 0 && va == vb);
  assert(rq == page);
  if (meta_out) *meta_out = (uint32_t)lrintf(H->mon[31]);
  for (int i = 0; i < 32; i++) {
    uint32_t w = (uint32_t)lrintf(H->mon[32 + i]);
    out[3 * i]     = (uint8_t)(w & 0xFFu);
    out[3 * i + 1] = (uint8_t)((w >> 8) & 0xFFu);
    out[3 * i + 2] = (uint8_t)((w >> 16) & 0xFFu);
  }
}

typedef struct {
  int saw_view_page;
  LV2_URID view_page_urid;
} StateCheck;

static LV2_State_Status check_store(LV2_State_Handle h, uint32_t key, const void* value,
                                    size_t size, uint32_t type, uint32_t flags) {
  (void)value; (void)size; (void)type; (void)flags;
  StateCheck* sc = (StateCheck*)h;
  if (key == sc->view_page_urid) sc->saw_view_page = 1;
  return LV2_STATE_SUCCESS;
}

static void dump_monitors_line(const Host* H) {
  static const char* const syms[64] = {
    "out_sel_pad", "out_seq_step", "out_seq_scene", "out_seq_pend",
    "out_pad_lvl1", "out_pad_lvl2", "out_pad_lvl3", "out_pad_lvl4",
    "out_pad_lvl5", "out_pad_lvl6", "out_pad_lvl7", "out_pad_lvl8",
    "out_pad_lvl9", "out_pad_lvl10", "out_pad_lvl11", "out_pad_lvl12",
    "out_pad_lvl13", "out_pad_lvl14", "out_pad_lvl15", "out_pad_lvl16",
    "out_pad_playhead",
    "out_view_a", "out_view_b", "out_view_req", "out_data_seq",
    "out_wave_seq", "out_hit_pack", "out_live_flags", "out_live_seq2",
    "out_bpm", "out_bar_phase", "out_view_meta",
    "out_view_d0", "out_view_d1", "out_view_d2", "out_view_d3",
    "out_view_d4", "out_view_d5", "out_view_d6", "out_view_d7",
    "out_view_d8", "out_view_d9", "out_view_d10", "out_view_d11",
    "out_view_d12", "out_view_d13", "out_view_d14", "out_view_d15",
    "out_view_d16", "out_view_d17", "out_view_d18", "out_view_d19",
    "out_view_d20", "out_view_d21", "out_view_d22", "out_view_d23",
    "out_view_d24", "out_view_d25", "out_view_d26", "out_view_d27",
    "out_view_d28", "out_view_d29", "out_view_d30", "out_view_d31"
  };
  for (int i = 0; i < 64; i++) {
    printf("%s%s=%f", i ? " " : "", syms[i], (double)H->mon[i]);
  }
  printf("\n");
  fflush(stdout);
}

int main(int argc, char** argv) {
  const char* wav_path = (argc > 1) ? argv[1] : "plugins/pads/samples/01_kick.wav";
  int pipe_mode = (argc > 2 && !strcmp(argv[2], "--pipe"));

  /* 1. Instantiate full host + legacy host (optional ports disconnected) */
  Host H1, H2;
  host_init(&H1, 1);
  host_init(&H2, 0);

  /* Ensure zero /dev/shm/eka_pads_* files exist */
  glob_t gl;
  memset(&gl, 0, sizeof gl);
  int gr = glob("/dev/shm/eka_pads_*", 0, NULL, &gl);
  assert(gr == GLOB_NOMATCH);
  globfree(&gl);

  /* Legacy host runs cleanly without optional ports */
  host_reset_atoms(&H2);
  host_run_block(&H2);
  H2.desc->cleanup(H2.h);

  /* 2. Load real sample via LV2 Worker on pad 0 */
  host_patch_path(&H1, "http://dmtry3.github.io/zynthian-eka/pads#sample1", wav_path);
  int err = 0;
  EpSample* ref = ep_sample_load(wav_path, 120.0, &err);
  assert(ref != NULL && err == EP_LOAD_OK && ref->npeaks == EP_PEAKS);

  /* Verify waveform pages 512..517 match worker-computed peaks byte-for-byte */
  uint8_t wbuf[6 * 96];
  uint32_t wmeta = 0;
  for (int sub = 0; sub < 6; sub++) {
    uint32_t m = 0;
    read_page(&H1, 512 + sub, wbuf + sub * 96, &m);
    assert(m > 0);
    if (sub == 0) wmeta = m;
    assert(m == wmeta);
  }
  assert(memcmp(wbuf, ref->peaks, EP_PEAKS * 2) == 0);
  ep_sample_free(ref);

  /* Unloaded pad 1 returns meta == 0 */
  uint8_t empty_pg[96];
  uint32_t emeta = 99;
  read_page(&H1, 512 + 6, empty_pg, &emeta);
  assert(emeta == 0);

  /* 3. Edit pad 0 & scene 0 and verify exact paged transfer */
  host_patch_int(&H1, "http://dmtry3.github.io/zynthian-eka/pads#sel_pad", 0);
  H1.ctl[0] = 5.0f; /* pitch = +5 st */
  host_reset_atoms(&H1);
  host_run_block(&H1);
  /* CMD_SET_VEL: op=1, scene=0, pad=0, step=2, vel=111 */
  int32_t cmd_vel = (1 << 20) | (0 << 17) | (0 << 13) | (2 << 8) | 111;
  host_patch_int(&H1, "http://dmtry3.github.io/zynthian-eka/pads#seq_cmd", cmd_vel);

  uint8_t pbuf[2 * 96];
  uint32_t pmeta0 = 0, pmeta1 = 0;
  read_page(&H1, 16, pbuf, &pmeta0);
  read_page(&H1, 17, pbuf + 96, &pmeta1);
  assert(pmeta0 > 0 && pmeta0 == pmeta1);
  EpPadParams got_pad;
  memcpy(&got_pad, pbuf, sizeof got_pad);
  assert(fabsf(got_pad.pitch - 5.0f) < 1e-4f);

  uint8_t sbuf[27 * 96];
  uint32_t smeta = 0;
  for (int sub = 0; sub < 27; sub++) {
    uint32_t m = 0;
    read_page(&H1, 64 + sub, sbuf + sub * 96, &m);
    if (sub == 0) smeta = m;
    assert(m == smeta);
  }
  EpScene got_sc;
  memcpy(&got_sc, sbuf, sizeof got_sc);
  assert(got_sc.steps[0][2].vel == 111);

  /* 4. Instance isolation */
  Host H3;
  host_init(&H3, 1);
  host_reset_atoms(&H3);
  host_run_block(&H3);
  uint8_t p3[2 * 96];
  read_page(&H3, 16, p3, NULL);
  read_page(&H3, 17, p3 + 96, NULL);
  EpPadParams got_p3;
  memcpy(&got_p3, p3, sizeof got_p3);
  assert(fabsf(got_p3.pitch - 0.0f) < 1e-4f);
  H3.desc->cleanup(H3.h);

  /* 5. Transient #view_page is excluded from LV2 State */
  const LV2_State_Interface* si = (const LV2_State_Interface*)H1.desc->extension_data(LV2_STATE__interface);
  assert(si != NULL);
  StateCheck sc = { 0, map_uri(NULL, "http://dmtry3.github.io/zynthian-eka/pads#view_page") };
  assert(si->save(H1.h, check_store, &sc, 0, NULL) == LV2_STATE_SUCCESS);
  assert(sc.saw_view_page == 0);

  /* 6. RT heap = 0 during run() + view_publish() + #view_page */
  host_reset_atoms(&H1);
  g_rt_allocs = 0;
  g_rt_section = 1;
  H1.desc->run(H1.h, 64);
  g_rt_section = 0;
  assert(g_rt_allocs == 0);

  if (pipe_mode) {
    /* Interactive pipe mode for check-pads-transport.py: read requested page ints, output %f monitor lines */
    host_patch_int(&H1, "http://dmtry3.github.io/zynthian-eka/pads#view_page", 0);
    dump_monitors_line(&H1);
    char line[64];
    while (fgets(line, sizeof line, stdin)) {
      if (line[0] == 'q') break;
      int pg = atoi(line);
      host_patch_int(&H1, "http://dmtry3.github.io/zynthian-eka/pads#view_page", pg);
      dump_monitors_line(&H1);
    }
  } else {
    printf("OK: Pads LV2 transport, worker peaks, optional ports, instance isolation, state exclusion, RT heap=0\n");
  }

  H1.desc->cleanup(H1.h);
  return 0;
}
