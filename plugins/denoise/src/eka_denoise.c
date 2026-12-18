/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "denoise_core.h"

#include <lv2/atom/atom.h>
#include <lv2/core/lv2.h>
#include <lv2/state/state.h>
#include <lv2/urid/urid.h>

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define DENOISE_URI         "http://dmtry3.github.io/zynthian-eka/denoise"
#define DENOISE_STATE_PROF  DENOISE_URI "#noise_profile"

enum {
    PORT_IN_L = 0,
    PORT_IN_R = 1,
    PORT_OUT_L = 2,
    PORT_OUT_R = 3,

    PORT_LEARN = 4,
    PORT_AMOUNT = 5,
    PORT_SENSITIVITY = 6,
    PORT_SMOOTH = 7,

    PORT_GATE_THRESH = 8,
    PORT_GATE_RANGE = 9,
    PORT_GATE_ATTACK = 10,
    PORT_GATE_RELEASE = 11,

    PORT_GATE_HOLD = 12,
    PORT_GATE_HYST = 13,
    PORT_SC_HPF = 14,
    PORT_MODE = 15,

    PORT_LISTEN = 16,
    PORT_MIX = 17,
    PORT_OUT_GAIN = 18,
    PORT_ENABLED = 19,

    PORT_DENOISE_GR = 20,
    PORT_GATE_GR = 21,
    PORT_GATE_STATE = 22,
    PORT_DET_DB = 23,
    PORT_PROFILE_READY = 24,

    PORT_SPEC_BASE = 25, /* 25 .. 40 (16 bands) */
    PORT_PROF_BASE = 41, /* 41 .. 56 (16 bands) */
    PORT_LATENCY   = 57,

    PORT_COUNT     = 58
};

typedef struct {
    DenoiseCore core;

    /* Audio ports */
    const float *in_l;
    const float *in_r;
    float *out_l;
    float *out_r;

    /* Control input ports */
    const float *p_learn;
    const float *p_amount;
    const float *p_sensitivity;
    const float *p_smooth;

    const float *p_gate_thresh;
    const float *p_gate_range;
    const float *p_gate_attack;
    const float *p_gate_release;

    const float *p_gate_hold;
    const float *p_gate_hyst;
    const float *p_sc_hpf;
    const float *p_mode;

    const float *p_listen;
    const float *p_mix;
    const float *p_out_gain;
    const float *p_enabled;

    /* Control output ports */
    float *o_denoise_gr;
    float *o_gate_gr;
    float *o_gate_state;
    float *o_det_db;
    float *o_profile_ready;
    float *o_spec[DN_SPEC_BANDS];
    float *o_prof[DN_SPEC_BANDS];
    float *o_latency;

    /* LV2 URIDs for state */
    LV2_URID_Map *map;
    LV2_URID urid_profile;
    LV2_URID urid_atom_string;
} EkaDenoise;

static inline float read_port(const float *p, float fallback) {
    return (p && isfinite(*p)) ? *p : fallback;
}

static LV2_Handle instantiate(const LV2_Descriptor *descriptor,
                              double rate,
                              const char *bundle_path,
                              const LV2_Feature *const *features) {
    (void)descriptor;
    (void)bundle_path;

    EkaDenoise *self = (EkaDenoise *)calloc(1, sizeof(EkaDenoise));
    if (!self) return NULL;

    for (int i = 0; features && features[i]; i++) {
        if (!strcmp(features[i]->URI, LV2_URID__map)) {
            self->map = (LV2_URID_Map *)features[i]->data;
        }
    }
    if (self->map) {
        self->urid_profile = self->map->map(self->map->handle, DENOISE_STATE_PROF);
        self->urid_atom_string = self->map->map(self->map->handle, LV2_ATOM__String);
    }

    dn_init(&self->core, rate);
    return (LV2_Handle)self;
}

static void connect_port(LV2_Handle instance, uint32_t port, void *data) {
    EkaDenoise *self = (EkaDenoise *)instance;
    if (port >= PORT_SPEC_BASE && port < PORT_SPEC_BASE + DN_SPEC_BANDS) {
        self->o_spec[port - PORT_SPEC_BASE] = (float *)data;
        return;
    }
    if (port >= PORT_PROF_BASE && port < PORT_PROF_BASE + DN_SPEC_BANDS) {
        self->o_prof[port - PORT_PROF_BASE] = (float *)data;
        return;
    }

    switch (port) {
        case PORT_IN_L:          self->in_l = (const float *)data; break;
        case PORT_IN_R:          self->in_r = (const float *)data; break;
        case PORT_OUT_L:         self->out_l = (float *)data; break;
        case PORT_OUT_R:         self->out_r = (float *)data; break;

        case PORT_LEARN:         self->p_learn = (const float *)data; break;
        case PORT_AMOUNT:        self->p_amount = (const float *)data; break;
        case PORT_SENSITIVITY:   self->p_sensitivity = (const float *)data; break;
        case PORT_SMOOTH:        self->p_smooth = (const float *)data; break;

        case PORT_GATE_THRESH:   self->p_gate_thresh = (const float *)data; break;
        case PORT_GATE_RANGE:    self->p_gate_range = (const float *)data; break;
        case PORT_GATE_ATTACK:   self->p_gate_attack = (const float *)data; break;
        case PORT_GATE_RELEASE:  self->p_gate_release = (const float *)data; break;

        case PORT_GATE_HOLD:     self->p_gate_hold = (const float *)data; break;
        case PORT_GATE_HYST:     self->p_gate_hyst = (const float *)data; break;
        case PORT_SC_HPF:        self->p_sc_hpf = (const float *)data; break;
        case PORT_MODE:          self->p_mode = (const float *)data; break;

        case PORT_LISTEN:        self->p_listen = (const float *)data; break;
        case PORT_MIX:           self->p_mix = (const float *)data; break;
        case PORT_OUT_GAIN:      self->p_out_gain = (const float *)data; break;
        case PORT_ENABLED:       self->p_enabled = (const float *)data; break;

        case PORT_DENOISE_GR:    self->o_denoise_gr = (float *)data; break;
        case PORT_GATE_GR:       self->o_gate_gr = (float *)data; break;
        case PORT_GATE_STATE:    self->o_gate_state = (float *)data; break;
        case PORT_DET_DB:        self->o_det_db = (float *)data; break;
        case PORT_PROFILE_READY: self->o_profile_ready = (float *)data; break;
        case PORT_LATENCY:       self->o_latency = (float *)data; break;
        default: break;
    }
}

static void activate(LV2_Handle instance) {
    EkaDenoise *self = (EkaDenoise *)instance;
    dn_reset(&self->core);
}

static void run(LV2_Handle instance, uint32_t nframes) {
    EkaDenoise *self = (EkaDenoise *)instance;

    if (self->o_latency) {
        *self->o_latency = (float)DN_LATENCY;
    }
    if (!self->in_l || !self->in_r || !self->out_l || !self->out_r || nframes == 0) {
        return;
    }

    DenoiseParams p;
    dn_params_default(&p);
    p.learn        = (read_port(self->p_learn, 0.0f) >= 0.5f) ? 1 : 0;
    p.amount       = read_port(self->p_amount, p.amount);
    p.sensitivity  = read_port(self->p_sensitivity, p.sensitivity);
    p.smooth       = read_port(self->p_smooth, p.smooth);

    p.gate_thresh  = read_port(self->p_gate_thresh, p.gate_thresh);
    p.gate_range   = read_port(self->p_gate_range, p.gate_range);
    p.gate_attack  = read_port(self->p_gate_attack, p.gate_attack);
    p.gate_release = read_port(self->p_gate_release, p.gate_release);

    p.gate_hold    = read_port(self->p_gate_hold, p.gate_hold);
    p.gate_hyst    = read_port(self->p_gate_hyst, p.gate_hyst);
    p.sc_hpf       = read_port(self->p_sc_hpf, p.sc_hpf);
    p.mode         = (read_port(self->p_mode, 0.0f) >= 0.5f) ? 1 : 0;

    p.listen       = (read_port(self->p_listen, 0.0f) >= 0.5f) ? 1 : 0;
    p.mix          = read_port(self->p_mix, p.mix);
    p.out_gain     = read_port(self->p_out_gain, p.out_gain);
    p.enabled      = (read_port(self->p_enabled, 1.0f) >= 0.5f) ? 1 : 0;

    DenoiseMeters m;
    dn_process(&self->core, &p, self->in_l, self->in_r,
               self->out_l, self->out_r, nframes, &m);

    if (self->o_denoise_gr)    *self->o_denoise_gr = m.denoise_gr_db;
    if (self->o_gate_gr)       *self->o_gate_gr = m.gate_gr_db;
    if (self->o_gate_state)    *self->o_gate_state = (float)m.gate_state;
    if (self->o_det_db)        *self->o_det_db = m.det_db;
    if (self->o_profile_ready) *self->o_profile_ready = m.profile_ready;

    for (int b = 0; b < DN_SPEC_BANDS; b++) {
        if (self->o_spec[b]) *self->o_spec[b] = m.spec_db[b];
        if (self->o_prof[b]) *self->o_prof[b] = m.prof_db[b];
    }
}

static void deactivate(LV2_Handle instance) {
    (void)instance;
}

static void cleanup(LV2_Handle instance) {
    free(instance);
}

/* ---------- LV2 State: save/restore learned noise profile ---------- */
static LV2_State_Status state_save(LV2_Handle instance,
                                   LV2_State_Store_Function store,
                                   LV2_State_Handle handle,
                                   uint32_t flags,
                                   const LV2_Feature *const *features) {
    (void)flags;
    (void)features;
    EkaDenoise *self = (EkaDenoise *)instance;
    if (!self->urid_profile || !self->urid_atom_string) {
        return LV2_STATE_SUCCESS;
    }

    float psd[DN_BINS];
    float ready = 0.0f;
    dn_get_profile(&self->core, psd, DN_BINS, &ready);

    char *buf = (char *)malloc(8192);
    if (!buf) return LV2_STATE_ERR_UNKNOWN;

    int pos = snprintf(buf, 8192, "v1 %.4f", ready);
    for (int k = 0; k < DN_BINS && pos > 0 && pos < 8160; k++) {
        int n = snprintf(buf + pos, (size_t)(8192 - pos), " %.6g", psd[k]);
        if (n < 0) break;
        pos += n;
    }

    LV2_State_Status st = store(handle,
                                self->urid_profile,
                                buf,
                                (size_t)pos + 1,
                                self->urid_atom_string,
                                LV2_STATE_IS_POD | LV2_STATE_IS_PORTABLE);
    free(buf);
    return st;
}

static LV2_State_Status state_restore(LV2_Handle instance,
                                      LV2_State_Retrieve_Function retrieve,
                                      LV2_State_Handle handle,
                                      uint32_t flags,
                                      const LV2_Feature *const *features) {
    (void)flags;
    (void)features;
    EkaDenoise *self = (EkaDenoise *)instance;
    if (!self->urid_profile || !self->urid_atom_string) {
        return LV2_STATE_SUCCESS;
    }

    size_t size = 0;
    uint32_t type = 0;
    uint32_t vflags = 0;
    const void *val = retrieve(handle, self->urid_profile, &size, &type, &vflags);
    if (!val || type != self->urid_atom_string || size < 4) {
        /* Factory presets omit noise profile: keep existing learned profile */
        return LV2_STATE_SUCCESS;
    }

    const char *s = (const char *)val;
    if (strncmp(s, "v1 ", 3) != 0) {
        return LV2_STATE_SUCCESS;
    }

    const char *p = s + 3;
    char *end = NULL;
    float ready = strtof(p, &end);
    if (end == p) return LV2_STATE_SUCCESS;
    p = end;

    float psd[DN_BINS];
    memset(psd, 0, sizeof(psd));
    int count = 0;
    while (count < DN_BINS && *p) {
        float v = strtof(p, &end);
        if (end == p) break;
        psd[count++] = v;
        p = end;
    }

    if (count > 0 && ready > 0.0f) {
        dn_set_profile(&self->core, psd, count, ready);
    } else {
        dn_clear_profile(&self->core);
    }
    return LV2_STATE_SUCCESS;
}

static const void *extension_data(const char *uri) {
    static const LV2_State_Interface state_iface = { state_save, state_restore };
    if (!strcmp(uri, LV2_STATE__interface)) {
        return &state_iface;
    }
    return NULL;
}

static const LV2_Descriptor descriptor = {
    DENOISE_URI,
    instantiate,
    connect_port,
    activate,
    run,
    deactivate,
    cleanup,
    extension_data
};

LV2_SYMBOL_EXPORT const LV2_Descriptor *lv2_descriptor(uint32_t index) {
    return (index == 0) ? &descriptor : NULL;
}
