/* Exercise the real Mist worker + LV2 page protocol with all old ports unchanged. */
#include <assert.h>
#include <sndfile.h>
#include "../plugins/mist/src/eka_mist.c"

static char uris[512][256];
static unsigned nuris;
static LV2_URID map_uri(LV2_URID_Map_Handle h, const char* uri) {
  (void)h;
  for (unsigned i = 0; i < nuris; i++) if (!strcmp(uris[i], uri)) return i + 1;
  assert(nuris < 512);
  snprintf(uris[nuris], sizeof uris[0], "%s", uri);
  return ++nuris;
}
static LV2_URID_Map mapper = { NULL, map_uri };
static unsigned rt_calls;
static int in_rt;
void* __real_malloc(size_t);
void* __real_calloc(size_t, size_t);
void* __real_realloc(void*, size_t);
void __real_free(void*);
void* __wrap_malloc(size_t n) { rt_calls += in_rt; return __real_malloc(n); }
void* __wrap_calloc(size_t n, size_t s) { rt_calls += in_rt; return __real_calloc(n, s); }
void* __wrap_realloc(void* p, size_t n) { rt_calls += in_rt; return __real_realloc(p, n); }
void __wrap_free(void* p) { rt_calls += in_rt; __real_free(p); }

typedef struct { uint32_t size; uint8_t data[2048]; } Message;
static Message jobs[64], replies[64];
static unsigned njobs, nreplies;
static LV2_Worker_Status schedule(LV2_Worker_Schedule_Handle h, uint32_t size, const void* data) {
  (void)h; assert(njobs < 64 && size <= sizeof jobs[0].data);
  jobs[njobs].size = size; memcpy(jobs[njobs++].data, data, size); return LV2_WORKER_SUCCESS;
}
static LV2_Worker_Status respond(LV2_Worker_Respond_Handle h, uint32_t size, const void* data) {
  (void)h; assert(nreplies < 64 && size <= sizeof replies[0].data);
  replies[nreplies].size = size; memcpy(replies[nreplies++].data, data, size); return LV2_WORKER_SUCCESS;
}
static void drain(Sampler* s) {
  while (njobs || nreplies) {
    Message queue[64]; unsigned n = njobs; memcpy(queue, jobs, n * sizeof *jobs); njobs = 0;
    for (unsigned i = 0; i < n; i++) assert(work(s, respond, NULL, queue[i].size, queue[i].data) == LV2_WORKER_SUCCESS);
    n = nreplies; memcpy(queue, replies, n * sizeof *replies); nreplies = 0;
    for (unsigned i = 0; i < n; i++) assert(work_response(s, queue[i].size, queue[i].data) == LV2_WORKER_SUCCESS);
  }
}
static union { LV2_Atom_Sequence seq; uint8_t bytes[8192]; } input, notify;
static float audio[2][8], packet[GS_WAVE_PAGE + 3];
static void publish(Sampler* s, int page) {
  LV2_Atom_Forge forge; LV2_Atom_Forge_Frame seq, obj;
  lv2_atom_forge_init(&forge, &mapper);
  lv2_atom_forge_set_buffer(&forge, input.bytes, sizeof input.bytes);
  lv2_atom_forge_sequence_head(&forge, &seq, 0);
  lv2_atom_forge_frame_time(&forge, 0);
  lv2_atom_forge_object(&forge, &obj, 0, s->patch_Set);
  lv2_atom_forge_key(&forge, s->patch_property); lv2_atom_forge_urid(&forge, s->p_wave_page);
  lv2_atom_forge_key(&forge, s->patch_value); lv2_atom_forge_int(&forge, page);
  lv2_atom_forge_pop(&forge, &obj); lv2_atom_forge_pop(&forge, &seq);
  notify.seq.atom.size = sizeof notify.bytes;
  in_rt = 1; run(s, 0); in_rt = 0;
}
static void load(Sampler* s, const char* path) {
  request_load(s, path, (uint32_t)strlen(path) + 1);
  assert(s->status == (is_empty_path(path) ? ST_EMPTY : ST_LOADING));
  drain(s);
}
static void write_file(int frames, int channels, int variant) {
  SF_INFO info = { 0 }; info.samplerate = 48000; info.channels = channels;
  info.format = SF_FORMAT_WAV | SF_FORMAT_FLOAT;
  SNDFILE* file = sf_open("wave-monitor.wav", SFM_WRITE, &info); assert(file);
  for (int i = 0; i < frames; i++) {
    float data[3] = { 0, 0, 0 };
    if (variant) {
      data[0] = variant == 1 ? 0.6f : (i % 5 == 0 ? -2.0f : 1.5f);
      data[1] = -data[0]; data[2] = 100; /* unheard channel must not change waveform scale */
    }
    assert(sf_writef_float(file, data, 1) == 1);
  }
  sf_close(file);
}
static LV2_State_Status check_stored(LV2_State_Handle h, uint32_t key, const void* value, size_t size, uint32_t type, uint32_t flags) {
  (void)value; (void)size; (void)type; (void)flags;
  Sampler* s = (Sampler*)h; assert(key != s->p_wave_page); return LV2_STATE_SUCCESS;
}
int main(void) {
  LV2_Worker_Schedule scheduler = { NULL, schedule };
  LV2_Feature map_feature = { LV2_URID__map, &mapper }, work_feature = { LV2_WORKER__schedule, &scheduler };
  const LV2_Feature* features[] = { &map_feature, &work_feature, NULL };
  Sampler* s = instantiate(NULL, 48000, ".", features); assert(s);
  connect_port(s, P_MIDI_IN, &input); connect_port(s, P_NOTIFY, &notify);
  connect_port(s, P_OUT_L, audio[0]); connect_port(s, P_OUT_R, audio[1]);
  /* An old host can leave every new output disconnected. */
  publish(s, 0);
  connect_port(s, P_WAVE_A, packet); connect_port(s, P_WAVE_SCALE, packet + 1);
  for (int i = 0; i < GS_WAVE_PAGE; i++) connect_port(s, P_WAVE0 + i, packet + i + 2);
  connect_port(s, P_WAVE_B, packet + GS_WAVE_PAGE + 2);
  unsigned previous = s->wave_gen, checks = 0;
  for (int variant = 0; variant < 3; variant++)
    for (int short_file = 0; short_file < 2; short_file++) {
      const int frames = short_file ? 7 : 4099;
      write_file(frames, variant == 1 ? 1 : 3, variant);
      load(s, "wave-monitor.wav");
      assert(s->status == ST_LOADED && s->wave_gen != previous); previous = s->wave_gen;
      for (int page = 0; page < GS_WAVE_PAGES; page++) {
        publish(s, page);
        assert(packet[0] == packet[GS_WAVE_PAGE + 2]);
        assert((unsigned)packet[0] == (s->wave_gen << 6) + (unsigned)page);
        assert(packet[1] == fmaxf(1, s->sample->peak));
        for (int i = 0; i < GS_WAVE_PAGE && page * GS_WAVE_PAGE + i < GS_WAVE_BINS; i++) {
          int bin = page * GS_WAVE_PAGE + i;
          int64_t first = (int64_t)bin * frames / GS_WAVE_BINS;
          int64_t last = (int64_t)(bin + 1) * frames / GS_WAVE_BINS;
          if (last == first) last++;
          float lo = INFINITY, hi = -INFINITY;
          for (int64_t frame = first; frame < last; frame++) for (int ch = 0; ch < 2; ch++) {
            float value = s->sample->data[0][2 * frame + ch];
            lo = fminf(lo, value); hi = fmaxf(hi, value);
          }
          const unsigned packed = (unsigned)packet[i + 2];
          assert((float)packed == packet[i + 2]);
          const float low = ((int)(packed & 4095) - 2047) / 2047.0f * packet[1];
          const float high = ((int)(packed >> 12) - 2047) / 2047.0f * packet[1];
          assert(fabsf(low - lo) <= packet[1] / 2047 + 1e-6f);
          assert(fabsf(high - hi) <= packet[1] / 2047 + 1e-6f);
          checks++;
        }
      }
      publish(s, -50); assert(s->wave_page == 0);
      publish(s, 500); assert(s->wave_page == GS_WAVE_PAGES - 1);
    }
  load(s, "missing-wave.wav"); assert(s->status == ST_ERROR && !s->sample);
  assert(s->wave_gen != previous); previous = s->wave_gen;
  publish(s, 0); assert(packet[1] == 1 && packet[2] == 0);
  load(s, "_"); assert(s->status == ST_EMPTY && s->wave_gen != previous);
  /* Discard stale work and accept only the newest sample. */
  request_load(s, "missing-wave.wav", 17);
  request_load(s, "wave-monitor.wav", 17);
  drain(s); assert(s->status == ST_LOADED);
  publish(s, 0); assert(rt_calls == 0);
  drain(s);
  assert(save(s, check_stored, s, 0, NULL) == LV2_STATE_SUCCESS);
  cleanup(s);
  printf("OK: Mist worker/pages: %u extrema, silence/mono/stereo/short/float peaks, generations, errors, stale work, RT heap=0\n", checks);
  return 0;
}
