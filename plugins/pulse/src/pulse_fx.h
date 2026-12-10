/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Eka Pulse DSP core: polyrhythmic multi-effect shaper.
 * No LV2 dependencies here so it can be unit-tested and offline-rendered in WSL.
 * Nothing allocates, locks, or does I/O after px_init(). */
#ifndef PULSE_FX_H
#define PULSE_FX_H

#include <stdint.h>

#define PX_SLOTS 4
#define PX_MAX_STEPS 16
#define PX_NSHAPES 6
#define PX_NRATES 9
#define PX_NTRIGS 4
#define PX_NPATTERNS 25 /* 0 = Custom, 1..24 = built-in patterns */

enum {
  PX_SLOT_TIME = 0,
  PX_SLOT_DRIVE = 1,
  PX_SLOT_FILTER = 2,
  PX_SLOT_GATE = 3
};

enum {
  PX_SHP_HOLD = 0,
  PX_SHP_DECAY = 1,
  PX_SHP_RAMP = 2,
  PX_SHP_PULSE = 3,
  PX_SHP_2X = 4,
  PX_SHP_3X = 5
};

enum {
  PX_TRIG_SYNC = 0,
  PX_TRIG_FREE = 1,
  PX_TRIG_AUDIO = 2,
  PX_TRIG_MIDI = 3
};

enum {
  PX_TIME_CURVE = 0,
  PX_TIME_CHOP = 1,
  PX_TIME_STUTTER = 2,
  PX_TIME_TAPESTOP = 3,
  PX_TIME_PITCH = 4,
  PX_TIME_REVERSE = 5,
  PX_TIME_COMB = 6
};

enum {
  PX_DRV_TUBE = 0,
  PX_DRV_FOLD = 1,
  PX_DRV_HARD = 2,
  PX_DRV_CRUSH = 3,
  PX_DRV_COMBO = 4,
  PX_DRV_RECTIFY = 5,
  PX_DRV_RINGMOD = 6
};

enum {
  PX_FLT_LP24 = 0,
  PX_FLT_LP12 = 1,
  PX_FLT_BP = 2,
  PX_FLT_HP = 3,
  PX_FLT_MORPH = 4,
  PX_FLT_NOTCH = 5,
  PX_FLT_PHASER = 6,
  PX_FLT_FORMANT = 7,
  PX_FLT_HP24 = 8
};

enum {
  PX_GATE_GATE = 0,
  PX_GATE_PAN = 1,
  PX_GATE_WIDTH = 2,
  PX_GATE_GATEPAN = 3,
  PX_GATE_HAAS = 4,
  PX_GATE_TREMOLO = 5,
  PX_GATE_DUCK = 6
};

enum {
  PX_XY_LP = 0,
  PX_XY_HP = 1,
  PX_XY_CRUSH = 2,
  PX_XY_COMB = 3
};

typedef struct {
  float ic1, ic2;
} PxSvf;

/* Beats per single step for step_rate 0..7 (8 = Free Hz). */
extern const float px_rate_beats[PX_NRATES - 1];

typedef struct {
  int   on;
  int   mode;
  float param1;                  /* 0..100 */
  float param2;                  /* 0..100 */
  float depth;                   /* -1..+1 */
  int   pattern;                 /* 0..24 */
  int   step_rate;               /* 0..8 (8 = Free) */
  int   steps;                   /* 1..16 */
  float warp;                    /* -1..+1 */
  int   trig;                    /* PX_TRIG_* */
  float threshold_db;            /* -60..0 */
  float env_depth;               /* -1..+1 */
  float smooth;                  /* -1..+1 (<0 = Punch in Gate, >=0 = Smooth) */
  float levels[PX_MAX_STEPS];    /* 0..1 */
  int   shapes[PX_MAX_STEPS];    /* 0..5 */
} PxSlotParams;

enum {
  PX_PAD_OFF = 0,
  PX_PAD_TAPESTOP = 1,
  PX_PAD_RPT16 = 2,
  PX_PAD_RPT8 = 3,
  PX_PAD_REVERSE = 4,
  PX_PAD_HALF = 5,
  PX_PAD_GATECHOP = 6,
  PX_PAD_FILTDROP = 7,
  PX_PAD_BITCRUSH = 8
};

typedef struct {
  PxSlotParams slot[PX_SLOTS];
  float mix;                     /* 0..1 */
  float low_split_hz;            /* 0 = Off, 60..500 */
  int   low_duck;                /* 0..1 */
  float free_hz;                 /* 0.25..32.0 steps/sec when step_rate == Free */
  float output_db;               /* -24..+6 */
  int   live_pad;                /* PX_PAD_* (0..8) */
  float xy_x;                    /* 0..1 (Cutoff / Pitch) */
  float xy_y;                    /* 0..1 (Depth / Res / FB) */
  int   xy_on;                   /* 0..1 */
  int   xy_mode;                 /* PX_XY_* (0..3) */
  int   bypass;                  /* output-only bypass; transport and effects keep running */
} PxParams;

typedef struct {
  double free_pos;               /* step position in Free/Audio/MIDI mode (0..steps) */
  float  phase;                  /* 0..1 normalized loop phase for UI */
  float  curve_raw;              /* 0..1 unsmoothed curve */
  float  curve_smooth;           /* 0..1 smoothed curve */
  float  prev_raw;               /* previous sample raw curve for Punch edge detect */
  float  punch_env;              /* 0..1 transient punch envelope */
  float  bypass_gain;            /* 0..1 click-free slot enable crossfade */
  int    last_step;              /* last integer step index (for ping-pong / chop) */
  float  last_frac;              /* 0..1 fractional position within current step */
  int    trig_active;            /* 1 while running after Audio/MIDI trigger */
  int    audio_armed;            /* 1 when ready for next Audio transient */
  int    audio_holdoff;          /* samples remaining in anti-chatter holdoff */
} PxSlotState;

typedef struct {
  double      sr;
  float       bpm;
  int         bpb;               /* beats per bar (default 4) */
  int         rolling;           /* 1 while host transport is running, 0 when stopped */
  double      transport_beats;   /* current song position in beats while rolling */
  double      origin_beats;      /* bar downbeat where transport started */
  int         midi_trig_pending; /* set by px_midi_trigger(), consumed in px_process() */
  PxSlotState st[PX_SLOTS];
  /* Input envelope follower (for Env -> Depth & Audio Trigger) */
  float       env_val;
  /* Slot 1: TIME stereo ring buffer (~4..5.5 s, allocated in px_init) */
  float*      time_buf;          /* interleaved stereo [L, R, ...] */
  uint32_t    time_frames;       /* power of 2 */
  uint32_t    time_mask;         /* time_frames - 1 */
  uint64_t    time_w;            /* monotonic write head */
  double      time_rpos;         /* current fractional read position */
  double      time_xfade_pos;    /* previous read position during jump crossfade */
  int         time_xfade_rem;    /* samples remaining in crossfade */
  int         time_xfade_len;    /* total crossfade length */
  double      time_anchor;       /* write head snapshot at step/repeat start */
  int         time_prev_step;    /* previous step index for Chop/Stutter */
  int         time_prev_act;     /* previous Chop/Stutter action */
  double      time_tape_delay;   /* accumulated delay in TapeStop mode */
  float       time_motor_speed;  /* smoothed motor speed (0..1) in TapeStop mode */
  double      time_pitch_ph;     /* 0..1 dual-tap pitch shifter phase */
  float       time_comb_fb[2];   /* damped comb resonator feedback state */
  /* Low Split LR4 crossover (2 channels x 2 cascaded Butterworth stages) */
  PxSvf       xover_lp[2][2];
  PxSvf       xover_hp[2][2];
  /* Slot 2: Drive & Crush state */
  float       drv_dc_x[2], drv_dc_y[2];
  float       drv_tone[2];
  float       drv_fold_x1[2];
  float       crush_phase[2], crush_hold[2];
  double      ring_phase[2];
  /* Slot 3: Filter & Phaser state */
  PxSvf       flt_svf[2][2];
  PxSvf       formant_svf[2][2];
  float       phaser_ap[2][4];
  float       phaser_fb[2];
  /* Slot 4: Gate & Space (Haas micro-delay + smooth pan) */
  float*      haas_buf;          /* interleaved stereo 2048 frames, allocated in px_init */
  uint32_t    haas_mask;
  uint32_t    haas_w;
  float       gate_pan_cur;
  double      trem_phase;
  /* Live Performance Pads & XY Pad state */
  int         pad_prev;
  int         pad_active;        /* last non-OFF pad, kept active while pad_gain fades out */
  double      pad_anchor;
  double      pad_rpos;
  double      pad_xfade_pos;
  int         pad_xfade_rem;
  int         pad_xfade_len;
  double      pad_tape_delay;
  double      pad_phase;         /* 0..1 sweep/chop phase while pad held */
  float       pad_chop_env;      /* smoothed GateChop envelope */
  float       pad_gain;          /* smooth 7 ms pad crossfade */
  PxSvf       pad_svf[2];
  float       pad_crush_ph[2], pad_crush_hold[2];
  float       xy_gain;           /* smooth XY crossfade */
  float       xy_x_cur;
  float       xy_y_cur;
  PxSvf       xy_svf[2];
  float       xy_crush_ph[2], xy_crush_hold[2];
  float       xy_comb_fb[2];
  /* Smoothed anti-zipper parameters */
  int         smooth_ready;
  float       xover_fc_cur;
  float       xover_mix_cur;
  float       drv_base_cur;
  float       drv_p2_cur;
  float       flt_cut_cur;
  float       flt_res_cur;
  /* Seamless scene switch de-click */
  int         scene_xfade_rem;
  int         scene_xfade_len;
  float       scene_hold_l;
  float       scene_hold_r;
  float       last_wet_l;
  float       last_wet_r;
  /* Master meters & limiter */
  float       in_peak;
  float       out_peak;
  float       lim_env;
  float       lim_release;
  float       lim_gr;            /* 0..1 gain reduction indicator (1 - g) */
  float       mix_cur;
  float       out_gain_cur;
  float       bypass_mix;
  int         bypass_ready;
} PulseFx;

float px_db(float db);
float px_eval_shape(int shape, float u, float warp);
void  px_apply_pattern(int pattern_id, float levels_pct[PX_MAX_STEPS], int shapes[PX_MAX_STEPS]);
void  px_default_params(PxParams* p);

int   px_init(PulseFx* x, double sr);
void  px_reset(PulseFx* x);
void  px_free(PulseFx* x);
void  px_set_transport(PulseFx* x, float bpm, int rolling, int has_pos, double beats, int bpb);
void  px_midi_trigger(PulseFx* x);
void  px_notify_scene_change(PulseFx* x);
void  px_process(PulseFx* x, const PxParams* p,
                 const float* in_l, const float* in_r,
                 float* out_l, float* out_r, uint32_t nframes);

#endif
