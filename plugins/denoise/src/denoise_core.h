/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef EKA_DENOISE_CORE_H
#define EKA_DENOISE_CORE_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define DN_FFT_SIZE    512
#define DN_FFT_LOG2    9
#define DN_HOP_SIZE    128
#define DN_BINS        (DN_FFT_SIZE / 2 + 1)
#define DN_LATENCY     DN_FFT_SIZE
#define DN_SPEC_BANDS  16

enum {
    DN_GATE_CLOSED = 0,
    DN_GATE_HOLD   = 1,
    DN_GATE_OPEN   = 2
};

typedef struct {
    int   learn;          /* 0 = Off, 1 = Learn */
    float amount;         /* 0 .. 100 % */
    float sensitivity;    /* -12 .. +18 dB */
    float smooth;         /* 0 .. 100 % */

    float gate_thresh;    /* -80 .. 0 dB */
    float gate_range;     /* 0 .. 80 dB */
    float gate_attack;    /* 0.1 .. 100 ms */
    float gate_release;   /* 10 .. 1000 ms */

    float gate_hold;      /* 0 .. 500 ms */
    float gate_hyst;      /* 0 .. 18 dB */
    float sc_hpf;         /* 20 .. 500 Hz */
    int   mode;           /* 0 = Manual, 1 = Adaptive */

    int   listen;         /* 0 = Out, 1 = Noise */
    float mix;            /* 0 .. 100 % */
    float out_gain;       /* -12 .. +12 dB */
    int   enabled;        /* 0 = Bypass, 1 = On */
} DenoiseParams;

typedef struct {
    float denoise_gr_db;
    float gate_gr_db;
    int   gate_state;
    float det_db;
    float profile_ready;
    float spec_db[DN_SPEC_BANDS];
    float prof_db[DN_SPEC_BANDS];
} DenoiseMeters;

typedef struct {
    double sr;

    /* Precomputed FFT / window tables */
    float win[DN_FFT_SIZE];
    float cos_tab[DN_FFT_SIZE / 2];
    float sin_tab[DN_FFT_SIZE / 2];
    uint16_t bitrev[DN_FFT_SIZE];
    int band_lo[DN_SPEC_BANDS];
    int band_hi[DN_SPEC_BANDS];

    /* STFT ring buffers */
    float in_buf[2][DN_FFT_SIZE];
    float out_buf[2][DN_FFT_SIZE];
    float dry_buf[2][DN_LATENCY];
    int   stft_pos;
    int   hop_cnt;
    int   dry_pos;

    /* Scratch FFT buffers (allocated in struct, zero heap alloc in run) */
    float fft_re[2][DN_FFT_SIZE];
    float fft_im[2][DN_FFT_SIZE];
    float gain_cur[DN_BINS];
    float gain_tmp[DN_BINS];

    /* Spectral noise profile & decision-directed state */
    float noise_psd[DN_BINS];
    float learn_sum[DN_BINS];
    float learn_max[DN_BINS];
    float prev_gain[DN_BINS];
    float prev_gamma[DN_BINS];
    uint32_t learn_frames;
    int   prev_learn;
    int   profile_has_data;
    float profile_ready;
    float denoise_gr_smooth;

    /* Spectrum & profile display bands (dB) */
    float spec_db[DN_SPEC_BANDS];
    float prof_db[DN_SPEC_BANDS];

    /* Gate sidechain 2-pole Butterworth HPF */
    float sc_hpf_hz;
    float hpf_b0, hpf_b1, hpf_b2, hpf_a1, hpf_a2;
    float hpf_z1[2], hpf_z2[2];

    /* Gate detector & envelope */
    float det_env;
    float det_db;
    int   gate_state;
    float hold_rem;
    float gate_env;

    /* Smoothed output controls */
    float mix_smooth;
    float gain_smooth;
    float byp_smooth;
} DenoiseCore;

void dn_params_default(DenoiseParams *p);
void dn_init(DenoiseCore *c, double sr);
void dn_reset(DenoiseCore *c);
void dn_clear_profile(DenoiseCore *c);
void dn_set_profile(DenoiseCore *c, const float *psd, int count, float ready);
void dn_get_profile(const DenoiseCore *c, float *psd, int count, float *ready);

void dn_process(DenoiseCore *c,
                const DenoiseParams *p,
                const float *in_l,
                const float *in_r,
                float *out_l,
                float *out_r,
                uint32_t nframes,
                DenoiseMeters *meters);

#ifdef __cplusplus
}
#endif

#endif /* EKA_DENOISE_CORE_H */
