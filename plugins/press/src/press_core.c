/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Eka Press: single-band live compressor core (pure C11, RT-safe). */
#include "press_core.h"

#include <math.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

static inline float clampf(float x, float lo, float hi) {
    if (x < lo) return lo;
    if (x > hi) return hi;
    return x;
}

static inline float sanitizef(float x) {
    if (!isfinite(x) || fabsf(x) < 1e-24f) return 0.0f;
    return x;
}

static inline float lin_to_db(float x) {
    if (x <= 1e-6f) return -120.0f;
    return 20.0f * log10f(x);
}

static inline float db_to_lin(float db) {
    /* 10^(db/20) == exp(db * ln(10)/20); avoids expensive general powf() */
    return expf(db * 0.11512925465f);
}

static inline float time_coeff(float ms, float sr) {
    if (ms <= 0.01f) return 0.0f;
    return expf(-1.0f / (ms * 0.001f * sr));
}

static void biquad_set_hpf(PressBiquad *b, float freq_hz, float sr) {
    float f = clampf(freq_hz, 20.0f, sr * 0.45f);
    float w0 = 2.0f * (float)M_PI * f / sr;
    float cs = cosf(w0);
    float sn = sinf(w0);
    float alpha = sn / 1.41421356237f; /* Butterworth Q = 0.7071 */
    float a0 = 1.0f + alpha;
    float inv_a0 = 1.0f / a0;

    b->b0 = ((1.0f + cs) * 0.5f) * inv_a0;
    b->b1 = -(1.0f + cs) * inv_a0;
    b->b2 = ((1.0f + cs) * 0.5f) * inv_a0;
    b->a1 = (-2.0f * cs) * inv_a0;
    b->a2 = (1.0f - alpha) * inv_a0;
}

static void biquad_set_lpf(PressBiquad *b, float freq_hz, float sr) {
    float f = clampf(freq_hz, 80.0f, sr * 0.45f);
    float w0 = 2.0f * (float)M_PI * f / sr;
    float cs = cosf(w0);
    float sn = sinf(w0);
    float alpha = sn / 1.41421356237f; /* Butterworth Q = 0.7071 */
    float a0 = 1.0f + alpha;
    float inv_a0 = 1.0f / a0;

    b->b0 = ((1.0f - cs) * 0.5f) * inv_a0;
    b->b1 = (1.0f - cs) * inv_a0;
    b->b2 = ((1.0f - cs) * 0.5f) * inv_a0;
    b->a1 = (-2.0f * cs) * inv_a0;
    b->a2 = (1.0f - alpha) * inv_a0;
}

static inline float biquad_run(PressBiquad *b, float x) {
    float y = b->b0 * x + b->z1;
    b->z1 = sanitizef(b->b1 * x - b->a1 * y + b->z2);
    b->z2 = sanitizef(b->b2 * x - b->a2 * y);
    return y;
}

void press_params_default(PressParams *p) {
    memset(p, 0, sizeof(*p));
    p->threshold_db = -18.0f;
    p->ratio        = 4.0f;
    p->attack_ms    = 10.0f;
    p->release_ms   = 150.0f;
    p->knee_db      = 6.0f;
    p->mode         = PRESS_MODE_CLEAN;

    p->sc_hpf_hz    = 20.0f;
    p->sc_lpf_hz    = 20000.0f;
    p->sc_gain_db   = 0.0f;
    p->stereo_link  = 100.0f;
    p->auto_release = 0;
    p->sc_listen    = 0;
    p->sc_source    = 0;

    p->drive_pct    = 0.0f;
    p->makeup_db    = 0.0f;
    p->auto_makeup  = 0;
    p->mix_pct      = 100.0f;
    p->soft_clip    = 1;
    p->output_db    = 0.0f;
    p->bypass       = 0;
}

static inline float peak_hold_step(float x, uint32_t hold_len,
                                   float *val, float *next, uint32_t *cnt) {
    if (hold_len == 0) {
        *val = x;
        *next = 0.0f;
        *cnt = 0;
        return x;
    }
    if (*cnt > hold_len) *cnt = hold_len;
    if (x >= *val) {
        *val = x;
        *next = 0.0f;
        *cnt = hold_len;
    } else {
        if (x > *next) *next = x;
        if (*cnt > 0) {
            (*cnt)--;
        } else {
            *val = *next;
            *next = x;
            *cnt = hold_len;
        }
    }
    return *val;
}

void press_core_reset(PressCore *c) {
    c->hpf_l.z1 = c->hpf_l.z2 = 0.0f;
    c->hpf_r.z1 = c->hpf_r.z2 = 0.0f;
    c->lpf_l.z1 = c->lpf_l.z2 = 0.0f;
    c->lpf_r.z1 = c->lpf_r.z2 = 0.0f;
    c->rms_l = c->rms_r = 0.0f;
    c->hold_val_l = c->hold_next_l = 0.0f;
    c->hold_cnt_l = 0;
    c->hold_val_r = c->hold_next_r = 0.0f;
    c->hold_cnt_r = 0;
    c->env_l = c->env_r = 0.0f;
    c->slow_l = c->slow_r = 0.0f;
    c->dc_x_l = c->dc_y_l = 0.0f;
    c->dc_x_r = c->dc_y_r = 0.0f;
    c->sm_init = 0;
    c->meters.in_peak_db  = -60.0f;
    c->meters.out_peak_db = -60.0f;
    c->meters.sc_peak_db  = -60.0f;
    c->meters.gr_db       = 0.0f;
}

void press_core_init(PressCore *c, float sample_rate) {
    memset(c, 0, sizeof(*c));
    c->sample_rate = (sample_rate >= 8000.0f) ? sample_rate : 48000.0f;
    c->inv_sr = 1.0f / c->sample_rate;
    c->last_hpf_hz = 20.0f;
    biquad_set_hpf(&c->hpf_l, 20.0f, c->sample_rate);
    biquad_set_hpf(&c->hpf_r, 20.0f, c->sample_rate);
    c->last_lpf_hz = 20000.0f;
    biquad_set_lpf(&c->lpf_l, 20000.0f, c->sample_rate);
    biquad_set_lpf(&c->lpf_r, 20000.0f, c->sample_rate);
    press_core_reset(c);
}

float press_compute_gr_db(float level_db, float threshold_db, float ratio, float knee_db) {
    float r = clampf(ratio, 1.0f, 20.0f);
    float inv_r = (r >= 19.9f) ? 0.0f : (1.0f / r);
    float slope = 1.0f - inv_r; /* 0..1 */
    if (slope <= 1e-6f) return 0.0f;

    float over = level_db - threshold_db;
    float w = clampf(knee_db, 0.0f, 30.0f);

    if (w <= 0.05f) {
        return (over > 0.0f) ? (slope * over) : 0.0f;
    }

    float half_w = 0.5f * w;
    if (over <= -half_w) {
        return 0.0f;
    } else if (over >= half_w) {
        return slope * over;
    } else {
        float x = over + half_w;
        return slope * (x * x) / (2.0f * w);
    }
}

/* Smooth soft-clipping ceiling at -0.3 dBFS (~0.966). */
static inline float soft_clip_sample(float x) {
    const float ceil_lin = 0.96605f; /* -0.3 dBFS */
    const float knee_lin = 0.74989f; /* -2.5 dBFS */
    float ax = fabsf(x);
    if (ax <= knee_lin) return x;
    float span = ceil_lin - knee_lin;
    float excess = (ax - knee_lin) / span;
    float shaped = knee_lin + span * tanhf(excess);
    return (x >= 0.0f) ? shaped : -shaped;
}

/* Warm analog-style saturation with mild even-harmonic asymmetry and level compensation. */
static inline float apply_drive(float x, float drive, float *dc_x, float *dc_y, float dc_r) {
    if (drive <= 1e-4f) return x;
    /* Pre-gain 1x .. 3.8x */
    float pre = 1.0f + drive * 2.8f;
    float bias = 0.10f * drive;
    float tb = tanhf(bias);
    float s = tanhf(x * pre + bias) - tb;
    /* Compensate small-signal slope: d/dx tanh(pre*x + bias) at 0 = pre * sech^2(bias) */
    float norm = 1.0f / (pre * (1.0f - tb * tb));
    float sat = s * norm;
    /* Mild loudness compensation as signal compresses into saturation */
    float wet = sat * (1.0f + 0.22f * drive);
    /* 1st-order DC blocker */
    float y = wet - (*dc_x) + dc_r * (*dc_y);
    *dc_x = sanitizef(wet);
    *dc_y = sanitizef(y);
    return x + drive * (y - x);
}

void press_core_process(PressCore *c, const PressParams *p,
                        const float *in_l, const float *in_r,
                        float *out_l, float *out_r,
                        uint32_t nframes) {
    press_core_process_sc(c, p, in_l, in_r, NULL, NULL, out_l, out_r, nframes);
}

void press_core_process_sc(PressCore *c, const PressParams *p,
                           const float *in_l, const float *in_r,
                           const float *sc_l, const float *sc_r,
                           float *out_l, float *out_r,
                           uint32_t nframes) {
    if (!c || !p || !in_l || !in_r || !out_l || !out_r || nframes == 0) return;

    const float sr = c->sample_rate;
    const float thresh = clampf(p->threshold_db, -60.0f, 0.0f);
    const float ratio  = clampf(p->ratio, 1.0f, 20.0f);
    const float atk_ms = clampf(p->attack_ms, 0.1f, 100.0f);
    const float rel_ms = clampf(p->release_ms, 10.0f, 1500.0f);
    const float knee   = clampf(p->knee_db, 0.0f, 18.0f);
    const int   mode   = (p->mode >= 0 && p->mode < PRESS_MODE_COUNT) ? p->mode : PRESS_MODE_CLEAN;

    const float hpf_hz   = clampf(p->sc_hpf_hz, 20.0f, 500.0f);
    const float lpf_hz   = clampf(p->sc_lpf_hz, 100.0f, 20000.0f);
    const float sc_gain_t = db_to_lin(clampf(p->sc_gain_db, -12.0f, 24.0f));
    const float link     = clampf(p->stereo_link, 0.0f, 100.0f) * 0.01f;
    const int   auto_rel = p->auto_release ? 1 : 0;
    const float sc_lstn_t = p->sc_listen ? 1.0f : 0.0f;
    const float sc_ext_t  = p->sc_source ? 1.0f : 0.0f;

    const float drive_t  = clampf(p->drive_pct, 0.0f, 100.0f) * 0.01f;
    const float mix_t    = clampf(p->mix_pct, 0.0f, 100.0f) * 0.01f;
    const float sclip_t  = p->soft_clip ? 1.0f : 0.0f;
    const float out_t    = db_to_lin(clampf(p->output_db, -24.0f, 12.0f));
    const float bypass_t = p->bypass ? 1.0f : 0.0f;

    /* Update sidechain HPF & LPF coefficients if changed */
    if (fabsf(hpf_hz - c->last_hpf_hz) > 0.25f) {
        c->last_hpf_hz = hpf_hz;
        biquad_set_hpf(&c->hpf_l, hpf_hz, sr);
        biquad_set_hpf(&c->hpf_r, hpf_hz, sr);
    }
    const float hpf_mix_t = (hpf_hz > 20.5f) ? 1.0f : 0.0f;

    if (fabsf(lpf_hz - c->last_lpf_hz) > 1.0f) {
        c->last_lpf_hz = lpf_hz;
        biquad_set_lpf(&c->lpf_l, lpf_hz, sr);
        biquad_set_lpf(&c->lpf_r, lpf_hz, sr);
    }
    const float lpf_mix_t = (lpf_hz < 19900.0f) ? 1.0f : 0.0f;

    /* Auto makeup: conservative estimate based on threshold & ratio */
    float auto_mk_db = 0.0f;
    if (p->auto_makeup) {
        float inv_r = (ratio >= 19.9f) ? 0.0f : (1.0f / ratio);
        float slope = 1.0f - inv_r;
        auto_mk_db = clampf(-0.42f * thresh * slope, 0.0f, 18.0f);
    }
    const float makeup_t = db_to_lin(clampf(p->makeup_db + auto_mk_db, -24.0f, 36.0f));

    /* Mode-specific detector & ballistic tuning */
    int   use_rms     = 0;
    float rms_ms      = 12.0f;
    float hold_ms     = 5.2f;
    float eff_atk_ms  = atk_ms;
    float eff_rel_ms  = rel_ms;
    float eff_knee    = knee;
    float fet_color_t = 0.0f;
    float tail_weight = 0.0f;
    float fast_rel_ms = rel_ms;
    float slow_atk_ms = 80.0f;
    float slow_rel_ms = clampf(rel_ms * 3.0f, 300.0f, 3500.0f);

    switch (mode) {
        case PRESS_MODE_CLEAN:
            use_rms     = 0;
            hold_ms     = 5.2f;
            if (auto_rel) {
                tail_weight = 0.45f;
                fast_rel_ms = clampf(eff_rel_ms * 0.35f, 8.0f, 200.0f);
                slow_rel_ms = clampf(eff_rel_ms * 3.0f, 300.0f, 3500.0f);
            }
            break;
        case PRESS_MODE_OPTO:
            use_rms     = 1;
            hold_ms     = 0.0f;
            eff_atk_ms  = 3.0f + atk_ms * 1.10f;
            eff_rel_ms  = rel_ms * 1.25f;
            rms_ms      = 12.0f;
            eff_knee    = clampf(knee + 6.0f, 0.0f, 24.0f);
            slow_atk_ms = 90.0f;
            if (auto_rel) {
                tail_weight = 0.55f;
                fast_rel_ms = clampf(eff_rel_ms * 0.35f, 12.0f, 250.0f);
                slow_rel_ms = clampf(eff_rel_ms * 3.5f, 500.0f, 4500.0f);
            } else {
                tail_weight = 0.40f;
                fast_rel_ms = clampf(eff_rel_ms * 0.50f, 12.0f, 350.0f);
                slow_rel_ms = clampf(eff_rel_ms * 2.8f, 350.0f, 3500.0f);
            }
            break;
        case PRESS_MODE_PUNCH:
            use_rms     = 0;
            hold_ms     = 4.5f;
            eff_atk_ms  = clampf(atk_ms * 0.55f, 0.05f, 100.0f);
            eff_rel_ms  = clampf(rel_ms * 0.75f, 8.0f, 1500.0f);
            eff_knee    = knee * 0.65f;
            fet_color_t = 0.14f;
            if (auto_rel) {
                tail_weight = 0.40f;
                fast_rel_ms = clampf(eff_rel_ms * 0.35f, 6.0f, 180.0f);
                slow_rel_ms = clampf(eff_rel_ms * 2.8f, 250.0f, 3000.0f);
            }
            break;
        case PRESS_MODE_GLUE:
            use_rms     = 0;
            hold_ms     = 5.5f;
            eff_atk_ms  = clampf(atk_ms * 1.20f, 0.15f, 120.0f);
            eff_rel_ms  = rel_ms * 1.15f;
            eff_knee    = clampf(knee + 3.0f, 0.0f, 21.0f);
            if (auto_rel) {
                tail_weight = 0.45f;
                fast_rel_ms = clampf(eff_rel_ms * 0.35f, 10.0f, 220.0f);
                slow_rel_ms = clampf(eff_rel_ms * 3.0f, 350.0f, 3800.0f);
                slow_atk_ms = 85.0f;
            } else {
                tail_weight = 0.22f;
                fast_rel_ms = clampf(eff_rel_ms * 0.80f, 10.0f, 1200.0f);
                slow_rel_ms = clampf(eff_rel_ms * 2.2f, 250.0f, 3000.0f);
                slow_atk_ms = 100.0f;
            }
            break;
    }

    /* Ensure fast_rel_ms never exceeds eff_rel_ms */
    if (fast_rel_ms > eff_rel_ms) fast_rel_ms = eff_rel_ms;

    /* Initialize smoothers on first block to avoid startup ramp */
    if (!c->sm_init) {
        c->sm_makeup_lin = makeup_t;
        c->sm_output_lin = out_t;
        c->sm_mix        = mix_t;
        c->sm_drive      = drive_t;
        c->sm_fet_color  = fet_color_t;
        c->sm_sc_listen  = sc_lstn_t;
        c->sm_sc_ext     = sc_ext_t;
        c->sm_hpf_mix    = hpf_mix_t;
        c->sm_lpf_mix    = lpf_mix_t;
        c->sm_sc_gain    = sc_gain_t;
        c->sm_sclip      = sclip_t;
        c->sm_bypass     = bypass_t;
        c->sm_init       = 1;
    }

    const uint32_t hold_len = (hold_ms > 0.0f) ? (uint32_t)lroundf(hold_ms * 0.001f * sr) : 0u;
    const float rms_c    = time_coeff(rms_ms, sr);
    const float atk_c    = time_coeff(eff_atk_ms, sr);
    const float rel_c    = time_coeff(eff_rel_ms, sr);
    const float fast_rel = time_coeff(fast_rel_ms, sr);
    const float slow_atk = time_coeff(slow_atk_ms, sr);
    const float slow_rel = time_coeff(slow_rel_ms, sr);
    const float sm_c     = 1.0f - time_coeff(8.0f, sr);
    const float dc_r     = 1.0f - (2.0f * (float)M_PI * 10.0f * c->inv_sr);

    float in_pk  = 0.0f;
    float out_pk = 0.0f;
    float sc_pk  = 0.0f;
    float gr_pk  = 0.0f;

    for (uint32_t i = 0; i < nframes; ++i) {
        /* Smooth parameters (~8 ms) */
        c->sm_makeup_lin += sm_c * (makeup_t    - c->sm_makeup_lin);
        c->sm_output_lin += sm_c * (out_t       - c->sm_output_lin);
        c->sm_mix        += sm_c * (mix_t       - c->sm_mix);
        c->sm_drive      += sm_c * (drive_t     - c->sm_drive);
        c->sm_fet_color  += sm_c * (fet_color_t - c->sm_fet_color);
        c->sm_sc_listen  += sm_c * (sc_lstn_t   - c->sm_sc_listen);
        c->sm_sc_ext     += sm_c * (sc_ext_t    - c->sm_sc_ext);
        c->sm_hpf_mix    += sm_c * (hpf_mix_t   - c->sm_hpf_mix);
        c->sm_lpf_mix    += sm_c * (lpf_mix_t   - c->sm_lpf_mix);
        c->sm_sc_gain    += sm_c * (sc_gain_t   - c->sm_sc_gain);
        c->sm_sclip      += sm_c * (sclip_t     - c->sm_sclip);
        c->sm_bypass     += sm_c * (bypass_t    - c->sm_bypass);

        float xl = sanitizef(in_l[i]);
        float xr = sanitizef(in_r[i]);

        float al = fabsf(xl);
        float ar = fabsf(xr);
        float ip = (al > ar) ? al : ar;
        if (ip > in_pk) in_pk = ip;

        /* Sidechain source selection (Int / Ext, clickless crossfade) + HPF */
        float sc_src_l = xl;
        float sc_src_r = xr;
        if (c->sm_sc_ext > 1e-4f) {
            float el = 0.0f;
            float er = 0.0f;
            if (sc_l && sc_r) {
                el = sanitizef(sc_l[i]);
                er = sanitizef(sc_r[i]);
            } else if (sc_l) {
                el = sanitizef(sc_l[i]);
                er = el;
            } else if (sc_r) {
                er = sanitizef(sc_r[i]);
                el = er;
            }
            sc_src_l = xl + c->sm_sc_ext * (el - xl);
            sc_src_r = xr + c->sm_sc_ext * (er - xr);
        }
        float fl = biquad_run(&c->hpf_l, sc_src_l);
        float fr = biquad_run(&c->hpf_r, sc_src_r);
        float scl = sc_src_l + c->sm_hpf_mix * (fl - sc_src_l);
        float scr = sc_src_r + c->sm_hpf_mix * (fr - sc_src_r);

        float ll = biquad_run(&c->lpf_l, scl);
        float lr = biquad_run(&c->lpf_r, scr);
        scl = (scl + c->sm_lpf_mix * (ll - scl)) * c->sm_sc_gain;
        scr = (scr + c->sm_lpf_mix * (lr - scr)) * c->sm_sc_gain;

        float ascl = fabsf(scl);
        float ascr = fabsf(scr);
        float sp = (ascl > ascr) ? ascl : ascr;
        if (sp > sc_pk) sc_pk = sp;

        /* Always keep RMS state warm for clickless mode switching */
        c->rms_l = sanitizef(rms_c * c->rms_l + (1.0f - rms_c) * (scl * scl));
        c->rms_r = sanitizef(rms_c * c->rms_r + (1.0f - rms_c) * (scr * scr));

        float det_l = use_rms ? sqrtf(c->rms_l * 2.0f) : ascl;
        float det_r = use_rms ? sqrtf(c->rms_r * 2.0f) : ascr;

        /* Stereo link */
        float det_max = (det_l > det_r) ? det_l : det_r;
        float lvl_l = det_l + link * (det_max - det_l);
        float lvl_r = det_r + link * (det_max - det_r);

        /* Instantaneous target gain reduction (positive dB) */
        float gr_inst_l = press_compute_gr_db(lin_to_db(lvl_l), thresh, ratio, eff_knee);
        float gr_inst_r = press_compute_gr_db(lin_to_db(lvl_r), thresh, ratio, eff_knee);

        /* 2-window peak-hold prevents LF waveform ripple without adding attack lag */
        float gr_t_l = peak_hold_step(gr_inst_l, hold_len, &c->hold_val_l, &c->hold_next_l, &c->hold_cnt_l);
        float gr_t_r = peak_hold_step(gr_inst_r, hold_len, &c->hold_val_r, &c->hold_next_r, &c->hold_cnt_r);

        /* Slow memory for two-stage program-dependent release (Opto / Glue / Auto Release) */
        if (tail_weight > 0.0f) {
            float s_c_l = (gr_t_l > c->slow_l) ? slow_atk : slow_rel;
            float s_c_r = (gr_t_r > c->slow_r) ? slow_atk : slow_rel;
            c->slow_l = sanitizef(s_c_l * c->slow_l + (1.0f - s_c_l) * gr_t_l);
            c->slow_r = sanitizef(s_c_r * c->slow_r + (1.0f - s_c_r) * gr_t_r);
        } else {
            c->slow_l = sanitizef(slow_rel * c->slow_l);
            c->slow_r = sanitizef(slow_rel * c->slow_r);
        }

        /* Envelope ballistics L */
        if (gr_t_l > c->env_l) {
            c->env_l = atk_c * c->env_l + (1.0f - atk_c) * gr_t_l;
        } else if (tail_weight > 0.0f) {
            float tail_l = tail_weight * c->slow_l;
            float floor_l = (tail_l > gr_t_l) ? tail_l : gr_t_l;
            c->env_l = sanitizef(fast_rel * c->env_l + (1.0f - fast_rel) * floor_l);
            if (c->env_l < floor_l) c->env_l = floor_l;
        } else {
            c->env_l = sanitizef(rel_c * c->env_l + (1.0f - rel_c) * gr_t_l);
        }

        /* Envelope ballistics R */
        if (gr_t_r > c->env_r) {
            c->env_r = atk_c * c->env_r + (1.0f - atk_c) * gr_t_r;
        } else if (tail_weight > 0.0f) {
            float tail_r = tail_weight * c->slow_r;
            float floor_r = (tail_r > gr_t_r) ? tail_r : gr_t_r;
            c->env_r = sanitizef(fast_rel * c->env_r + (1.0f - fast_rel) * floor_r);
            if (c->env_r < floor_r) c->env_r = floor_r;
        } else {
            c->env_r = sanitizef(rel_c * c->env_r + (1.0f - rel_c) * gr_t_r);
        }

        float gr_now = (c->env_l > c->env_r) ? c->env_l : c->env_r;
        float gr_meter = (p->bypass && c->sm_bypass >= 0.9999f)
                             ? 0.0f
                             : gr_now * (1.0f - c->sm_bypass);
        if (gr_meter > gr_pk) gr_pk = gr_meter;

        /* Apply gain reduction + makeup */
        float gl = db_to_lin(-c->env_l) * c->sm_makeup_lin;
        float gr = db_to_lin(-c->env_r) * c->sm_makeup_lin;

        float wl = xl * gl;
        float wr = xr * gr;

        /* Subtle per-channel FET harmonic density proportional to GR in Punch mode */
        float eff_drive_l = c->sm_drive;
        float eff_drive_r = c->sm_drive;
        if (c->sm_fet_color > 1e-4f) {
            eff_drive_l = clampf(eff_drive_l + c->sm_fet_color * clampf(c->env_l / 12.0f, 0.0f, 1.0f), 0.0f, 1.0f);
            eff_drive_r = clampf(eff_drive_r + c->sm_fet_color * clampf(c->env_r / 12.0f, 0.0f, 1.0f), 0.0f, 1.0f);
        }

        if (eff_drive_l > 1e-4f) {
            wl = apply_drive(wl, eff_drive_l, &c->dc_x_l, &c->dc_y_l, dc_r);
        } else {
            c->dc_x_l = 0.0f;
            c->dc_y_l = 0.0f;
        }
        if (eff_drive_r > 1e-4f) {
            wr = apply_drive(wr, eff_drive_r, &c->dc_x_r, &c->dc_y_r, dc_r);
        } else {
            c->dc_x_r = 0.0f;
            c->dc_y_r = 0.0f;
        }

        /* Parallel mix (Dry/Wet) */
        float yl = xl + c->sm_mix * (wl - xl);
        float yr = xr + c->sm_mix * (wr - xr);

        /* Output trim */
        yl *= c->sm_output_lin;
        yr *= c->sm_output_lin;

        /* Sidechain audition crossfade */
        if (c->sm_sc_listen > 1e-4f) {
            yl = yl + c->sm_sc_listen * (scl - yl);
            yr = yr + c->sm_sc_listen * (scr - yr);
        }

        /* Clickless soft clip ceiling */
        if (c->sm_sclip > 1e-4f) {
            float cl = soft_clip_sample(yl);
            float cr = soft_clip_sample(yr);
            yl = yl + c->sm_sclip * (cl - yl);
            yr = yr + c->sm_sclip * (cr - yr);
        }

        /* Clickless true bypass crossfade */
        if (p->bypass && c->sm_bypass >= 0.9999f) {
            yl = xl;
            yr = xr;
        } else if (c->sm_bypass > 1e-4f) {
            yl = yl + c->sm_bypass * (xl - yl);
            yr = yr + c->sm_bypass * (xr - yr);
        }

        yl = sanitizef(yl);
        yr = sanitizef(yr);
        out_l[i] = yl;
        out_r[i] = yr;

        float ayl = fabsf(yl);
        float ayr = fabsf(yr);
        float op = (ayl > ayr) ? ayl : ayr;
        if (op > out_pk) out_pk = op;
    }

    c->meters.in_peak_db  = clampf(lin_to_db(in_pk),  -60.0f, 12.0f);
    c->meters.out_peak_db = clampf(lin_to_db(out_pk), -60.0f, 12.0f);
    c->meters.sc_peak_db  = clampf(lin_to_db(sc_pk),  -60.0f, 12.0f);
    c->meters.gr_db       = clampf(gr_pk, 0.0f, 36.0f);
}
