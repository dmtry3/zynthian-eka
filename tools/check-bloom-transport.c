/* Real Bloom JACK transport, private history and LV2 page protocol checks. */
#include <assert.h>
#include "../plugins/bloom/src/eka_bloom.c"

static int in_rt;
static unsigned rt_calls;
void* __real_malloc(size_t);
void* __real_calloc(size_t,size_t);
void* __real_realloc(void*,size_t);
void __real_free(void*);
void* __wrap_malloc(size_t n) { rt_calls += in_rt; return __real_malloc(n); }
void* __wrap_calloc(size_t n,size_t size) { rt_calls += in_rt; return __real_calloc(n,size); }
void* __wrap_realloc(void* p,size_t n) { rt_calls += in_rt; return __real_realloc(p,n); }
void __wrap_free(void* p) { rt_calls += in_rt; __real_free(p); }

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
static uint8_t inbuf[4096], outbuf[65536];
static LV2_Atom_Forge forge;
static LV2_Atom_Forge_Frame seq_frame;
static Arp* A;
static int fails, ons, offs;
static float roll_packet[47];

static void check(const char* name, int ok) {
  printf("%s: %s\n", ok ? "PASS" : "FAIL", name);
  if (!ok) fails++;
}

static void begin_block(void) {
  lv2_atom_forge_set_buffer(&forge, inbuf, sizeof inbuf);
  lv2_atom_forge_sequence_head(&forge, &seq_frame, 0);
}

static void note_on(uint8_t note) {
  const uint8_t msg[3] = { 0x90, note, 100 };
  lv2_atom_forge_frame_time(&forge, 0);
  lv2_atom_forge_atom(&forge, 3, A->midi_Event);
  lv2_atom_forge_write(&forge, msg, 3);
}

/* time:Position as jalv sends it (bar 0-based, barBeat 0-based) */
static void position(float speed, long bar, float bar_beat) {
  LV2_Atom_Forge_Frame f;
  lv2_atom_forge_frame_time(&forge, 0);
  lv2_atom_forge_object(&forge, &f, 0, A->time_Position);
  lv2_atom_forge_key(&forge, A->time_speed); lv2_atom_forge_float(&forge, speed);
  lv2_atom_forge_key(&forge, A->time_barBeat); lv2_atom_forge_float(&forge, bar_beat);
  lv2_atom_forge_key(&forge, A->time_bar); lv2_atom_forge_long(&forge, bar);
  lv2_atom_forge_key(&forge, A->time_bpm); lv2_atom_forge_float(&forge, 120.0f);
  lv2_atom_forge_key(&forge, A->time_bpb); lv2_atom_forge_float(&forge, 4.0f);
  lv2_atom_forge_pop(&forge, &f);
}

static void end_block_run(void) {
  lv2_atom_forge_pop(&forge, &seq_frame);
  LV2_Atom_Sequence* out = (LV2_Atom_Sequence*)outbuf;
  out->atom.size = sizeof outbuf - sizeof(LV2_Atom);
  in_rt = 1; run(A, BLOCK); in_rt = 0;
  LV2_ATOM_SEQUENCE_FOREACH(out, ev) {
    if (ev->body.type != A->midi_Event) continue;
    const uint8_t* b = (const uint8_t*)LV2_ATOM_BODY_CONST(&ev->body);
    if ((b[0] & 0xF0) == 0x90 && b[2] > 0) ons++;
    else if ((b[0] & 0xF0) == 0x80 || (b[0] & 0xF0) == 0x90) offs++;
  }
}

static void run_secs(double s) {
  for (int i = 0; i < (int)(s * SR / BLOCK); i++) { begin_block(); end_block_run(); }
}

static void request_cursor(int cursor) {
  uint8_t bytes[128]; LV2_Atom_Forge f; LV2_Atom_Forge_Frame object;
  lv2_atom_forge_init(&f, &map); lv2_atom_forge_set_buffer(&f, bytes, sizeof bytes);
  lv2_atom_forge_object(&f, &object, 0, A->patch_Set);
  lv2_atom_forge_key(&f, A->patch_property); lv2_atom_forge_urid(&f, A->p_roll_cursor);
  lv2_atom_forge_key(&f, A->patch_value); lv2_atom_forge_int(&f, cursor);
  lv2_atom_forge_pop(&f, &object);
  in_rt = 1; handle_patch_set(A, (LV2_Atom_Object*)bytes); in_rt = 0;
}
static void fill_notes(unsigned first, unsigned count) {
  for (unsigned i = first; i < first + count; i++) {
    unsigned note = 40 + i % 32;
    viz_note(A, i * 10, 0x90, note, 100);
    viz_note(A, i * 10 + 5, 0x80, note, 0);
  }
}
static void fixture(void) {
  viz_forget(A); fill_notes(0, 600);
  A->bpb = 4; A->viz->clk = 7000;
  A->viz->nheld = 32;
  for (unsigned i = 0; i < 32; i++) A->viz->held[i] = i;
}
typedef struct { uint32_t key; int32_t value; } Saved;
static Saved saved[80];
static unsigned nsaved;
static LV2_State_Status store_pattern(LV2_State_Handle h, uint32_t key, const void* value, size_t size, uint32_t type, uint32_t flags) {
  (void)h; (void)flags; assert(key != A->p_roll_cursor && size == 4 && type == A->atom_Int && nsaved < 80);
  saved[nsaved++] = (Saved){ key, *(const int32_t*)value }; return LV2_STATE_SUCCESS;
}
static const void* get_pattern(LV2_State_Handle h, uint32_t key, size_t* size, uint32_t* type, uint32_t* flags) {
  (void)h; *size = 4; *type = A->atom_Int; *flags = LV2_STATE_IS_POD;
  for (unsigned i = 0; i < nsaved; i++) if (saved[i].key == key) return &saved[i].value;
  return NULL;
}
static void check_pattern_state(void) {
  A->stepv[3][F_SHIFT] = -7; apply_step(A, 3);
  assert(save(A, store_pattern, NULL, 0, NULL) == LV2_STATE_SUCCESS && nsaved == 80);
  A->stepv[3][F_SHIFT] = 7; request_cursor(123);
  assert(restore(A, get_pattern, NULL, 0, NULL) == LV2_STATE_SUCCESS);
  check("old musical State round-trips without display cursor", A->stepv[3][F_SHIFT] == -7 && A->roll_cursor == 123);
}

static void check_roll_pages(void) {
  fixture(); request_cursor(-2); in_rt = 1; publish_roll(A); in_rt = 0;
  check("snapshot captures all 512 ring entries", A->snapshot_head == 600);
  check("packet guards match", roll_packet[0] == roll_packet[46]);
  check("32 held keys fit the metadata", (((unsigned)roll_packet[3] >> 4) & 63) == 32 &&
        (((unsigned)roll_packet[3] >> 10) & 127) == 30 && (((unsigned)roll_packet[3] >> 17) & 127) == 31);
  for (unsigned cursor = 88; cursor < 600; cursor += 16) {
    request_cursor(cursor); in_rt = 1; publish_roll(A); in_rt = 0;
    assert(((unsigned)roll_packet[0] & 65535) == cursor);
    assert((((unsigned)roll_packet[2] >> 16) & 3) == 1);
    for (unsigned i = 0; i < 16; i++) {
      unsigned note = (unsigned)roll_packet[15 + i * 2];
      assert((note & 127) == 40 + (cursor + i) % 32);
      assert(((note >> 7) & 127) == 100);
      assert(fabs(roll_packet[14 + i * 2] * 15360 + 7000 - (cursor + i) * 10) < 0.01);
    }
  }
  /* The full snapshot survives more than one live ring overwrite. */
  fill_notes(600, 600); A->viz->clk = 13000;
  request_cursor(88); in_rt = 1; publish_roll(A); in_rt = 0;
  check("frozen backfill survives ring overwrite", ((unsigned)roll_packet[15] & 127) == 40 + 88 % 32);
  request_cursor(-1); in_rt = 1; publish_roll(A); in_rt = 0;
  check("live tail still follows latest notes", ((unsigned)roll_packet[0] & 65535) == 1200 - 16);
  viz_forget(A); A->viz->head = 65530; fill_notes(65530, 20);
  A->viz->clk = 655500;
  request_cursor(-1); in_rt = 1; publish_roll(A); in_rt = 0;
  check("note-ID wrapping remains exact in floats", ((unsigned)roll_packet[2] & 65535) == (65550 & 65535));
  /* Note-offs must close a matching entry even after more than 16 other notes. */
  viz_forget(A); viz_note(A, 0, 0x90, 100, 100);
  for (int i = 0; i < 25; i++) viz_note(A, i + 1, 0x90, 30 + i, 100);
  viz_note(A, 100, 0x80, 100, 0);
  check("long-held notes close beyond the old 16-note search", A->viz->ring[0].off == 100);
}
static void serve_packets(void) {
  fixture();
  char line[128];
  while (fgets(line, sizeof line, stdin)) {
    if (!strncmp(line, "reset", 5)) {
      viz_forget(A); fill_notes(0, 8); A->viz->clk = 1500; puts("OK"); fflush(stdout); continue;
    }
    if (!strncmp(line, "wrap0", 5)) { A->viz->clk = 15360 * 64 - 5; puts("OK"); fflush(stdout); continue; }
    if (!strncmp(line, "wrap1", 5)) { A->viz->clk = 15360 * 64 + 20; puts("OK"); fflush(stdout); continue; }
    if (!strncmp(line, "meter16", 7)) { A->bpb = 16; puts("OK"); fflush(stdout); continue; }
    if (!strncmp(line, "empty", 5)) { viz_forget(A); A->viz->nheld = 0; A->viz->clk = 0; puts("OK"); fflush(stdout); continue; }
    int cursor;
    if (sscanf(line, "%d", &cursor) != 1) break;
    if (cursor != A->roll_cursor || cursor == -2) request_cursor(cursor);
    in_rt = 1; publish_roll(A); in_rt = 0;
    for (int i = 0; i < 47; i++) printf(i ? " %f" : "%f", roll_packet[i]);
    putchar('\n'); fflush(stdout);
  }
}

int main(int argc, char** argv) {
  const LV2_Feature fmap = { LV2_URID__map, &map };
  const LV2_Feature* feats[] = { &fmap, NULL };
  A = (Arp*)instantiate(NULL, SR, "/tmp", feats);
  if (!A) { printf("FAIL: instantiate\n"); return 1; }
  lv2_atom_forge_init(&forge, &map);
  for (int i = 0; i < 47; i++) connect_port(A, P_ROLL_A + i, roll_packet + i);
  if (argc > 1 && !strcmp(argv[1], "--serve")) { serve_packets(); cleanup(A); return 0; }
  connect_port(A, P_MIDI_IN, inbuf);
  connect_port(A, P_MIDI_OUT, outbuf);

  /* a held chord, the transport never started: free running (arpeggiate without the sequencer) */
  begin_block(); note_on(60); note_on(64); note_on(67); end_block_run();
  ons = 0; run_secs(1.0);
  check("transport never started: plays on its own clock", ons >= 6);

  /* transport starts at bar 3 (0-based 2), beat 1 */
  begin_block(); position(1, 2, 0); end_block_run();
  check("start: the pattern from step 1", A->core.step_count == 1);
  ons = 0; run_secs(1.0);
  check("rolling: plays", ons >= 6);

  /* stop in the middle of a bar: silent from now on, the sounding note is released */
  run_secs(0.37);
  begin_block(); position(0, 3, 1.3f); end_block_run();
  check("stop releases the sounding note", !A->core.sounding);
  ons = 0; run_secs(1.5);
  check("stopped after running: silent", ons == 0);

  /* start again at another bar: from step 1 again, not where it stopped */
  ons = 0;
  begin_block(); position(1, 7, 0); end_block_run();
  check("start again: step 1", A->core.step_count == 1);
  run_secs(0.6);
  check("start again: plays", ons >= 3);
  check("the widget's roll starts empty: only the notes since the start", A->viz->head == (uint32_t)ons);

  /* No GUI heartbeat exists: JACK alone keeps playback running. */
  ons = 0; run_secs(2.0);
  check("JACK rolling without UI keeps playing", ons >= 12);
  float latch = 1;
  connect_port(A, P_LATCH, &latch);
  begin_block(); end_block_run();
  check("Latch enabled", A->core.latch);
  begin_block(); position(0, 9, 0); end_block_run();
  run_secs(0.2);
  check("actual JACK stop clears Latch without UI/input-port writes", !A->core.latch && latch == 1);
  double stopped_clock = A->clk;
  unsigned seq_idle_start = A->roll_seq;
  float token_idle_start = roll_packet[0];
  float step_out = -1.0f;
  float dev_out[ARP_MAX_STEPS];
  for (int i = 0; i < ARP_MAX_STEPS; i++) { dev_out[i] = -1.0f; connect_port(A, P_DEV0 + i, &dev_out[i]); }
  connect_port(A, P_STEP_COUNT, &step_out);
  run_secs(0.2);
  check("JACK stop freezes the clock", A->clk == stopped_clock);
  check("paused/idle run does not spam roll_seq or roll_a/b", A->roll_seq == seq_idle_start && roll_packet[0] == token_idle_start);
  step_out = -999.0f; dev_out[0] = -999.0f;
  begin_block(); end_block_run();
  check("step_count and dev outputs are diff-gated when unchanged", step_out == -999.0f && dev_out[0] == -999.0f);
  activate(A);
  begin_block(); end_block_run();
  check("activate resets publish state", step_out >= 0.0f && dev_out[0] >= 0.0f && A->roll_seq == seq_idle_start + 1);
  begin_block(); position(1, 9, 0); end_block_run();
  ons = 0; unsigned seq_roll_start = A->roll_seq;
  run_secs(0.4);
  check("JACK restart immediately plays from step one", ons >= 2);
  check("rolling publish_roll is throttled (~25 Hz + note flushes, not every block)",
        A->roll_seq - seq_roll_start > 0 && A->roll_seq - seq_roll_start < 30);
  latch = 0; begin_block(); end_block_run();
  latch = 1; begin_block(); end_block_run();
  check("Latch can be enabled again", A->core.latch);
  check_roll_pages();
  check_pattern_state();
  Arp* other = instantiate(NULL, SR, "/tmp", feats);
  check("instances own separate history", other && other->viz != A->viz && other->viz->head == 0);
  if (other) { in_rt = 1; publish_roll(other); in_rt = 0; viz_note(other, 0, 0x90, 99, 100); check("history never crosses instances", other->viz->head == 1 && A->viz->head == 26); cleanup(other); }
  check("transport, snapshot and pages allocate no RT heap", rt_calls == 0);

  cleanup(A);
  printf("%d failed\n", fails);
  return fails ? 1 : 0;
}
