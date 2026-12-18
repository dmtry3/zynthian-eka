/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "denoise_core.h"

#include <math.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define DN_EPS       1e-18f
#define DN_DB_FLOOR  -90.0f
#define DN_OLA_NORM  (1.0f / 1.5f) /* 75% overlap squared Hann sum = 1.5 */

static inline float clampf(float x, float lo, float hi) {
    if (x < lo) return lo;
    if (x > hi) return hi;
    return x;
}

static inline float flush_denormal(float x) {
    return (fabsf(x) < 1e-24f) ? 0.0f : x;
}

static inline float db_to_lin(float db) {
    return powf(10.0f, db * 0.05f);
}

static inline float lin_to_db(float lin, float floor_db) {
    if (lin <= 1e-10f) return floor_db;
    float db = 20.0f * log10f(lin);
    return (db < floor_db) ? floor_db : db;
}

static inline float psd_to_db(float psd, float floor_db) {
    /*
     * For a full-scale sine wave of amplitude 1.0 with Hann window (coherent gain 0.5),
     * DFT bin amplitude at k is 0.25 * N, so power = (0.25 * N)^2.
     * Normalize power by (0.25 * N)^2 so a 0 dBFS sine reads ~0 dB on the analyzer.
     */
    const float ref = (0.25f * (float)DN_FFT_SIZE) * (0.25f * (float)DN_FFT_SIZE);
    if (psd <= 1e-18f) return floor_db;
    float db = 10.0f * log10f(psd / ref);
    return clampf(db, floor_db, 0.0f);
}

static void fft_run(const DenoiseCore *c, float *re, float *im, int inverse) {
    for (int i = 0; i < DN_FFT_SIZE; i++) {
        int j = c->bitrev[i];
        if (i < j) {
            float tr = re[i]; re[i] = re[j]; re[j] = tr;
            float ti = im[i]; im[i] = im[j]; im[j] = ti;
        }
    }

    for (int s = 1; s <= DN_FFT_LOG2; s++) {
        int m = 1 << s;
        int half = m >> 1;
        int step = DN_FFT_SIZE / m;
        for (int k = 0; k < DN_FFT_SIZE; k += m) {
            for (int j = 0; j < half; j++) {
                int idx = j * step;
                float wr = c->cos_tab[idx];
                float wi = inverse ? c->sin_tab[idx] : -c->sin_tab[idx];
                int u = k + j;
                int v = u + half;
                float tr = wr * re[v] - wi * im[v];
                float ti = wr * im[v] + wi * re[v];
                re[v] = re[u] - tr;
                im[v] = im[u] - ti;
                re[u] += tr;
                im[u] += ti;
            }
        }
    }

    if (inverse) {
        const float inv_n = 1.0f / (float)DN_FFT_SIZE;
        for (int i = 0; i < DN_FFT_SIZE; i++) {
            re[i] *= inv_n;
            im[i] *= inv_n;
        }
    }
}

static void update_sc_hpf(DenoiseCore *c, float hz) {
    float sr = (float)c->sr;
    hz = clampf(hz, 20.0f, fminf(500.0f, sr * 0.45f));
    if (fabsf(hz - c->sc_hpf_hz) < 0.05f) return;
    c->sc_hpf_hz = hz;

    float w0 = (float)(2.0 * M_PI * (double)hz / c->sr);
    float cs = cosf(w0);
    float sn = sinf(w0);
    float alpha = sn / 1.41421356f; /* Butterworth Q = 1/sqrt(2) */
    float a0 = 1.0f + alpha;
    float inv_a0 = 1.0f / a0;

    c->hpf_b0 = ((1.0f + cs) * 0.5f) * inv_a0;
    c->hpf_b1 = -(1.0f + cs) * inv_a0;
    c->hpf_b2 = ((1.0f + cs) * 0.5f) * inv_a0;
    c->hpf_a1 = (-2.0f * cs) * inv_a0;
    c->hpf_a2 = (1.0f - alpha) * inv_a0;
}

static void refresh_profile_bands(DenoiseCore *c) {
    for (int b = 0; b < DN_SPEC_BANDS; b++) {
        int lo = c->band_lo[b];
        int hi = c->band_hi[b];
        if (!c->profile_has_data) {
            c->prof_db[b] = DN_DB_FLOOR;
            continue;
        }
        float sum = 0.0f;
        int cnt = 0;
        for (int k = lo; k <= hi; k++) {
            sum += c->noise_psd[k];
            cnt++;
        }
        float avg = (cnt > 0) ? (sum / (float)cnt) : 0.0f;
        c->prof_db[b] = psd_to_db(avg, DN_DB_FLOOR);
    }
}

void dn_params_default(DenoiseParams *p) {
    memset(p, 0, sizeof(*p));
    p->learn        = 0;
    p->amount       = 60.0f;
    p->sensitivity  = 0.0f;
    p->smooth       = 40.0f;

    p->gate_thresh  = -45.0f;
    p->gate_range   = 30.0f;
    p->gate_attack  = 2.0f;
    p->gate_release = 120.0f;

    p->gate_hold    = 40.0f;
    p->gate_hyst    = 4.0f;
    p->sc_hpf       = 80.0f;
    p->mode         = 0;

    p->listen       = 0;
    p->mix          = 100.0f;
    p->out_gain     = 0.0f;
    p->enabled      = 1;
}

void dn_init(DenoiseCore *c, double sr) {
    memset(c, 0, sizeof(*c));
    c->sr = (sr > 8000.0) ? sr : 48000.0;

    /* Periodic Hann window for exact COLA at 75% overlap */
    for (int i = 0; i < DN_FFT_SIZE; i++) {
        c->win[i] = 0.5f * (1.0f - cosf((float)(2.0 * M_PI * i / DN_FFT_SIZE)));
    }
    for (int i = 0; i < DN_FFT_SIZE / 2; i++) {
        double ang = 2.0 * M_PI * (double)i / (double)DN_FFT_SIZE;
        c->cos_tab[i] = (float)cos(ang);
        c->sin_tab[i] = (float)sin(ang);
    }
    for (int i = 0; i < DN_FFT_SIZE; i++) {
        uint16_t r = 0;
        int x = i;
        for (int b = 0; b < DN_FFT_LOG2; b++) {
            r = (uint16_t)((r << 1) | (x & 1));
            x >>= 1;
        }
        c->bitrev[i] = r;
    }

    /* 16 log-spaced spectrum bands from ~40 Hz to min(16000, 0.48 * sr) */
    double f_min = 40.0;
    double f_max = fmin(16000.0, c->sr * 0.48);
    double bin_hz = c->sr / (double)DN_FFT_SIZE;
    int prev_hi = 0;
    for (int b = 0; b < DN_SPEC_BANDS; b++) {
        double t0 = (double)b / (double)DN_SPEC_BANDS;
        double t1 = (double)(b + 1) / (double)DN_SPEC_BANDS;
        double f0 = f_min * pow(f_max / f_min, t0);
        double f1 = f_min * pow(f_max / f_min, t1);
        int lo = (int)floor(f0 / bin_hz + 0.5);
        int hi = (int)floor(f1 / bin_hz + 0.5);
        if (lo < 1) lo = 1;
        if (lo <= prev_hi && prev_hi < DN_BINS - 1) lo = prev_hi;
        if (hi < lo) hi = lo;
        if (hi >= DN_BINS) hi = DN_BINS - 1;
        c->band_lo[b] = lo;
        c->band_hi[b] = hi;
        prev_hi = hi;
    }

    c->sc_hpf_hz = -1.0f;
    update_sc_hpf(c, 80.0f);

    dn_clear_profile(c);
    dn_reset(c);
}

void dn_clear_profile(DenoiseCore *c) {
    memset(c->noise_psd, 0, sizeof(c->noise_psd));
    memset(c->learn_sum, 0, sizeof(c->learn_sum));
    memset(c->learn_max, 0, sizeof(c->learn_max));
    c->learn_frames = 0;
    c->profile_has_data = 0;
    c->profile_ready = 0.0f;
    refresh_profile_bands(c);
}

void dn_set_profile(DenoiseCore *c, const float *psd, int count, float ready) {
    dn_clear_profile(c);
    if (!psd || count <= 0) return;
    int n = (count < DN_BINS) ? count : DN_BINS;
    int any = 0;
    for (int k = 0; k < n; k++) {
        float v = psd[k];
        if (isfinite(v) && v > 0.0f) {
            c->noise_psd[k] = v;
            any = 1;
        }
    }
    if (any && ready > 0.0f) {
        c->profile_has_data = 1;
        c->profile_ready = clampf(ready, 0.0f, 1.0f);
    }
    refresh_profile_bands(c);
}

void dn_get_profile(const DenoiseCore *c, float *psd, int count, float *ready) {
    if (psd && count > 0) {
        int n = (count < DN_BINS) ? count : DN_BINS;
        memcpy(psd, c->noise_psd, (size_t)n * sizeof(float));
        if (count > n) {
            memset(psd + n, 0, (size_t)(count - n) * sizeof(float));
        }
    }
    if (ready) {
        *ready = c->profile_has_data ? c->profile_ready : 0.0f;
    }
}

void dn_reset(DenoiseCore *c) {
    memset(c->in_buf, 0, sizeof(c->in_buf));
    memset(c->out_buf, 0, sizeof(c->out_buf));
    memset(c->dry_buf, 0, sizeof(c->dry_buf));
    c->stft_pos = 0;
    c->hop_cnt = 0;
    c->dry_pos = 0;

    for (int k = 0; k < DN_BINS; k++) {
        c->prev_gain[k] = 1.0f;
        c->prev_gamma[k] = 1.0f;
    }
    c->prev_learn = 0;
    c->denoise_gr_smooth = 0.0f;

    for (int b = 0; b < DN_SPEC_BANDS; b++) {
        c->spec_db[b] = DN_DB_FLOOR;
    }

    c->hpf_z1[0] = c->hpf_z1[1] = 0.0f;
    c->hpf_z2[0] = c->hpf_z2[1] = 0.0f;

    c->det_env = 0.0f;
    c->det_db = -80.0f;
    c->gate_state = DN_GATE_CLOSED;
    c->hold_rem = 0.0f;
    c->gate_env = 1.0f;

    c->mix_smooth = 1.0f;
    c->gain_smooth = 1.0f;
    c->byp_smooth = 1.0f;
}

static void process_stft_frame(DenoiseCore *c, const DenoiseParams *p) {
    /* Copy windowed input frames for L and R */
    int pos = c->stft_pos;
    for (int i = 0; i < DN_FFT_SIZE; i++) {
        int idx = (pos + i) & (DN_FFT_SIZE - 1);
        float w = c->win[i];
        c->fft_re[0][i] = c->in_buf[0][idx] * w;
        c->fft_im[0][i] = 0.0f;
        c->fft_re[1][i] = c->in_buf[1][idx] * w;
        c->fft_im[1][i] = 0.0f;
    }

    fft_run(c, c->fft_re[0], c->fft_im[0], 0);
    fft_run(c, c->fft_re[1], c->fft_im[1], 0);

    const int learn_on = (p->learn != 0) ? 1 : 0;
    const int adaptive = (p->mode != 0) ? 1 : 0;
    const float amount = clampf(p->amount, 0.0f, 100.0f) * 0.01f;
    const float sens_db = clampf(p->sensitivity, -12.0f, 18.0f);
    const float smooth = clampf(p->smooth, 0.0f, 100.0f) * 0.01f;

    /* Rising edge of Learn resets profile accumulator */
    if (learn_on && !c->prev_learn) {
        memset(c->learn_sum, 0, sizeof(c->learn_sum));
        memset(c->learn_max, 0, sizeof(c->learn_max));
        c->learn_frames = 0;
        c->profile_ready = 0.0f;
    }
    c->prev_learn = learn_on;

    /* Compute bin powers & update noise profile if learning or adaptive */
    const float frames_for_ready = (float)(0.6 * c->sr / (double)DN_HOP_SIZE);
    if (learn_on) {
        c->learn_frames++;
        float inv_frames = 1.0f / (float)c->learn_frames;
        for (int k = 0; k < DN_BINS; k++) {
            float pl = c->fft_re[0][k] * c->fft_re[0][k] + c->fft_im[0][k] * c->fft_im[0][k];
            float pr = c->fft_re[1][k] * c->fft_re[1][k] + c->fft_im[1][k] * c->fft_im[1][k];
            float pmax = (pl > pr) ? pl : pr;
            c->learn_sum[k] += pmax;
            if (pmax > c->learn_max[k]) c->learn_max[k] = pmax;
            c->noise_psd[k] = (c->learn_sum[k] * inv_frames) * 0.7f + c->learn_max[k] * 0.3f;
        }
        c->profile_has_data = 1;
        c->profile_ready = clampf((float)c->learn_frames / fmaxf(frames_for_ready, 1.0f), 0.0f, 1.0f);
    } else if (adaptive) {
        if (!c->profile_has_data || c->learn_frames < 16) {
            /* Warm up over the first ~16 hops (~42 ms) so the STFT window is full */
            c->learn_frames++;
            if (c->learn_frames >= 4) {
                float alpha_init = (c->learn_frames == 4) ? 1.0f : 0.25f;
                for (int k = 0; k < DN_BINS; k++) {
                    float pl = c->fft_re[0][k] * c->fft_re[0][k] + c->fft_im[0][k] * c->fft_im[0][k];
                    float pr = c->fft_re[1][k] * c->fft_re[1][k] + c->fft_im[1][k] * c->fft_im[1][k];
                    float pmax = (pl > pr) ? pl : pr;
                    c->noise_psd[k] += alpha_init * (pmax - c->noise_psd[k]);
                }
                c->profile_has_data = 1;
                c->profile_ready = clampf((float)(c->learn_frames - 3) / 13.0f, 0.0f, 1.0f);
            }
        } else {
            for (int k = 0; k < DN_BINS; k++) {
                float pl = c->fft_re[0][k] * c->fft_re[0][k] + c->fft_im[0][k] * c->fft_im[0][k];
                float pr = c->fft_re[1][k] * c->fft_re[1][k] + c->fft_im[1][k] * c->fft_im[1][k];
                float pmax = (pl > pr) ? pl : pr;
                float cur = c->noise_psd[k];
                if (pmax < cur) {
                    c->noise_psd[k] = cur + 0.03f * (pmax - cur);
                } else if (pmax < cur * 5.0f + 1e-12f) {
                    c->noise_psd[k] = cur + 0.025f * (pmax - cur);
                } else {
                    /* Very slow upward creep so sustained tones stay intact */
                    c->noise_psd[k] = cur + 0.0005f * (cur * 4.0f - cur);
                }
            }
            c->profile_ready = 1.0f;
        }
    }

    /* Update 16-band spectrum and profile visualization */
    for (int b = 0; b < DN_SPEC_BANDS; b++) {
        int lo = c->band_lo[b];
        int hi = c->band_hi[b];
        float sum_sig = 0.0f;
        float sum_prof = 0.0f;
        int cnt = 0;
        for (int k = lo; k <= hi; k++) {
            float pl = c->fft_re[0][k] * c->fft_re[0][k] + c->fft_im[0][k] * c->fft_im[0][k];
            float pr = c->fft_re[1][k] * c->fft_re[1][k] + c->fft_im[1][k] * c->fft_im[1][k];
            sum_sig += 0.5f * (pl + pr);
            sum_prof += c->noise_psd[k];
            cnt++;
        }
        float avg_sig = (cnt > 0) ? (sum_sig / (float)cnt) : 0.0f;
        float target_sig_db = psd_to_db(avg_sig, DN_DB_FLOOR);
        /* Fast rise, moderate fall for readable spectrum bars */
        float coef = (target_sig_db > c->spec_db[b]) ? 0.55f : 0.22f;
        c->spec_db[b] += coef * (target_sig_db - c->spec_db[b]);

        if (c->profile_has_data) {
            float avg_prof = (cnt > 0) ? (sum_prof / (float)cnt) : 0.0f;
            c->prof_db[b] = psd_to_db(avg_prof, DN_DB_FLOOR);
        } else {
            c->prof_db[b] = DN_DB_FLOOR;
        }
    }

    /* Compute spectral gains */
    const int do_denoise = (!learn_on && c->profile_has_data && c->profile_ready > 0.05f && amount > 1e-4f);
    if (!do_denoise) {
        for (int k = 0; k < DN_BINS; k++) {
            c->gain_cur[k] = 1.0f;
            c->prev_gain[k] = 1.0f;
            c->prev_gamma[k] = 1.0f;
        }
        c->denoise_gr_smooth *= 0.85f;
    } else {
        const float sens_lin = powf(10.0f, sens_db * 0.1f);
        const float g_floor = powf(10.0f, -36.0f * amount / 20.0f);
        const float alpha_dd = 0.60f + 0.36f * smooth;
        const float rel_coef = 0.15f + 0.70f * smooth; /* temporal smoothing on falling gain */

        for (int k = 0; k < DN_BINS; k++) {
            float pl = c->fft_re[0][k] * c->fft_re[0][k] + c->fft_im[0][k] * c->fft_im[0][k];
            float pr = c->fft_re[1][k] * c->fft_re[1][k] + c->fft_im[1][k] * c->fft_im[1][k];
            float pmax = (pl > pr) ? pl : pr;

            float n_k = c->noise_psd[k] * sens_lin + DN_EPS;
            float gamma = pmax / n_k;
            if (gamma > 1e6f) gamma = 1e6f;

            float inst_xi = (gamma > 1.0f) ? (gamma - 1.0f) : 0.0f;
            float xi = alpha_dd * (c->prev_gain[k] * c->prev_gain[k] * c->prev_gamma[k])
                     + (1.0f - alpha_dd) * inst_xi;
            if (xi < 0.0f) xi = 0.0f;

            float g = xi / (1.0f + xi);
            g = g_floor + (1.0f - g_floor) * g;

            /* Fast attack when signal appears, smoothed release */
            if (g < c->prev_gain[k]) {
                g = rel_coef * c->prev_gain[k] + (1.0f - rel_coef) * g;
            } else {
                g = 0.25f * c->prev_gain[k] + 0.75f * g;
            }

            c->gain_tmp[k] = clampf(g, g_floor, 1.0f);
            c->prev_gamma[k] = gamma;
        }

        /* 3-bin frequency smoothing to suppress musical noise */
        const float wf = 0.28f * smooth;
        const float wc = 1.0f - 2.0f * wf;
        c->gain_cur[0] = c->gain_tmp[0];
        c->gain_cur[DN_BINS - 1] = c->gain_tmp[DN_BINS - 1];
        for (int k = 1; k < DN_BINS - 1; k++) {
            float gs = wf * c->gain_tmp[k - 1] + wc * c->gain_tmp[k] + wf * c->gain_tmp[k + 1];
            c->gain_cur[k] = clampf(gs, g_floor, 1.0f);
        }

        double gr_sum = 0.0;
        for (int k = 0; k < DN_BINS; k++) {
            float g = c->gain_cur[k];
            c->prev_gain[k] = g;
            gr_sum += -20.0 * log10((double)(g > 1e-4f ? g : 1e-4f));
        }
        float avg_gr = clampf((float)(gr_sum / (double)DN_BINS), 0.0f, 48.0f);
        c->denoise_gr_smooth += 0.35f * (avg_gr - c->denoise_gr_smooth);
    }

    /* Apply stereo-linked gain to both channels (Hermitian symmetry) */
    for (int ch = 0; ch < 2; ch++) {
        c->fft_re[ch][0] *= c->gain_cur[0];
        c->fft_im[ch][0] = 0.0f;
        c->fft_re[ch][DN_FFT_SIZE / 2] *= c->gain_cur[DN_FFT_SIZE / 2];
        c->fft_im[ch][DN_FFT_SIZE / 2] = 0.0f;
        for (int k = 1; k < DN_FFT_SIZE / 2; k++) {
            float g = c->gain_cur[k];
            c->fft_re[ch][k] *= g;
            c->fft_im[ch][k] *= g;
            c->fft_re[ch][DN_FFT_SIZE - k] = c->fft_re[ch][k];
            c->fft_im[ch][DN_FFT_SIZE - k] = -c->fft_im[ch][k];
        }

        fft_run(c, c->fft_re[ch], c->fft_im[ch], 1);

        /* Overlap-add into output ring buffer */
        for (int i = 0; i < DN_FFT_SIZE; i++) {
            int idx = (pos + i) & (DN_FFT_SIZE - 1);
            c->out_buf[ch][idx] += c->fft_re[ch][i] * c->win[i] * DN_OLA_NORM;
        }
    }
}

void dn_process(DenoiseCore *c,
                const DenoiseParams *p,
                const float *in_l,
                const float *in_r,
                float *out_l,
                float *out_r,
                uint32_t nframes,
                DenoiseMeters *meters) {
    update_sc_hpf(c, p->sc_hpf);

    const float sr = (float)c->sr;
    const float gate_thresh = clampf(p->gate_thresh, -80.0f, 0.0f);
    const float gate_hyst = clampf(p->gate_hyst, 0.0f, 18.0f);
    const float close_thresh = gate_thresh - gate_hyst;
    const float gate_range = clampf(p->gate_range, 0.0f, 80.0f);
    const float gate_floor = db_to_lin(-gate_range);
    const float hold_samples = clampf(p->gate_hold, 0.0f, 500.0f) * 0.001f * sr;

    const float atk_ms = clampf(p->gate_attack, 0.1f, 100.0f);
    const float rel_ms = clampf(p->gate_release, 10.0f, 1000.0f);
    const float atk_coef = 1.0f - expf(-1.0f / (atk_ms * 0.001f * sr));
    const float rel_coef = 1.0f - expf(-1.0f / (rel_ms * 0.001f * sr));

    const float det_atk = 1.0f - expf(-1.0f / (0.001f * sr));
    const float det_rel = 1.0f - expf(-1.0f / (0.030f * sr));

    const float target_mix = clampf(p->mix, 0.0f, 100.0f) * 0.01f;
    const float target_gain = db_to_lin(clampf(p->out_gain, -12.0f, 12.0f));
    const float target_byp = (p->enabled != 0) ? 1.0f : 0.0f;
    const float ctrl_coef = 1.0f - expf(-1.0f / (0.010f * sr)); /* ~10 ms smoothing */
    const int listen_noise = (p->listen != 0) ? 1 : 0;

    float block_det_max = -80.0f;
    float block_gate_gr_max = 0.0f;

    for (uint32_t i = 0; i < nframes; i++) {
        float xl = isfinite(in_l[i]) ? in_l[i] : 0.0f;
        float xr = isfinite(in_r[i]) ? in_r[i] : 0.0f;

        /* Delay-aligned dry signal (exact DN_LATENCY = DN_FFT_SIZE samples) */
        float dry_l = c->dry_buf[0][c->dry_pos];
        float dry_r = c->dry_buf[1][c->dry_pos];
        c->dry_buf[0][c->dry_pos] = xl;
        c->dry_buf[1][c->dry_pos] = xr;
        c->dry_pos = (c->dry_pos + 1) & (DN_LATENCY - 1);

        /* STFT ring buffer I/O */
        float stft_l = c->out_buf[0][c->stft_pos];
        float stft_r = c->out_buf[1][c->stft_pos];
        c->out_buf[0][c->stft_pos] = 0.0f;
        c->out_buf[1][c->stft_pos] = 0.0f;
        c->in_buf[0][c->stft_pos] = xl;
        c->in_buf[1][c->stft_pos] = xr;
        c->stft_pos = (c->stft_pos + 1) & (DN_FFT_SIZE - 1);

        c->hop_cnt++;
        if (c->hop_cnt >= DN_HOP_SIZE) {
            c->hop_cnt = 0;
            process_stft_frame(c, p);
        }

        /* Gate sidechain HPF (Transposed Direct Form II) */
        float sc_l = c->hpf_b0 * stft_l + c->hpf_z1[0];
        c->hpf_z1[0] = flush_denormal(c->hpf_b1 * stft_l - c->hpf_a1 * sc_l + c->hpf_z2[0]);
        c->hpf_z2[0] = flush_denormal(c->hpf_b2 * stft_l - c->hpf_a2 * sc_l);

        float sc_r = c->hpf_b0 * stft_r + c->hpf_z1[1];
        c->hpf_z1[1] = flush_denormal(c->hpf_b1 * stft_r - c->hpf_a1 * sc_r + c->hpf_z2[1]);
        c->hpf_z2[1] = flush_denormal(c->hpf_b2 * stft_r - c->hpf_a2 * sc_r);

        float peak = fmaxf(fabsf(sc_l), fabsf(sc_r));
        float dcoef = (peak > c->det_env) ? det_atk : det_rel;
        c->det_env = flush_denormal(c->det_env + dcoef * (peak - c->det_env));
        c->det_db = lin_to_db(c->det_env, -80.0f);
        if (c->det_db > block_det_max) block_det_max = c->det_db;

        /* Gate state machine */
        if (gate_range <= 0.05f) {
            c->gate_state = DN_GATE_OPEN;
            c->hold_rem = 0.0f;
        } else {
            if (c->gate_state == DN_GATE_CLOSED) {
                if (c->det_db >= gate_thresh) {
                    c->gate_state = DN_GATE_OPEN;
                }
            } else if (c->gate_state == DN_GATE_OPEN) {
                if (c->det_db < close_thresh) {
                    if (hold_samples > 0.5f) {
                        c->gate_state = DN_GATE_HOLD;
                        c->hold_rem = hold_samples;
                    } else {
                        c->gate_state = DN_GATE_CLOSED;
                    }
                }
            } else { /* DN_GATE_HOLD */
                if (c->det_db >= gate_thresh) {
                    c->gate_state = DN_GATE_OPEN;
                } else {
                    c->hold_rem -= 1.0f;
                    if (c->hold_rem <= 0.0f) {
                        c->gate_state = DN_GATE_CLOSED;
                    }
                }
            }
        }

        float target_gate = (c->gate_state == DN_GATE_CLOSED && gate_range > 0.05f)
                          ? gate_floor : 1.0f;
        float gcoef = (target_gate > c->gate_env) ? atk_coef : rel_coef;
        c->gate_env = flush_denormal(c->gate_env + gcoef * (target_gate - c->gate_env));

        float wet_l = stft_l * c->gate_env;
        float wet_r = stft_r * c->gate_env;

        float gate_gr = -lin_to_db(c->gate_env, -80.0f);
        if (gate_gr < 0.0f) gate_gr = 0.0f;
        if (gate_gr > block_gate_gr_max) block_gate_gr_max = gate_gr;

        /* Output controls smoothing */
        c->mix_smooth  += ctrl_coef * (target_mix  - c->mix_smooth);
        c->gain_smooth += ctrl_coef * (target_gain - c->gain_smooth);
        c->byp_smooth  += ctrl_coef * (target_byp  - c->byp_smooth);

        float proc_l, proc_r;
        if (listen_noise) {
            proc_l = (dry_l - wet_l) * c->gain_smooth;
            proc_r = (dry_r - wet_r) * c->gain_smooth;
        } else {
            proc_l = (dry_l + c->mix_smooth * (wet_l - dry_l)) * c->gain_smooth;
            proc_r = (dry_r + c->mix_smooth * (wet_r - dry_r)) * c->gain_smooth;
        }

        out_l[i] = dry_l + c->byp_smooth * (proc_l - dry_l);
        out_r[i] = dry_r + c->byp_smooth * (proc_r - dry_r);
    }

    if (meters) {
        int active = (p->enabled != 0);
        meters->denoise_gr_db = active ? clampf(c->denoise_gr_smooth, 0.0f, 48.0f) : 0.0f;
        meters->gate_gr_db    = active ? clampf(block_gate_gr_max, 0.0f, 80.0f) : 0.0f;
        meters->gate_state    = c->gate_state;
        meters->det_db        = clampf(block_det_max, -80.0f, 0.0f);
        meters->profile_ready = c->profile_has_data ? c->profile_ready : 0.0f;
        memcpy(meters->spec_db, c->spec_db, sizeof(meters->spec_db));
        memcpy(meters->prof_db, c->prof_db, sizeof(meters->prof_db));
    }
}
