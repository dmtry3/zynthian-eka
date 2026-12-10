#include "pads_core.h"
#include <math.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

static inline float clampf(float x, float lo, float hi) {
  return x < lo ? lo : (x > hi ? hi : x);
}

static inline float fast_tanh(float x) {
  if (x > 3.0f) return 1.0f;
  if (x < -3.0f) return -1.0f;
  float x2 = x * x;
  return x * (27.0f + x2) / (27.0f + 9.0f * x2);
}

static inline float rng_bipolar(uint32_t* st) {
  uint32_t x = *st ? *st : 0x12345678u;
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  *st = x;
  return ((float)(x & 0xFFFFu) / 32767.5f) - 1.0f;
}

static inline int rng_pct(uint32_t* st) {
  uint32_t x = *st ? *st : 0x12345678u;
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  *st = x;
  return (int)(((x & 0xFFFFu) * 100u) >> 16); /* uniform 0..99 */
}

static inline float lfo_eval(int wave, double ph, float sh) {
  switch (wave & 7) {
    case EP_LFO_TRI:  return 1.0f - 4.0f * fabsf((float)ph - 0.5f);
    case EP_LFO_SAW:  return 2.0f * (float)ph - 1.0f;
    case EP_LFO_SQR:  return ph < 0.5 ? 1.0f : -1.0f;
    case EP_LFO_SH:   return sh;
    case EP_LFO_SINE:
    default:          return sinf((float)(ph * 2.0 * M_PI));
  }
}

/* Effective LFO frequency in Hz: Free (0.05..20 Hz) or BPM-Synced (4/1 .. 1/16T) */
static inline double lfo_effective_hz(int wave_flags, float rate, double bpm) {
  float r = clampf(rate, 0.05f, 20.0f);
  if ((wave_flags & 16) == 0) return (double)r;
  static const double div_beats[9] = {
    16.0, 8.0, 4.0, 2.0, 1.0, 0.5, 0.25, 1.0 / 3.0, 1.0 / 6.0
  };
  double t = log((double)r / 0.05) / log(400.0);
  int idx = (int)llround(t * 8.0);
  if (idx < 0) idx = 0;
  if (idx > 8) idx = 8;
  double b = bpm < 40.0 ? 40.0 : (bpm > 240.0 ? 240.0 : bpm);
  return (b / 60.0) / div_beats[idx];
}

static inline double repeat_steps_for_div(int div) {
  switch (div) {
    case EP_RPT_8:   return 2.0;         /* 1/8 note = 2 sixteenth steps */
    case EP_RPT_16:  return 1.0;         /* 1/16 note = 1 step */
    case EP_RPT_16T: return 2.0 / 3.0;   /* 1/16 triplet */
    case EP_RPT_32:  return 0.5;         /* 1/32 note = 0.5 step */
    default:         return 0.0;
  }
}

static inline float pad_mod_sum(const EpCore* c, const EpVoice* v, int pad, int dst) {
  const EpPadParams* p = &c->pad[pad];
  float sum = 0.0f;
  for (int s = 0; s < EP_MOD_SLOTS; s++) {
    int src = p->mod_src[s];
    if (src == EP_MSRC_OFF || p->mod_dst[s] != dst) continue;
    float amt = p->mod_amt[s];
    if (fabsf(amt) < 0.01f) continue;
    float sv = 0.0f;
    switch (src) {
      case EP_MSRC_VEL:
        if ((dst == EP_MDST_DECAY || dst == EP_MDST_FILTER) && amt > 0.0f) {
          sv = -(1.0f - v->hit_vel);
        } else {
          sv = v->hit_vel;
        }
        break;
      case EP_MSRC_RAND: sv = v->hit_rand; break;
      case EP_MSRC_LFO1: sv = c->lfo_val[pad][0]; break;
      case EP_MSRC_LFO2: sv = c->lfo_val[pad][1]; break;
      case EP_MSRC_ENV:  sv = v->env_fol; break;
      default: break;
    }
    sum += sv * amt;
  }
  return sum;
}

/* ---------- Pad Defaults & Core Init ---------- */

void ep_pad_defaults(EpPadParams* p, int pad_index) {
  memset(p, 0, sizeof *p);
  p->pitch = 0.0f;
  p->decay = 100.0f;
  p->filter = 0.0f;
  p->level = 80.0f;
  p->start = 0.0f;
  p->end = 100.0f;
  p->mode = EP_MODE_ONESHOT;
  p->punch = 0.0f;
  p->drive = 0.0f;
  p->pan = 0.0f;
  p->vel_sens = 75.0f;
  p->choke = 0;
  p->width = 0.0f;
  p->mute = 0;
  p->solo = 0;
  p->midi_note = 36 + (pad_index & 15);
  for (int a = 0; a < EP_AUX_BUSES; a++) p->aux[a] = 0.0f;
  p->lfo_wave[0] = EP_LFO_SINE;
  p->lfo_rate[0] = 1.5f;
  p->lfo_wave[1] = EP_LFO_TRI;
  p->lfo_rate[1] = 4.0f;
  p->attack = 0.0f;
  p->reso = 20.0f;
  p->link_pad = 0;
  p->link_mode = EP_LINK_LAYER;
  p->release = 15.0f; /* ~25 ms default click-free gate release */
  p->speed = 100.0f;  /* 100% = 1.00x (time-stretch bypassed) */
}

static void init_scene_ranges(EpScene* sc) {
  for (int p = 0; p < EP_PADS; p++) {
    sc->pad_start[p] = 0;
    sc->pad_end[p] = EP_STEPS_DEF;
  }
}

void ep_core_init(EpCore* c, double sr) {
  memset(c, 0, sizeof *c);
  c->sr = sr > 1000.0 ? sr : 48000.0;
  c->master_vol = 85.0f;
  c->stereo_width = 100.0f;
  c->bus_glue = 0.0f;
  c->retrig_ms = 25;
  c->min_vel = 0;
  c->xtalk = 0;
  c->play_mode = EP_PLAY_NORMAL;
  c->repeat_div = EP_RPT_OFF;
  c->rng_state = 0x12345678u;
  c->sel_playhead = -1.0f;
  c->perf_filter = 0.0f;
  c->perf_reso = 20.0f;
  c->perf_filter_s = 0.0f;
  c->perf_reso_s = 20.0f;
  for (int g = 0; g <= EP_CHOKE_MAX; g++) c->choke_env[g] = 1.0f;
  for (int i = 0; i < EP_PADS; i++) {
    ep_pad_defaults(&c->pad[i], i);
    c->gen[i] = 1;
    c->seq.pad_last_step[i] = -1;
    c->seq.pad_cur_step[i] = -1;
    c->seq.skip_step[i] = -1;
    c->held_pad[i] = (int8_t)i;
  }
  for (int s = 0; s < EP_SCENES; s++) {
    init_scene_ranges(&c->scenes[s]);
  }
  c->seq.mode = EP_SEQ_STOP;
  c->seq.scene = 0;
  c->seq.pend_scene = -1;
  c->seq.cur_step = -1;
  c->seq.num_steps = EP_STEPS_DEF;
  c->seq.quantize = 100;
  c->seq.bpm = 120.0;
  c->seq.swing = 50.0f;
  c->seq.last_step_fired = -1;
  c->seq.last_metro_beat = -1;
  c->seq.fill_ret_scene = -1;
  c->seq.chain_on = 0;
  c->seq.chain_len = 4;
  c->seq.chain_pos = 0;
  c->seq.chain[0] = 0;
  c->seq.chain[1] = 0;
  c->seq.chain[2] = 1;
  c->seq.chain[3] = 2;
  c->seq.chain[4] = 0;
  c->seq.chain[5] = 1;
  c->seq.chain[6] = 2;
  c->seq.chain[7] = 3;
  c->seq.undo_scene_idx = -1;
}

void ep_core_reset(EpCore* c) {
  memset(c->voices, 0, sizeof c->voices);
  memset(c->activity, 0, sizeof c->activity);
  c->sel_playhead = -1.0f;
  c->comp_env = 0.0f;
  c->click_env = 0.0f;
  c->click_phase = 0.0f;
  c->held_mask = 0;
  c->mf_ic1_l = c->mf_ic2_l = c->mf_ic1_r = c->mf_ic2_r = 0.0f;
  c->perf_fx = EP_FX_NONE;
  c->perf_fx_cur = EP_FX_NONE;
  c->perf_break = 0;
  c->perf_aux1_throw = 0;
  c->perf_break_env = 0.0f;
  c->perf_throw_env = 0.0f;
  c->fx_wet = 0.0f;
  c->fx_write = 0;
  c->fx_read_pos = 0.0;
  c->fx_tape_rate = 1.0f;
  memset(c->fx_buf_l, 0, sizeof c->fx_buf_l);
  memset(c->fx_buf_r, 0, sizeof c->fx_buf_r);
  c->seq.bar_phase = 0.0;
  c->seq.cur_step = (c->seq.mode == EP_SEQ_STOP) ? -1 : 0;
  c->seq.last_step_fired = -1;
  c->seq.last_metro_beat = -1;
  c->seq.countin_rem = 0;
  c->seq.countin_phase = 0.0;
  c->seq.skip_next_mask = 0;
  for (int i = 0; i < EP_PADS; i++) {
    c->seq.pad_phase[i] = 0.0;
    c->seq.pad_last_step[i] = -1;
    c->seq.pad_cur_step[i] = -1;
    c->seq.pad_bar[i] = 0;
    c->seq.skip_step[i] = -1;
  }
  memset(c->seq.roll_rem, 0, sizeof c->seq.roll_rem);
}

uint32_t ep_core_set_source(EpCore* c, int pad, const EpSource* src) {
  if (pad < 0 || pad >= EP_PADS) return 0;
  uint32_t old_gen = c->gen[pad];
  float fstep = 1.0f / (float)(c->sr * EP_FADE_MS * 0.001 + 1.0);
  for (int i = 0; i < EP_VOICES; i++) {
    if (c->voices[i].active && c->voices[i].pad == pad) {
      if (c->voices[i].fade_step == 0.0f) {
        c->voices[i].fade = 1.0f;
        c->voices[i].fade_step = fstep;
      } else if (c->voices[i].fade_step < fstep) {
        c->voices[i].fade_step = fstep;
      }
    }
  }
  c->gen[pad]++;
  if (src && src->data && src->frames > 0) {
    c->src[pad] = *src;
  } else {
    memset(&c->src[pad], 0, sizeof c->src[pad]);
  }
  return old_gen;
}

int ep_core_gen_in_use(const EpCore* c, int pad, uint32_t gen) {
  for (int i = 0; i < EP_VOICES; i++) {
    if (c->voices[i].active && c->voices[i].pad == pad && c->voices[i].gen == gen)
      return 1;
  }
  return 0;
}

void ep_core_all_off(EpCore* c) {
  for (int i = 0; i < EP_VOICES; i++) c->voices[i].active = 0;
  c->held_mask = 0;
}

static int any_solo(const EpCore* c) {
  for (int i = 0; i < EP_PADS; i++) {
    if (c->pad[i].solo) return 1;
  }
  return 0;
}

static int find_voice_slot(EpCore* c) {
  for (int i = 0; i < EP_VOICES; i++) {
    if (!c->voices[i].active) return i;
  }
  int best = 0;
  uint64_t oldest = UINT64_MAX;
  int found_fading = 0;
  for (int i = 0; i < EP_VOICES; i++) {
    int fading = c->voices[i].fade_step > 0.0f;
    if (fading && !found_fading) {
      found_fading = 1;
      best = i;
      oldest = c->voices[i].age;
    } else if (fading == found_fading && c->voices[i].age < oldest) {
      best = i;
      oldest = c->voices[i].age;
    }
  }
  return best;
}

static void trigger_voice_single(EpCore* c, int pad, int vel, float pitch_off, float filt_off,
                                 const EpStepExt* ext) {
  if (pad < 0 || pad >= EP_PADS) return;
  const EpSource* s = &c->src[pad];
  const EpPadParams* p = &c->pad[pad];
  if (!s->data || s->frames <= 0) return;

  if (p->mode == EP_MODE_LOOP_LATCH) {
    /* Loop + Gate OFF: toggle on/off on repeated press */
    int stopped = 0;
    double rel_sec = 0.010 * pow(500.0, (double)clampf(p->release, 0.0f, 100.0f) / 100.0);
    float rel_step = 1.0f / (float)(c->sr * rel_sec + 1.0);
    for (int i = 0; i < EP_VOICES; i++) {
      EpVoice* v = &c->voices[i];
      if (v->active && v->pad == pad && v->loop_mode && !v->gate_mode && v->fade_step == 0.0f) {
        v->released = 1;
        v->fade = 1.0f;
        v->fade_step = rel_step;
        stopped = 1;
      }
    }
    if (stopped) return;
  }

  float fstep = 1.0f / (float)(c->sr * EP_FADE_MS * 0.001 + 1.0);
  for (int i = 0; i < EP_VOICES; i++) {
    EpVoice* v = &c->voices[i];
    if (!v->active) continue;
    int same_pad = (v->pad == pad);
    int same_choke = (p->choke > 0 && c->pad[v->pad].choke == p->choke);
    if (same_pad || same_choke) {
      if (v->fade_step == 0.0f) {
        v->fade = 1.0f;
        v->fade_step = fstep;
      } else if (v->fade_step < fstep) {
        v->fade_step = fstep;
      }
    }
  }

  int slot = find_voice_slot(c);
  EpVoice* v = &c->voices[slot];
  memset(v, 0, sizeof *v);

  float vel_norm = clampf((float)vel / 127.0f, 0.0f, 1.0f);
  v->hit_vel = vel_norm;
  v->hit_rand = rng_bipolar(&c->rng_state);
  v->env_fol = vel_norm;
  v->plock_pitch = clampf(pitch_off, -24.0f, 24.0f);
  v->plock_filter = clampf(filt_off, -100.0f, 100.0f);
  if (ext) {
    v->plock_speed = (ext->speed_plock >= 25 && ext->speed_plock <= 200) ? (float)ext->speed_plock : 0.0f;
    for (int a = 0; a < EP_AUX_BUSES; a++) {
      uint8_t av = ext->aux_plock[a] & 0x7Fu;
      v->plock_aux[a] = (av >= 1 && av <= 101) ? (float)(av - 1) : -1.0f;
    }
  } else {
    v->plock_speed = 0.0f;
    for (int a = 0; a < EP_AUX_BUSES; a++) v->plock_aux[a] = -1.0f;
  }

  float eff_start = clampf(p->start + pad_mod_sum(c, v, pad, EP_MDST_START) * 0.5f, 0.0f, 99.0f);
  float st_frac = clampf(eff_start * 0.01f, 0.0f, 0.99f);
  float en_frac = clampf(p->end * 0.01f, st_frac + 0.002f, 1.0f);
  if (en_frac > 1.0f) en_frac = 1.0f;

  v->active = 1;
  v->pad = pad;
  v->gen = c->gen[pad];
  v->start_frame = (double)st_frac * (double)(s->frames - 1);
  v->end_frame = (double)en_frac * (double)(s->frames - 1);
  if (v->end_frame <= v->start_frame) v->end_frame = (double)(s->frames - 1);

  v->reverse = (p->mode == EP_MODE_REV_ONESHOT || p->mode == EP_MODE_REV_GATE);
  v->loop_mode = (p->mode == EP_MODE_LOOP || p->mode == EP_MODE_LOOP_LATCH);
  v->gate_mode = (p->mode == EP_MODE_GATE || p->mode == EP_MODE_REV_GATE || p->mode == EP_MODE_LOOP);
  v->pos = v->reverse ? v->end_frame : v->start_frame;

  float vs = clampf(p->vel_sens * 0.01f, 0.0f, 1.0f);
  v->vel_gain = (1.0f - vs) + vs * (vel_norm * vel_norm);

  /* Click-free S-curve Attack fade-in:
   * - attack > 0.5%: 1..500 ms exponential
   * - attack == 0%: 2 ms micro-fade if trimmed/reversed, 0.5 ms otherwise (eliminates start clicks) */
  if (p->attack > 0.5f) {
    double atk_sec = 0.001 * pow(500.0, (double)clampf(p->attack, 0.0f, 100.0f) / 100.0);
    v->atk_env = 0.0f;
    v->atk_inc = (float)(1.0 / (atk_sec * c->sr + 1.0));
  } else {
    double micro_sec = (v->start_frame > 0.5 || v->reverse) ? 0.002 : 0.0005;
    v->atk_env = 0.0f;
    v->atk_inc = (float)(1.0 / (micro_sec * c->sr + 1.0));
  }

  v->env = 1.0f;
  float eff_decay = clampf(p->decay + pad_mod_sum(c, v, pad, EP_MDST_DECAY), 0.0f, 100.0f);
  v->full_sample = (eff_decay >= 99.5f);
  if (!v->full_sample) {
    double dec_sec = 0.010 * pow(1000.0, (double)eff_decay / 100.0);
    v->decay_coef = (float)exp(-6.90775527898 / (dec_sec * c->sr));
  } else {
    v->decay_coef = 1.0f;
  }

  v->fade = 1.0f;
  v->fade_step = 0.0f;
  v->gr_inc = 1.0f / (float)(c->sr * 0.072 + 1.0);
  v->gr_corr = 1.0f;
  v->gr_init = 0;
  v->punch_env = 1.0f;
  v->punch_coef = (float)exp(-1.0 / (0.025 * c->sr));
  v->age = ++c->voice_seq;

  float act = 0.35f + 0.65f * vel_norm;
  if (act > c->activity[pad]) c->activity[pad] = act;
}

static void trigger_plock_internal(EpCore* c, int pad, int vel, float pitch_off, float filt_off,
                                   const EpStepExt* ext, int depth) {
  if (pad < 0 || pad >= EP_PADS) return;
  const EpPadParams* p = &c->pad[pad];

  /* Round-Robin chain resolution at top-level trigger */
  if (depth == 0 && p->link_pad >= 1 && p->link_pad <= EP_PADS && p->link_mode == EP_LINK_RR) {
    int chain[EP_PADS];
    int n = 0;
    uint16_t seen = 0;
    int cur = pad;
    while (n < EP_PADS && !(seen & (1u << cur))) {
      chain[n++] = cur;
      seen |= (uint16_t)(1u << cur);
      int lp = c->pad[cur].link_pad;
      if (lp >= 1 && lp <= EP_PADS && c->pad[cur].link_mode == EP_LINK_RR) {
        cur = lp - 1;
      } else {
        break;
      }
    }
    int chosen = chain[c->rr_pos[pad] % (uint8_t)n];
    c->rr_pos[pad] = (uint8_t)((c->rr_pos[pad] + 1) % n);
    trigger_voice_single(c, chosen, vel, pitch_off, filt_off, ext);
    return;
  }

  trigger_voice_single(c, pad, vel, pitch_off, filt_off, ext);

  /* Layer mode: trigger linked target pad simultaneously (max depth 2 prevents cycles) */
  if (depth < 2 && p->link_pad >= 1 && p->link_pad <= EP_PADS && p->link_mode == EP_LINK_LAYER) {
    int target = p->link_pad - 1;
    if (target != pad) {
      trigger_plock_internal(c, target, vel, pitch_off, filt_off, ext, depth + 1);
    }
  }
}

void ep_core_trigger_ex(EpCore* c, int pad, int vel, float pitch_off, float filt_off, int depth) {
  trigger_plock_internal(c, pad, vel, pitch_off, filt_off, NULL, depth);
}

void ep_core_trigger(EpCore* c, int pad, int vel) {
  ep_core_trigger_ex(c, pad, vel, 0.0f, 0.0f, 0);
}

void ep_core_trigger_16level(EpCore* c, int sel_pad, int slot, int vel,
                             int* out_vel, float* out_pitch, float* out_filt) {
  if (sel_pad < 0 || sel_pad >= EP_PADS) sel_pad = 0;
  if (slot < 0) slot = 0;
  if (slot >= EP_PADS) slot = EP_PADS - 1;
  int eff_vel = vel > 0 ? (vel > 127 ? 127 : vel) : 100;
  float p_off = 0.0f;
  float f_off = 0.0f;
  switch (c->play_mode) {
    case EP_PLAY_CHROM:
      /* Slot 0..15 -> 0..+15 semitones (Pad 1 = root, Pad 13 = +1 octave) */
      p_off = (float)slot;
      break;
    case EP_PLAY_16VEL:
      /* 16 linear velocity levels from 8 to 127 */
      eff_vel = 8 + (slot * 119) / 15;
      break;
    case EP_PLAY_16FLT:
      /* 16 filter steps from -90% (dark LP) to +90% (bright HP) */
      f_off = -90.0f + (float)slot * 12.0f;
      break;
    default:
      break;
  }
  if (out_vel) *out_vel = eff_vel;
  if (out_pitch) *out_pitch = p_off;
  if (out_filt) *out_filt = f_off;
  ep_core_trigger_ex(c, sel_pad, eff_vel, p_off, f_off, 0);
}

void ep_core_hold_start(EpCore* c, int slot, int sound_pad, int vel, float pitch_off, float filt_off) {
  if (slot < 0 || slot >= EP_PADS || sound_pad < 0 || sound_pad >= EP_PADS) return;
  c->held_mask |= (uint16_t)(1u << slot);
  c->held_pad[slot] = (int8_t)sound_pad;
  c->held_vel[slot] = (uint8_t)(vel > 127 ? 127 : (vel < 1 ? 100 : vel));
  c->held_pitch[slot] = pitch_off;
  c->held_filt[slot] = filt_off;
  double rsteps = repeat_steps_for_div(c->repeat_div);
  if (rsteps > 0.0) {
    double bpm = c->seq.bpm < 40.0 ? 40.0 : (c->seq.bpm > 240.0 ? 240.0 : c->seq.bpm);
    double samples_per_step = c->sr / ((bpm / 60.0) * 4.0);
    c->rpt_timer[slot] = rsteps * samples_per_step;
  } else {
    c->rpt_timer[slot] = 0.0;
  }
}

void ep_core_hold_stop(EpCore* c, int slot) {
  if (slot < 0 || slot >= EP_PADS) return;
  c->held_mask &= (uint16_t)~(1u << slot);
  c->rpt_timer[slot] = 0.0;
}

static void release_pad_voices(EpCore* c, int pad, int depth) {
  if (pad < 0 || pad >= EP_PADS) return;
  const EpPadParams* p = &c->pad[pad];
  /* Exponential Gate/Loop S-curve release: 0..100% -> 10 ms .. 5000 ms (15% ~ 25 ms) */
  double rel_sec = 0.010 * pow(500.0, (double)clampf(p->release, 0.0f, 100.0f) / 100.0);
  float fstep = 1.0f / (float)(c->sr * rel_sec + 1.0);
  for (int i = 0; i < EP_VOICES; i++) {
    EpVoice* v = &c->voices[i];
    if (v->active && v->pad == pad && v->gate_mode && !v->released) {
      v->released = 1;
      if (v->fade_step == 0.0f) {
        v->fade = 1.0f;
        v->fade_step = fstep;
      } else if (v->fade_step < fstep) {
        v->fade_step = fstep;
      }
    }
  }
  if (depth < 2 && p->link_pad >= 1 && p->link_pad <= EP_PADS && p->link_mode == EP_LINK_LAYER) {
    int target = p->link_pad - 1;
    if (target != pad) {
      release_pad_voices(c, target, depth + 1);
    }
  }
}

void ep_core_release(EpCore* c, int pad) {
  release_pad_voices(c, pad, 0);
}

/* ---------- Step Sequencer ---------- */

static inline void get_pad_range(const EpScene* sc, int p, int* out_s, int* out_e) {
  int s = (int)sc->pad_start[p];
  int e = (int)sc->pad_end[p];
  if (e == 0) e = EP_STEPS_DEF;
  if (s < 0) s = 0;
  if (s >= EP_STEPS) s = EP_STEPS - 1;
  if (e <= s) e = s + 1;
  if (e > EP_STEPS) e = EP_STEPS;
  *out_s = s;
  *out_e = e;
}

static void trigger_click(EpCore* c, int accent) {
  c->click_freq = accent ? 1500.0f : 960.0f;
  c->click_env = accent ? 0.32f : 0.20f;
  c->click_phase = 0.0f;
}

void ep_seq_save_undo(EpCore* c, int scene) {
  if (scene < 0 || scene >= EP_SCENES) return;
  c->seq.undo_scene = c->scenes[scene];
  c->seq.undo_scene_ext = c->scenes_ext[scene];
  c->seq.undo_scene_idx = scene;
}

int ep_seq_undo(EpCore* c) {
  int sc = c->seq.undo_scene_idx;
  if (sc < 0 || sc >= EP_SCENES) return 0;
  EpScene cur = c->scenes[sc];
  EpSceneExt cur_ext = c->scenes_ext[sc];
  c->scenes[sc] = c->seq.undo_scene;
  c->scenes_ext[sc] = c->seq.undo_scene_ext;
  c->seq.undo_scene = cur; /* allows toggle Undo/Redo! */
  c->seq.undo_scene_ext = cur_ext;
  return 1;
}

static int seq_align_pad_step(double pp, int plen, double tol) {
  if (plen <= 0) return -1;
  int cur_rel = (int)floor(pp);
  if (cur_rel < 0) cur_rel = 0;
  if (cur_rel >= plen) cur_rel = plen - 1;
  double frac = pp - (double)cur_rel;
  if (frac < tol) {
    return (cur_rel == 0) ? -1 : (cur_rel - 1);
  }
  return cur_rel;
}

void ep_seq_set_mode(EpCore* c, int mode) {
  if (mode < EP_SEQ_STOP) mode = EP_SEQ_STOP;
  if (mode > EP_SEQ_REC) mode = EP_SEQ_REC;
  if (mode == c->seq.mode) return;
  int was_stopped = (c->seq.mode == EP_SEQ_STOP);
  if (mode == EP_SEQ_REC) {
    ep_seq_save_undo(c, c->seq.scene);
  }
  c->seq.mode = mode;
  if (mode == EP_SEQ_STOP) {
    c->seq.cur_step = -1;
    c->seq.last_step_fired = -1;
    c->seq.last_metro_beat = -1;
    c->seq.countin_rem = 0;
    c->seq.countin_phase = 0.0;
    c->seq.fill_ret_scene = -1;
    c->seq.skip_next_mask = 0;
    for (int p = 0; p < EP_PADS; p++) {
      c->seq.pad_last_step[p] = -1;
      c->seq.pad_cur_step[p] = -1;
      c->seq.skip_step[p] = -1;
    }
    memset(c->seq.roll_rem, 0, sizeof c->seq.roll_rem);
    if (c->seq.pend_scene >= 0) {
      c->seq.scene = c->seq.pend_scene;
      c->seq.pend_scene = -1;
    }
  } else if (was_stopped) {
    if (!c->seq.host_playing) {
      c->seq.bar_phase = 0.0;
    }
    c->seq.last_step_fired = -1;
    c->seq.last_metro_beat = -1;
    if (c->seq.chain_on && c->seq.chain_len > 0) {
      c->seq.chain_pos = 0;
      c->seq.scene = c->seq.chain[0] % EP_SCENES;
      c->seq.pend_scene = -1;
    }
    if (mode == EP_SEQ_REC && c->seq.countin_en && !c->seq.host_playing) {
      c->seq.countin_rem = 16;
      c->seq.countin_phase = 0.0;
      trigger_click(c, 1);
      c->seq.last_metro_beat = 0;
    } else {
      c->seq.countin_rem = 0;
      c->seq.countin_phase = 0.0;
    }
    const EpScene* sc = &c->scenes[c->seq.scene];
    for (int p = 0; p < EP_PADS; p++) {
      int ps, pe;
      get_pad_range(sc, p, &ps, &pe);
      int plen = pe - ps;
      double pp = c->seq.host_playing ? fmod(c->seq.bar_phase, (double)plen) : 0.0;
      if (pp < 0.0) pp += (double)plen;
      c->seq.pad_phase[p] = pp;
      c->seq.pad_last_step[p] = c->seq.host_playing ? seq_align_pad_step(pp, plen, 0.35) : -1;
      c->seq.pad_cur_step[p] = -1;
      c->seq.pad_bar[p] = 0;
      c->seq.skip_step[p] = -1;
    }
  }
}

void ep_seq_set_len(EpCore* c, int steps) {
  if (steps < EP_STEPS_MIN) steps = EP_STEPS_MIN;
  if (steps > EP_STEPS) steps = EP_STEPS;
  c->seq.num_steps = steps;
  for (int p = 0; p < EP_PADS; p++) {
    ep_seq_set_pad_range(c, c->seq.scene, p, 0, steps);
  }
}

void ep_seq_set_pad_range(EpCore* c, int scene, int pad, int start_step, int end_step) {
  if (scene < 0 || scene >= EP_SCENES || pad < 0 || pad >= EP_PADS) return;
  if (start_step < 0) start_step = 0;
  if (start_step >= EP_STEPS) start_step = EP_STEPS - 1;
  if (end_step <= start_step) end_step = start_step + 1;
  if (end_step > EP_STEPS) end_step = EP_STEPS;
  c->scenes[scene].pad_start[pad] = (uint8_t)start_step;
  c->scenes[scene].pad_end[pad] = (uint8_t)end_step;
  if (scene == c->seq.scene) {
    int plen = end_step - start_step;
    double len = (double)plen;
    if (c->seq.pad_phase[pad] >= len) {
      c->seq.pad_phase[pad] = fmod(c->seq.pad_phase[pad], len);
    }
    if (c->seq.pad_last_step[pad] >= plen) {
      c->seq.pad_last_step[pad] = plen - 1;
    }
  }
}

void ep_seq_set_quantize(EpCore* c, int q) {
  if (q < 0) q = 0;
  if (q > 100) q = 100;
  c->seq.quantize = q;
}

void ep_seq_request_scene(EpCore* c, int scene) {
  if (scene < 0 || scene >= EP_SCENES) return;
  c->seq.fill_ret_scene = -1;
  if (c->seq.mode == EP_SEQ_STOP) {
    c->seq.scene = scene;
    c->seq.pend_scene = -1;
  } else if (scene == c->seq.scene) {
    c->seq.pend_scene = -1;
  } else {
    c->seq.pend_scene = scene;
  }
}

void ep_seq_request_fill(EpCore* c, int fill_scene) {
  if (fill_scene < 0 || fill_scene >= EP_SCENES) return;
  if (c->seq.mode == EP_SEQ_STOP) {
    c->seq.scene = fill_scene;
    c->seq.pend_scene = -1;
    c->seq.fill_ret_scene = -1;
    return;
  }
  int ret = (c->seq.fill_ret_scene >= 0) ? c->seq.fill_ret_scene : c->seq.scene;
  if (fill_scene == ret) {
    c->seq.fill_ret_scene = -1;
    c->seq.pend_scene = -1;
    return;
  }
  /* Immediately jump into the fill scene aligned to current bar_phase, and queue return at next bar! */
  c->seq.scene = fill_scene;
  c->seq.fill_ret_scene = ret;
  c->seq.pend_scene = ret;
  const EpScene* sc = &c->scenes[fill_scene];
  for (int p = 0; p < EP_PADS; p++) {
    int ps, pe;
    get_pad_range(sc, p, &ps, &pe);
    double plen = (double)(pe - ps);
    double pp = fmod(c->seq.bar_phase, plen);
    if (pp < 0.0) pp += plen;
    c->seq.pad_phase[p] = pp;
    c->seq.pad_last_step[p] = (pp < 0.08) ? -1 : (int)floor(pp);
    c->seq.roll_rem[p] = 0;
  }
}

void ep_seq_sync_host(EpCore* c, double bpm, int playing, double bar_beat, int bpb) {
  if (bpm >= 40.0 && bpm <= 240.0) c->seq.bpm = bpm;
  int was_host = c->seq.host_playing;
  c->seq.host_playing = playing ? 1 : 0;
  if (was_host && !c->seq.host_playing && c->seq.mode != EP_SEQ_STOP) {
    ep_seq_set_mode(c, EP_SEQ_STOP);
    return;
  }
  int just_started = (!was_host && c->seq.host_playing);
  if (just_started && c->seq.mode == EP_SEQ_STOP) {
    ep_seq_set_mode(c, EP_SEQ_PLAY);
  }
  int nsteps = c->seq.num_steps;
  if (nsteps < EP_STEPS_MIN || nsteps > EP_STEPS) nsteps = EP_STEPS_DEF;
  double len = (double)nsteps;
  if (playing && bpb > 0 && bar_beat >= 0.0) {
    double ph = fmod(bar_beat * 4.0, len);
    if (ph < 0.0) ph += len;
    double err = ph - c->seq.bar_phase;
    if (err >  len * 0.5) err -= len;
    if (err < -len * 0.5) err += len;

    const EpScene* sc = &c->scenes[c->seq.scene];
    if (just_started || fabs(err) > 1.0) {
      double tol = just_started ? 0.35 : 0.15;
      c->seq.bar_phase = ph;
      for (int p = 0; p < EP_PADS; p++) {
        int ps, pe;
        get_pad_range(sc, p, &ps, &pe);
        int plen = pe - ps;
        double pp = fmod(ph, (double)plen);
        if (pp < 0.0) pp += (double)plen;
        c->seq.pad_phase[p] = pp;
        c->seq.pad_last_step[p] = seq_align_pad_step(pp, plen, tol);
        c->seq.roll_rem[p] = 0;
      }
    } else if (fabs(err) > 0.002) {
      c->seq.bar_phase = ph;
      for (int p = 0; p < EP_PADS; p++) {
        int ps, pe;
        get_pad_range(sc, p, &ps, &pe);
        double plen = (double)(pe - ps);
        double pp = fmod(c->seq.pad_phase[p] + err, plen);
        if (pp < 0.0) pp += plen;
        c->seq.pad_phase[p] = pp;
      }
    }
  } else if (just_started) {
    /* Host started transport without BBT barBeat: start immediately from step 0 */
    c->seq.bar_phase = 0.0;
    for (int p = 0; p < EP_PADS; p++) {
      c->seq.pad_phase[p] = 0.0;
      c->seq.pad_last_step[p] = -1;
      c->seq.pad_bar[p] = 0;
      c->seq.roll_rem[p] = 0;
    }
  }
}

static inline double step_micro_offset(uint8_t roll_byte) {
  int8_t m = (int8_t)roll_byte >> 2; /* arithmetic shift: -32..+31 */
  return (double)m / 64.0;
}

static inline uint8_t pack_roll_micro(int roll, double micro_steps) {
  int m = (int)llround(micro_steps * 64.0);
  if (m < -30) m = -30;
  if (m > 30)  m = 30;
  return (uint8_t)(((m & 0x3F) << 2) | (roll & 3));
}

void ep_seq_record_hit_ex(EpCore* c, int pad, int vel, int pitch_off, int filt_off) {
  if (c->seq.mode != EP_SEQ_REC || c->seq.countin_rem > 0 || pad < 0 || pad >= EP_PADS || vel <= 0) return;
  EpScene* sc = &c->scenes[c->seq.scene];
  int ps, pe;
  get_pad_range(sc, pad, &ps, &pe);
  int plen = pe - ps;
  double ph = c->seq.pad_phase[pad];
  double nearest = floor(ph + 0.5);
  double err = ph - nearest;
  double keep = 1.0 - clampf((float)c->seq.quantize * 0.01f, 0.0f, 1.0f);
  double micro = err * keep;

  int rel = ((int)llround(nearest)) % plen;
  if (rel < 0) rel += plen;
  int abs_step = ps + rel;
  sc->steps[pad][abs_step].vel = (uint8_t)(vel > 127 ? 127 : vel);
  int old_roll = sc->steps[pad][abs_step].roll & 3;
  sc->steps[pad][abs_step].roll = pack_roll_micro(old_roll, micro);
  if (pitch_off < -24) pitch_off = -24;
  if (pitch_off > 24) pitch_off = 24;
  if (filt_off < -100) filt_off = -100;
  if (filt_off > 100) filt_off = 100;
  sc->steps[pad][abs_step].pitch_off = (int8_t)pitch_off;
  sc->steps[pad][abs_step].filt_off = (int8_t)filt_off;

  int cur_rel = (int)floor(ph) % plen;
  if (rel != cur_rel) {
    c->seq.skip_step[pad] = abs_step;
    c->seq.skip_next_mask |= (uint16_t)(1u << pad);
  }
}

void ep_seq_record_hit(EpCore* c, int pad, int vel) {
  ep_seq_record_hit_ex(c, pad, vel, 0, 0);
}

void ep_seq_clear_pad(EpCore* c, int scene, int pad) {
  if (scene < 0 || scene >= EP_SCENES || pad < 0 || pad >= EP_PADS) return;
  ep_seq_save_undo(c, scene);
  memset(c->scenes[scene].steps[pad], 0, sizeof c->scenes[scene].steps[pad]);
  memset(c->scenes_ext[scene].steps[pad], 0, sizeof c->scenes_ext[scene].steps[pad]);
}

void ep_seq_clear_scene(EpCore* c, int scene) {
  if (scene < 0 || scene >= EP_SCENES) return;
  memset(&c->scenes[scene], 0, sizeof c->scenes[scene]);
  memset(&c->scenes_ext[scene], 0, sizeof c->scenes_ext[scene]);
  init_scene_ranges(&c->scenes[scene]);
}

void ep_seq_copy_scene(EpCore* c, int src_scene, int dst_scene) {
  if (src_scene < 0 || src_scene >= EP_SCENES || dst_scene < 0 || dst_scene >= EP_SCENES) return;
  if (src_scene == dst_scene) return;
  c->scenes[dst_scene] = c->scenes[src_scene];
  c->scenes_ext[dst_scene] = c->scenes_ext[src_scene];
}

void ep_seq_rotate_pad(EpCore* c, int scene, int pad, int dir) {
  if (scene < 0 || scene >= EP_SCENES || pad < 0 || pad >= EP_PADS) return;
  EpScene* sc = &c->scenes[scene];
  EpSceneExt* se = &c->scenes_ext[scene];
  int ps, pe;
  get_pad_range(sc, pad, &ps, &pe);
  int plen = pe - ps;
  if (plen <= 1) return;
  ep_seq_save_undo(c, scene);
  EpStep tmp[EP_STEPS];
  EpStepExt tmp_ext[EP_STEPS];
  for (int i = 0; i < plen; i++) {
    int dst = (dir >= 0) ? ((i + 1) % plen) : ((i + plen - 1) % plen);
    tmp[dst] = sc->steps[pad][ps + i];
    tmp_ext[dst] = se->steps[pad][ps + i];
  }
  for (int i = 0; i < plen; i++) {
    sc->steps[pad][ps + i] = tmp[i];
    se->steps[pad][ps + i] = tmp_ext[i];
  }
}

void ep_seq_euclid_pad(EpCore* c, int scene, int pad, int hits, int rot) {
  if (scene < 0 || scene >= EP_SCENES || pad < 0 || pad >= EP_PADS) return;
  EpScene* sc = &c->scenes[scene];
  EpSceneExt* se = &c->scenes_ext[scene];
  int ps, pe;
  get_pad_range(sc, pad, &ps, &pe);
  int plen = pe - ps;
  if (plen <= 0) return;
  if (hits < 0) hits = 0;
  if (hits > plen) hits = plen;
  ep_seq_save_undo(c, scene);
  int r = ((rot % plen) + plen) % plen;
  for (int i = 0; i < plen; i++) {
    int idx = (i + plen - r) % plen;
    EpStep* st = &sc->steps[pad][ps + i];
    memset(st, 0, sizeof *st);
    memset(&se->steps[pad][ps + i], 0, sizeof se->steps[pad][ps + i]);
    if (hits > 0 && ((idx * hits) % plen) < hits) {
      st->vel = (i % 4 == 0) ? 115 : 95;
    }
  }
}

/* Compute the swing-adjusted phase (0..16) at which step `s` fires */
static double step_trigger_phase(int s, float swing) {
  if ((s & 1) == 0) return (double)s;
  double shift = ((double)clampf(swing, 50.0f, 75.0f) - 50.0) / 50.0;
  return (double)s + shift;
}

static void fire_pad_step(EpCore* c, int p, int abs_step, double samples_per_step) {
  c->seq.pad_cur_step[p] = abs_step;
  const EpScene* sc = &c->scenes[c->seq.scene];
  int skip = (c->seq.skip_step[p] == abs_step && (c->seq.skip_next_mask & (1u << p)));
  if (c->seq.skip_step[p] == abs_step) {
    c->seq.skip_step[p] = -1;
    c->seq.skip_next_mask &= (uint16_t)~(1u << p);
  }
  EpStep st = sc->steps[p][abs_step];
  EpStepExt ext = c->scenes_ext[c->seq.scene].steps[p][abs_step];
  if (st.vel > 0) {
    /* 4-bar trig mask: bit 7 of aux_plock[bar 0..3] set => skip this bar */
    if (ext.aux_plock[c->seq.pad_bar[p] & 3u] & 0x80u) {
      c->seq.roll_rem[p] = 0;
      return;
    }
    int ch = (st.chance == 0 || st.chance > 100) ? 100 : (int)st.chance;
    if (!skip && ch < 100 && rng_pct(&c->rng_state) >= ch) {
      c->seq.roll_rem[p] = 0;
      return;
    }
    if (!skip) {
      trigger_plock_internal(c, p, st.vel, (float)st.pitch_off, (float)st.filt_off, &ext, 0);
    }
    int r = st.roll & 3;
    if (r > 0 && r <= 3) {
      int sub = r + 1; /* 2x, 3x, 4x */
      c->seq.roll_rem[p] = (uint8_t)(sub - 1);
      c->seq.roll_vel[p] = st.vel;
      c->seq.roll_pitch[p] = st.pitch_off;
      c->seq.roll_filt[p] = st.filt_off;
      c->seq.roll_speed[p] = ext.speed_plock;
      for (int a = 0; a < EP_AUX_BUSES; a++) c->seq.roll_aux[p][a] = ext.aux_plock[a];
      c->seq.roll_interval[p] = samples_per_step / (double)sub;
      c->seq.roll_timer[p] = c->seq.roll_interval[p];
    } else {
      c->seq.roll_rem[p] = 0;
    }
  }
}

/* Band-limited windowed-sinc resampler (8-tap for <=1x, adaptive anti-aliased up to 40-tap for >1x). */
static inline void sample_read_hq(const EpSource* s, double pos, double step, float* out_l, float* out_r) {
  int64_t base = (int64_t)floor(pos);
  double frac = pos - (double)base;
  int64_t max_i = s->frames - 1;

  if (step <= 1.0001 && step >= 0.9999 && frac < 1e-6) {
    int64_t i = base < 0 ? 0 : (base > max_i ? max_i : base);
    *out_l = s->data[2 * i];
    *out_r = s->data[2 * i + 1];
    return;
  }

  double cutoff = (step > 1.02) ? (0.92 / step) : 1.0;
  int half = (step > 1.02) ? (int)ceil(4.0 * step) : 4;
  if (half < 4) half = 4;
  if (half > 20) half = 20;

  double inv_half = 1.0 / (double)half;
  double start_x = (double)(-half + 1) - frac;

  double d_sinc = M_PI * cutoff;
  double s_cos_d = cos(d_sinc), s_sin_d = sin(d_sinc);
  double u0 = M_PI * start_x * cutoff;
  double s_sin = sin(u0), s_cos = cos(u0);

  double d_win = M_PI * inv_half;
  double w_cos_d = cos(d_win), w_sin_d = sin(d_win);
  double v0 = M_PI * start_x * inv_half;
  double w_sin = sin(v0), w_cos = cos(v0);

  double sum_l = 0.0, sum_r = 0.0, sum_w = 0.0;
  int count = 2 * half;

  for (int t = 0; t < count; t++) {
    int k = -half + 1 + t;
    double x = (double)k - frac;
    double u = M_PI * x * cutoff;
    double sinc = (fabs(u) < 1e-6) ? 1.0 : (s_sin / u);
    double win = 0.5 * (1.0 + w_cos);
    double w = sinc * win;

    int64_t idx = base + k;
    if (idx < 0) idx = 0;
    else if (idx > max_i) idx = max_i;

    sum_l += w * (double)s->data[2 * idx];
    sum_r += w * (double)s->data[2 * idx + 1];
    sum_w += w;

    double ns = s_sin * s_cos_d + s_cos * s_sin_d;
    double nc = s_cos * s_cos_d - s_sin * s_sin_d;
    s_sin = ns; s_cos = nc;

    double nws = w_sin * w_cos_d + w_cos * w_sin_d;
    double nwc = w_cos * w_cos_d - w_sin * w_sin_d;
    w_sin = nws; w_cos = nwc;
  }

  double inv_w = (fabs(sum_w) > 1e-9) ? (1.0 / sum_w) : 1.0;
  *out_l = (float)(sum_l * inv_w);
  *out_r = (float)(sum_r * inv_w);
}

/* Two-stage overlap-centered WSOLA phase alignment for spawning a grain near target_pos.
 * Aligns the midpoint of the upcoming crossfade (offset = hop/2) to exact 1-sample accuracy
 * across a +-640-sample (~13.3 ms, down to 75 Hz) search window, and returns the normalized
 * correlation in [0..1] for constant-energy crossfade compensation. */
static double wsola_align_pos(const EpSource* s, double target_pos, double ref_pos,
                              double lo, double hi, double hop_frames, int reverse,
                              float* out_corr) {
  if (out_corr) *out_corr = 0.5f;
  if (!s || !s->data || s->frames < 32) return target_pos;
  int64_t ilo = (int64_t)lo;
  int64_t ihi = (int64_t)hi;
  if (ilo < 0) ilo = 0;
  if (ihi >= s->frames) ihi = s->frames - 1;
  if (ihi - ilo < 128) return target_pos;

  const int dir = reverse ? -1 : 1;
  const int64_t mid_off = (int64_t)llround(hop_frames * 0.35);
  int64_t ref_i = (int64_t)llround(ref_pos);
  int64_t tgt_i = (int64_t)llround(target_pos);
  if (ref_i < ilo) ref_i = ilo;
  if (ref_i > ihi) ref_i = ihi;

  /* Stage 1 (coarse): 20 taps spaced by 8 samples (~3.3 ms), search +-640 samples step 8 */
  const int c_stride = 8;
  const int c_taps = 20;
  const int c_span = (c_taps - 1) * c_stride;
  float c_tmpl[20];
  float c_ref_e = 0.0f;
  int64_t ref_m = ref_i + mid_off * dir;
  for (int k = 0; k < c_taps; k++) {
    int64_t idx = ref_m + (int64_t)(k * c_stride * dir);
    if (idx < ilo) idx = ilo;
    else if (idx > ihi) idx = ihi;
    float m = 0.5f * (s->data[idx * 2] + s->data[idx * 2 + 1]);
    c_tmpl[k] = m;
    c_ref_e += m * m;
  }
  if (c_ref_e < 1e-8f) return target_pos;

  const int search = 640;
  int64_t c_min = tgt_i - search;
  int64_t c_max = tgt_i + search;
  int64_t min_valid = reverse ? (ilo + mid_off + c_span) : ilo;
  int64_t max_valid = reverse ? ihi : (ihi - mid_off - c_span);
  if (min_valid > max_valid) return target_pos;
  if (c_min < min_valid) c_min = min_valid;
  if (c_max > max_valid) c_max = max_valid;
  if (c_min > c_max) return target_pos;

  int64_t best_coarse = tgt_i;
  if (best_coarse < c_min) best_coarse = c_min;
  if (best_coarse > c_max) best_coarse = c_max;
  float best_score = -1e30f;
  for (int64_t cand = c_min; cand <= c_max; cand += 8) {
    float dot = 0.0f, ce = 0.0f;
    int64_t cm = cand + mid_off * dir;
    for (int k = 0; k < c_taps; k++) {
      int64_t idx = cm + (int64_t)(k * c_stride * dir);
      float m = 0.5f * (s->data[idx * 2] + s->data[idx * 2 + 1]);
      dot += c_tmpl[k] * m;
      ce += m * m;
    }
    if (ce > 1e-8f) {
      float score = dot / sqrtf(ce * c_ref_e);
      if (score > best_score) {
        best_score = score;
        best_coarse = cand;
      }
    }
  }

  /* Stage 2 (fine): exact 1-sample search around best_coarse +-8 with 24 denser taps (stride 3) */
  const int f_stride = 3;
  const int f_taps = 24;
  float f_tmpl[24];
  float f_ref_e = 0.0f;
  for (int k = 0; k < f_taps; k++) {
    int64_t idx = ref_m + (int64_t)(k * f_stride * dir);
    if (idx < ilo) idx = ilo;
    else if (idx > ihi) idx = ihi;
    float m = 0.5f * (s->data[idx * 2] + s->data[idx * 2 + 1]);
    f_tmpl[k] = m;
    f_ref_e += m * m;
  }
  if (f_ref_e < 1e-8f) return (double)best_coarse;

  int64_t f_min = best_coarse - 8;
  int64_t f_max = best_coarse + 8;
  if (f_min < c_min) f_min = c_min;
  if (f_max > c_max) f_max = c_max;

  int64_t best_fine = best_coarse;
  float best_fscore = -1e30f;
  for (int64_t cand = f_min; cand <= f_max; cand++) {
    float dot = 0.0f, ce = 0.0f;
    int64_t cm = cand + mid_off * dir;
    for (int k = 0; k < f_taps; k++) {
      int64_t idx = cm + (int64_t)(k * f_stride * dir);
      if (idx < ilo) idx = ilo;
      else if (idx > ihi) idx = ihi;
      float m = 0.5f * (s->data[idx * 2] + s->data[idx * 2 + 1]);
      dot += f_tmpl[k] * m;
      ce += m * m;
    }
    if (ce > 1e-8f) {
      float score = dot / sqrtf(ce * f_ref_e);
      if (score > best_fscore) {
        best_fscore = score;
        best_fine = cand;
      }
    }
  }
  if (out_corr) {
    *out_corr = best_fscore < 0.0f ? 0.0f : (best_fscore > 1.0f ? 1.0f : best_fscore);
  }
  return (double)best_fine;
}

/* Render a contiguous voice block without sequencer events inside it */
static void render_voices(EpCore* c, float* out_l, float* out_r,
                          float* const aux_l[EP_AUX_BUSES],
                          float* const aux_r[EP_AUX_BUSES],
                          uint32_t off, uint32_t nframes, int sel_pad) {
  float* ol_buf = out_l + off;
  float* or_buf = out_r + off;
  memset(ol_buf, 0, nframes * sizeof(float));
  memset(or_buf, 0, nframes * sizeof(float));
  float* al[EP_AUX_BUSES] = { 0 };
  float* ar[EP_AUX_BUSES] = { 0 };
  for (int a = 0; a < EP_AUX_BUSES; a++) {
    if (aux_l && aux_r && aux_l[a] && aux_r[a]) {
      al[a] = aux_l[a] + off;
      ar[a] = aux_r[a] + off;
      memset(al[a], 0, nframes * sizeof(float));
      memset(ar[a], 0, nframes * sizeof(float));
    }
  }

  const int solo_active = any_solo(c);
  const float act_decay = (float)exp(-(double)nframes / (0.14 * c->sr));
  const float env_atk = 1.0f - (float)exp(-1.0 / (0.002 * c->sr));
  const float env_rel = 1.0f - (float)exp(-1.0 / (0.055 * c->sr));
  /* Smooth choke-group mute/solo audibility gain per block (click-free 3 ms ramp) */
  float cg_step = (float)nframes / (float)(0.003 * c->sr + 1.0);
  if (cg_step > 1.0f) cg_step = 1.0f;
  for (int g = 0; g <= EP_CHOKE_MAX; g++) {
    float tgt = 1.0f;
    if (c->choke_solo_mask) {
      tgt = (g >= 1 && (c->choke_solo_mask & (1u << (g - 1)))) ? 1.0f : 0.0f;
    } else if (g >= 1 && (c->choke_mute_mask & (1u << (g - 1)))) {
      tgt = 0.0f;
    }
    if (c->choke_env[g] < tgt) {
      c->choke_env[g] += cg_step;
      if (c->choke_env[g] > tgt) c->choke_env[g] = tgt;
    } else if (c->choke_env[g] > tgt) {
      c->choke_env[g] -= cg_step;
      if (c->choke_env[g] < tgt) c->choke_env[g] = tgt;
    }
  }
  for (int i = 0; i < EP_PADS; i++) {
    c->activity[i] *= act_decay;
    if (c->activity[i] < 0.002f) c->activity[i] = 0.0f;
    for (int k = 0; k < EP_LFOS; k++) {
      double hz = lfo_effective_hz(c->pad[i].lfo_wave[k], c->pad[i].lfo_rate[k], c->seq.bpm);
      c->lfo_phase[i][k] += (hz * (double)nframes) / c->sr;
      if (c->lfo_phase[i][k] >= 1.0) {
        c->lfo_phase[i][k] -= floor(c->lfo_phase[i][k]);
        c->lfo_sh[i][k] = rng_bipolar(&c->rng_state);
      }
      c->lfo_val[i][k] = lfo_eval(c->pad[i].lfo_wave[k], c->lfo_phase[i][k], c->lfo_sh[i][k]);
    }
  }

  float sel_ph = -1.0f;
  uint64_t sel_newest = 0;

  for (int vi = 0; vi < EP_VOICES; vi++) {
    EpVoice* v = &c->voices[vi];
    if (!v->active) continue;

    const int pad = v->pad;
    const EpSource* s = &c->src[pad];
    const EpPadParams* p = &c->pad[pad];
    if (!s->data || s->frames <= 0 || v->gen != c->gen[pad]) {
      v->active = 0;
      continue;
    }

    int audible = solo_active ? p->solo : !p->mute;
    int cg = (p->choke >= 1 && p->choke <= EP_CHOKE_MAX) ? p->choke : 0;
    float cg_gain = c->choke_env[cg];
    float eff_level = clampf(p->level + pad_mod_sum(c, v, pad, EP_MDST_LEVEL), 0.0f, 150.0f);
    float pad_gain = audible ? (clampf(eff_level * 0.01f, 0.0f, 1.5f) * v->vel_gain * cg_gain) : 0.0f;
    float aux_amt[EP_AUX_BUSES];
    for (int a = 0; a < EP_AUX_BUSES; a++) {
      float ea = (v->plock_aux[a] >= 0.0f) ? v->plock_aux[a] : p->aux[a];
      if (a == 0) ea += pad_mod_sum(c, v, pad, EP_MDST_AUX1);
      else if (a == 1) ea += pad_mod_sum(c, v, pad, EP_MDST_AUX2);
      aux_amt[a] = (audible && cg_gain > 0.001f && al[a] && ar[a]) ? clampf(ea * 0.01f, 0.0f, 1.0f) : 0.0f;
    }

    float eff_pan = clampf(p->pan + pad_mod_sum(c, v, pad, EP_MDST_PAN), -100.0f, 100.0f);
    float pan_norm = eff_pan * 0.01f;
    float angle = (pan_norm + 1.0f) * (float)(0.25 * M_PI);
    float gain_l = pad_gain * cosf(angle) * 1.41421356f;
    float gain_r = pad_gain * sinf(angle) * 1.41421356f;

    float eff_pitch = clampf(p->pitch + v->plock_pitch + pad_mod_sum(c, v, pad, EP_MDST_PITCH) * 0.12f, -36.0f, 36.0f);
    double base_step = ((double)s->rate / c->sr) * pow(2.0, (double)eff_pitch / 12.0);
    float eff_speed = (v->plock_speed >= 25.0f) ? v->plock_speed : p->speed;
    double speed_ratio = (double)clampf(eff_speed, 25.0f, 200.0f) * 0.01;
    int stretch_on = fabs(speed_ratio - 1.0) >= 0.005;
    double grain_sec = (speed_ratio < 1.0) ? 0.072 : 0.048;
    double hop_frames = 0.5 * grain_sec * c->sr * base_step;
    if (stretch_on) {
      v->gr_inc = 1.0f / (float)(c->sr * grain_sec + 1.0);
    } else if (v->gr_init) {
      float w0 = 0.5f * (1.0f - cosf(2.0f * (float)M_PI * v->gr_phase));
      double snap = (w0 >= 0.5f) ? v->gr_pos[0] : v->gr_pos[1];
      if (snap < v->start_frame) snap = v->start_frame;
      if (snap > v->end_frame) snap = v->end_frame;
      v->pos = snap;
      v->gr_init = 0;
    }
    float punch_st = clampf(p->punch, -100.0f, 100.0f) * 0.24f;

    float filt = clampf(p->filter + v->plock_filter + pad_mod_sum(c, v, pad, EP_MDST_FILTER), -100.0f, 100.0f);
    float reso_n = clampf(p->reso, 0.0f, 100.0f) * 0.01f;
    float k = 1.40f - 1.25f * reso_n; /* reso=20% -> k=1.15; reso=100% -> k=0.15 */
    int filt_mode = 0;
    float g = 0.0f, a1 = 0.0f, a2 = 0.0f, a3 = 0.0f;
    if (filt < -1.0f) {
      filt_mode = -1;
      float t = (100.0f + filt) / 100.0f;
      float fc = 80.0f * powf(250.0f, t);
      if (fc > 0.45f * (float)c->sr) fc = 0.45f * (float)c->sr;
      g = tanf((float)M_PI * fc / (float)c->sr);
      a1 = 1.0f / (1.0f + g * (g + k));
      a2 = g * a1;
      a3 = g * a2;
    } else if (filt > 1.0f) {
      filt_mode = 1;
      float t = filt / 100.0f;
      float fc = 20.0f * powf(400.0f, t);
      if (fc > 0.45f * (float)c->sr) fc = 0.45f * (float)c->sr;
      g = tanf((float)M_PI * fc / (float)c->sr);
      a1 = 1.0f / (1.0f + g * (g + k));
      a2 = g * a1;
      a3 = g * a2;
    }

    float drive = clampf(p->drive + pad_mod_sum(c, v, pad, EP_MDST_DRIVE), 0.0f, 100.0f);
    float sat_gain = 1.0f + (drive < 50.0f ? drive : 50.0f) * 0.10f;
    float crush_amt = drive > 50.0f ? (drive - 50.0f) * 0.02f : 0.0f;
    float hold_inc = crush_amt > 0.0f ? 1.0f / (1.0f + crush_amt * 15.0f) : 1.0f;
    float q_steps = crush_amt > 0.0f ? (64.0f - crush_amt * 56.0f) : 0.0f;

    float pw = clampf((p->width + pad_mod_sum(c, v, pad, EP_MDST_WIDTH)) * 0.01f, -1.0f, 1.0f);
    int wid_active = fabsf(pw) > 0.005f;
    int wid_tap1 = (int)(c->sr * 0.0065);
    int wid_tap2 = (int)(c->sr * 0.0135);
    if (wid_tap1 < 32) wid_tap1 = 32;
    if (wid_tap1 > 480) wid_tap1 = 480;
    if (wid_tap2 < 64) wid_tap2 = 64;
    if (wid_tap2 > 1000) wid_tap2 = 1000;
    float wid_lp_a = (float)exp(-2.0 * M_PI * 140.0 / c->sr);
    float ap1_g = 0.87f;
    float ap2_g = 0.52f;
    double loop_len = v->end_frame - v->start_frame;
    double end_fade_frames = base_step * speed_ratio * (c->sr * (EP_END_FADE_MS * 0.001));
    double max_end_fade = loop_len * 0.25;
    if (end_fade_frames > max_end_fade) end_fade_frames = max_end_fade;
    double inv_end_fade = (end_fade_frames > 1e-6) ? (1.0 / end_fade_frames) : 0.0;
    double gr_edge_frames = base_step * (c->sr * 0.003);
    if (gr_edge_frames > max_end_fade) gr_edge_frames = max_end_fade;
    double inv_gr_edge = (gr_edge_frames > 1e-6) ? (1.0 / gr_edge_frames) : 0.0;
    double loop_xfade = base_step * (c->sr * 0.004);
    if (loop_xfade > max_end_fade) loop_xfade = max_end_fade;
    double inv_loop_xfade = (loop_xfade > 1e-6) ? (1.0 / loop_xfade) : 0.0;

    float peak_voice = 0.0f;

    for (uint32_t i = 0; i < nframes; i++) {
      if (v->loop_mode && loop_len > 1.0) {
        if (v->pos >= v->end_frame) {
          v->pos = v->start_frame + fmod(v->pos - v->start_frame, loop_len);
        }
      } else if (v->reverse) {
        if (v->pos < v->start_frame) { v->active = 0; break; }
      } else {
        if (v->pos >= v->end_frame) { v->active = 0; break; }
      }

      double step = base_step;
      if (punch_st != 0.0f && v->punch_env > 0.001f) {
        step *= pow(2.0, (double)(punch_st * v->punch_env) / 12.0);
        v->punch_env *= v->punch_coef;
      }

      float l = 0.0f, r = 0.0f;
      if (!stretch_on) {
        sample_read_hq(s, v->pos, step, &l, &r);
        if (v->loop_mode && inv_loop_xfade > 0.0 && loop_len > 16.0) {
          double rem = v->end_frame - v->pos;
          if (rem < loop_xfade && rem >= 0.0) {
            float t = (float)(rem * inv_loop_xfade);
            float w_end = t * t * (3.0f - 2.0f * t);
            float sl = 0.0f, sr_ = 0.0f;
            sample_read_hq(s, v->start_frame + (loop_xfade - rem), step, &sl, &sr_);
            l = l * w_end + sl * (1.0f - w_end);
            r = r * w_end + sr_ * (1.0f - w_end);
          }
        }
      } else {
        if (!v->gr_init) {
          v->gr_init = 1;
          v->gr_phase = 0.0f;
          v->gr_corr = 1.0f;
          v->gr_pos[0] = v->pos;
          v->gr_pos[1] = v->pos;
        }
        float w0 = 0.5f * (1.0f - cosf(2.0f * (float)M_PI * v->gr_phase));
        float w1 = 1.0f - w0;
        float l0 = 0.0f, r0 = 0.0f, l1 = 0.0f, r1 = 0.0f;
        for (int gk = 0; gk < 2; gk++) {
          double gp = v->gr_pos[gk];
          if (gp >= v->start_frame && gp <= v->end_frame) {
            float gl_s = 0.0f, gr_s = 0.0f;
            sample_read_hq(s, gp, step, &gl_s, &gr_s);
            if (!v->loop_mode && inv_gr_edge > 0.0) {
              double d_lo = gp - v->start_frame;
              double d_hi = v->end_frame - gp;
              double d_min = d_lo < d_hi ? d_lo : d_hi;
              if (d_min < gr_edge_frames) {
                float t = (float)(d_min * inv_gr_edge);
                if (t < 0.0f) t = 0.0f;
                if (t > 1.0f) t = 1.0f;
                float eg = t * t * (3.0f - 2.0f * t);
                gl_s *= eg;
                gr_s *= eg;
              }
            }
            if (gk == 0) { l0 = gl_s; r0 = gr_s; }
            else         { l1 = gl_s; r1 = gr_s; }
          }
        }
        float denom = sqrtf(w0 * w0 + w1 * w1 + 2.0f * v->gr_corr * w0 * w1);
        float comp = (denom > 0.25f) ? (1.0f / denom) : 1.0f;
        l = (l0 * w0 + l1 * w1) * comp;
        r = (r0 * w0 + r1 * w1) * comp;
      }
      float env_in = 0.5f * (fabsf(l) + fabsf(r)) * v->env;
      v->env_fol += (env_in > v->env_fol ? env_atk : env_rel) * (env_in - v->env_fol);

      if (drive > 0.5f) {
        l = fast_tanh(l * sat_gain);
        r = fast_tanh(r * sat_gain);
        if (crush_amt > 0.0f) {
          v->hold_phase += hold_inc;
          if (v->hold_phase >= 1.0f) {
            v->hold_phase -= 1.0f;
            v->hold_l = floorf(l * q_steps + 0.5f) / q_steps;
            v->hold_r = floorf(r * q_steps + 0.5f) / q_steps;
          }
          l = v->hold_l;
          r = v->hold_r;
        }
      }

      if (filt_mode != 0) {
        float v3l = l - v->ic2_l;
        float v1l = a1 * v->ic1_l + a2 * v3l;
        float v2l = v->ic2_l + a2 * v->ic1_l + a3 * v3l;
        v->ic1_l = 2.0f * v1l - v->ic1_l;
        v->ic2_l = 2.0f * v2l - v->ic2_l;
        l = (filt_mode < 0) ? v2l : (l - k * v1l - v2l);

        float v3r = r - v->ic2_r;
        float v1r = a1 * v->ic1_r + a2 * v3r;
        float v2r = v->ic2_r + a2 * v->ic1_r + a3 * v3r;
        v->ic1_r = 2.0f * v1r - v->ic1_r;
        v->ic2_r = 2.0f * v2r - v->ic2_r;
        r = (filt_mode < 0) ? v2r : (r - k * v1r - v2r);
      }

      if (wid_active) {
        if (pw < 0.0f) {
          float mid = 0.5f * (l + r);
          float side = 0.5f * (l - r) * (1.0f + pw);
          l = mid + side;
          r = mid - side;
        } else {
          v->wid_lp_l = wid_lp_a * v->wid_lp_l + (1.0f - wid_lp_a) * l;
          v->wid_lp_r = wid_lp_a * v->wid_lp_r + (1.0f - wid_lp_a) * r;
          float hi_l = l - v->wid_lp_l;
          float hi_r = r - v->wid_lp_r;
          float hi_mid = 0.5f * (hi_l + hi_r);
          float hi_side = 0.5f * (hi_l - hi_r) * (1.0f + 1.5f * pw);

          float ap1 = -ap1_g * hi_mid + v->wid_ap1_x + ap1_g * v->wid_ap1_y;
          v->wid_ap1_x = hi_mid;
          v->wid_ap1_y = ap1;
          float ap2 = -ap2_g * ap1 + v->wid_ap2_x + ap2_g * v->wid_ap2_y;
          v->wid_ap2_x = ap1;
          v->wid_ap2_y = ap2;

          int wp = v->wid_pos;
          float d1 = v->wid_buf[(wp - wid_tap1) & 1023];
          float d2 = v->wid_buf[(wp - wid_tap2) & 1023];
          v->wid_buf[wp] = hi_mid;
          v->wid_pos = (wp + 1) & 1023;

          float synth_side = (0.55f * ap2 + 0.70f * d1 - 0.50f * d2) * pw;
          float total_side = hi_side + synth_side;
          float mid_att = 1.0f - 0.25f * pw;
          l = v->wid_lp_l + hi_mid * mid_att + total_side;
          r = v->wid_lp_r + hi_mid * mid_att - total_side;
        }
      }

      float atk_g = 1.0f;
      if (v->atk_env < 1.0f) {
        float t = v->atk_env;
        atk_g = t * t * (3.0f - 2.0f * t);
        v->atk_env += v->atk_inc;
        if (v->atk_env > 1.0f) v->atk_env = 1.0f;
      }

      float fg = v->fade;
      if (v->fade_step > 0.0f) {
        fg = fg * fg * (3.0f - 2.0f * fg);
      }
      float end_fg = 1.0f;
      if (!v->loop_mode && inv_end_fade > 0.0) {
        double rem_frames = v->reverse ? (v->pos - v->start_frame) : (v->end_frame - v->pos);
        if (rem_frames < end_fade_frames) {
          float t = (float)(rem_frames * inv_end_fade);
          if (t < 0.0f) t = 0.0f;
          if (t > 1.0f) t = 1.0f;
          end_fg = t * t * (3.0f - 2.0f * t);
        }
      }
      float amp = atk_g * v->env * fg * end_fg;
      float ol = l * amp * gain_l;
      float or_ = r * amp * gain_r;
      ol_buf[i] += ol;
      or_buf[i] += or_;
      for (int a = 0; a < EP_AUX_BUSES; a++) {
        if (aux_amt[a] > 0.005f) {
          al[a][i] += ol * aux_amt[a];
          ar[a][i] += or_ * aux_amt[a];
        }
      }

      float m = fabsf(ol) > fabsf(or_) ? fabsf(ol) : fabsf(or_);
      if (m > peak_voice) peak_voice = m;

      double gstep = v->reverse ? -step : step;
      if (!stretch_on) {
        v->pos += gstep;
      } else {
        v->pos += gstep * speed_ratio;
        for (int k = 0; k < 2; k++) {
          v->gr_pos[k] += gstep;
          if (v->loop_mode && loop_len > 1.0) {
            if (v->gr_pos[k] >= v->end_frame) {
              v->gr_pos[k] = v->start_frame + fmod(v->gr_pos[k] - v->start_frame, loop_len);
            } else if (v->gr_pos[k] < v->start_frame) {
              v->gr_pos[k] = v->end_frame - fmod(v->start_frame - v->gr_pos[k], loop_len);
            }
          }
        }
        float prev_ph = v->gr_phase;
        v->gr_phase += v->gr_inc;
        if (prev_ph < 0.5f && v->gr_phase >= 0.5f) {
          v->gr_pos[1] = wsola_align_pos(s, v->pos, v->gr_pos[0], v->start_frame, v->end_frame,
                                         hop_frames, v->reverse, &v->gr_corr);
        }
        if (v->gr_phase >= 1.0f) {
          v->gr_phase -= 1.0f;
          v->gr_pos[0] = wsola_align_pos(s, v->pos, v->gr_pos[1], v->start_frame, v->end_frame,
                                         hop_frames, v->reverse, &v->gr_corr);
        }
      }

      if (!v->full_sample) {
        v->env *= v->decay_coef;
        if (v->env < 0.0005f) { v->active = 0; break; }
      }
      if (v->fade_step > 0.0f) {
        v->fade -= v->fade_step;
        if (v->fade <= 0.0f) { v->active = 0; break; }
      }
    }

    if (peak_voice > c->activity[pad]) {
      c->activity[pad] = peak_voice > 1.0f ? 1.0f : peak_voice;
    }
    /* Keep latched Loop pads visibly lit even during silent gaps until toggled off */
    if (v->active && v->loop_mode && !v->gate_mode && v->fade_step == 0.0f && c->activity[pad] < 0.22f) {
      c->activity[pad] = 0.22f;
    }

    if (v->active && pad == sel_pad && v->age > sel_newest && s->frames > 1) {
      sel_newest = v->age;
      sel_ph = clampf((float)(v->pos / (double)(s->frames - 1)), 0.0f, 1.0f);
    }
  }

  c->sel_playhead = sel_ph;

  /* Play Mode Master Performance FX:
   * 1) Aux1 Throw (momentary full send to Aux 1 before Break mute)
   * 2) Punch-in Stutter (1/4, 1/8, 1/16) & Tape Stop (master ring buffer)
   * 3) Master DJ Filter (LP/HP + Reso with click-free center crossfade)
   * 4) Drop / Break (mutes Main Out smoothly while Aux 1..4 tails keep ringing) */
  {
    const uint32_t fx_mask = EP_FX_BUF_LEN - 1u;
    const float ramp_3ms = 1.0f / (float)(0.003 * c->sr + 1.0);
    const float filt_s_coef = 1.0f - (float)exp(-1.0 / (0.012 * c->sr));
    const float tape_dec = 1.0f / (float)(0.45 * c->sr + 1.0);
    const double bpm_cl = c->seq.bpm < 40.0 ? 40.0 : (c->seq.bpm > 240.0 ? 240.0 : c->seq.bpm);

    /* Detect FX engage / mode switch */
    if (c->perf_fx != EP_FX_NONE && c->perf_fx != c->perf_fx_cur) {
      int prev_fx = c->perf_fx_cur;
      c->perf_fx_cur = c->perf_fx;
      if (c->perf_fx == EP_FX_STUT_4 || c->perf_fx == EP_FX_STUT_8 || c->perf_fx == EP_FX_STUT_16) {
        double beats = (c->perf_fx == EP_FX_STUT_4) ? 1.0 : ((c->perf_fx == EP_FX_STUT_8) ? 0.5 : 0.25);
        uint32_t llen = (uint32_t)llround((60.0 / bpm_cl) * beats * c->sr);
        if (llen < 256u) llen = 256u;
        if (llen > EP_FX_BUF_LEN - 256u) llen = EP_FX_BUF_LEN - 256u;
        c->fx_loop_len = llen;
        if (prev_fx == EP_FX_STUT_4 || prev_fx == EP_FX_STUT_8 || prev_fx == EP_FX_STUT_16) {
          c->fx_read_pos = fmod(c->fx_read_pos, (double)llen);
        } else {
          c->fx_loop_start = (c->fx_write - llen) & fx_mask;
          c->fx_read_pos = 0.0;
        }
      } else if (c->perf_fx == EP_FX_TAPE_STOP) {
        c->fx_read_pos = (double)c->fx_write;
        c->fx_tape_rate = 1.0f;
      }
    }

    const float throw_tgt = c->perf_aux1_throw ? 1.0f : 0.0f;
    const float break_tgt = c->perf_break ? 1.0f : 0.0f;
    const float fx_tgt = (c->perf_fx != EP_FX_NONE) ? 1.0f : 0.0f;

    for (uint32_t i = 0; i < nframes; i++) {
      float l = ol_buf[i];
      float r = or_buf[i];

      /* Aux1 Throw: smoothly blend Aux 1 toward 100% of summed dry mix */
      if (c->perf_throw_env < throw_tgt) {
        c->perf_throw_env += ramp_3ms;
        if (c->perf_throw_env > throw_tgt) c->perf_throw_env = throw_tgt;
      } else if (c->perf_throw_env > throw_tgt) {
        c->perf_throw_env -= ramp_3ms;
        if (c->perf_throw_env < throw_tgt) c->perf_throw_env = throw_tgt;
      }
      if (c->perf_throw_env > 0.0005f && al[0] && ar[0]) {
        al[0][i] += (l - al[0][i]) * c->perf_throw_env;
        ar[0][i] += (r - ar[0][i]) * c->perf_throw_env;
      }

      /* Stutter / Tape Stop ring buffer */
      if (c->fx_wet < fx_tgt) {
        c->fx_wet += ramp_3ms;
        if (c->fx_wet > fx_tgt) c->fx_wet = fx_tgt;
      } else if (c->fx_wet > fx_tgt) {
        c->fx_wet -= ramp_3ms;
        if (c->fx_wet <= 0.0f) {
          c->fx_wet = 0.0f;
          if (c->perf_fx == EP_FX_NONE) c->perf_fx_cur = EP_FX_NONE;
        }
      }

      int active_fx = c->perf_fx_cur;
      if (active_fx == EP_FX_NONE) {
        c->fx_buf_l[c->fx_write] = l;
        c->fx_buf_r[c->fx_write] = r;
        c->fx_write = (c->fx_write + 1u) & fx_mask;
      } else if (active_fx == EP_FX_TAPE_STOP) {
        c->fx_buf_l[c->fx_write] = l;
        c->fx_buf_r[c->fx_write] = r;
        c->fx_write = (c->fx_write + 1u) & fx_mask;
        float fl = 0.0f, fr = 0.0f;
        if (c->fx_tape_rate > 0.001f) {
          uint32_t i0 = ((uint32_t)c->fx_read_pos) & fx_mask;
          uint32_t i1 = (i0 + 1u) & fx_mask;
          float frac = (float)(c->fx_read_pos - floor(c->fx_read_pos));
          fl = c->fx_buf_l[i0] + (c->fx_buf_l[i1] - c->fx_buf_l[i0]) * frac;
          fr = c->fx_buf_r[i0] + (c->fx_buf_r[i1] - c->fx_buf_r[i0]) * frac;
          float amp = c->fx_tape_rate < 0.08f ? (c->fx_tape_rate / 0.08f) : 1.0f;
          fl *= amp;
          fr *= amp;
          c->fx_read_pos += (double)c->fx_tape_rate;
          if (c->fx_read_pos >= (double)EP_FX_BUF_LEN) c->fx_read_pos -= (double)EP_FX_BUF_LEN;
          c->fx_tape_rate -= tape_dec;
          if (c->fx_tape_rate < 0.0f) c->fx_tape_rate = 0.0f;
        }
        l = l + (fl - l) * c->fx_wet;
        r = r + (fr - r) * c->fx_wet;
      } else {
        /* Stutter loop playback (keep ring buffer frozen so long holds never overwrite slice) */
        uint32_t llen = c->fx_loop_len > 256u ? c->fx_loop_len : 256u;
        uint32_t rp = (uint32_t)c->fx_read_pos;
        if (rp >= llen) rp = 0;
        uint32_t ridx = (c->fx_loop_start + rp) & fx_mask;
        float fl = c->fx_buf_l[ridx];
        float fr = c->fx_buf_r[ridx];
        /* Tiny 64-sample wrap crossfade at loop end for click-free repeats */
        const uint32_t xf = 64u;
        if (llen > xf * 2u && rp >= llen - xf) {
          uint32_t k = rp - (llen - xf);
          float a = (float)k / (float)xf;
          uint32_t widx = (c->fx_loop_start + k) & fx_mask;
          fl = fl * (1.0f - a) + c->fx_buf_l[widx] * a;
          fr = fr * (1.0f - a) + c->fx_buf_r[widx] * a;
        }
        rp++;
        if (rp >= llen) rp = 0;
        c->fx_read_pos = (double)rp;
        l = l + (fl - l) * c->fx_wet;
        r = r + (fr - r) * c->fx_wet;
      }

      /* Master DJ Filter (LP/HP + Reso with smooth ramping & clickless center crossfade) */
      c->perf_filter_s += filt_s_coef * (c->perf_filter - c->perf_filter_s);
      c->perf_reso_s   += filt_s_coef * (c->perf_reso - c->perf_reso_s);
      float f_abs = fabsf(c->perf_filter_s);
      if (f_abs > 0.25f) {
        float rn = clampf(c->perf_reso_s, 0.0f, 100.0f) * 0.01f;
        float mk = 1.40f - 1.22f * rn;
        float mfc;
        if (c->perf_filter_s < 0.0f) {
          float t = (100.0f + c->perf_filter_s) * 0.01f;
          mfc = 60.0f * powf(300.0f, t);
        } else {
          float t = c->perf_filter_s * 0.01f;
          mfc = 20.0f * powf(500.0f, t);
        }
        if (mfc > 0.45f * (float)c->sr) mfc = 0.45f * (float)c->sr;
        float mg_f = tanf((float)M_PI * mfc / (float)c->sr);
        float ma1 = 1.0f / (1.0f + mg_f * (mg_f + mk));
        float ma2 = mg_f * ma1;
        float ma3 = mg_f * ma2;

        float v3l = l - c->mf_ic2_l;
        float v1l = ma1 * c->mf_ic1_l + ma2 * v3l;
        float v2l = c->mf_ic2_l + ma2 * c->mf_ic1_l + ma3 * v3l;
        c->mf_ic1_l = 2.0f * v1l - c->mf_ic1_l;
        c->mf_ic2_l = 2.0f * v2l - c->mf_ic2_l;
        float fl = (c->perf_filter_s < 0.0f) ? v2l : (l - mk * v1l - v2l);

        float v3r = r - c->mf_ic2_r;
        float v1r = ma1 * c->mf_ic1_r + ma2 * v3r;
        float v2r = c->mf_ic2_r + ma2 * c->mf_ic1_r + ma3 * v3r;
        c->mf_ic1_r = 2.0f * v1r - c->mf_ic1_r;
        c->mf_ic2_r = 2.0f * v2r - c->mf_ic2_r;
        float fr = (c->perf_filter_s < 0.0f) ? v2r : (r - mk * v1r - v2r);

        float fwet = f_abs < 5.0f ? (f_abs * 0.2f) : 1.0f;
        l = l + (fl - l) * fwet;
        r = r + (fr - r) * fwet;
      } else {
        c->mf_ic1_l = c->mf_ic2_l = c->mf_ic1_r = c->mf_ic2_r = 0.0f;
      }

      /* Drop / Break: smoothly mute Main Out while Aux 1..4 tails keep ringing */
      if (c->perf_break_env < break_tgt) {
        c->perf_break_env += ramp_3ms;
        if (c->perf_break_env > break_tgt) c->perf_break_env = break_tgt;
      } else if (c->perf_break_env > break_tgt) {
        c->perf_break_env -= ramp_3ms;
        if (c->perf_break_env < break_tgt) c->perf_break_env = break_tgt;
      }
      if (c->perf_break_env > 0.0005f) {
        float bg = 1.0f - c->perf_break_env;
        l *= bg;
        r *= bg;
      }

      ol_buf[i] = l;
      or_buf[i] = r;
    }
  }

  /* Mix internal metronome / count-in click into main output only */
  if (c->click_env > 0.0005f) {
    float ph_inc = (float)(2.0 * M_PI * (double)c->click_freq / c->sr);
    float c_dec = (float)exp(-1.0 / (0.014 * c->sr));
    for (uint32_t i = 0; i < nframes; i++) {
      if (c->click_env <= 0.0005f) { c->click_env = 0.0f; break; }
      float cs = sinf(c->click_phase) * c->click_env;
      ol_buf[i] += cs;
      or_buf[i] += cs;
      c->click_phase += ph_inc;
      c->click_env *= c_dec;
    }
  }

  /* Master volume, stereo width, Bus Glue compressor, and soft limiter */
  float mg = clampf(c->master_vol * 0.01f, 0.0f, 1.5f);
  float sw = clampf(c->stereo_width * 0.01f, 0.0f, 2.0f);
  float glue = clampf(c->bus_glue * 0.01f, 0.0f, 1.0f);
  float comp_atk = 1.0f - (float)exp(-1.0 / (0.010 * c->sr));
  float comp_rel = 1.0f - (float)exp(-1.0 / (0.100 * c->sr));
  float comp_thr = 0.85f - 0.63f * glue; /* 0.85 down to 0.22 */
  float comp_rat = 1.0f + 3.5f * glue;   /* 1:1 up to 4.5:1 */
  float comp_mkp = 1.0f + 0.65f * glue;  /* smooth makeup gain */
  float comp_slope = 1.0f - (1.0f / comp_rat);

  for (uint32_t i = 0; i < nframes; i++) {
    float l = ol_buf[i] * mg;
    float r = or_buf[i] * mg;
    if (fabsf(sw - 1.0f) > 0.001f) {
      float mid  = 0.5f * (l + r);
      float side = 0.5f * (l - r) * sw;
      l = mid + side;
      r = mid - side;
    }
    if (glue > 0.005f) {
      float det = fabsf(l) > fabsf(r) ? fabsf(l) : fabsf(r);
      c->comp_env += (det > c->comp_env ? comp_atk : comp_rel) * (det - c->comp_env);
      float gr = 1.0f;
      if (c->comp_env > comp_thr && c->comp_env > 1e-6f) {
        gr = powf(comp_thr / c->comp_env, comp_slope);
      }
      float cg = gr * comp_mkp;
      l *= cg;
      r *= cg;
    }
    if (l > 0.75f) l = 0.75f + 0.25f * fast_tanh((l - 0.75f) * 4.0f);
    else if (l < -0.75f) l = -0.75f + 0.25f * fast_tanh((l + 0.75f) * 4.0f);
    if (r > 0.75f) r = 0.75f + 0.25f * fast_tanh((r - 0.75f) * 4.0f);
    else if (r < -0.75f) r = -0.75f + 0.25f * fast_tanh((r + 0.75f) * 4.0f);
    ol_buf[i] = l;
    or_buf[i] = r;
  }
  for (int a = 0; a < EP_AUX_BUSES; a++) {
    if (!al[a] || !ar[a]) continue;
    for (uint32_t i = 0; i < nframes; i++) {
      float l = al[a][i] * mg;
      float r = ar[a][i] * mg;
      if (l > 0.75f) l = 0.75f + 0.25f * fast_tanh((l - 0.75f) * 4.0f);
      else if (l < -0.75f) l = -0.75f + 0.25f * fast_tanh((l + 0.75f) * 4.0f);
      if (r > 0.75f) r = 0.75f + 0.25f * fast_tanh((r - 0.75f) * 4.0f);
      else if (r < -0.75f) r = -0.75f + 0.25f * fast_tanh((r + 0.75f) * 4.0f);
      al[a][i] = l;
      ar[a][i] = r;
    }
  }
}

/* Advance Note Repeat timers on held pads for `adv` samples, firing re-triggers if due */
static void process_note_repeat(EpCore* c, uint32_t adv, double samples_per_step) {
  if (!c->held_mask || c->repeat_div <= EP_RPT_OFF) return;
  double rsteps = repeat_steps_for_div(c->repeat_div);
  if (rsteps <= 0.0) return;
  double interval = rsteps * samples_per_step;
  if (interval < 128.0) interval = 128.0;
  for (int s = 0; s < EP_PADS; s++) {
    if (!(c->held_mask & (1u << s))) continue;
    c->rpt_timer[s] -= (double)adv;
    if (c->rpt_timer[s] <= 0.0) {
      c->rpt_timer[s] += interval;
      if (c->rpt_timer[s] < 0.0) c->rpt_timer[s] = interval;
      int p = c->held_pad[s];
      int v = c->held_vel[s];
      float po = c->held_pitch[s];
      float fo = c->held_filt[s];
      ep_core_trigger_ex(c, p, v, po, fo, 0);
      if (c->seq.mode == EP_SEQ_REC && c->seq.countin_rem == 0) {
        ep_seq_record_hit_ex(c, p, v, (int)lrintf(po), (int)lrintf(fo));
      }
    }
  }
}

void ep_core_process_aux(EpCore* c, float* out_l, float* out_r,
                         float* const aux_l[EP_AUX_BUSES],
                         float* const aux_r[EP_AUX_BUSES],
                         uint32_t nframes, int sel_pad) {
  uint32_t done = 0;

  while (done < nframes) {
    uint32_t chunk = nframes - done;
    if (chunk > 256) chunk = 256;

    double bpm = c->seq.bpm < 40.0 ? 40.0 : (c->seq.bpm > 240.0 ? 240.0 : c->seq.bpm);
    double steps_per_sample = (bpm / 60.0) * 4.0 / c->sr;
    double samples_per_step = 1.0 / steps_per_sample;

    if (c->seq.mode != EP_SEQ_STOP && c->seq.countin_rem > 0) {
      /* 1-bar Count-in before recording begins */
      render_voices(c, out_l, out_r, aux_l, aux_r, done, chunk, sel_pad);
      double dstep = (double)chunk * steps_per_sample;
      c->seq.countin_phase += dstep;
      int beat = (int)floor(c->seq.countin_phase / 4.0);
      if (beat > c->seq.last_metro_beat && beat < 4) {
        c->seq.last_metro_beat = beat;
        trigger_click(c, beat == 0);
      }
      int rem = 16 - (int)floor(c->seq.countin_phase);
      if (rem <= 0) {
        c->seq.countin_rem = 0;
        c->seq.countin_phase = 0.0;
        c->seq.bar_phase = 0.0;
        c->seq.last_metro_beat = -1;
        for (int p = 0; p < EP_PADS; p++) {
          c->seq.pad_phase[p] = 0.0;
          c->seq.pad_last_step[p] = -1;
          c->seq.pad_bar[p] = 0;
        }
      } else {
        c->seq.countin_rem = rem;
      }
      c->seq.cur_step = -1;
    } else if (c->seq.mode != EP_SEQ_STOP) {
      /* Process sub-chunk sample-accurately up to the next per-pad step or roll event */
      uint32_t sub_pos = 0;
      while (sub_pos < chunk) {
        const EpScene* sc = &c->scenes[c->seq.scene];

        /* Metronome click on beat 0, 1, 2, 3 */
        int metro_active = (c->seq.metro_mode == EP_METRO_ON) ||
                           (c->seq.metro_mode == EP_METRO_REC && c->seq.mode == EP_SEQ_REC);
        if (metro_active) {
          int cur_beat = ((int)floor(c->seq.bar_phase / 4.0)) & 3;
          if (cur_beat != c->seq.last_metro_beat) {
            c->seq.last_metro_beat = cur_beat;
            trigger_click(c, cur_beat == 0);
          }
        }

        /* Fire initial step immediately for any pad starting from idle */
        for (int p = 0; p < EP_PADS; p++) {
          if (c->seq.pad_last_step[p] < 0 && c->seq.pad_phase[p] < 0.35) {
            int ps, pe;
            get_pad_range(sc, p, &ps, &pe);
            c->seq.pad_last_step[p] = 0;
            fire_pad_step(c, p, ps, samples_per_step);
          }
        }

        uint32_t rem = chunk - sub_pos;
        uint32_t adv = rem;
        int ev_kind = 0; /* 0 = none, 1 = pad step, 2 = roll */
        int ev_pad = -1;
        int ev_rel = 0;
        int ev_abs = 0;

        /* Find earliest upcoming step across all 16 polyrhythmic pad lanes */
        for (int p = 0; p < EP_PADS; p++) {
          int ps, pe;
          get_pad_range(sc, p, &ps, &pe);
          int plen = pe - ps;
          double len = (double)plen;
          int next_rel = (c->seq.pad_last_step[p] + 1) % plen;
          double target_ph = step_trigger_phase(next_rel, c->seq.swing)
                           + step_micro_offset(sc->steps[p][ps + next_rel].roll);
          target_ph = fmod(target_ph, len);
          if (target_ph < 0.0) target_ph += len;
          double dph = target_ph - c->seq.pad_phase[p];
          if (plen == 1 && dph <= 0.0) dph += 1.0;
          else if (dph < -len * 0.5) dph += len;
          else if (dph < 0.0) dph = 0.0;
          long long ts = llround(dph * samples_per_step);
          uint32_t to_st = ts <= 0 ? 0u : (uint32_t)ts;
          if (to_st <= adv) {
            adv = to_st;
            ev_kind = 1;
            ev_pad = p;
            ev_rel = next_rel;
            ev_abs = ps + next_rel;
          }
        }

        /* Check ratchet timers */
        for (int p = 0; p < EP_PADS; p++) {
          if (c->seq.roll_rem[p] > 0) {
            uint32_t tr = c->seq.roll_timer[p] <= 0.0 ? 0 : (uint32_t)ceil(c->seq.roll_timer[p]);
            if (tr <= adv) {
              adv = tr;
              ev_kind = 2;
              ev_pad = p;
            }
          }
        }

        if (adv > 0) {
          render_voices(c, out_l, out_r, aux_l, aux_r, done + sub_pos, adv, sel_pad);
          process_note_repeat(c, adv, samples_per_step);
          double dstep = (double)adv * steps_per_sample;
          double prev_bar = c->seq.bar_phase;
          c->seq.bar_phase = fmod(prev_bar + dstep, 16.0);
          /* Quantized scene switch / Fill return / Scene Chain advance at 16-step bar boundary */
          if (c->seq.bar_phase < prev_bar) {
            int next_sc = -1;
            if (c->seq.pend_scene >= 0) {
              next_sc = c->seq.pend_scene;
              c->seq.pend_scene = -1;
              c->seq.fill_ret_scene = -1;
            } else if (c->seq.chain_on && c->seq.chain_len > 0) {
              c->seq.chain_pos = (c->seq.chain_pos + 1) % c->seq.chain_len;
              next_sc = c->seq.chain[c->seq.chain_pos] % EP_SCENES;
            }
            if (next_sc >= 0 && next_sc != c->seq.scene) {
              c->seq.scene = next_sc;
              for (int p = 0; p < EP_PADS; p++) {
                c->seq.pad_phase[p] = c->seq.bar_phase;
                c->seq.pad_last_step[p] = -1;
                c->seq.pad_bar[p] = 0;
              }
              sc = &c->scenes[c->seq.scene];
            } else {
              for (int p = 0; p < EP_PADS; p++) {
                int ps, pe;
                get_pad_range(sc, p, &ps, &pe);
                c->seq.pad_phase[p] = fmod(c->seq.pad_phase[p] + dstep, (double)(pe - ps));
              }
            }
          } else {
            for (int p = 0; p < EP_PADS; p++) {
              int ps, pe;
              get_pad_range(sc, p, &ps, &pe);
              c->seq.pad_phase[p] = fmod(c->seq.pad_phase[p] + dstep, (double)(pe - ps));
            }
          }
          for (int p = 0; p < EP_PADS; p++) {
            if (c->seq.roll_rem[p] > 0) c->seq.roll_timer[p] -= (double)adv;
          }
          sub_pos += adv;
        }

        if (ev_kind == 1 && ev_pad >= 0) {
          if (ev_rel == 0 && c->seq.pad_last_step[ev_pad] >= 0) {
            c->seq.pad_bar[ev_pad]++;
          }
          c->seq.pad_last_step[ev_pad] = ev_rel;
          fire_pad_step(c, ev_pad, ev_abs, samples_per_step);
          /* Fire any other polyrhythmic pads landing on the exact same sample */
          for (int p = 0; p < EP_PADS; p++) {
            if (p == ev_pad) continue;
            int ps, pe;
            get_pad_range(sc, p, &ps, &pe);
            int plen = pe - ps;
            double len = (double)plen;
            int nr = (c->seq.pad_last_step[p] + 1) % plen;
            double tp = step_trigger_phase(nr, c->seq.swing);
            if (tp >= len) tp = fmod(tp, len);
            double dp = tp - c->seq.pad_phase[p];
            if (dp < -len * 0.5) dp += len;
            if (dp >= -1e-4 && dp <= 1e-4) {
              if (nr == 0 && c->seq.pad_last_step[p] >= 0) {
                c->seq.pad_bar[p]++;
              }
              c->seq.pad_last_step[p] = nr;
              fire_pad_step(c, p, ps + nr, samples_per_step);
            }
          }
        } else if (ev_kind == 2 && ev_pad >= 0) {
          c->seq.roll_rem[ev_pad]--;
          c->seq.roll_timer[ev_pad] += c->seq.roll_interval[ev_pad];
          EpStepExt rext;
          rext.speed_plock = c->seq.roll_speed[ev_pad];
          for (int a = 0; a < EP_AUX_BUSES; a++) rext.aux_plock[a] = c->seq.roll_aux[ev_pad][a];
          trigger_plock_internal(c, ev_pad, c->seq.roll_vel[ev_pad],
                                 (float)c->seq.roll_pitch[ev_pad],
                                 (float)c->seq.roll_filt[ev_pad], &rext, 0);
        }
      }
      c->seq.cur_step = (sel_pad >= 0 && sel_pad < EP_PADS) ? c->seq.pad_cur_step[sel_pad] : -1;
    } else {
      render_voices(c, out_l, out_r, aux_l, aux_r, done, chunk, sel_pad);
      process_note_repeat(c, chunk, samples_per_step);
    }

    done += chunk;
  }
}

void ep_core_process(EpCore* c, float* out_l, float* out_r, uint32_t nframes, int sel_pad) {
  ep_core_process_aux(c, out_l, out_r, NULL, NULL, nframes, sel_pad);
}
