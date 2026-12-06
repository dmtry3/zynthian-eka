/* Eka Roll engine tests: Undo/Redo touch bounce, zynseq beat sync (zbeat port).
   Build and run: make test (or gcc ... test/test_transport.c, see Makefile). */
#include "../plugins/roll/src/eka_roll.c"
#include <lv2/atom/forge.h>

static int rt, heap_calls;
void* __real_malloc(size_t); void* __real_calloc(size_t,size_t); void* __real_realloc(void*,size_t); void __real_free(void*);
void* __wrap_malloc(size_t n) { if(rt) heap_calls++; return __real_malloc(n); }
void* __wrap_calloc(size_t n,size_t z) { if(rt) heap_calls++; return __real_calloc(n,z); }
void* __wrap_realloc(void* p,size_t n) { if(rt) heap_calls++; return __real_realloc(p,n); }
void __wrap_free(void* p) { if(rt) heap_calls++; __real_free(p); }
static char uris[512][128];
static int nuris;
static LV2_URID map_uri(LV2_URID_Map_Handle h, const char* uri) {
  (void)h;
  for (int i = 0; i < nuris; i++) if (!strcmp(uris[i], uri)) return (LV2_URID)(i + 1);
  snprintf(uris[nuris], sizeof uris[0], "%s", uri);
  return (LV2_URID)(++nuris);
}

#define SR 48000.0
#define BLOCK 256
static LV2_URID_Map map = { NULL, map_uri };
static float ctl[N_IN], outv[N_OUT], lvel = 100.0f;
static int qmask_ui = 255;           /* test fixture command state */
static uint8_t inbuf[4096], outbuf[65536];
static LV2_Atom_Forge forge;
static LV2_Atom_Forge_Frame seq_frame;
static Looper* L;
static int fails, force_fresh_version=1, unexpected_state_keys;

static void check(const char* name, int ok) {
  printf("%s: %s\n", ok ? "PASS" : "FAIL", name);
  if (!ok) fails++;
}

static void begin_block(void) {
  lv2_atom_forge_set_buffer(&forge, inbuf, sizeof inbuf);
  lv2_atom_forge_sequence_head(&forge, &seq_frame, 0);
}

/* time:Position as jalv sends it (bar 0-based, barBeat 0-based) */
static void position(float speed, long bar, float bar_beat) {
  LV2_Atom_Forge_Frame f;
  lv2_atom_forge_frame_time(&forge, 0);
  lv2_atom_forge_object(&forge, &f, 0, L->time_Position);
  lv2_atom_forge_key(&forge, L->time_speed); lv2_atom_forge_float(&forge, speed);
  lv2_atom_forge_key(&forge, L->time_barBeat); lv2_atom_forge_float(&forge, bar_beat);
  lv2_atom_forge_key(&forge, L->time_bar); lv2_atom_forge_long(&forge, bar);
  lv2_atom_forge_key(&forge, L->time_bpm); lv2_atom_forge_float(&forge, 120.0f);
  lv2_atom_forge_key(&forge, L->time_bpb); lv2_atom_forge_float(&forge, 4.0f);
  lv2_atom_forge_pop(&forge, &f);
}

static WorkRequest queued; static int have_work;
static LV2_Worker_Status schedule_work(LV2_Worker_Schedule_Handle h,uint32_t n,const void* bytes) {
  (void)h; if(n!=sizeof queued || have_work) return LV2_WORKER_ERR_NO_SPACE;
  memcpy(&queued,bytes,n); have_work=1; return LV2_WORKER_SUCCESS;
}
static LV2_Worker_Schedule schedule={NULL,schedule_work};
static void wait_worker(void) { if(have_work) { WorkRequest task=queued; have_work=0; work(L,NULL,NULL,sizeof task,&task); } }
/* patch:Set of the sslot parameter, as jalv sends it when Zynthian sets the parameter */
static void patch_set_slot(int slot) {
  LV2_Atom_Forge_Frame f;
  lv2_atom_forge_frame_time(&forge, 0);
  lv2_atom_forge_object(&forge, &f, 0, L->patch_Set);
  lv2_atom_forge_key(&forge, L->patch_property); lv2_atom_forge_urid(&forge, L->par_sslot);
  lv2_atom_forge_key(&forge, L->patch_value); lv2_atom_forge_float(&forge, (float)slot);
  lv2_atom_forge_pop(&forge, &f);
}

static void end_block_run(void) {
  lv2_atom_forge_pop(&forge, &seq_frame);
  L->uiin->qmask = qmask_ui; L->uiin->magic = UIIN_MAGIC; L->ui_fields |= 1;
  if(force_fresh_version) { update_source_version(L); L->ui_version=L->source_version; }
  LV2_Atom_Sequence* out = (LV2_Atom_Sequence*)outbuf;
  out->atom.size = sizeof outbuf - sizeof(LV2_Atom);
  rt=1; run(L, BLOCK); rt=0;
  wait_worker();
}

static void run_secs(double s) {
  for (int i = 0; i < (int)(s * SR / BLOCK); i++) { begin_block(); end_block_run(); }
}

static void connect_all(void) {
  lv2_atom_forge_init(&forge, &map);
  connect_port(L, 0, inbuf);
  connect_port(L, 1, outbuf);
  for (int i = 0; i < N_IN; i++) connect_port(L, 2 + i, &ctl[i]);
  for (int i = 0; i < N_OUT; i++) connect_port(L, OUT_BASE + i, &outv[i]);
  connect_port(L, P_LVEL, &lvel);
}


/* a 1-bar loop with two layers, playing */
static void make_loop(void) {
  L->loop_len = 4 * PPQN; L->loop_anchor = 0; L->nlayers = 2;
  hist_clear(L);
  push(L, L->und, &L->nund, (HEnt){ H_LAYER, 0, -1 });          /* layer 2 was an overdub */
  for (int i = 0; i < 2; i++) {
    L->layers[i].n = 1;
    L->layers[i].ev[0] = (Ev){ .tick = 0, .dur = 100, .st = 0x90, .d1 = 60 + i, .d2 = 100 };
  }
  L->state = ST_PLAY;
}

typedef struct {
  uint8_t loop_buf[65536]; size_t loop_sz; uint32_t loop_type;
  int32_t sslot; int has_sslot;
  int32_t sync, grid, rec_trig; int has_sync, has_grid, has_rec_trig;
} MockState;

static LV2_State_Status mock_store(LV2_State_Handle h, uint32_t key, const void* val,
                                   size_t sz, uint32_t type, uint32_t flags) {
  (void)flags;
  MockState* m = (MockState*)h;
  if (key == L->st_loop && sz <= sizeof m->loop_buf) {
    memcpy(m->loop_buf, val, sz); m->loop_sz = sz; m->loop_type = type;
    return LV2_STATE_SUCCESS;
  }
  if (key == L->par_sslot && sz >= 4) {
    m->sslot = *(const int32_t*)val; m->has_sslot = 1;
    return LV2_STATE_SUCCESS;
  }
  if (key == L->par_sync && sz >= 4) { m->sync = *(const int32_t*)val; m->has_sync = 1; return LV2_STATE_SUCCESS; }
  if (key == L->par_grid && sz >= 4) { m->grid = *(const int32_t*)val; m->has_grid = 1; return LV2_STATE_SUCCESS; }
  if (key == L->par_rec_trig && sz >= 4) { m->rec_trig = *(const int32_t*)val; m->has_rec_trig = 1; return LV2_STATE_SUCCESS; }
  unexpected_state_keys++;
  return LV2_STATE_SUCCESS;
}

static const void* mock_retrieve(LV2_State_Handle h, uint32_t key, size_t* sz,
                                 uint32_t* type, uint32_t* flags) {
  MockState* m = (MockState*)h;
  if (flags) *flags = LV2_STATE_IS_POD | LV2_STATE_IS_PORTABLE;
  if (key == L->st_loop && m->loop_sz > 0) {
    if (sz) *sz = m->loop_sz;
    if (type) *type = m->loop_type;
    return m->loop_buf;
  }
  if (key == L->par_sslot && m->has_sslot) {
    if (sz) *sz = sizeof m->sslot;
    if (type) *type = L->atom_Int;
    return &m->sslot;
  }
  if (key == L->par_sync && m->has_sync) { if (sz) *sz = 4; if (type) *type = L->atom_Int; return &m->sync; }
  if (key == L->par_grid && m->has_grid) { if (sz) *sz = 4; if (type) *type = L->atom_Int; return &m->grid; }
  if (key == L->par_rec_trig && m->has_rec_trig) { if (sz) *sz = 4; if (type) *type = L->atom_Int; return &m->rec_trig; }
  return NULL;
}

static float packet[53], native_shift;
static void set_patch(LV2_URID property,int32_t value) {
  _Alignas(8) uint8_t bytes[128]; LV2_Atom_Forge f; LV2_Atom_Forge_Frame frame;
  lv2_atom_forge_init(&f,&map); lv2_atom_forge_set_buffer(&f,bytes,sizeof bytes);
  lv2_atom_forge_object(&f,&frame,0,L->patch_Set);
  lv2_atom_forge_key(&f,L->patch_property); lv2_atom_forge_urid(&f,property);
  lv2_atom_forge_key(&f,L->patch_value); lv2_atom_forge_int(&f,value);
  lv2_atom_forge_pop(&f,&frame); rt=1; handle_patch_set(L,(LV2_Atom_Object*)bytes); rt=0;
}
static int serve(void) {
  for(int i=0;i<53;++i) connect_port(L,48+i,packet+i);
  make_loop();
  for(int layer=0;layer<2;++layer) {
    L->layers[layer].n=97;
    for(int i=0;i<97;++i) L->layers[layer].ev[i]=(Ev){(uint32_t)(i*37),(uint32_t)(60+i),0x92,(uint8_t)(48+i%24),(uint8_t)(80+i%30),0};
  }
  L->ncc=3;
  for(int i=0;i<3;++i) L->cc[i]=(Ev){(uint32_t)(i*240),0,0xB2,74,(uint8_t)(20+i*20),0};
  L->viz_dirty=1;
  int command;
  while(scanf("%d",&command)==1) {
    if(command==-1000001) ccout_note(L,2,74,99);
    else if(command==-1000002) { L->layers[0].ev[0].d1=72; L->viz_dirty=1; }
    else if(command==-1000003) { run_cmd(L,C_EXPORT); wait_worker(); }
    else set_patch(L->view_page_urid,command);
    if(L->viz_dirty) { L->source_version=L->source_version%16777215u+1; L->viz_dirty=0; }
    publish_view(L);
    for(int i=0;i<53;++i) printf("%f%c",packet[i],i==52?'\n':' ');
    fflush(stdout);
  }
  cleanup(L); return 0;
}

int main(int argc, char** argv) {
  const LV2_Feature fmap = { LV2_URID__map, &map };
  const LV2_Feature fwork={LV2_WORKER__schedule,&schedule};
  const LV2_Feature* feats[] = { &fmap,&fwork, NULL };
  L = (Looper*)instantiate(&desc, SR, "/tmp", feats);
  if (!L) { printf("FAIL: instantiate\n"); return 1; }
  connect_all();
  ctl[I_LAYER] = 1; ctl[I_LAUNCH] = 2; ctl[I_QSTR] = 100; ctl[I_QTARGET] = 2; ctl[I_ELAYER] = 1;
  ctl[I_SLOT] = 1; ctl[I_QMASK] = 255;
  if(argc>1 && !strcmp(argv[1],"--serve")) return serve();

  /* transport rolls from bar 0 */
  begin_block(); position(1, 0, 0); end_block_run();
  run_secs(0.5);
  check("transport rolling", outv[O_RUN] == 1.0f);

  /* ---- Undo/Redo knob gesture: turned and back = Undo, left 0.5 s = Redo ---- */
  make_loop();
  run_cmd(L, C_HALF); run_cmd(L, C_DOUBLE);                       /* two edits to undo */
  ctl[C_UNDO] = 1; run_secs(0.1);
  check("knob turned: nothing yet", L->nund == 3);
  ctl[C_UNDO] = 0; run_secs(0.05);
  check("turned and back: Undo (Double)", L->nund == 2 && L->msg_code == 30 + E_DOUBLE);
  ctl[C_UNDO] = 1; run_secs(0.03); ctl[C_UNDO] = 0; run_secs(0.05);
  check("a bounce right after is ignored", L->nund == 2);
  run_secs(0.4);
  ctl[C_UNDO] = 1; run_secs(0.45);
  check("held 0.45 s: nothing yet", L->nred == 1);
  run_secs(0.1);
  check("held 0.5 s: Redo (Double)", L->nred == 0 && L->msg_code == 40 + E_DOUBLE);
  run_secs(0.5);
  ctl[C_UNDO] = 0; run_secs(0.05);
  check("turning back after the Redo does nothing", L->nund == 3);
  run_secs(0.4);
  ctl[C_UNDO] = 1; ctl[C_PLAY] = 1; run_secs(0.7);    /* two ports at once = snapshot restore */
  check("undo set by a snapshot restore is not a gesture", L->nund == 3 && L->state == ST_PLAY);
  ctl[C_UNDO] = 0; ctl[C_PLAY] = 0; run_secs(0.9);
  L->uiin->redo++; run_secs(0.05);
  check("private redo counter reaches the engine", L->msg_code == 26);

  /* ---- Undo/Redo scenarios ---- */
#define UNDO() do { run_secs(0.35); run_cmd(L, C_UNDO); } while (0)
#define REDO() do { run_secs(0.35); run_cmd(L, C_REDO); } while (0)
  make_loop();
  L->layers[0].ev[0].tick = 37; L->layers[1].ev[0].tick = 517;
  ctl[I_QGRID] = 3; qmask_ui = 255; run_secs(0.02);
  run_cmd(L, C_QAPPLY);
  check("quantize: both layers on the grid", L->layers[0].ev[0].tick == 0 && L->layers[1].ev[0].tick == 480);
  UNDO();
  check("undo quantize: notes back, message 'Undo: Quantize'",
        L->layers[0].ev[0].tick == 37 && L->layers[1].ev[0].tick == 517 && L->msg_code == 30 + E_QUANT);
  REDO();
  check("redo quantize: on the grid again, 'Redo: Quantize'",
        L->layers[0].ev[0].tick == 0 && L->layers[1].ev[0].tick == 480 && L->msg_code == 40 + E_QUANT);
  UNDO();
  check("undo it again", L->layers[0].ev[0].tick == 37 && L->layers[1].ev[0].tick == 517);
  UNDO();
  check("next undo hides overdub layer 2 ('Undo: layer 2')", L->nlayers == 1 && L->msg_code == 52);
  UNDO();
  check("nothing more to undo (the first layer stays)", L->nlayers == 1 && L->msg_code == 25);
  REDO();
  check("redo: layer 2 back ('Redo: layer 2')", L->nlayers == 2 && L->msg_code == 62 && L->layers[1].ev[0].tick == 517);
  REDO();
  check("redo: quantize again", L->layers[0].ev[0].tick == 0 && L->layers[1].ev[0].tick == 480 && L->msg_code == 40);
  REDO();
  check("nothing more to redo", L->msg_code == 26);

  /* a new edit forgets what could be redone */
  UNDO();
  run_cmd(L, C_HALF);
  REDO();
  check("after a new edit, Redo has nothing", L->msg_code == 26);
  UNDO();
  check("undo Half", L->loop_len == 4 * PPQN && L->msg_code == 30 + E_HALF);

  /* overdub: undo while recording drops the take, redo brings it back */
  run_cmd(L, C_REC);
  check("overdub started (layer 3)", L->state == ST_OVERDUB && L->nlayers == 3);
  L->layers[2].n = 1; L->layers[2].ev[0] = (Ev){ .tick = 960, .dur = 100, .st = 0x90, .d1 = 70, .d2 = 90 };
  UNDO();
  check("undo during overdub: take dropped, playing ('Undo: overdub')",
        L->state == ST_PLAY && L->nlayers == 2 && L->msg_code == 20);
  REDO();
  check("redo: the take is back as layer 3", L->nlayers == 3 && L->layers[2].n == 1 && L->msg_code == 63);
  UNDO();
  check("undo: layer 3 hidden again", L->nlayers == 2 && L->msg_code == 53);
  run_cmd(L, C_REC); run_cmd(L, C_REC);                 /* empty overdub: not kept, not in the history */
  REDO();
  check("a new (empty) overdub forgets the hidden layer", L->nlayers == 2 && L->msg_code == 26);

  /* an edit after hiding a layer: undo the edit keeps the hidden layer for redo */
  run_cmd(L, C_REC); L->layers[2].n = 1; run_cmd(L, C_REC);      /* overdub layer 3 with one note */
  UNDO();                                                         /* hide layer 3 */
  ctl[I_TRANSP] = 5; ctl[I_ELAYER] = 1; run_secs(0.02);
  run_cmd(L, C_EAPPLY);
  check("transpose is an edit", L->layers[0].transp == 5);
  UNDO();
  check("undo transpose", L->layers[0].transp == 0 && L->msg_code == 30 + E_TRANSP);
  REDO();
  check("redo transpose", L->layers[0].transp == 5 && L->msg_code == 40 + E_TRANSP);
  ctl[I_TRANSP] = 0;

  /* mutes are not undone */
  L->layers[0].muted = 1;
  UNDO();
  check("undo of an edit keeps the current mute", L->layers[0].muted == 1 && L->layers[0].transp == 0);
  L->layers[0].muted = 0;

  /* many edits: the oldest are forgotten, the newest undo and redo fine */
  make_loop();
  for (int k = 0; k < 12; k++) run_cmd(L, (k & 1) ? C_DOUBLE : C_HALF);
  int undone = 0;
  for (int k = 0; k < 14; k++) { UNDO(); if (L->msg_code == 30 + E_HALF || L->msg_code == 30 + E_DOUBLE) undone++; }
  /* edits alternate Half / Double: after undoing k of 12 the loop is as after edit 12 - k */
  check("12 edits: at least 6 can be undone, back to the right state",
        undone >= 6 && L->loop_len == (((12 - undone) & 1) ? 2 * PPQN : 4 * PPQN));
  int redone = 0;
  for (int k = 0; k < 14; k++) { REDO(); if (L->msg_code >= 40 && L->msg_code < 44) redone++; }
  check("and redone the same number of times", redone == undone);

  /* CC recorded in an overdub pass are part of the history */
#define ADD_CC(t, v) do { L->cc[L->ncc++] = (Ev){ .tick = (t), .dur = 0, .st = 0xB0, .d1 = 74, .d2 = (v) }; } while (0)
  make_loop();
  L->layers[0].ev[0].tick = 37; L->layers[1].ev[0].tick = 517; L->ncc = 0;
  run_cmd(L, C_QAPPLY);
  run_cmd(L, C_REC);                                    /* overdub pass with only CC */
  ADD_CC(100, 10); ADD_CC(900, 90);
  run_cmd(L, C_REC);
  check("CC-only pass: no empty layer, CC kept", L->nlayers == 2 && L->ncc == 2);
  UNDO();
  check("undo: the CC pass goes ('Undo: CC'), quantize stays",
        L->ncc == 0 && L->msg_code == 30 + E_CC && L->layers[0].ev[0].tick == 0);
  UNDO();
  check("undo: then the quantize", L->layers[0].ev[0].tick == 37 && L->msg_code == 30 + E_QUANT && L->ncc == 0);
  REDO();
  check("redo: quantize", L->layers[0].ev[0].tick == 0 && L->ncc == 0);
  REDO();
  check("redo: the CC pass ('Redo: CC')", L->ncc == 2 && L->cc[1].d2 == 90 && L->msg_code == 40 + E_CC);

  run_cmd(L, C_REC);                                    /* overdub pass with notes and CC */
  L->layers[2].n = 1; L->layers[2].ev[0] = (Ev){ .tick = 960, .dur = 100, .st = 0x90, .d1 = 72, .d2 = 90 };
  ADD_CC(1500, 50);
  run_cmd(L, C_REC);
  UNDO();
  check("undo of a layer also removes the CC of its pass", L->nlayers == 2 && L->ncc == 2 && L->msg_code == 53);
  REDO();
  check("redo brings both back", L->nlayers == 3 && L->ncc == 3);
  run_cmd(L, C_REC);
  ADD_CC(2000, 60);
  UNDO();
  check("undo during an overdub drops its CC too", L->state == ST_PLAY && L->nlayers == 3 && L->ncc == 3);
  REDO();
  check("redo: that pass back with its CC", L->nlayers == 4 && L->ncc == 4);

  /* delete layer and clear are undoable / redoable */
  make_loop(); run_cmd(L, C_HALF);
  L->state = ST_PLAY; ctl[I_LAYER] = 1;
  run_cmd(L, C_LDEL); run_cmd(L, C_LDEL);
  check("layer 1 deleted (1 layer left)", L->nlayers == 1 && L->layers[0].ev[0].d1 == 61);
  UNDO();
  check("undo layer delete brings layer 1 back", L->nlayers == 2 && L->layers[0].ev[0].d1 == 60 && L->msg_code == 30 + E_LDEL);
  REDO();
  check("redo layer delete removes it again", L->nlayers == 1 && L->msg_code == 40 + E_LDEL);
  run_cmd(L, C_CLEAR); run_cmd(L, C_CLEAR);
  check("clear empties the loop", L->state == ST_EMPTY && L->nlayers == 0 && L->msg_code == 24);
  UNDO();
  check("undo clear restores loop and resumes play", L->state == ST_PLAY && L->nlayers == 1 && L->msg_code == 30 + E_CLEAR);
  REDO();
  check("redo clear empties it again", L->state == ST_EMPTY && L->nlayers == 0 && L->msg_code == 40 + E_CLEAR);

  /* changing selected layer cancels pending delete confirm */
  make_loop();
  ctl[I_LAYER] = 1; run_secs(0.05);
  run_cmd(L, C_LDEL);
  check("first L Delete arms confirm=2", L->confirm == 2);
  ctl[I_LAYER] = 2; run_secs(0.05);
  check("changing layer cancels delete confirm", L->confirm == 0);
  ctl[I_LAYER] = 1; run_secs(0.05);

  /* max 8 layers message on overdub */
  make_loop();
  L->nlayers = MAX_LAYERS;
  run_cmd(L, C_REC);
  check("overdub at max 8 layers posts msg 27", L->state == ST_PLAY && L->msg_code == 27);

  /* tap-mute via UiIn */
  make_loop();
  L->uiin->lmute_layer = 1; L->uiin->lmute++;
  begin_block(); end_block_run();
  check("uiin lmute toggles layer 2 mute on", L->layers[1].muted == 1);
  L->uiin->lmute++;
  begin_block(); end_block_run();
  check("uiin lmute toggles layer 2 mute off", L->layers[1].muted == 0);

  /* Layer Vel % and CC mute / delete with Undo */
  make_loop();
  ctl[I_LAYER] = 1; lvel = 100.0f; run_secs(0.05);
  lvel = 50.0f; run_secs(0.05);
  check("lvel sets layer 1 vel to 50%", L->layers[0].vel == 50 && L->layers[1].vel == 100);
  ctl[I_LAYER] = 2; lvel = 150.0f; run_secs(0.05);
  check("switching layer with simultaneous lvel change does not overwrite layer 2", L->layers[1].vel == 100);
  lvel = 140.0f; run_secs(0.05);
  check("turning lvel on layer 2 sets layer 2 vel to 140%", L->layers[1].vel == 140);
  ctl[I_LAYER] = 1; lvel = 100.0f; run_secs(0.05);

  L->ncc = 0;
  ADD_CC(100, 64); ADD_CC(500, 100);
  L->uiin->lmute_layer = 8; L->uiin->lmute++;
  begin_block(); end_block_run();
  check("uiin lmute=8 mutes CC lane and sets mute bit 8", L->cc_muted == 1 && (((int)outv[O_MUTE] >> 8) & 1));
  L->uiin->cc_sel = 1;
  run_cmd(L, C_LMUTE);
  check("C_LMUTE with cc_sel unmutes CC lane", L->cc_muted == 0);
  run_cmd(L, C_LDEL);
  check("first C_LDEL with cc_sel arms confirm=4", L->confirm == 4 && L->ncc == 2);
  run_cmd(L, C_LDEL);
  check("second C_LDEL with cc_sel clears CC lane", L->ncc == 0 && L->msg_code == 28);
  UNDO();
  check("undo CC clear restores CC lane", L->ncc == 2 && L->msg_code == 30 + E_CC_CLEAR);
  REDO();
  check("redo CC clear removes CC lane again", L->ncc == 0 && L->msg_code == 40 + E_CC_CLEAR);
  L->uiin->cc_sel = 0;

  /* ---- Quantize: only the layers in qmask (the device log had qmask = 253: layer 1 on, layer 2 off) ---- */
  make_loop();
  L->layers[0].ev[0].tick = 37; L->layers[1].ev[0].tick = 517;          /* both off the 1/16 grid */
  hist_clear(L);
  ctl[I_QGRID] = 3; qmask_ui = 253; run_secs(0.05);
  ctl[C_QAPPLY] = 1; run_secs(0.05);
  check("quantize qmask 253: layer 1 moved, layer 2 untouched",
        L->layers[0].ev[0].tick == 0 && L->layers[1].ev[0].tick == 517);
  ctl[C_QAPPLY] = 0; run_secs(0.05);
  qmask_ui = 255; ctl[I_QGRID] = 0;

  /* ---- Triplet grids, Swing, and Auto-Quantize on record / overdub ---- */
  make_loop();
  L->layers[0].ev[0].tick = 310; L->layers[0].ev[0].dur = 100;
  ctl[I_QGRID] = 5; ctl[I_QSTR] = 100; ctl[I_QTARGET] = 0; L->uiin->qswing = 50;
  run_cmd(L, C_QAPPLY);
  check("quantize 1/8T snaps 310 -> 320", L->layers[0].ev[0].tick == 320);

  make_loop();
  L->layers[0].ev[0].tick = 260; L->layers[0].ev[0].dur = 100;
  ctl[I_QGRID] = 3; ctl[I_QSTR] = 100; ctl[I_QTARGET] = 0; L->uiin->qswing = 67;
  run_cmd(L, C_QAPPLY);
  check("quantize 1/16 with 67% swing snaps odd step 260 -> 322", L->layers[0].ev[0].tick == 322);
  L->uiin->qswing = 50;

  /* Auto-quantize on overdub note close */
  make_loop();
  ctl[I_QGRID] = 3; ctl[I_QSTR] = 100; ctl[I_QTARGET] = 0;
  run_cmd(L, C_REC);                                   /* enter OVERDUB (layer 3) */
  L->clk = L->loop_anchor + 255;
  rec_note_on(L, 0, 64, 100);
  L->clk = L->loop_anchor + 400;
  close_note(L, 0, 64);
  check("auto-quantize on overdub snaps 255 -> 240", L->layers[2].ev[0].tick == 240);
  run_cmd(L, C_REC);                                   /* exit OVERDUB */
  ctl[I_QGRID] = 0; ctl[I_QTARGET] = 2;

  /* Common JACK/LV2 transport works without a widget or any sequencer heartbeat. */
  begin_block(); position(1,0,0); end_block_run(); run_secs(.3);
  const double before=L->clk;
  run_secs(1);
  check("JACK rolls without UI or scene heartbeat", outv[O_RUN]==1 && L->clk>before);
  begin_block(); position(0,0,0); end_block_run(); run_secs(.2);
  const double stopped=L->clk; run_secs(.5);
  check("actual JACK stop freezes the loop",outv[O_RUN]==0 && L->clk==stopped && !L->noffs);
  begin_block(); position(1,2,0); end_block_run(); run_secs(.01);
  check("JACK restart anchors the loop at bar start",outv[O_RUN]==1 && fabs(L->loop_anchor-8*PPQN)<1);

  /* ---- Edit page: Shift (ticks from the widget) + Apply, note delete by touch ---- */
  cleanup(L);
  L = (Looper*)instantiate(&desc, SR, "/tmp", feats);
  connect_all();
  begin_block(); position(1, 0, 0); end_block_run();
  run_secs(0.2);
  make_loop();
  ctl[I_ELAYER] = 1; ctl[I_TRANSP] = 0;
  L->uiin->shift = 3 * 240;                                       /* 3/16 later */
  run_cmd(L, C_EAPPLY);
  check("shift: layer 1 moved 3/16 later", L->layers[0].ev[0].tick == 720 && L->layers[1].ev[0].tick == 0 &&
        L->msg_code == 21);
  L->uiin->shift = -960;                                          /* a quarter earlier: wraps to the loop end */
  run_cmd(L, C_EAPPLY);
  check("shift: earlier than the start wraps to the end", L->layers[0].ev[0].tick == 4 * PPQN - 240);
  run_cmd(L, C_UNDO);
  check("undo shift", L->layers[0].ev[0].tick == 720 && L->msg_code == 30 + E_SHIFT);
  run_cmd(L, C_REDO);
  check("redo shift", L->layers[0].ev[0].tick == 4 * PPQN - 240 && L->msg_code == 40 + E_SHIFT);
  L->uiin->shift = 240; ctl[I_TRANSP] = 2;
  run_cmd(L, C_EAPPLY);
  check("shift + transpose in one Apply", L->layers[0].ev[0].tick == 0 && L->layers[0].transp == 2 &&
        L->msg_code == 22);
  run_cmd(L, C_UNDO);
  check("one undo takes back both", L->layers[0].ev[0].tick == 4 * PPQN - 240 && L->layers[0].transp == 0);
  L->uiin->shift = 0; ctl[I_TRANSP] = 0;
  run_cmd(L, C_EAPPLY);
  check("nothing to apply", L->msg_code == 18);
  L->state = ST_OVERDUB; L->uiin->shift = 240;
  run_cmd(L, C_EAPPLY);
  check("no shift while overdubbing", L->msg_code == 10 && L->layers[0].ev[0].tick == 4 * PPQN - 240);
  L->state = ST_PLAY; L->uiin->shift = 0;

  make_loop();
  L->layers[0].n = 2;
  L->layers[0].ev[1] = (Ev){ .tick = 960, .dur = 100, .st = 0x90, .d1 = 64, .d2 = 100 };
  L->uiin->ndel_layer = 0; L->uiin->ndel_tick = 960; L->uiin->ndel_pitch = 64; L->uiin->ndel++;
  begin_block(); end_block_run();
  check("tap deletes the note", L->layers[0].n == 1 && L->layers[0].ev[0].d1 == 60 && L->msg_code == 23);
  L->uiin->ndel_tick = 480; L->uiin->ndel++;
  begin_block(); end_block_run();
  check("tap on a note that isn't there: nothing", L->layers[0].n == 1 && L->msg_code == 10);
  run_cmd(L, C_UNDO);
  check("undo note delete", L->layers[0].n == 2 && L->msg_code == 30 + E_NDEL);
  begin_block(); end_block_run();
  check("no repeat without a new tap", L->layers[0].n == 2);

  /* ---- Edit page: tap empty cell to add note + Reverse layer (both undoable) ---- */
  make_loop();
  L->layers[0].ev[0] = (Ev){ .tick = 0, .dur = 480, .st = 0x90, .d1 = 60, .d2 = 100 };
  L->uiin->nadd_layer = 0; L->uiin->nadd_tick = 480; L->uiin->nadd_dur = 240; L->uiin->nadd_pitch = 67;
  L->uiin->nadd++;
  begin_block(); end_block_run();
  check("uiin nadd adds note to layer 1", L->layers[0].n == 2 && L->layers[0].ev[1].tick == 480 &&
        L->layers[0].ev[1].d1 == 67 && L->msg_code == 29);
  run_cmd(L, C_UNDO);
  check("undo note add removes it (msg 70)", L->layers[0].n == 1 && L->msg_code == 70);
  run_cmd(L, C_REDO);
  check("redo note add restores it (msg 80)", L->layers[0].n == 2 && L->msg_code == 80);

  L->uiin->lrev_layer = 0; L->uiin->lrev++;
  begin_block(); end_block_run();
  check("uiin lrev reverses layer 1 (0+480 -> 3360, 480+240 -> 3120)",
        L->layers[0].ev[0].tick == 3360 && L->layers[0].ev[1].tick == 3120 && L->msg_code == 69);
  L->uiin->lrev++;
  begin_block(); end_block_run();
  check("second lrev is exact involution (back to 0 and 480)",
        L->layers[0].ev[0].tick == 0 && L->layers[0].ev[1].tick == 480);
  run_cmd(L, C_UNDO);
  check("undo reverse (msg 71)", L->layers[0].ev[0].tick == 3360 && L->msg_code == 71);
  run_cmd(L, C_REDO);
  check("redo reverse (msg 81)", L->layers[0].ev[0].tick == 0 && L->msg_code == 81);

  /* ---- slot selected by touch (LV2 parameter sslot): save, and load on a snapshot restore ---- */
  char dir[] = "/tmp/eka_roll_testXXXXXX";
  if (!mkdtemp(dir)) { printf("FAIL: mkdtemp\n"); return 1; }
  snprintf(L->dir, sizeof L->dir, "%s", dir);
  run_cmd(L, C_SAVE);
  check("save without a selected slot: asks for one", L->msg_code == 12);
  begin_block(); patch_set_slot(3); end_block_run();
  check("sslot parameter selects slot 3", L->sel_slot == 3);
  run_cmd(L, C_SAVE);
  wait_worker();
  run_secs(0.1);
  check("saved to slot 3", (atomic_load(&L->slot_mask) & 4) && L->msg_code == 1);

  cleanup(L);
  L = (Looper*)instantiate(&desc, SR, "/tmp", feats);
  connect_all();
  snprintf(L->dir, sizeof L->dir, "%s", dir);
  worker_request(L, 4, 0);
  wait_worker();
  begin_block(); position(1, 0, 0); end_block_run();
  run_secs(0.3);
  ctl[I_QGRID] = 2; ctl[I_QSTR] = 50;                            /* snapshot restore: a burst of values... */
  run_secs(0.2);
  begin_block(); patch_set_slot(3); end_block_run();             /* ...then the slot parameter */
  wait_worker();
  run_secs(2.5);
  check("snapshot restore loads the selected slot", L->state == ST_PLAY && L->nlayers == 2);
  {
    char p[320];
    slot_path(L, 3, p, sizeof p); remove(p); rmdir(dir);
  }

  /* ---- LV2 State save / restore (Zynthian snapshot persistence) ---- */
  {
    const LV2_State_Interface* si = (const LV2_State_Interface*)extension_data(LV2_STATE__interface);
    check("extension_data exposes LV2_State_Interface", si != NULL && si->save != NULL && si->restore != NULL);
    make_loop();
    L->layers[0].transp = 3; L->layers[0].vel = 75; L->layers[1].muted = 1; L->layers[1].vel = 150;
    L->ncc = 0; ADD_CC(240, 88); L->cc_muted = 1; L->sel_slot = 5;
    MockState ms; memset(&ms, 0, sizeof ms);
    LV2_State_Status st = si->save(L, mock_store, &ms, 0, NULL);
    check("state_save stores loop chunk and sslot", st == LV2_STATE_SUCCESS && ms.loop_sz > 12 && ms.has_sslot && ms.sslot == 5);

    cleanup(L);
    L = (Looper*)instantiate(&desc, SR, "/tmp", feats);
    connect_all();
    st = si->restore(L, mock_retrieve, &ms, 0, NULL);
    begin_block(); end_block_run();
    check("state_restore restores layers, vel, transp, mutes, CC and autoloaded",
          st == LV2_STATE_SUCCESS && L->state == ST_PLAY && L->nlayers == 2 && L->loop_len == 4 * PPQN &&
          L->layers[0].transp == 3 && L->layers[0].vel == 75 && L->layers[1].muted == 1 && L->layers[1].vel == 150 &&
          L->ncc == 1 && L->cc[0].d2 == 88 && L->cc_muted == 1 && L->sel_slot == 5 && L->autoloaded == 1);

    /* saving empty state and restoring clears loop */
    do_clear(L);
    memset(&ms, 0, sizeof ms);
    st = si->save(L, mock_store, &ms, 0, NULL);
    make_loop();
    st = si->restore(L, mock_retrieve, &ms, 0, NULL);
    begin_block(); end_block_run();
    check("state_restore of empty chunk clears loop", st == LV2_STATE_SUCCESS && L->state == ST_EMPTY && L->nlayers == 0);
  }

  /* Native Shift computes and applies without any UI. */
  make_loop(); ctl[I_TRANSP]=0; ctl[I_ELAYER]=1;
  connect_port(L,P_SHIFT,&native_shift); native_shift=0; run_secs(.01);
  native_shift=3; run_secs(.01);
  check("Shift accumulates in DSP without UI",L->ui.shift==720);
  run_cmd(L,C_EAPPLY);
  check("Apply consumes native Shift without UI",L->layers[0].ev[0].tick==720 && L->ui.shift==0);
  native_shift=0; run_secs(.01);
  check("controller returning to zero does not create inverse Shift",L->ui.shift==0);
  /* Frozen snapshot and true patch command path (compact v2 binary). */
  for(int i=0;i<53;++i) connect_port(L,48+i,packet+i);
  L->viz_dirty=1; set_patch(L->view_page_urid,-3); publish_view(L);
  check("frozen snapshot has guarded first page",packet[0]>=0 && packet[0]==packet[52] && packet[1]==-3);
  uint32_t v2_magic=0, v2_ver=0;
  memcpy(&v2_magic, L->viz, 4); memcpy(&v2_ver, (const uint8_t*)L->viz + 4, 4);
  const uint32_t version=v2_ver, captured=L->view_capture;
  const size_t snap_sz_before = L->view_size;
  uint8_t snap_copy[256];
  memcpy(snap_copy, L->viz, snap_sz_before < sizeof snap_copy ? snap_sz_before : sizeof snap_copy);
  L->layers[0].ev[0].d1=70; L->viz_dirty=1;
  set_patch(L->view_page_urid,1); publish_view(L);
  memcpy(&v2_ver, (const uint8_t*)L->viz + 4, 4);
  check("in-flight pages keep the frozen source",v2_magic==VIZ_MAGIC2 && v2_ver==version && L->view_capture==captured && !memcmp(L->viz, snap_copy, snap_sz_before < sizeof snap_copy ? snap_sz_before : sizeof snap_copy));
  set_patch(L->view_page_urid,-4); publish_view(L);
  check("new capture refreshes exact events",L->view_capture!=captured && (L->view_size!=snap_sz_before || memcmp(L->viz, snap_copy, snap_sz_before < sizeof snap_copy ? snap_sz_before : sizeof snap_copy)!=0));
  /* Play/Stop, Mute, Layer Vel, Settings, and Transport restart must NOT bump source_version. */
  {
    update_source_version(L);
    const uint32_t sv0 = L->source_version;
    run_cmd(L, C_PLAY); update_source_version(L);
    run_cmd(L, C_LMUTE); update_source_version(L);
    set_patch(L->par_sync, 1); set_patch(L->par_grid, 1); set_patch(L->par_rec_trig, 1);
    set_patch(L->par_sync, 0); set_patch(L->par_grid, 0); set_patch(L->par_rec_trig, 0);
    loop_from_start(L); update_source_version(L);
    check("play/mute/settings/transport do not trigger snapshot reload", L->source_version == sv0);
    run_cmd(L, C_LMUTE);
  }
  set_patch(L->view_page_urid,-2); ccout_note(L,3,71,91); publish_view(L);
  check("CC forwarding packet packs channel/controller/value",(int)packet[7]==(3|(71<<4)|(91<<11)));
  // Stale coordinates are consumed without mutating a newer loop.
  force_fresh_version=0;
  set_patch(L->ui_urid[11],0); set_patch(L->ui_urid[12],720); set_patch(L->ui_urid[13],70);
  set_patch(L->ui_urid[27],(int32_t)(L->source_version-1));
  set_patch(L->ui_urid[14],1); set_patch(L->ui_urid[14],0); run_secs(.01);
  check("stale snapshot edit cannot delete a newer note",L->layers[0].n==1);
  force_fresh_version=1;
  set_patch(L->ui_urid[11],0); set_patch(L->ui_urid[12],720); set_patch(L->ui_urid[13],70);
  set_patch(L->ui_urid[27],(int32_t)L->source_version);
  set_patch(L->ui_urid[14],1); set_patch(L->ui_urid[14],0); run_secs(.01);
  check("LV2 patch note-delete trigger reaches engine",L->layers[0].n==0);
  const uint32_t command_count=L->ui.ndel;
  set_patch(L->ui_urid[14],0); run_secs(.01);
  check("restored zero command cannot replay a touch edit",L->ui.ndel==command_count);
  for(int i=0;i<53;++i) connect_port(L,48+i,NULL);
  publish_view(L);
  check("legacy host can leave all new monitors disconnected",1);

  // Worst-case loop: compact v2 transfers byte-exactly and display snapshot thins dense CC.
  L->nlayers=8; L->ncc=MAX_CC; L->loop_len=96*PPQN;
  for(int layer=0;layer<8;++layer) {
    L->layers[layer].n=MAX_EVENTS;
    for(int i=0;i<MAX_EVENTS;++i) L->layers[layer].ev[i]=(Ev){(uint32_t)(i*19),(uint32_t)(i+1),0x92,(uint8_t)(i%128),(uint8_t)(i%127+1),0};
  }
  for(int i=0;i<MAX_CC;++i) L->cc[i]=(Ev){(uint32_t)(i*3),0,0xB2,(uint8_t)(i%128),(uint8_t)(i%128),0};
  for(int i=0;i<53;++i) connect_port(L,48+i,packet+i);
  L->viz_dirty=1; set_patch(L->view_page_urid,-77); publish_view(L);
  const size_t full_size=L->view_size;
  uint8_t* reconstructed=malloc(full_size+141); size_t copied=0;
  for(int page=0;copied<full_size;++page) {
    set_patch(L->view_page_urid,page); rt=1; publish_view(L); rt=0;
    for(int i=0;i<47;++i) {
      uint32_t word=(uint32_t)packet[5+i];
      for(int b=0;b<3;++b) reconstructed[copied++]=(uint8_t)(word>>(8*b));
    }
  }
  check("all 32000 notes and thinned CC transfer byte-exactly and compactly",
        full_size > 16 && full_size < sizeof(VizHdr)+(32000+16384)*sizeof(Ev)/2 && !memcmp(reconstructed,L->viz,full_size));
  free(reconstructed);
  check("transient display/command parameters are excluded from State",unexpected_state_keys==0);

  // The actual Export command freezes exact data and schedules file I/O in LV2 Worker.
  make_loop();
  L->layers[0].ev[0]=(Ev){960,240,0x92,60,100,0}; L->layers[0].transp=3; L->layers[0].vel=75;
  L->layers[1].muted=1; L->ncc=3; L->cc_muted=0;
  L->cc[0]=(Ev){240,0,0xB2,74,99,0}; L->cc[1]=(Ev){480,0,0xE2,1,65,0}; L->cc[2]=(Ev){720,0,0xD2,85,0,0};
  L->viz_dirty=1;
  run_cmd(L,C_EXPORT);
  check("headless Export queues LV2 Worker, not UI file I/O",have_work && atomic_load(&L->req)==5);
  wait_worker(); check("LV2 Worker writes MIDI successfully",atomic_load(&L->export_status)==1);
  uint32_t exp_magic=0; memcpy(&exp_magic, L->export_viz, 4);
  check("export snapshot carries valid identity",exp_magic==VIZ_MAGIC2 && L->export_size>16);
  set_patch(L->view_page_urid,-1);
  check("sequencer export reads same frozen musical snapshot",
        L->view_size==L->export_size && !memcmp(L->viz, L->export_viz, L->export_size) &&
        ((const uint8_t*)L->viz)[16]==3 && ((const uint8_t*)L->viz)[17]==75);
  check("run/patch/snapshot paths allocate no RT heap",heap_calls==0);

  /* ---- Free transport (Sync=Free), Grid=Free, Launch=Free, Rec Start=1st Note, State & Slot Thumbnails ---- */
  {
    /* Stop JACK transport first */
    begin_block(); position(0, 0, 0); end_block_run();
    run_secs(0.2);
    check("JACK stopped -> not advancing in JACK sync", outv[O_RUN] == 0.0f);

    /* Enable Sync=Free: clock advances even while JACK is stopped */
    set_patch(L->par_sync, 1);
    double clk_before = L->clk;
    run_secs(0.2);
    check("Sync=Free advances clock with JACK stopped", outv[O_RUN] == 1.0f && L->clk > clk_before + 100.0);

    /* Launch=Free + Length=Free: immediate rec start/stop with arbitrary non-bar length */
    do_clear(L);
    ctl[I_LENGTH] = 0; ctl[I_LAUNCH] = 0;
    run_cmd(L, C_REC);
    check("Launch=Free starts recording immediately", L->state == ST_REC);
    run_secs(0.37);
    /* JACK start/stop while recording in Sync=Free must NOT abort recording */
    begin_block(); position(1, 0, 0); end_block_run();
    begin_block(); position(0, 0, 0); end_block_run();
    run_secs(0.15);
    check("Sync=Free ignores JACK Start/Stop during recording", L->state == ST_REC);
    run_cmd(L, C_REC);
    check("Launch=Free finishes recording immediately with arbitrary length",
          L->state == ST_PLAY && L->loop_len > 0 && (L->loop_len % (4 * PPQN)) != 0);
    run_cmd(L, C_PLAY);
    run_secs(0.2);
    check("Play/Stop in Free mode stops playhead at 0", L->state == ST_STOP && outv[O_POS] == 0.0f);

    /* Rec Start = 1st Note */
    do_clear(L);
    set_patch(L->par_rec_trig, 1);
    run_cmd(L, C_REC);
    check("Rec Start=1st Note arms with arm_clk < 0", L->state == ST_ARM_REC && L->arm_clk < 0);
    run_secs(0.2);
    check("Rec Start=1st Note stays armed until MIDI note arrives", L->state == ST_ARM_REC);
    {
      begin_block();
      uint8_t msg[3] = { 0x90, 64, 100 };
      lv2_atom_forge_frame_time(&forge, 0);
      lv2_atom_forge_atom(&forge, 3, L->midi_Event);
      lv2_atom_forge_write(&forge, msg, 3);
      end_block_run();
    }
    check("First MIDI note starts recording at tick 0 without duplicating note",
          L->state == ST_REC && L->nlayers == 1 && L->layers[0].n == 1 && L->layers[0].ev[0].tick == 0 && L->layers[0].ev[0].d1 == 64);
    run_secs(0.25);
    run_cmd(L, C_REC);
    check("1st Note loop closes cleanly", L->state == ST_PLAY && L->layers[0].ev[0].dur > 0);

    /* Short free loop Half */
    uint32_t len_before = L->loop_len;
    run_cmd(L, C_HALF);
    check("Half works on short free loop", L->loop_len == len_before / 2);

    /* State save/restore of sync, grid, rec_trig */
    set_patch(L->par_grid, 1);
    const LV2_State_Interface* si = (const LV2_State_Interface*)extension_data(LV2_STATE__interface);
    MockState ms; memset(&ms, 0, sizeof ms);
    si->save(L, mock_store, &ms, 0, NULL);
    check("state_save persists sync, grid, rec_trig",
          ms.has_sync && ms.sync == 1 && ms.has_grid && ms.grid == 1 && ms.has_rec_trig && ms.rec_trig == 1);
    set_patch(L->par_sync, 0); set_patch(L->par_grid, 0); set_patch(L->par_rec_trig, 0);
    si->restore(L, mock_retrieve, &ms, 0, NULL);
    begin_block(); end_block_run();
    check("state_restore restores sync, grid, rec_trig",
          L->sync_mode == 1 && L->grid_mode == 1 && L->rec_trig == 1);

    /* Worker slot thumbnail generation and monitor transfer (pages 4990..4992) */
    char tdir[] = "/tmp/eka_roll_thumbXXXXXX";
    if (mkdtemp(tdir)) {
      snprintf(L->dir, sizeof L->dir, "%s", tdir);
      L->sel_slot = 2;
      run_cmd(L, C_SAVE);
      wait_worker();
      set_patch(L->view_page_urid, -2);
      rt = 1; publish_view(L); rt = 0;
      uint32_t tver = (uint32_t)packet[42];
      check("live metadata advertises slot thumbnail version in v[42]", tver > 0);
      uint8_t tbuf[THUMB_PAGES * 141];
      memset(tbuf, 0, sizeof tbuf);
      for (int p = 0; p < THUMB_PAGES; p++) {
        set_patch(L->view_page_urid, THUMB_PAGE_BASE + p);
        rt = 1; publish_view(L); rt = 0;
        for (int i = 0; i < 47; i++) {
          uint32_t word = (uint32_t)packet[5 + i];
          tbuf[p * 141 + i * 3 + 0] = (uint8_t)(word & 0xFF);
          tbuf[p * 141 + i * 3 + 1] = (uint8_t)((word >> 8) & 0xFF);
          tbuf[p * 141 + i * 3 + 2] = (uint8_t)((word >> 16) & 0xFF);
        }
      }
      SlotThumbs dec;
      memcpy(&dec, tbuf, sizeof dec);
      int any_cell = 0;
      for (int c = 0; c < THUMB_COLS; c++) if (dec.cells[1][c]) any_cell = 1;
      check("slot 2 thumbnail transferred via pages 4990..4992 with note pixels",
            dec.ver == tver && (dec.mask & (1u << 1)) && any_cell);
      char sp[320]; slot_path(L, 2, sp, sizeof sp); remove(sp); rmdir(tdir);
    }
    check("new free/thumb paths allocate no RT heap", heap_calls == 0);

    /* ---- Edit Trim left/right (undoable, zero RT heap) ---- */
    make_loop();
    L->loop_len = 4 * PPQN;
    L->layers[0].n = 3;
    L->layers[0].ev[0] = (Ev){ .tick = 100, .dur = 200, .st = 0x90, .d1 = 60, .d2 = 100 }; /* before start -> dropped */
    L->layers[0].ev[1] = (Ev){ .tick = 800, .dur = 400, .st = 0x90, .d1 = 64, .d2 = 100 }; /* overlaps start 960 -> clipped to [0, 240) */
    L->layers[0].ev[2] = (Ev){ .tick = 2600, .dur = 500, .st = 0x90, .d1 = 67, .d2 = 100 }; /* overlaps end 2880 -> clipped to [1640, 280) */
    L->ncc = 2;
    L->cc[0] = (Ev){ .tick = 200, .dur = 0, .st = 0xB0, .d1 = 74, .d2 = 30 };  /* dropped */
    L->cc[1] = (Ev){ .tick = 1200, .dur = 0, .st = 0xB0, .d1 = 74, .d2 = 90 }; /* kept at 240 */
    L->viz_dirty = 1; update_source_version(L);
    set_patch(L->ui_urid[27], (int32_t)L->source_version);
    set_patch(L->ui_urid[28], 960);
    set_patch(L->ui_urid[29], 2880);
    set_patch(L->ui_urid[30], 1);
    set_patch(L->ui_urid[30], 0);
    begin_block(); end_block_run();
    check("trim_loop crops [960, 2880), clips notes and shifts CC",
          L->loop_len == 1920 && L->msg_code == 68 && L->layers[0].n == 2 &&
          L->layers[0].ev[0].tick == 0 && L->layers[0].ev[0].dur == 240 && L->layers[0].ev[0].d1 == 64 &&
          L->layers[0].ev[1].tick == 1640 && L->layers[0].ev[1].dur == 280 && L->layers[0].ev[1].d1 == 67 &&
          L->ncc == 1 && L->cc[0].tick == 240);
    run_cmd(L, C_UNDO);
    check("undo trim restores original loop length, notes and CC",
          L->loop_len == 4 * PPQN && L->layers[0].n == 3 && L->ncc == 2 && L->msg_code == 72);
    run_cmd(L, C_REDO);
    check("redo trim re-applies crop", L->loop_len == 1920 && L->layers[0].n == 2 && L->msg_code == 82);
    check("trim_loop allocates no RT heap", heap_calls == 0);

    /* ---- Output throttling, quantization, immediate flush on state/run, activate() reset ---- */
    make_loop();
    set_patch(L->par_sync, 1);
    activate(L);
    check("activate resets output publish state", L->out_published == 0 && L->out_frames == 0 && L->view_published == 0);
    begin_block(); end_block_run();
    const float pos0 = outv[O_POS];
    const float beat0 = outv[O_BEAT];
    /* One 256-frame block (~5.3 ms) is below the 40 ms throttle: continuous outputs must not change yet. */
    begin_block(); end_block_run();
    check("continuous outputs throttled below 40 ms", outv[O_POS] == pos0 && outv[O_BEAT] == beat0);
    /* After ~50 ms, continuous outputs update and are quantized (0.002 for pos, 0.01 for beat, 0.1 for bpm). */
    run_secs(0.05);
    check("continuous outputs update after 40 ms and are quantized",
          outv[O_POS] != pos0 &&
          fabsf(outv[O_POS] * 500.0f - roundf(outv[O_POS] * 500.0f)) < 1e-4f &&
          fabsf(outv[O_BEAT] * 100.0f - roundf(outv[O_BEAT] * 100.0f)) < 1e-4f &&
          fabsf(outv[O_BPM] * 10.0f - roundf(outv[O_BPM] * 10.0f)) < 1e-4f);
    /* State transition flushes continuous outputs immediately (e.g. PLAY -> STOP resets pos to 0 in Sync=Free). */
    L->state = ST_STOP;
    begin_block(); end_block_run();
    check("state transition flushes discrete and continuous outputs immediately",
          outv[O_STATE] == (float)ST_STOP && outv[O_POS] == 0.0f);
  }

  cleanup(L);
  printf("%d failed\n", fails);
  return fails ? 1 : 0;
}
