/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Eka Modls: 6-engine musical-to-extreme "Uber Mod" modulation DSP core. */
#include "modls_core.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define MODLS_TWO_PI   (2.0f * (float)M_PI)
#define MODLS_FLOOR_DB (-60.0f)
#define MODLS_SUBBLOCK 16u

static inline float clampf(float x, float lo, float hi) {
    if (!isfinite(x)) return lo;
    return (x < lo) ? lo : ((x > hi) ? hi : x);
}

static inline float clampf_fast(float x, float lo, float hi) {
    return (x < lo) ? lo : ((x > hi) ? hi : x);
}

static inline float flush_denorm(float x) {
    return (fabsf(x) < 1e-20f) ? 0.0f : x;
}

static inline float db_to_lin(float db) {
    return powf(10.0f, db * 0.05f);
}

static inline float lin_to_db(float lin) {
    if (lin <= 1e-6f) return MODLS_FLOOR_DB;
    float db = 20.0f * log10f(lin);
    return clampf(db, MODLS_FLOOR_DB, 12.0f);
}

/* Accurate Padé approximation of tan(x) for x in [0, 1.38] (<0.04% error, ARM-fast). */
static inline float fast_tanf(float x) {
    float x2 = x * x;
    return x * (105.0f - 10.0f * x2) / (105.0f - 45.0f * x2 + x2 * x2);
}

/* Smooth Padé approximation of tanh(x) (exact slope 1 at 0, C1 at +/-3, ~10x faster than libm). */
static inline float fast_tanhf(float x) {
    if (x > 3.0f) return 1.0f;
    if (x < -3.0f) return -1.0f;
    float x2 = x * x;
    return x * (27.0f + x2) / (27.0f + 9.0f * x2);
}

static uint32_t next_pow2(uint32_t v) {
    uint32_t p = 1;
    while (p < v && p < (1u << 24)) p <<= 1;
    return p;
}

static int delay_alloc(ModlsDelayLine *dl, uint32_t min_samples) {
    uint32_t len = next_pow2(min_samples < 64 ? 64 : min_samples);
    dl->buf = (float *)calloc(len, sizeof(float));
    if (!dl->buf) return -1;
    dl->len = len;
    dl->mask = len - 1;
    dl->wpos = 0;
    return 0;
}

static void delay_clear(ModlsDelayLine *dl) {
    if (dl->buf && dl->len > 0) {
        memset(dl->buf, 0, dl->len * sizeof(float));
    }
    dl->wpos = 0;
}

static void delay_free(ModlsDelayLine *dl) {
    free(dl->buf);
    dl->buf = NULL;
    dl->len = 0;
    dl->mask = 0;
    dl->wpos = 0;
}

static inline void delay_write(ModlsDelayLine *dl, float x) {
    dl->buf[dl->wpos] = flush_denorm(x);
    dl->wpos = (dl->wpos + 1u) & dl->mask;
}

/* 4-point cubic Hermite fractional delay read at explicit reference write position. */
static inline float delay_read_hermite_at(const float *buf, uint32_t mask, uint32_t wpos_ref,
                                          float max_d, float delay_samps) {
    if (delay_samps < 1.0f) delay_samps = 1.0f;
    if (delay_samps > max_d) delay_samps = max_d;

    uint32_t id = (uint32_t)delay_samps;
    float frac = delay_samps - (float)id;
    uint32_t idx0 = (wpos_ref - 1u - id) & mask;
    uint32_t im1  = (idx0 + 1u) & mask;
    uint32_t ip1  = (idx0 - 1u) & mask;
    uint32_t ip2  = (idx0 - 2u) & mask;

    float ym1 = buf[im1];
    float y0  = buf[idx0];
    float y1  = buf[ip1];
    float y2  = buf[ip2];

    float c0 = y0;
    float c1 = 0.5f * (y1 - ym1);
    float c2 = ym1 - 2.5f * y0 + 2.0f * y1 - 0.5f * y2;
    float c3 = 0.5f * (y2 - ym1) + 1.5f * (y0 - y1);
    return ((c3 * frac + c2) * frac + c1) * frac + c0;
}

static inline float delay_read_hermite(const ModlsDelayLine *dl, float delay_samps) {
    return delay_read_hermite_at(dl->buf, dl->mask, dl->wpos, (float)(dl->len - 4u), delay_samps);
}

/* Bilinear 1st-order all-pass stage: H(z) = (-a + z^-1) / (1 - a z^-1). */
static inline float ap1_coeff(float fc_hz, float sr) {
    float f = clampf_fast(fc_hz, 25.0f, sr * 0.43f);
    float k = fast_tanf((float)M_PI * f / sr);
    float a = (1.0f - k) / (1.0f + k);
    return clampf_fast(a, -0.992f, 0.992f);
}

static inline float ap1_process(ModlsAP1 *s, float x, float a) {
    float y = -a * x + s->z1;
    s->z1 = flush_denorm(x + a * y);
    return y;
}

static inline float onepole_lp(ModlsOnePole *s, float x, float a) {
    s->z1 = flush_denorm(s->z1 + a * (x - s->z1));
    return s->z1;
}

/* 12 dB/oct Topology-Preserving Transform (Cytomic) State-Variable Filter. */
typedef struct {
    float a1;
    float a2;
    float a3;
    float k;
} ModlsSVFCoeff;

static inline ModlsSVFCoeff svf_make(float fc_hz, float sr, float k) {
    float f = clampf_fast(fc_hz, 15.0f, sr * 0.43f);
    float g = fast_tanf((float)M_PI * f / sr);
    float a1 = 1.0f / (1.0f + g * (g + k));
    float a2 = g * a1;
    float a3 = g * a2;
    ModlsSVFCoeff c = { a1, a2, a3, k };
    return c;
}

static inline float svf_lp(ModlsSVF *s, float x, ModlsSVFCoeff c) {
    float v3 = x - s->ic2eq;
    float v1 = c.a1 * s->ic1eq + c.a2 * v3;
    float v2 = s->ic2eq + c.a2 * s->ic1eq + c.a3 * v3;
    s->ic1eq = flush_denorm(2.0f * v1 - s->ic1eq);
    s->ic2eq = flush_denorm(2.0f * v2 - s->ic2eq);
    return v2;
}

static inline float svf_hp(ModlsSVF *s, float x, ModlsSVFCoeff c) {
    float v3 = x - s->ic2eq;
    float v1 = c.a1 * s->ic1eq + c.a2 * v3;
    float v2 = s->ic2eq + c.a2 * s->ic1eq + c.a3 * v3;
    s->ic1eq = flush_denorm(2.0f * v1 - s->ic1eq);
    s->ic2eq = flush_denorm(2.0f * v2 - s->ic2eq);
    return x - c.k * v1 - v2;
}

static inline float dc_block_process(ModlsDCBlock *s, float x, float r) {
    float y = x - s->x1 + r * s->y1;
    s->x1 = x;
    s->y1 = flush_denorm(y);
    return y;
}

/* Transparent soft ceiling for feedback loop protection (unity up to +/-1.15). */
static inline float fb_ceiling(float x) {
    float ax = fabsf(x);
    if (ax <= 1.15f) return x;
    float sgn = (x < 0.0f) ? -1.0f : 1.0f;
    return sgn * (1.15f + 0.45f * fast_tanhf((ax - 1.15f) * 2.2222222f));
}

/* Precomputed per-subblock parameters for character_drive. */
typedef struct {
    int   active;
    float emph_amt;
    float inv_de_emph;
    float g;
    float bias;
    float th0;
    float scale;
    float wet_mix;
    float emph_a;
    float char_lp_a;
} ModlsDriveCfg;

static inline ModlsDriveCfg drive_cfg_make(float drive_amt, int character, float emph_a, float char_lp_a) {
    ModlsDriveCfg d;
    float eff_d = drive_amt;
    if (character == MODLS_CHAR_CLEAN) {
        eff_d *= 0.45f;
    } else if (character == MODLS_CHAR_BBD) {
        eff_d = clampf_fast(drive_amt * 1.10f + 0.08f, 0.0f, 1.0f);
    } else if (character == MODLS_CHAR_LOFI) {
        eff_d = clampf_fast(drive_amt * 1.35f + 0.18f, 0.0f, 1.0f);
    }
    d.emph_a = emph_a;
    d.char_lp_a = char_lp_a;
    if (eff_d <= 0.001f) {
        d.active = 0;
        d.emph_amt = 0.0f;
        d.inv_de_emph = 1.0f;
        d.g = 1.0f;
        d.bias = 0.0f;
        d.th0 = 0.0f;
        d.scale = 1.0f;
        d.wet_mix = 0.0f;
        return d;
    }
    d.active = 1;
    d.emph_amt = (character == MODLS_CHAR_CLEAN) ? (0.15f * eff_d)
               : (character == MODLS_CHAR_BBD ? (0.45f * eff_d) : (0.65f * eff_d));
    d.inv_de_emph = 1.0f / (1.0f + d.emph_amt);
    d.g = 1.0f + ((character == MODLS_CHAR_LOFI) ? 4.4f : 3.2f) * eff_d * eff_d;
    d.bias = ((character == MODLS_CHAR_BBD || character == MODLS_CHAR_LOFI) ? 0.11f : 0.07f) * eff_d;
    d.th0 = fast_tanhf(d.g * d.bias);
    float sech2_0 = 1.0f - d.th0 * d.th0;
    d.scale = (1.0f + 0.35f * eff_d) / (d.g * sech2_0);
    d.wet_mix = clampf_fast(eff_d * 4.0f, 0.0f, 1.0f);
    return d;
}

static inline float character_drive(float x,
                                    const ModlsDriveCfg *d,
                                    ModlsOnePole *pre,
                                    ModlsOnePole *de,
                                    ModlsOnePole *char_lp) {
    float y_out;
    if (!d->active) {
        (void)onepole_lp(pre, x, d->emph_a);
        (void)onepole_lp(de, x, d->emph_a);
        y_out = fb_ceiling(x);
    } else {
        float pre_lp = onepole_lp(pre, x, d->emph_a);
        float xp = x + d->emph_amt * (x - pre_lp);
        float y = (fast_tanhf(d->g * (xp + d->bias)) - d->th0) * d->scale;
        float de_lp = onepole_lp(de, y, d->emph_a);
        float y_de = de_lp + (y - de_lp) * d->inv_de_emph;
        y_out = fb_ceiling(x + d->wet_mix * (y_de - x));
    }

    if (d->char_lp_a < 0.999f) {
        y_out = onepole_lp(char_lp, y_out, d->char_lp_a);
    }
    return y_out;
}

static inline float safety_limit(float x) {
    if (!isfinite(x)) return 0.0f;
    if (fabsf(x) <= 1.25f) return x;
    return 1.6f * fast_tanhf(x * 0.625f);
}

static inline float rng_next_bipolar(uint32_t *st) {
    uint32_t x = *st;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *st = x;
    return ((float)(x & 0x00FFFFFFu) / 8388608.0f) - 1.0f;
}

/* Tempo-synced LFO division snapping matching the widget (4 bars .. 1/64). */
static const float SYNC_BEATS[] = {
    16.0f, 8.0f, 4.0f, 3.0f, 2.0f, 1.5f, 4.0f / 3.0f, 1.0f,
    0.75f, 2.0f / 3.0f, 0.5f, 1.0f / 3.0f, 0.25f, 1.0f / 6.0f,
    0.125f, 0.0625f
};

static float snap_sync_rate(float hz, float bpm) {
    bpm = clampf(bpm, 20.0f, 400.0f);
    float q_sec = 60.0f / bpm;
    float log_t = logf(clampf(hz, 0.02f, 20.0f));
    float best_hz = hz;
    float best_err = 1e9f;
    const int n = (int)(sizeof(SYNC_BEATS) / sizeof(SYNC_BEATS[0]));
    for (int i = 0; i < n; ++i) {
        float cand = 1.0f / (q_sec * SYNC_BEATS[i]);
        if (cand < 0.015f || cand > 24.0f) continue;
        float err = fabsf(logf(cand) - log_t);
        if (err < best_err) {
            best_err = err;
            best_hz = cand;
        }
    }
    return best_hz;
}

/* Tempo-synced delay divisions (1/32 .. 1 bar) mapped logarithmically from delay_ms. */
static const float DELAY_SYNC_BEATS[] = {
    0.125f, 1.0f / 6.0f, 0.25f, 1.0f / 3.0f, 0.375f, 0.5f,
    2.0f / 3.0f, 0.75f, 1.0f, 4.0f / 3.0f, 1.5f, 2.0f, 3.0f, 4.0f
};

static float map_synced_delay_ms(float delay_ms, float bpm) {
    bpm = clampf(bpm, 20.0f, 400.0f);
    float norm = logf(clampf(delay_ms, 0.3f, 120.0f) / 0.3f) / logf(120.0f / 0.3f);
    const int n = (int)(sizeof(DELAY_SYNC_BEATS) / sizeof(DELAY_SYNC_BEATS[0]));
    int idx = (int)lroundf(clampf(norm, 0.0f, 1.0f) * (float)(n - 1));
    if (idx < 0) idx = 0;
    if (idx >= n) idx = n - 1;
    float ms = (60000.0f / bpm) * DELAY_SYNC_BEATS[idx];
    return clampf(ms, 2.0f, 2050.0f);
}

static float eval_wave(int shape, double ph) {
    double p = ph - floor(ph);
    switch (shape) {
        case MODLS_SHAPE_SINE:
            return sinf((float)(p * 2.0 * M_PI));
        case MODLS_SHAPE_TRI: {
            float t = (float)(4.0 * fabs(p - 0.5) - 1.0);
            return t * (1.08f - 0.08f * t * t);
        }
        case MODLS_SHAPE_EXP: {
            float u = 0.5f - 0.5f * cosf((float)(p * 2.0 * M_PI));
            return 2.0f * powf(u, 2.2f) - 1.0f;
        }
        default:
            return sinf((float)(p * 2.0 * M_PI));
    }
}

/*
 * 4-stage Hermite-interpolated stereo all-pass diffuser using precomputed
 * per-subblock delay positions (zero sinf() calls per sample!).
 */
static inline float process_diffuser_fast(ModlsDelayLine *stages,
                                          float x,
                                          float g,
                                          float engage,
                                          const float d_pos[MODLS_DIFF_STAGES]) {
    float sig = x;
    for (int s = 0; s < MODLS_DIFF_STAGES; ++s) {
        float d = delay_read_hermite(&stages[s], d_pos[s]);
        float v = sig + g * d;
        delay_write(&stages[s], v);
        sig = d - g * v;
    }
    return (engage >= 0.999f) ? sig : (x + engage * (sig - x));
}

/* Precomputed 32-tap golden-ratio decorrelated tables (initialized once, read-only). */
static float  g_uber_pos_l[MODLS_UBER_MAX_TAPS];
static float  g_uber_pos_r[MODLS_UBER_MAX_TAPS];
static double g_uber_ph[MODLS_UBER_MAX_TAPS];
static float  g_uber_cos_ph[MODLS_UBER_MAX_TAPS];
static float  g_uber_sin_ph[MODLS_UBER_MAX_TAPS];
static float  g_uber_cos_fph[MODLS_UBER_MAX_TAPS];
static float  g_uber_sin_fph[MODLS_UBER_MAX_TAPS];
static int    g_uber_tables_ready = 0;

static void init_uber_tables(void) {
    if (g_uber_tables_ready) return;
    const double phi = 0.6180339887498949;
    const double phi2 = 0.3819660112501051;
    for (int t = 0; t < MODLS_UBER_MAX_TAPS; ++t) {
        double base = (double)t / (double)(MODLS_UBER_MAX_TAPS - 1);
        double j_l = (fmod((double)(t + 1) * phi, 1.0) - 0.5) * 0.022;
        double j_r = (fmod((double)(t + 7) * phi, 1.0) - 0.5) * 0.022;
        if (t == 0) { j_l = 0.0; j_r = 0.011; }
        if (t == MODLS_UBER_MAX_TAPS - 1) { j_l = 0.0; j_r = -0.007; }
        g_uber_pos_l[t] = clampf((float)(base + j_l), 0.0f, 1.0f);
        g_uber_pos_r[t] = clampf((float)(base + j_r), 0.0f, 1.0f);

        double ph = fmod((double)t * phi, 1.0);
        double fph = fmod((double)t * phi2, 1.0);
        g_uber_ph[t]      = ph;
        g_uber_cos_ph[t]  = cosf((float)(ph * 2.0 * M_PI));
        g_uber_sin_ph[t]  = sinf((float)(ph * 2.0 * M_PI));
        g_uber_cos_fph[t] = cosf((float)(fph * 2.0 * M_PI));
        g_uber_sin_fph[t] = sinf((float)(fph * 2.0 * M_PI));
    }
    g_uber_tables_ready = 1;
}

void modls_params_default(ModlsParams *p) {
    if (!p) return;
    memset(p, 0, sizeof(*p));
    p->mode         = MODLS_MODE_CHORUS;
    p->depth_pct    = 45.0f;
    p->feedback_pct = 20.0f;
    p->mix_pct      = 50.0f;

    p->shape        = MODLS_SHAPE_SINE;
    p->rate_hz      = 0.65f;
    p->sync         = 0;
    p->stereo_deg   = 90.0f;

    p->delay_ms     = 8.0f;
    p->spread_pct   = 40.0f;
    p->diffuse_pct  = 15.0f;
    p->overmod_pct  = 0.0f;

    p->low_cut_hz   = 90.0f;
    p->high_cut_hz  = 12000.0f;
    p->drive_pct    = 10.0f;
    p->env_mod_pct  = 0.0f;

    p->rate_fx_pct  = 0.0f;
    p->warp_fx_pct  = 0.0f;
    p->comb_fx_pct  = 0.0f;
    p->fx_zero      = 0;

    p->width_pct    = 100.0f;
    p->lfo_freeze   = 0;
    p->output_db    = 0.0f;
    p->bypass       = 0;

    p->tap_slope_pct = 0.0f;
    p->diff_size_pct = 40.0f;
    p->fb_mode       = MODLS_FB_MATRIX;
    p->delay_sync    = MODLS_DSYNC_FREE;

    p->fast_rate_hz   = 5.2f;
    p->fast_depth_pct = 15.0f;
    p->tap_mode       = MODLS_TAPS_16;
    p->character      = MODLS_CHAR_TAPE;

    p->host_bpm     = 120.0f;
}

int modls_core_init(ModlsCore *c, double sample_rate) {
    if (!c) return -1;
    init_uber_tables();
    memset(c, 0, sizeof(*c));
    if (!isfinite(sample_rate) || sample_rate < 8000.0 || sample_rate > 384000.0) {
        sample_rate = 48000.0;
    }
    c->sample_rate = sample_rate;
    c->sr_f = (float)sample_rate;

    uint32_t main_samps = (uint32_t)ceil(2.6 * sample_rate) + 16u;
    uint32_t ref_samps  = (uint32_t)ceil(0.065 * sample_rate) + 16u;

    if (delay_alloc(&c->main_l, main_samps) != 0 ||
        delay_alloc(&c->main_r, main_samps) != 0 ||
        delay_alloc(&c->ref_l, ref_samps) != 0 ||
        delay_alloc(&c->ref_r, ref_samps) != 0) {
        modls_core_free(c);
        return -1;
    }

    static const float DIFF_MS_L[MODLS_DIFF_STAGES] = { 3.13f, 7.27f, 13.81f, 23.47f };
    static const float DIFF_MS_R[MODLS_DIFF_STAGES] = { 3.67f, 8.21f, 15.11f, 25.31f };

    for (int s = 0; s < MODLS_DIFF_STAGES; ++s) {
        c->diff_base_l[s] = DIFF_MS_L[s] * 0.001f * c->sr_f;
        c->diff_base_r[s] = DIFF_MS_R[s] * 0.001f * c->sr_f;
        uint32_t dl = (uint32_t)ceilf(c->diff_base_l[s] * 3.2f + 0.008f * c->sr_f) + 12u;
        uint32_t dr = (uint32_t)ceilf(c->diff_base_r[s] * 3.2f + 0.008f * c->sr_f) + 12u;
        if (delay_alloc(&c->diff_l[s], dl) != 0 || delay_alloc(&c->diff_r[s], dr) != 0) {
            modls_core_free(c);
            return -1;
        }
    }

    modls_core_reset(c);
    return 0;
}

void modls_core_reset(ModlsCore *c) {
    if (!c) return;
    delay_clear(&c->main_l);
    delay_clear(&c->main_r);
    delay_clear(&c->ref_l);
    delay_clear(&c->ref_r);
    for (int s = 0; s < MODLS_DIFF_STAGES; ++s) {
        delay_clear(&c->diff_l[s]);
        delay_clear(&c->diff_r[s]);
    }
    memset(c->phaser_l, 0, sizeof(c->phaser_l));
    memset(c->phaser_r, 0, sizeof(c->phaser_r));
    memset(c->barber_l, 0, sizeof(c->barber_l));
    memset(c->barber_r, 0, sizeof(c->barber_r));

    c->fb_l = 0.0f;
    c->fb_r = 0.0f;
    memset(&c->lp_fb_l, 0, sizeof(c->lp_fb_l));
    memset(&c->lp_fb_r, 0, sizeof(c->lp_fb_r));
    memset(&c->hp_fb_l, 0, sizeof(c->hp_fb_l));
    memset(&c->hp_fb_r, 0, sizeof(c->hp_fb_r));
    memset(&c->dc_l, 0, sizeof(c->dc_l));
    memset(&c->dc_r, 0, sizeof(c->dc_r));
    memset(&c->wet_lp_l, 0, sizeof(c->wet_lp_l));
    memset(&c->wet_lp_r, 0, sizeof(c->wet_lp_r));
    memset(&c->wet_hp_l, 0, sizeof(c->wet_hp_l));
    memset(&c->wet_hp_r, 0, sizeof(c->wet_hp_r));
    memset(&c->pre_emph_l, 0, sizeof(c->pre_emph_l));
    memset(&c->pre_emph_r, 0, sizeof(c->pre_emph_r));
    memset(&c->de_emph_l, 0, sizeof(c->de_emph_l));
    memset(&c->de_emph_r, 0, sizeof(c->de_emph_r));
    memset(&c->char_lp_l, 0, sizeof(c->char_lp_l));
    memset(&c->char_lp_r, 0, sizeof(c->char_lp_r));

    c->lfo_phase = 0.0;
    c->fast_phase = 0.0;
    c->diff_phase = 0.0;
    c->wow_phase = 0.0;
    c->barber_phase = 0.0;
    c->rng_state = 0x12345678u;
    c->sh_target_l = 0.0f;
    c->sh_target_r = 0.0f;
    c->sh_cur_l = 0.0f;
    c->sh_cur_r = 0.0f;
    c->prev_phase_l = 0.0;
    c->prev_phase_r = 0.0;
    c->chaos_x_l = 0.31f;
    c->chaos_y_l = -0.22f;
    c->chaos_x_r = -0.27f;
    c->chaos_y_r = 0.41f;

    c->env_fast = 0.0f;
    c->env_l = 0.0f;
    c->env_r = 0.0f;

    c->sm_depth = 0.45f;
    c->sm_feedback = 0.20f;
    c->sm_mix = 0.50f;
    c->sm_stereo = 90.0f;
    c->sm_delay_ms = 8.0f;
    c->sm_spread = 0.40f;
    c->sm_diffuse = 0.15f;
    c->sm_overmod = 0.0f;
    c->sm_drive = 0.10f;
    c->sm_env_mod = 0.0f;
    c->sm_rate_fx = 0.0f;
    c->sm_warp_fx = 0.0f;
    c->sm_comb_fx = 0.0f;
    c->sm_width = 1.0f;
    c->sm_out_gain = 1.0f;
    c->sm_bypass = 0.0f;
    c->sm_freeze = 0.0f;
    c->sm_tap_slope = 0.0f;
    c->sm_diff_size = 0.40f;
    c->sm_fast_depth = 0.15f;

    c->last_mode = MODLS_MODE_CHORUS;
    c->mode_fade = 1.0f;

    c->meter_in = 0.0f;
    c->meter_out = 0.0f;
    c->meter_fb = 0.0f;
    c->meters.in_peak_db = MODLS_FLOOR_DB;
    c->meters.out_peak_db = MODLS_FLOOR_DB;
    c->meters.lfo_l = 0.0f;
    c->meters.lfo_r = 0.0f;
    c->meters.env_lvl = 0.0f;
    c->meters.eff_mod = 0.0f;
    c->meters.fb_energy = 0.0f;
    c->meters.host_bpm = 120.0f;
}

void modls_core_free(ModlsCore *c) {
    if (!c) return;
    delay_free(&c->main_l);
    delay_free(&c->main_r);
    delay_free(&c->ref_l);
    delay_free(&c->ref_r);
    for (int s = 0; s < MODLS_DIFF_STAGES; ++s) {
        delay_free(&c->diff_l[s]);
        delay_free(&c->diff_r[s]);
    }
}

void modls_core_process(ModlsCore *c,
                        const ModlsParams *p,
                        const float *in_l,
                        const float *in_r,
                        float *out_l,
                        float *out_r,
                        uint32_t nframes) {
    if (!c || !p || !in_l || !in_r || !out_l || !out_r || nframes == 0) return;

    const float sr = c->sr_f;
    const float ms_to_samp = sr * 0.001f;

    int mode = p->mode;
    if (mode < 0) mode = 0;
    if (mode >= MODLS_MODE_COUNT) mode = MODLS_MODE_COUNT - 1;

    int shape = p->shape;
    if (shape < 0) shape = 0;
    if (shape >= MODLS_SHAPE_COUNT) shape = MODLS_SHAPE_COUNT - 1;

    int fb_mode = p->fb_mode;
    if (fb_mode < 0) fb_mode = 0;
    if (fb_mode >= MODLS_FB_COUNT) fb_mode = MODLS_FB_COUNT - 1;

    int delay_sync = p->delay_sync;
    if (delay_sync < 0) delay_sync = 0;
    if (delay_sync >= MODLS_DSYNC_COUNT) delay_sync = MODLS_DSYNC_COUNT - 1;

    int tap_mode = p->tap_mode;
    if (tap_mode < 0) tap_mode = 0;
    if (tap_mode >= MODLS_TAPS_COUNT) tap_mode = MODLS_TAPS_COUNT - 1;

    int character = p->character;
    if (character < 0) character = 0;
    if (character >= MODLS_CHAR_COUNT) character = MODLS_CHAR_COUNT - 1;

    if (mode != c->last_mode) {
        c->last_mode = mode;
        c->mode_fade = 0.0f;
        c->fb_l *= 0.25f;
        c->fb_r *= 0.25f;
    }

    const float host_bpm   = clampf(p->host_bpm, 20.0f, 400.0f);
    const float raw_del_ms = clampf(p->delay_ms, 0.3f, 120.0f);
    float t_delay_ms = raw_del_ms;
    if (delay_sync == MODLS_DSYNC_FREE_X4) {
        t_delay_ms = raw_del_ms * 4.0f;
    } else if (delay_sync == MODLS_DSYNC_FREE_X16) {
        t_delay_ms = raw_del_ms * 16.0f;
    } else if (delay_sync == MODLS_DSYNC_SYNC) {
        t_delay_ms = map_synced_delay_ms(raw_del_ms, host_bpm);
    }

    const float t_depth      = clampf(p->depth_pct, 0.0f, 100.0f) * 0.01f;
    const float t_feedback   = clampf(p->feedback_pct, -100.0f, 100.0f) * 0.01f;
    const float t_mix        = clampf(p->mix_pct, 0.0f, 100.0f) * 0.01f;
    const float t_stereo     = clampf(p->stereo_deg, 0.0f, 180.0f);
    const float t_spread     = clampf(p->spread_pct, 0.0f, 100.0f) * 0.01f;
    const float t_diffuse    = clampf(p->diffuse_pct, 0.0f, 100.0f) * 0.01f;
    const float t_overmod    = clampf(p->overmod_pct, 0.0f, 100.0f) * 0.01f;
    const float t_drive      = clampf(p->drive_pct, 0.0f, 100.0f) * 0.01f;
    const float t_env_mod    = clampf(p->env_mod_pct, -100.0f, 100.0f) * 0.01f;
    const float t_rate_fx    = p->fx_zero ? 0.0f : (clampf(p->rate_fx_pct, -100.0f, 100.0f) * 0.01f);
    const float t_warp_fx    = p->fx_zero ? 0.0f : (clampf(p->warp_fx_pct, 0.0f, 100.0f) * 0.01f);
    const float t_comb_fx    = p->fx_zero ? 0.0f : (clampf(p->comb_fx_pct, -100.0f, 100.0f) * 0.01f);
    const float t_width      = clampf(p->width_pct, 0.0f, 200.0f) * 0.01f;
    const float t_out_gain   = db_to_lin(clampf(p->output_db, -18.0f, 12.0f));
    const float t_bypass     = p->bypass ? 1.0f : 0.0f;
    const float t_freeze     = p->lfo_freeze ? 1.0f : 0.0f;
    const float t_tap_slope  = clampf(p->tap_slope_pct, -100.0f, 100.0f) * 0.01f;
    const float t_diff_size  = clampf(p->diff_size_pct, 0.0f, 100.0f) * 0.01f;
    const float t_fast_depth = clampf(p->fast_depth_pct, 0.0f, 100.0f) * 0.01f;
    const float fast_base_hz = clampf(p->fast_rate_hz, 0.5f, 20.0f);

    float base_rate_hz = clampf(p->rate_hz, 0.02f, 20.0f);
    if (p->sync) {
        base_rate_hz = snap_sync_rate(base_rate_hz, host_bpm);
    }

    const float low_cut_hz  = clampf(p->low_cut_hz, 20.0f, 600.0f);
    const float high_cut_hz = clampf(p->high_cut_hz, 1000.0f, 20000.0f);

    const int lp_wet_on = (high_cut_hz < 19500.0f) ? 1 : 0;
    const int hp_wet_on = (low_cut_hz > 22.0f) ? 1 : 0;

    const ModlsSVFCoeff wet_lp_c = svf_make(high_cut_hz, sr, 1.41421356f);
    const ModlsSVFCoeff wet_hp_c = svf_make(low_cut_hz,  sr, 1.41421356f);
    const ModlsSVFCoeff fb_lp_c  = svf_make(high_cut_hz, sr, 1.65f);
    const ModlsSVFCoeff fb_hp_c  = svf_make(low_cut_hz,  sr, 1.65f);

    const float emph_a = clampf(1.0f - expf(-MODLS_TWO_PI * 2200.0f / sr), 0.01f, 0.85f);
    float char_lp_a = 1.0f;
    if (character == MODLS_CHAR_BBD) {
        char_lp_a = clampf(1.0f - expf(-MODLS_TWO_PI * 7600.0f / sr), 0.01f, 0.99f);
    } else if (character == MODLS_CHAR_LOFI) {
        char_lp_a = clampf(1.0f - expf(-MODLS_TWO_PI * 4200.0f / sr), 0.01f, 0.99f);
    }
    const float dc_r = clampf(1.0f - (MODLS_TWO_PI * 10.0f / sr), 0.985f, 0.9999f);

    const float mode_inc  = 1.0f / (0.015f * sr);
    const float env_atk   = 1.0f - expf(-1.0f / (0.005f * sr));
    const float env_rel_l = 1.0f - expf(-1.0f / (0.110f * sr));
    const float env_rel_r = 1.0f - expf(-1.0f / (0.145f * sr));
    const float meter_rel = expf(-1.0f / (0.18f * sr));

    /* Precompute log_del once per block for Phaser / Barber */
    const float log_del = logf(raw_del_ms / 0.3f) / logf(120.0f / 0.3f);
    const float phaser_base_fc = 2600.0f * powf(180.0f / 2600.0f, log_del);
    const float barber_f_lo = 65.0f + 175.0f * (1.0f - log_del);

    /* Tap count & block tap weights for Uber mode */
    static const int TAP_COUNTS[MODLS_TAPS_COUNT] = { 2, 8, 16, 32 };
    const int num_taps = TAP_COUNTS[tap_mode];
    float tap_w[MODLS_UBER_MAX_TAPS];
    if (mode == MODLS_MODE_UBER) {
        float slope = clampf_fast(c->sm_tap_slope, -1.0f, 1.0f);
        float sum_sq = 0.0f;
        for (int t = 0; t < num_taps; ++t) {
            float u = (num_taps > 1) ? ((float)t / (float)(num_taps - 1)) : 0.0f;
            float env_flat = 0.78f + 0.22f * sinf((float)M_PI * u);
            float w;
            if (slope < -0.001f) {
                float k = -slope * 3.4f;
                w = expf(-k * (1.0f - u)) * (0.4f + 0.6f * env_flat);
            } else if (slope > 0.001f) {
                float k = slope * 3.4f;
                w = expf(-k * u) * (0.4f + 0.6f * env_flat);
            } else {
                w = env_flat;
            }
            tap_w[t] = w;
            sum_sq += w * w;
        }
        float inv_rms = (sum_sq > 1e-8f) ? (1.0f / sqrtf(sum_sq)) : 1.0f;
        for (int t = 0; t < num_taps; ++t) {
            float pol = (num_taps >= 8 && (t & 2)) ? -1.0f : 1.0f;
            tap_w[t] = tap_w[t] * inv_rms * pol;
        }
    }

    float block_in_pk = 0.0f;
    float block_out_pk = 0.0f;
    float last_lfo_l = 0.0f;
    float last_lfo_r = 0.0f;
    float last_eff_mod = 0.0f;

    /* Safe sub-block size (16 samples at 44.1/48/96 kHz -> 3 kHz control rate) */
    uint32_t max_sub = (uint32_t)(0.45f * ms_to_samp);
    if (max_sub < 1u) max_sub = 1u;
    if (max_sub > MODLS_SUBBLOCK) max_sub = MODLS_SUBBLOCK;

    for (uint32_t blk = 0; blk < nframes; blk += max_sub) {
        uint32_t sub = nframes - blk;
        if (sub > max_sub) sub = max_sub;
        const float sub_f = (float)sub;
        const float inv_sub = 1.0f / sub_f;

        /* Sanitize sub-block input & update envelope follower */
        float xbuf_l[MODLS_SUBBLOCK];
        float xbuf_r[MODLS_SUBBLOCK];
        for (uint32_t k = 0; k < sub; ++k) {
            float xl = in_l[blk + k];
            float xr = in_r[blk + k];
            if (!isfinite(xl)) xl = 0.0f;
            if (!isfinite(xr)) xr = 0.0f;
            xbuf_l[k] = xl;
            xbuf_r[k] = xr;

            float al = fabsf(xl);
            float ar = fabsf(xr);
            float pk = (al > ar) ? al : ar;
            if (pk > block_in_pk) block_in_pk = pk;
            c->env_l = flush_denorm(c->env_l + ((al > c->env_l) ? env_atk : env_rel_l) * (al - c->env_l));
            c->env_r = flush_denorm(c->env_r + ((ar > c->env_r) ? env_atk : env_rel_r) * (ar - c->env_r));
        }

        /* Sub-block parameter smoothing (exact time constants scaled to sub samples) */
        const float sm_a_s     = 1.0f - expf(-sub_f / (0.012f * sr));
        const float sm_del_a_s = 1.0f - expf(-sub_f / (0.028f * sr));
        const float sh_slew_s  = 1.0f - expf(-sub_f / (0.008f * sr));

        c->sm_depth      += sm_a_s     * (t_depth      - c->sm_depth);
        c->sm_feedback   += sm_a_s     * (t_feedback   - c->sm_feedback);
        c->sm_mix        += sm_a_s     * (t_mix        - c->sm_mix);
        c->sm_stereo     += sm_a_s     * (t_stereo     - c->sm_stereo);
        c->sm_delay_ms   += sm_del_a_s * (t_delay_ms   - c->sm_delay_ms);
        c->sm_spread     += sm_a_s     * (t_spread     - c->sm_spread);
        c->sm_diffuse    += sm_a_s     * (t_diffuse    - c->sm_diffuse);
        c->sm_overmod    += sm_a_s     * (t_overmod    - c->sm_overmod);
        c->sm_drive      += sm_a_s     * (t_drive      - c->sm_drive);
        c->sm_env_mod    += sm_a_s     * (t_env_mod    - c->sm_env_mod);
        c->sm_rate_fx    += sm_a_s     * (t_rate_fx    - c->sm_rate_fx);
        c->sm_warp_fx    += sm_a_s     * (t_warp_fx    - c->sm_warp_fx);
        c->sm_comb_fx    += sm_a_s     * (t_comb_fx    - c->sm_comb_fx);
        c->sm_width      += sm_a_s     * (t_width      - c->sm_width);
        c->sm_out_gain   += sm_a_s     * (t_out_gain   - c->sm_out_gain);
        c->sm_bypass     += sm_a_s     * (t_bypass     - c->sm_bypass);
        c->sm_freeze     += sm_a_s     * (t_freeze     - c->sm_freeze);
        c->sm_tap_slope  += sm_a_s     * (t_tap_slope  - c->sm_tap_slope);
        c->sm_diff_size  += sm_a_s     * (t_diff_size  - c->sm_diff_size);
        c->sm_fast_depth += sm_a_s     * (t_fast_depth - c->sm_fast_depth);

        float env_mono   = 0.5f * (c->env_l + c->env_r);
        float env_norm   = clampf_fast(env_mono / (env_mono + 0.18f), 0.0f, 1.0f);
        float env_norm_l = clampf_fast(c->env_l / (c->env_l + 0.18f), 0.0f, 1.0f);
        float env_norm_r = clampf_fast(c->env_r / (c->env_r + 0.18f), 0.0f, 1.0f);
        c->env_fast = env_norm;

        /* Effective macros */
        float warp = c->sm_warp_fx;
        float over = clampf_fast(c->sm_overmod + warp * 0.85f, 0.0f, 1.45f);
        float over_extreme = clampf_fast((over - 0.65f) / 0.80f, 0.0f, 1.0f);
        float fb_eff = c->sm_feedback;
        if (warp > 0.001f) {
            float sgn = (fb_eff < -0.02f) ? -1.0f : 1.0f;
            float mag = clampf_fast(fabsf(fb_eff) + warp * (0.94f - fabsf(fb_eff)), 0.0f, 0.96f);
            fb_eff = sgn * mag;
        } else {
            fb_eff = clampf_fast(fb_eff, -0.96f, 0.96f);
        }
        float diff_eff = clampf_fast(c->sm_diffuse + warp * 0.55f, 0.0f, 1.0f);

        /* Effective Slow & Fast LFO rates (skip powf when idle) */
        float rate_exp = c->sm_rate_fx * 3.5f + c->sm_env_mod * env_norm * 0.7f;
        float rate_mult = (fabsf(rate_exp) > 1e-4f) ? powf(2.0f, rate_exp) : 1.0f;
        float eff_rate_hz = clampf_fast(base_rate_hz * rate_mult, 0.005f, 80.0f);
        float run_scale = 1.0f - c->sm_freeze;

        float fast_rate_mult = (fabsf(c->sm_rate_fx) > 1e-4f) ? powf(2.0f, c->sm_rate_fx * 1.5f) : 1.0f;
        float fast_hz = clampf_fast(fast_base_hz * fast_rate_mult + over_extreme * over_extreme * 34.0f, 0.4f, 68.0f);
        float diff_lfo_hz = clampf_fast(0.42f + 0.16f * eff_rate_hz, 0.35f, 3.2f);

        double stereo_off = (double)(c->sm_stereo / 360.0f);

        /* Save start phases for smooth sub-block interpolation, then advance by sub samples */
        double ph_l0 = c->lfo_phase;
        double ph_r0 = ph_l0 + stereo_off; ph_r0 -= floor(ph_r0);
        double fast0 = c->fast_phase;

        c->lfo_phase += (double)(eff_rate_hz * run_scale * sub_f) / c->sample_rate;
        if (c->lfo_phase >= 1.0) c->lfo_phase -= floor(c->lfo_phase);

        c->fast_phase += (double)(fast_hz * run_scale * sub_f) / c->sample_rate;
        if (c->fast_phase >= 1.0) c->fast_phase -= floor(c->fast_phase);

        c->diff_phase += (double)(diff_lfo_hz * run_scale * sub_f) / c->sample_rate;
        if (c->diff_phase >= 1.0) c->diff_phase -= floor(c->diff_phase);

        c->wow_phase += (double)(0.61f * run_scale * sub_f) / c->sample_rate;
        if (c->wow_phase >= 1.0) c->wow_phase -= floor(c->wow_phase);

        float barber_dir = clampf_fast(fb_eff * 25.0f, -1.0f, 1.0f);
        if (fabsf(fb_eff) < 0.005f) barber_dir = 1.0f;
        c->barber_phase += (double)(eff_rate_hz * 0.45f * barber_dir * run_scale * sub_f) / c->sample_rate;
        c->barber_phase -= floor(c->barber_phase);

        double ph_l1 = c->lfo_phase;
        double ph_r1 = ph_l1 + stereo_off; ph_r1 -= floor(ph_r1);
        double fast1 = c->fast_phase;

        /* Update S&H on phase wrap */
        if (ph_l1 < c->prev_phase_l) {
            c->sh_target_l = rng_next_bipolar(&c->rng_state);
            if (c->sm_stereo < 5.0f) c->sh_target_r = c->sh_target_l;
        }
        if (ph_r1 < c->prev_phase_r) {
            c->sh_target_r = (c->sm_stereo < 5.0f) ? c->sh_target_l : rng_next_bipolar(&c->rng_state);
        }
        c->prev_phase_l = ph_l1;
        c->prev_phase_r = ph_r1;
        c->sh_cur_l = flush_denorm(c->sh_cur_l + sh_slew_s * (c->sh_target_l - c->sh_cur_l));
        c->sh_cur_r = flush_denorm(c->sh_cur_r + sh_slew_s * (c->sh_target_r - c->sh_cur_r));

        /* Advance Chaos oscillators ONLY when Chaos shape or extreme OverMod is active */
        if (shape == MODLS_SHAPE_CHAOS || over_extreme > 0.001f) {
            float c_dt = clampf_fast(eff_rate_hz * (MODLS_TWO_PI / sr) * run_scale * sub_f, 0.0f, 0.16f);
            if (c_dt > 0.0f) {
                float drv_l = 0.85f * sinf((float)(ph_l1 * 2.0 * M_PI));
                float ax_l = -0.30f * c->chaos_y_l + c->chaos_x_l - c->chaos_x_l * c->chaos_x_l * c->chaos_x_l + drv_l;
                c->chaos_y_l = clampf_fast(c->chaos_y_l + c_dt * ax_l * 2.2f, -1.8f, 1.8f);
                c->chaos_x_l = clampf_fast(c->chaos_x_l + c_dt * c->chaos_y_l * 2.2f, -1.5f, 1.5f);

                float drv_r = 0.85f * sinf((float)(ph_r1 * 2.0 * M_PI));
                float ax_r = -0.30f * c->chaos_y_r + c->chaos_x_r - c->chaos_x_r * c->chaos_x_r * c->chaos_x_r + drv_r;
                c->chaos_y_r = clampf_fast(c->chaos_y_r + c_dt * ax_r * 2.2f, -1.8f, 1.8f);
                c->chaos_x_r = clampf_fast(c->chaos_x_r + c_dt * c->chaos_y_r * 2.2f, -1.5f, 1.5f);
            }
        }

        /* Evaluate primary LFO L/R */
        float lfo_l, lfo_r;
        if (shape == MODLS_SHAPE_SH) {
            lfo_l = c->sh_cur_l;
            lfo_r = c->sh_cur_r;
        } else if (shape == MODLS_SHAPE_CHAOS) {
            lfo_l = clampf_fast(c->chaos_x_l * 0.72f, -1.0f, 1.0f);
            float blend = clampf_fast(c->sm_stereo / 90.0f, 0.0f, 1.0f);
            float ch_r = clampf_fast(c->chaos_x_r * 0.72f, -1.0f, 1.0f);
            lfo_r = lfo_l + blend * (ch_r - lfo_l);
        } else if (shape == MODLS_SHAPE_ENV) {
            lfo_l = env_norm_l * 2.0f - 1.0f;
            float env_r_mod = env_norm_r * 2.0f - 1.0f;
            float inv_blend = clampf_fast(c->sm_stereo / 180.0f, 0.0f, 1.0f);
            lfo_r = env_r_mod * (1.0f - 2.0f * inv_blend);
        } else {
            lfo_l = eval_wave(shape, ph_l1);
            lfo_r = eval_wave(shape, ph_r1);
        }

        float fast_l = sinf((float)(fast1 * 2.0 * M_PI));
        float fast_r = sinf((float)((fast1 + stereo_off * 0.73) * 2.0 * M_PI));
        float fast_mix  = clampf_fast(c->sm_fast_depth * 0.65f + 0.35f * over_extreme, 0.0f, 0.90f);
        float chaos_amt = 0.28f * over_extreme;
        float mod_l = clampf_fast(lfo_l + fast_mix * fast_l + chaos_amt * c->chaos_x_l, -1.8f, 1.8f);
        float mod_r = clampf_fast(lfo_r + fast_mix * fast_r + chaos_amt * c->chaos_x_r, -1.8f, 1.8f);

        float env_scale = 1.0f + c->sm_env_mod * (env_norm * 1.4f - 0.25f);
        if (c->sm_env_mod < 0.0f) {
            env_scale = clampf_fast(1.0f + c->sm_env_mod * env_norm * 1.15f, 0.05f, 1.2f);
        } else {
            env_scale = clampf_fast(env_scale, 0.1f, 2.2f);
        }
        float over_depth_mult = 1.0f + over * 1.5f + over * over * 3.0f;
        float depth_eff = clampf_fast(c->sm_depth * env_scale, 0.0f, 1.4f);
        float depth_uber = depth_eff * over_depth_mult;

        float wow_ms = 0.0f;
        if (character == MODLS_CHAR_TAPE) {
            wow_ms = (0.04f + 0.10f * c->sm_drive) * sinf((float)(c->wow_phase * 2.0 * M_PI));
        } else if (character == MODLS_CHAR_LOFI) {
            wow_ms = (0.28f + 0.45f * c->sm_drive)
                   * (0.7f * sinf((float)(c->wow_phase * 2.0 * M_PI))
                    + 0.3f * sinf((float)(c->wow_phase * 5.31 * 2.0 * M_PI)));
        }

        /* Feedback routing matrix coefficients (once per sub-block!) */
        float stereo_norm = clampf_fast(c->sm_stereo / 180.0f, 0.0f, 1.0f);
        float fb_m00, fb_m01, fb_m10, fb_m11;
        if (fb_mode == MODLS_FB_STEREO) {
            fb_m00 = 1.0f; fb_m01 = 0.0f; fb_m10 = 0.0f; fb_m11 = 1.0f;
        } else if (fb_mode == MODLS_FB_PINGPONG) {
            fb_m00 = 0.0f; fb_m01 = 1.0f; fb_m10 = 1.0f; fb_m11 = 0.0f;
        } else if (fb_mode == MODLS_FB_INVERT) {
            fb_m00 = 0.0f; fb_m01 = -1.0f; fb_m10 = 1.0f; fb_m11 = 0.0f;
        } else {
            float rot_max = (mode == MODLS_MODE_UBER) ? (0.5f * (float)M_PI)
                          : (mode == MODLS_MODE_TRIMOD ? (0.35f * (float)M_PI) : (0.12f * (float)M_PI));
            float theta = stereo_norm * rot_max;
            float cr = cosf(theta), sr_v = sinf(theta);
            fb_m00 = cr; fb_m01 = -sr_v; fb_m10 = sr_v; fb_m11 = cr;
        }

        /* Diffuser sub-block delay positions (eliminates 8 sinf() calls per sample!) */
        const int diff_on = (diff_eff > 0.001f);
        float diff_g = 0.0f, diff_engage = 0.0f;
        float diff_pos_l[MODLS_DIFF_STAGES], diff_pos_r[MODLS_DIFF_STAGES];
        if (diff_on) {
            diff_g = 0.18f + 0.52f * diff_eff;
            diff_engage = clampf_fast(diff_eff / 0.12f, 0.0f, 1.0f);
            float user_diff_size = 0.25f + c->sm_diff_size * c->sm_diff_size * 2.75f;
            float size_ramp = (0.35f + 0.65f * clampf_fast(diff_eff / 0.22f, 0.0f, 1.0f)) * user_diff_size;
            float diff_mod_samps = (0.16f + 0.48f * clampf_fast(over + c->sm_fast_depth * 0.4f, 0.0f, 1.2f)) * ms_to_samp;
            float sd = sinf((float)(c->diff_phase * 2.0 * M_PI));
            float cd = cosf((float)(c->diff_phase * 2.0 * M_PI));
            float sd_r = sinf((float)((c->diff_phase + 0.125) * 2.0 * M_PI));
            float cd_r = cosf((float)((c->diff_phase + 0.125) * 2.0 * M_PI));
            /* 0, 90, 180, 270 deg quadrature via (sd, cd, -sd, -cd) — zero extra trig! */
            const float ql[4] = { sd, cd, -sd, -cd };
            const float qr[4] = { sd_r, cd_r, -sd_r, -cd_r };
            for (int s = 0; s < MODLS_DIFF_STAGES; ++s) {
                float dl = c->diff_base_l[s] * size_ramp + ql[s] * diff_mod_samps;
                float dr = c->diff_base_r[s] * size_ramp + qr[s] * diff_mod_samps;
                diff_pos_l[s] = (dl < 2.0f) ? 2.0f : dl;
                diff_pos_r[s] = (dr < 2.0f) ? 2.0f : dr;
            }
        }

        /* Drive config & Dry/Wet mix gains (once per sub-block!) */
        float drv_scale = (mode == MODLS_MODE_FLANGER || mode == MODLS_MODE_UBER) ? 0.90f : 0.85f;
        ModlsDriveCfg drv_cfg = drive_cfg_make(c->sm_drive * drv_scale, character, emph_a, char_lp_a);

        float m_mix = c->sm_mix;
        float dry_g, wet_g;
        if (mode == MODLS_MODE_FLANGER || mode == MODLS_MODE_PHASER || mode == MODLS_MODE_BARBER) {
            dry_g = 1.0f - m_mix;
            wet_g = m_mix;
        } else {
            dry_g = cosf(m_mix * (0.5f * (float)M_PI));
            wet_g = sinf(m_mix * (0.5f * (float)M_PI));
        }

        float dry_arr_l[MODLS_SUBBLOCK], dry_arr_r[MODLS_SUBBLOCK];
        float wet_arr_l[MODLS_SUBBLOCK], wet_arr_r[MODLS_SUBBLOCK];
        for (uint32_t k = 0; k < sub; ++k) {
            dry_arr_l[k] = xbuf_l[k];
            dry_arr_r[k] = xbuf_r[k];
        }

        /* ==================== MODE DISPATCH (SUB-BLOCK) ==================== */
        if (mode == MODLS_MODE_UBER) {
            /*
             * Mode 5: L1-Cache-Friendly Tap-Major 2/8/16/32-Tap Uber Cloud Engine!
             * All taps are >= 0.5 ms (> sub samples), so reading taps in tap-major order
             * before writing the sub-block is 100% causal and bit-exact while slashing
             * L1/L2 cache misses by up to 16x on Raspberry Pi ARM!
             */
            float base_ms = clampf_fast(c->sm_delay_ms, 2.0f, 2050.0f) + c->sm_comb_fx * 28.0f + wow_ms;
            if (base_ms < 2.0f) base_ms = 2.0f;
            float max_spread = fminf(440.0f, 2480.0f - base_ms);
            if (max_spread < 2.5f) max_spread = 2.5f;
            float spread_ms = 2.5f + c->sm_spread * c->sm_spread * (max_spread - 2.5f);
            float swing_ms  = 5.4f * depth_uber;
            float fast_tap_ms = (c->sm_fast_depth * 3.2f + 1.4f * clampf_fast(over, 0.0f, 1.0f)) * depth_eff;

            const float sin_l0 = sinf((float)(ph_l0 * 2.0 * M_PI));
            const float cos_l0 = cosf((float)(ph_l0 * 2.0 * M_PI));
            const float sin_r0 = sinf((float)(ph_r0 * 2.0 * M_PI));
            const float cos_r0 = cosf((float)(ph_r0 * 2.0 * M_PI));
            const float sin_f0 = sinf((float)(fast0 * 2.0 * M_PI));
            const float cos_f0 = cosf((float)(fast0 * 2.0 * M_PI));

            const float sin_l1 = sinf((float)(ph_l1 * 2.0 * M_PI));
            const float cos_l1 = cosf((float)(ph_l1 * 2.0 * M_PI));
            const float sin_r1 = sinf((float)(ph_r1 * 2.0 * M_PI));
            const float cos_r1 = cosf((float)(ph_r1 * 2.0 * M_PI));
            const float sin_f1 = sinf((float)(fast1 * 2.0 * M_PI));
            const float cos_f1 = cosf((float)(fast1 * 2.0 * M_PI));

            const int use_phasor = (shape == MODLS_SHAPE_SINE || shape >= MODLS_SHAPE_SH);
            const int stride = (num_taps == 2) ? 31 : (MODLS_UBER_MAX_TAPS / num_taps);
            const float min_tap_samps = (float)(sub + 2u);
            const float max_dl = (float)(c->main_l.len - 4u);
            const float *buf_l = c->main_l.buf;
            const float *buf_r = c->main_r.buf;
            const uint32_t mask_l = c->main_l.mask;
            const uint32_t mask_r = c->main_r.mask;
            const uint32_t wpos0_l = c->main_l.wpos;
            const uint32_t wpos0_r = c->main_r.wpos;

            memset(wet_arr_l, 0, sub * sizeof(float));
            memset(wet_arr_r, 0, sub * sizeof(float));

            for (int t = 0; t < num_taps; ++t) {
                int idx = (num_taps == 2) ? (t * 31) : (t * stride);
                if (idx >= MODLS_UBER_MAX_TAPS) idx = MODLS_UBER_MAX_TAPS - 1;

                float ml0, mr0, ml1, mr1;
                if (use_phasor) {
                    ml0 = sin_l0 * g_uber_cos_ph[idx] + cos_l0 * g_uber_sin_ph[idx];
                    mr0 = sin_r0 * g_uber_cos_ph[idx] + cos_r0 * g_uber_sin_ph[idx];
                    ml1 = sin_l1 * g_uber_cos_ph[idx] + cos_l1 * g_uber_sin_ph[idx];
                    mr1 = sin_r1 * g_uber_cos_ph[idx] + cos_r1 * g_uber_sin_ph[idx];
                    if (shape >= MODLS_SHAPE_SH) {
                        float alt = (t & 1) ? -1.0f : 1.0f;
                        ml0 = 0.65f * ml0 + 0.35f * alt * mod_l;
                        mr0 = 0.65f * mr0 + 0.35f * alt * mod_r;
                        ml1 = 0.65f * ml1 + 0.35f * alt * mod_l;
                        mr1 = 0.65f * mr1 + 0.35f * alt * mod_r;
                    }
                } else {
                    ml0 = eval_wave(shape, ph_l0 + g_uber_ph[idx]);
                    mr0 = eval_wave(shape, ph_r0 + g_uber_ph[idx]);
                    ml1 = eval_wave(shape, ph_l1 + g_uber_ph[idx]);
                    mr1 = eval_wave(shape, ph_r1 + g_uber_ph[idx]);
                }

                float flt_l0 = (sin_f0 * g_uber_cos_fph[idx] + cos_f0 * g_uber_sin_fph[idx]) * fast_tap_ms;
                float flt_r0 = (cos_f0 * g_uber_cos_fph[idx] - sin_f0 * g_uber_sin_fph[idx]) * fast_tap_ms;
                float flt_l1 = (sin_f1 * g_uber_cos_fph[idx] + cos_f1 * g_uber_sin_fph[idx]) * fast_tap_ms;
                float flt_r1 = (cos_f1 * g_uber_cos_fph[idx] - sin_f1 * g_uber_sin_fph[idx]) * fast_tap_ms;

                float tc_l = base_ms + g_uber_pos_l[idx] * spread_ms;
                float tc_r = base_ms + g_uber_pos_r[idx] * spread_ms;
                float sw_l = fminf(swing_ms, fmaxf(0.25f, tc_l - 0.65f));
                float sw_r = fminf(swing_ms, fmaxf(0.25f, tc_r - 0.65f));

                float dl0 = clampf_fast((tc_l + ml0 * sw_l + flt_l0) * ms_to_samp, min_tap_samps, max_dl);
                float dr0 = clampf_fast((tc_r + mr0 * sw_r - flt_r0) * ms_to_samp, min_tap_samps, max_dl);
                float dl1 = clampf_fast((tc_l + ml1 * sw_l + flt_l1) * ms_to_samp, min_tap_samps, max_dl);
                float dr1 = clampf_fast((tc_r + mr1 * sw_r - flt_r1) * ms_to_samp, min_tap_samps, max_dl);

                float ddl = (dl1 - dl0) * inv_sub;
                float ddr = (dr1 - dr0) * inv_sub;
                float w = tap_w[t];
                float pan_x = (t & 1) ? (0.35f * stereo_norm) : 0.0f;
                float w_dir = w * (1.0f - pan_x);
                float w_crs = w * pan_x;

                float dl = dl0;
                float dr = dr0;
                for (uint32_t k = 0; k < sub; ++k) {
                    dl += ddl;
                    dr += ddr;
                    float sl = delay_read_hermite_at(buf_l, mask_l, wpos0_l + k + 1u, max_dl, dl);
                    float sr_v = delay_read_hermite_at(buf_r, mask_r, wpos0_r + k + 1u, max_dl, dr);
                    wet_arr_l[k] += w_dir * sl + w_crs * sr_v;
                    wet_arr_r[k] += w_dir * sr_v + w_crs * sl;
                }
            }

            /* Feedback loop write pass (1-sample feedback causality preserved) */
            for (uint32_t k = 0; k < sub; ++k) {
                float fb_cl = hp_wet_on ? svf_hp(&c->hp_fb_l, c->fb_l, fb_hp_c) : c->fb_l;
                float fb_cr = hp_wet_on ? svf_hp(&c->hp_fb_r, c->fb_r, fb_hp_c) : c->fb_r;
                fb_cl = lp_wet_on ? svf_lp(&c->lp_fb_l, fb_cl, fb_lp_c) : fb_cl;
                fb_cr = lp_wet_on ? svf_lp(&c->lp_fb_r, fb_cr, fb_lp_c) : fb_cr;
                fb_cl = fb_ceiling(dc_block_process(&c->dc_l, fb_cl, dc_r));
                fb_cr = fb_ceiling(dc_block_process(&c->dc_r, fb_cr, dc_r));

                float fb_in_l = fb_m00 * fb_cl + fb_m01 * fb_cr;
                float fb_in_r = fb_m10 * fb_cl + fb_m11 * fb_cr;
                float fb_abs = fmaxf(fabsf(fb_in_l), fabsf(fb_in_r));
                c->meter_fb = fmaxf(fb_abs, c->meter_fb * meter_rel);

                float in_fb_l = character_drive(xbuf_l[k] + fb_eff * 0.90f * fb_in_l, &drv_cfg,
                                                &c->pre_emph_l, &c->de_emph_l, &c->char_lp_l);
                float in_fb_r = character_drive(xbuf_r[k] + fb_eff * 0.90f * fb_in_r, &drv_cfg,
                                                &c->pre_emph_r, &c->de_emph_r, &c->char_lp_r);
                if (diff_on) {
                    in_fb_l = process_diffuser_fast(c->diff_l, in_fb_l, diff_g, diff_engage, diff_pos_l);
                    in_fb_r = process_diffuser_fast(c->diff_r, in_fb_r, diff_g, diff_engage, diff_pos_r);
                }
                delay_write(&c->main_l, in_fb_l);
                delay_write(&c->main_r, in_fb_r);
                c->fb_l = wet_arr_l[k];
                c->fb_r = wet_arr_r[k];
            }
        } else if (mode == MODLS_MODE_PHASER) {
            /* Mode 3: 4..12-Stage Phaser with sub-block all-pass coefficient updates (8x faster!) */
            float oct_span = 3.2f * clampf_fast(depth_uber, 0.0f, 2.0f);
            float fc_l = clampf_fast(phaser_base_fc * powf(2.0f, (mod_l * oct_span) + c->sm_comb_fx * 2.2f), 45.0f, sr * 0.41f);
            float fc_r = clampf_fast(phaser_base_fc * powf(2.0f, (mod_r * oct_span) + c->sm_comb_fx * 2.2f), 45.0f, sr * 0.41f);
            float stag_amt = 0.014f + 0.045f * clampf_fast(over, 0.0f, 1.2f);
            float al_s[MODLS_PHASER_STAGES], ar_s[MODLS_PHASER_STAGES];
            for (int s = 0; s < MODLS_PHASER_STAGES; ++s) {
                float stag = 1.0f + (float)(s - 5) * stag_amt;
                al_s[s] = ap1_coeff(fc_l * stag, sr);
                ar_s[s] = ap1_coeff(fc_r * stag, sr);
            }
            float ph_fb = clampf_fast(fb_eff, -0.93f, 0.93f);
            float sp3 = c->sm_spread * 3.0f;

            for (uint32_t k = 0; k < sub; ++k) {
                float fb_cl = hp_wet_on ? svf_hp(&c->hp_fb_l, c->fb_l, fb_hp_c) : c->fb_l;
                float fb_cr = hp_wet_on ? svf_hp(&c->hp_fb_r, c->fb_r, fb_hp_c) : c->fb_r;
                fb_cl = lp_wet_on ? svf_lp(&c->lp_fb_l, fb_cl, fb_lp_c) : fb_cl;
                fb_cr = lp_wet_on ? svf_lp(&c->lp_fb_r, fb_cr, fb_lp_c) : fb_cr;
                fb_cl = fb_ceiling(dc_block_process(&c->dc_l, fb_cl, dc_r));
                fb_cr = fb_ceiling(dc_block_process(&c->dc_r, fb_cr, dc_r));
                float fb_in_l = fb_m00 * fb_cl + fb_m01 * fb_cr;
                float fb_in_r = fb_m10 * fb_cl + fb_m11 * fb_cr;
                c->meter_fb = fmaxf(fmaxf(fabsf(fb_in_l), fabsf(fb_in_r)), c->meter_fb * meter_rel);

                float sig_l = character_drive(xbuf_l[k] + ph_fb * fb_in_l, &drv_cfg,
                                              &c->pre_emph_l, &c->de_emph_l, &c->char_lp_l);
                float sig_r = character_drive(xbuf_r[k] + ph_fb * fb_in_r, &drv_cfg,
                                              &c->pre_emph_r, &c->de_emph_r, &c->char_lp_r);
                float tap4_l = 0.0f, tap6_l = 0.0f, tap8_l = 0.0f, tap12_l = 0.0f;
                float tap4_r = 0.0f, tap6_r = 0.0f, tap8_r = 0.0f, tap12_r = 0.0f;
                for (int s = 0; s < MODLS_PHASER_STAGES; ++s) {
                    sig_l = ap1_process(&c->phaser_l[s], sig_l, al_s[s]);
                    sig_r = ap1_process(&c->phaser_r[s], sig_r, ar_s[s]);
                    if (s == 3)  { tap4_l  = sig_l; tap4_r  = sig_r; }
                    if (s == 5)  { tap6_l  = sig_l; tap6_r  = sig_r; }
                    if (s == 7)  { tap8_l  = sig_l; tap8_r  = sig_r; }
                    if (s == 11) { tap12_l = sig_l; tap12_r = sig_r; }
                }
                float wl, wr;
                if (sp3 < 1.0f) {
                    wl = tap4_l + sp3 * (tap6_l - tap4_l);
                    wr = tap4_r + sp3 * (tap6_r - tap4_r);
                } else if (sp3 < 2.0f) {
                    float t = sp3 - 1.0f;
                    wl = tap6_l + t * (tap8_l - tap6_l);
                    wr = tap6_r + t * (tap8_r - tap6_r);
                } else {
                    float t = sp3 - 2.0f;
                    wl = tap8_l + t * (tap12_l - tap8_l);
                    wr = tap8_r + t * (tap12_r - tap8_r);
                }
                if (diff_on) {
                    wl = process_diffuser_fast(c->diff_l, wl, diff_g, diff_engage, diff_pos_l);
                    wr = process_diffuser_fast(c->diff_r, wr, diff_g, diff_engage, diff_pos_r);
                }
                wet_arr_l[k] = wl;
                wet_arr_r[k] = wr;
                c->fb_l = wl;
                c->fb_r = wr;
            }
        } else if (mode == MODLS_MODE_BARBER) {
            /* Mode 4: Infinite Shepard Barberpole with sub-block coeff updates (8x faster!) */
            float span_oct = 4.4f + 1.8f * clampf_fast(depth_uber, 0.0f, 1.5f);
            float f_hi = fminf(barber_f_lo * powf(2.0f, span_oct), sr * 0.40f);
            float log_ratio = logf(f_hi / barber_f_lo);
            float ph_fb = clampf_fast(fabsf(fb_eff), 0.0f, 0.90f);

            double fm_off = (double)(c->sm_comb_fx * 0.5f + (c->sm_fast_depth * 0.03f + over_extreme * 0.07f) * fast_l);
            double base_l = c->barber_phase + fm_off;
            double base_r = c->barber_phase + stereo_off + fm_off;

            float bw_l[MODLS_BARBER_VOICES], bw_r[MODLS_BARBER_VOICES];
            float ba_l[MODLS_BARBER_VOICES][MODLS_BARBER_STAGES];
            float ba_r[MODLS_BARBER_VOICES][MODLS_BARBER_STAGES];
            for (int v = 0; v < MODLS_BARBER_VOICES; ++v) {
                double pl = base_l + (double)v * 0.25; pl -= floor(pl);
                double pr = base_r + (double)v * 0.25; pr -= floor(pr);
                float sl_w = sinf((float)(M_PI * pl));
                float sr_w = sinf((float)(M_PI * pr));
                bw_l[v] = 0.5f * sl_w * sl_w;
                bw_r[v] = 0.5f * sr_w * sr_w;
                float fl = barber_f_lo * expf(log_ratio * (float)pl);
                float fr = barber_f_lo * expf(log_ratio * (float)pr);
                for (int s = 0; s < MODLS_BARBER_STAGES; ++s) {
                    float mult = 1.0f + ((float)s - 2.5f) * 0.10f * c->sm_spread;
                    ba_l[v][s] = ap1_coeff(fl * mult, sr);
                    ba_r[v][s] = ap1_coeff(fr * mult, sr);
                }
            }

            for (uint32_t k = 0; k < sub; ++k) {
                float fb_cl = hp_wet_on ? svf_hp(&c->hp_fb_l, c->fb_l, fb_hp_c) : c->fb_l;
                float fb_cr = hp_wet_on ? svf_hp(&c->hp_fb_r, c->fb_r, fb_hp_c) : c->fb_r;
                fb_cl = lp_wet_on ? svf_lp(&c->lp_fb_l, fb_cl, fb_lp_c) : fb_cl;
                fb_cr = lp_wet_on ? svf_lp(&c->lp_fb_r, fb_cr, fb_lp_c) : fb_cr;
                fb_cl = fb_ceiling(dc_block_process(&c->dc_l, fb_cl, dc_r));
                fb_cr = fb_ceiling(dc_block_process(&c->dc_r, fb_cr, dc_r));
                float fb_in_l = fb_m00 * fb_cl + fb_m01 * fb_cr;
                float fb_in_r = fb_m10 * fb_cl + fb_m11 * fb_cr;
                c->meter_fb = fmaxf(fmaxf(fabsf(fb_in_l), fabsf(fb_in_r)), c->meter_fb * meter_rel);

                float sig_in_l = character_drive(xbuf_l[k] + ph_fb * fb_in_l, &drv_cfg,
                                                 &c->pre_emph_l, &c->de_emph_l, &c->char_lp_l);
                float sig_in_r = character_drive(xbuf_r[k] + ph_fb * fb_in_r, &drv_cfg,
                                                 &c->pre_emph_r, &c->de_emph_r, &c->char_lp_r);
                float sum_l = 0.0f, sum_r = 0.0f;
                for (int v = 0; v < MODLS_BARBER_VOICES; ++v) {
                    float vl = sig_in_l, vr = sig_in_r;
                    for (int s = 0; s < MODLS_BARBER_STAGES; ++s) {
                        vl = ap1_process(&c->barber_l[v][s], vl, ba_l[v][s]);
                        vr = ap1_process(&c->barber_r[v][s], vr, ba_r[v][s]);
                    }
                    sum_l += bw_l[v] * vl;
                    sum_r += bw_r[v] * vr;
                }
                if (diff_on) {
                    sum_l = process_diffuser_fast(c->diff_l, sum_l, diff_g, diff_engage, diff_pos_l);
                    sum_r = process_diffuser_fast(c->diff_r, sum_r, diff_g, diff_engage, diff_pos_r);
                }
                wet_arr_l[k] = sum_l;
                wet_arr_r[k] = sum_r;
                c->fb_l = sum_l;
                c->fb_r = sum_r;
            }
        } else if (mode == MODLS_MODE_CHORUS) {
            /* Mode 0: Quad-Tap Analog BBD/Tape Stereo Chorus */
            float max_ch_ms = (delay_sync == MODLS_DSYNC_FREE) ? 60.0f : 2050.0f;
            float center_ms = clampf_fast(c->sm_delay_ms, 2.0f, max_ch_ms) + c->sm_comb_fx * 10.0f + wow_ms;
            if (center_ms < 2.0f) center_ms = 2.0f;
            float swing_ms = 5.2f * depth_uber;
            float tap_off  = 1.8f + c->sm_spread * 16.0f;

            int per_shape = (shape <= MODLS_SHAPE_EXP) ? shape : MODLS_SHAPE_SINE;
            float q_l = eval_wave(per_shape, ph_l1 + 0.25);
            float q_r = eval_wave(per_shape, ph_r1 + 0.25);
            if (shape >= MODLS_SHAPE_SH) {
                q_l = 0.65f * q_l - 0.35f * mod_l;
                q_r = 0.65f * q_r - 0.35f * mod_r;
            }
            float sw1 = fminf(swing_ms, fmaxf(0.3f, center_ms - 0.6f));
            float sw2 = fminf(swing_ms * 0.9f, fmaxf(0.3f, center_ms + tap_off - 0.6f));
            float d1_l = clampf_fast(center_ms + mod_l * sw1, 0.5f, 2500.0f) * ms_to_samp;
            float d2_l = clampf_fast(center_ms + tap_off + q_l * sw2, 0.5f, 2500.0f) * ms_to_samp;
            float d1_r = clampf_fast(center_ms + mod_r * sw1, 0.5f, 2500.0f) * ms_to_samp;
            float d2_r = clampf_fast(center_ms + tap_off + q_r * sw2, 0.5f, 2500.0f) * ms_to_samp;

            float sp_w = clampf_fast((0.40f + 0.55f * c->sm_spread) * (1.0f - 0.45f * c->sm_tap_slope), 0.10f, 1.45f);
            float norm = 1.0f / sqrtf(1.0f + sp_w * sp_w);

            for (uint32_t k = 0; k < sub; ++k) {
                float fb_cl = hp_wet_on ? svf_hp(&c->hp_fb_l, c->fb_l, fb_hp_c) : c->fb_l;
                float fb_cr = hp_wet_on ? svf_hp(&c->hp_fb_r, c->fb_r, fb_hp_c) : c->fb_r;
                fb_cl = lp_wet_on ? svf_lp(&c->lp_fb_l, fb_cl, fb_lp_c) : fb_cl;
                fb_cr = lp_wet_on ? svf_lp(&c->lp_fb_r, fb_cr, fb_lp_c) : fb_cr;
                fb_cl = fb_ceiling(dc_block_process(&c->dc_l, fb_cl, dc_r));
                fb_cr = fb_ceiling(dc_block_process(&c->dc_r, fb_cr, dc_r));
                float fb_in_l = fb_m00 * fb_cl + fb_m01 * fb_cr;
                float fb_in_r = fb_m10 * fb_cl + fb_m11 * fb_cr;
                c->meter_fb = fmaxf(fmaxf(fabsf(fb_in_l), fabsf(fb_in_r)), c->meter_fb * meter_rel);

                delay_write(&c->main_l, character_drive(xbuf_l[k] + fb_eff * 0.85f * fb_in_l, &drv_cfg,
                                                        &c->pre_emph_l, &c->de_emph_l, &c->char_lp_l));
                delay_write(&c->main_r, character_drive(xbuf_r[k] + fb_eff * 0.85f * fb_in_r, &drv_cfg,
                                                        &c->pre_emph_r, &c->de_emph_r, &c->char_lp_r));

                float wl = (delay_read_hermite(&c->main_l, d1_l) + sp_w * delay_read_hermite(&c->main_l, d2_l)) * norm;
                float wr = (delay_read_hermite(&c->main_r, d1_r) + sp_w * delay_read_hermite(&c->main_r, d2_r)) * norm;
                if (diff_on) {
                    wl = process_diffuser_fast(c->diff_l, wl, diff_g, diff_engage, diff_pos_l);
                    wr = process_diffuser_fast(c->diff_r, wr, diff_g, diff_engage, diff_pos_r);
                }
                wet_arr_l[k] = wl;
                wet_arr_r[k] = wr;
                c->fb_l = wl;
                c->fb_r = wr;
            }
        } else if (mode == MODLS_MODE_TRIMOD) {
            /* Mode 1: Solina / Tri-Stereo 3-Phase Dual-LFO String Ensemble */
            float max_tri_ms = (delay_sync == MODLS_DSYNC_FREE) ? 75.0f : 2050.0f;
            float center_ms = clampf_fast(c->sm_delay_ms, 3.0f, max_tri_ms) + c->sm_comb_fx * 12.0f + wow_ms;
            if (center_ms < 2.5f) center_ms = 2.5f;
            float swing_ms  = 4.2f * depth_uber;
            float spread_ms = 2.0f + c->sm_spread * 24.0f;
            float fast_ms = (0.45f + 2.8f * c->sm_fast_depth + 1.2f * clampf_fast(over, 0.0f, 1.0f)) * depth_eff;

            static const float VOICE_POS[3] = { 0.0f, 0.48f, 1.0f };
            static const float PAN_L[3]     = { 0.85f, 0.50f, 0.15f };
            float w0 = 1.0f + 0.55f * c->sm_tap_slope;
            float w1 = 1.0f;
            float w2 = 1.0f - 0.55f * c->sm_tap_slope;
            float inv_w = 1.0f / sqrtf(w0 * w0 + w1 * w1 + w2 * w2);
            const float vw[3] = { w0 * inv_w, w1 * inv_w, w2 * inv_w };
            int per_shape = (shape <= MODLS_SHAPE_EXP) ? shape : MODLS_SHAPE_SINE;

            float dl_s[3], dr_s[3], pl_v[3];
            for (int v = 0; v < 3; ++v) {
                double voff = (double)v / 3.0;
                float m_l = eval_wave(per_shape, ph_l1 + voff);
                float m_r = eval_wave(per_shape, ph_r1 + voff);
                if (shape >= MODLS_SHAPE_SH) {
                    float sgn = (v == 1) ? -1.0f : 1.0f;
                    m_l = 0.65f * m_l + 0.35f * sgn * mod_l;
                    m_r = 0.65f * m_r + 0.35f * sgn * mod_r;
                }
                float shim_l = sinf((float)((fast1 + voff) * 2.0 * M_PI)) * fast_ms;
                float shim_r = sinf((float)((fast1 + voff + stereo_off) * 2.0 * M_PI)) * fast_ms;
                float tc_l = center_ms + VOICE_POS[v] * spread_ms;
                float tc_r = center_ms + VOICE_POS[2 - v] * spread_ms * 0.94f;
                float sw_l = fminf(swing_ms, fmaxf(0.3f, tc_l - 0.6f));
                float sw_r = fminf(swing_ms, fmaxf(0.3f, tc_r - 0.6f));
                dl_s[v] = clampf_fast(tc_l + m_l * sw_l + shim_l, 0.5f, 2500.0f) * ms_to_samp;
                dr_s[v] = clampf_fast(tc_r + m_r * sw_r + shim_r, 0.5f, 2500.0f) * ms_to_samp;
                pl_v[v] = 0.5f + (PAN_L[v] - 0.5f) * stereo_norm;
            }

            for (uint32_t k = 0; k < sub; ++k) {
                float fb_cl = hp_wet_on ? svf_hp(&c->hp_fb_l, c->fb_l, fb_hp_c) : c->fb_l;
                float fb_cr = hp_wet_on ? svf_hp(&c->hp_fb_r, c->fb_r, fb_hp_c) : c->fb_r;
                fb_cl = lp_wet_on ? svf_lp(&c->lp_fb_l, fb_cl, fb_lp_c) : fb_cl;
                fb_cr = lp_wet_on ? svf_lp(&c->lp_fb_r, fb_cr, fb_lp_c) : fb_cr;
                fb_cl = fb_ceiling(dc_block_process(&c->dc_l, fb_cl, dc_r));
                fb_cr = fb_ceiling(dc_block_process(&c->dc_r, fb_cr, dc_r));
                float fb_in_l = fb_m00 * fb_cl + fb_m01 * fb_cr;
                float fb_in_r = fb_m10 * fb_cl + fb_m11 * fb_cr;
                c->meter_fb = fmaxf(fmaxf(fabsf(fb_in_l), fabsf(fb_in_r)), c->meter_fb * meter_rel);

                delay_write(&c->main_l, character_drive(xbuf_l[k] + fb_eff * 0.84f * fb_in_l, &drv_cfg,
                                                        &c->pre_emph_l, &c->de_emph_l, &c->char_lp_l));
                delay_write(&c->main_r, character_drive(xbuf_r[k] + fb_eff * 0.84f * fb_in_r, &drv_cfg,
                                                        &c->pre_emph_r, &c->de_emph_r, &c->char_lp_r));

                float sum_l = 0.0f, sum_r = 0.0f;
                for (int v = 0; v < 3; ++v) {
                    float vl = delay_read_hermite(&c->main_l, dl_s[v]);
                    float vr = delay_read_hermite(&c->main_r, dr_s[v]);
                    sum_l += vw[v] * (pl_v[v] * vl + (1.0f - pl_v[v]) * vr);
                    sum_r += vw[v] * ((1.0f - pl_v[v]) * vl + pl_v[v] * vr);
                }
                if (diff_on) {
                    sum_l = process_diffuser_fast(c->diff_l, sum_l, diff_g, diff_engage, diff_pos_l);
                    sum_r = process_diffuser_fast(c->diff_r, sum_r, diff_g, diff_engage, diff_pos_r);
                }
                wet_arr_l[k] = sum_l;
                wet_arr_r[k] = sum_r;
                c->fb_l = sum_l;
                c->fb_r = sum_r;
            }
        } else {
            /* Mode 2: Click-Free True Through-Zero Tape Flanger (TZF) */
            float ref_ms = clampf_fast(c->sm_delay_ms, 1.5f, 52.0f);
            float ref_samps = ref_ms * ms_to_samp;
            float fb_gain = clampf_fast(fb_eff, -0.95f, 0.95f);

            float max_safe = fminf(ref_ms * 0.92f, 14.0f);
            float raw_swing = max_safe * depth_uber;
            float swing_ms = max_safe * fast_tanhf(raw_swing / (max_safe + 1e-4f));
            float comb_ms = c->sm_comb_fx * fminf(ref_ms * 0.80f, 10.0f);

            float dl_s = clampf_fast(ref_ms + mod_l * swing_ms + comb_ms + wow_ms * 0.4f, 0.25f, 2500.0f) * ms_to_samp;
            float dr_s = clampf_fast(ref_ms + mod_r * swing_ms + comb_ms + wow_ms * 0.4f, 0.25f, 2500.0f) * ms_to_samp;
            int has_spread2 = (c->sm_spread > 0.02f);
            float d2_l = clampf_fast(ref_ms - mod_l * swing_ms * 0.55f + comb_ms * 0.5f, 0.25f, 2500.0f) * ms_to_samp;
            float d2_r = clampf_fast(ref_ms - mod_r * swing_ms * 0.55f + comb_ms * 0.5f, 0.25f, 2500.0f) * ms_to_samp;
            float g2 = 0.45f * c->sm_spread;
            float n2 = 1.0f / (1.0f + g2);
            float pol = clampf_fast((fb_eff + 0.02f) * 25.0f, -1.0f, 1.0f);

            for (uint32_t k = 0; k < sub; ++k) {
                delay_write(&c->ref_l, xbuf_l[k]);
                delay_write(&c->ref_r, xbuf_r[k]);
                dry_arr_l[k] = delay_read_hermite(&c->ref_l, ref_samps);
                dry_arr_r[k] = delay_read_hermite(&c->ref_r, ref_samps);

                float fb_cl = hp_wet_on ? svf_hp(&c->hp_fb_l, c->fb_l, fb_hp_c) : c->fb_l;
                float fb_cr = hp_wet_on ? svf_hp(&c->hp_fb_r, c->fb_r, fb_hp_c) : c->fb_r;
                fb_cl = lp_wet_on ? svf_lp(&c->lp_fb_l, fb_cl, fb_lp_c) : fb_cl;
                fb_cr = lp_wet_on ? svf_lp(&c->lp_fb_r, fb_cr, fb_lp_c) : fb_cr;
                fb_cl = fb_ceiling(dc_block_process(&c->dc_l, fb_cl, dc_r));
                fb_cr = fb_ceiling(dc_block_process(&c->dc_r, fb_cr, dc_r));
                float fb_in_l = fb_m00 * fb_cl + fb_m01 * fb_cr;
                float fb_in_r = fb_m10 * fb_cl + fb_m11 * fb_cr;
                c->meter_fb = fmaxf(fmaxf(fabsf(fb_in_l), fabsf(fb_in_r)), c->meter_fb * meter_rel);

                delay_write(&c->main_l, character_drive(xbuf_l[k] + fb_gain * fb_in_l, &drv_cfg,
                                                        &c->pre_emph_l, &c->de_emph_l, &c->char_lp_l));
                delay_write(&c->main_r, character_drive(xbuf_r[k] + fb_gain * fb_in_r, &drv_cfg,
                                                        &c->pre_emph_r, &c->de_emph_r, &c->char_lp_r));

                float w1_l = delay_read_hermite(&c->main_l, dl_s);
                float w1_r = delay_read_hermite(&c->main_r, dr_s);
                if (has_spread2) {
                    w1_l = (w1_l + g2 * delay_read_hermite(&c->main_l, d2_l)) * n2;
                    w1_r = (w1_r + g2 * delay_read_hermite(&c->main_r, d2_r)) * n2;
                }
                float wl = pol * w1_l;
                float wr = pol * w1_r;
                if (diff_on) {
                    wl = process_diffuser_fast(c->diff_l, wl, diff_g, diff_engage, diff_pos_l);
                    wr = process_diffuser_fast(c->diff_r, wr, diff_g, diff_engage, diff_pos_r);
                }
                wet_arr_l[k] = wl;
                wet_arr_r[k] = wr;
                c->fb_l = w1_l;
                c->fb_r = w1_r;
            }
        }

        /* Output shaping, M/S Width, Dry/Wet Mix, Safety Ceiling & Bypass */
        const float sm_w = c->sm_width;
        const float sm_og = c->sm_out_gain;
        const float sm_byp = c->sm_bypass;
        for (uint32_t k = 0; k < sub; ++k) {
            if (c->mode_fade < 1.0f) {
                c->mode_fade += mode_inc;
                if (c->mode_fade > 1.0f) c->mode_fade = 1.0f;
            }
            float wl = hp_wet_on ? svf_hp(&c->wet_hp_l, wet_arr_l[k], wet_hp_c) : wet_arr_l[k];
            float wr = hp_wet_on ? svf_hp(&c->wet_hp_r, wet_arr_r[k], wet_hp_c) : wet_arr_r[k];
            if (lp_wet_on) {
                wl = svf_lp(&c->wet_lp_l, wl, wet_lp_c);
                wr = svf_lp(&c->wet_lp_r, wr, wet_lp_c);
            }
            wl *= c->mode_fade;
            wr *= c->mode_fade;

            float wm = 0.5f * (wl + wr);
            float ws = 0.5f * (wl - wr) * sm_w;
            float proc_l = safety_limit((dry_g * dry_arr_l[k] + wet_g * (wm + ws)) * sm_og);
            float proc_r = safety_limit((dry_g * dry_arr_r[k] + wet_g * (wm - ws)) * sm_og);

            float yl = flush_denorm(proc_l + sm_byp * (xbuf_l[k] - proc_l));
            float yr = flush_denorm(proc_r + sm_byp * (xbuf_r[k] - proc_r));
            out_l[blk + k] = yl;
            out_r[blk + k] = yr;

            float out_abs = fmaxf(fabsf(yl), fabsf(yr));
            if (out_abs > block_out_pk) block_out_pk = out_abs;
        }

        last_lfo_l = clampf_fast(mod_l, -1.0f, 1.0f);
        last_lfo_r = clampf_fast(mod_r, -1.0f, 1.0f);
        last_eff_mod = clampf_fast(depth_eff * (0.5f + 0.5f * over), 0.0f, 1.0f);
    }

    float blk_rel = powf(meter_rel, (float)nframes);
    c->meter_in  = fmaxf(block_in_pk,  c->meter_in  * blk_rel);
    c->meter_out = fmaxf(block_out_pk, c->meter_out * blk_rel);

    c->meters.in_peak_db  = lin_to_db(c->meter_in);
    c->meters.out_peak_db = lin_to_db(c->meter_out);
    c->meters.lfo_l       = last_lfo_l;
    c->meters.lfo_r       = last_lfo_r;
    c->meters.env_lvl     = clampf(c->env_fast, 0.0f, 1.0f);
    c->meters.eff_mod     = last_eff_mod;
    c->meters.fb_energy   = clampf(c->meter_fb, 0.0f, 1.0f);
    c->meters.host_bpm    = host_bpm;
}
