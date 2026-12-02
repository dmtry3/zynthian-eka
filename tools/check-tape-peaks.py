#!/usr/bin/env python3
"""Compile the real Tape LV2 display protocol in a disposable directory."""
import os,re,shlex,subprocess,tempfile
from pathlib import Path
root=Path(__file__).resolve().parents[1]
ttl=(root/'plugins/tape/lv2/eka_tape.ttl').read_text()
ports={int(i):s for i,s in re.findall(r'lv2:index\s+(\d+)\s*;\s*lv2:symbol\s+"([^"]+)"',ttl)}
legacy={20: 'in_l', 21: 'in_r', 22: 'out_l', 23: 'out_r', 24: 'events_in', 0: 'rec', 1: 'undo', 2: 'redo', 3: 'reset', 4: 'mute', 5: 'reverse', 6: 'lock', 7: 'trk_next', 8: 'trk_prev', 9: 'part_next', 10: 'part_prev', 11: 'play', 12: 'w_loop', 13: 'w_mixer', 14: 'solo', 15: 'fade_clear', 16: 'level', 17: 'pan', 18: 'master', 19: 'speed', 25: 'o_track', 26: 'o_part', 27: 'o_pend', 28: 'o_widget', 29: 'o_action', 30: 'o_act_cnt', 31: 'o_held', 32: 'o_bpm', 33: 'o_bar', 34: 'o_beat', 35: 'o_bpb', 36: 'o_rolling', 37: 'o_tsrc', 38: 'o_clk_bpm', 39: 'o_pos_cnt', 40: 'events_out', 41: 'o_st1', 42: 'o_st2', 43: 'o_st3', 44: 'o_st4', 45: 'o_pos1', 46: 'o_pos2', 47: 'o_pos3', 48: 'o_pos4', 49: 'o_len1', 50: 'o_len2', 51: 'o_len3', 52: 'o_len4', 53: 'o_flags', 54: 'o_pool', 55: 'o_parts', 56: 'o_pk1', 57: 'o_pk2', 58: 'o_pk3', 59: 'o_pk4', 60: 'o_mpk_l', 61: 'o_mpk_r', 62: 'o_spd1', 63: 'o_spd2', 64: 'o_spd3', 65: 'o_spd4', 66: 'o_espd1', 67: 'o_espd2', 68: 'o_espd3', 69: 'o_espd4', 70: 'o_st5', 71: 'o_st6', 72: 'o_pos5', 73: 'o_pos6', 74: 'o_len5', 75: 'o_len6', 76: 'o_pk5', 77: 'o_pk6', 78: 'o_spd5', 79: 'o_spd6', 80: 'o_espd5', 81: 'o_espd6', 82: 'o_mutes', 83: 'o_revs', 84: 'o_stops', 85: 'o_locks', 86: 'o_grid', 87: 'o_pool_mb', 88: 'o_session', 89: 'o_sess_prog', 90: 'o_count', 91: 'o_pstat', 92: 'o_solos'}
assert all(ports.get(i)==s for i,s in legacy.items()), 'Legacy ports changed'
flags=['-std=c++17','-O2','-Wall','-Wextra','-fno-exceptions','-fno-rtti','-pthread', '-I'+str(root/'plugins/tape/third_party/signalsmith')]
if os.environ.get('SAN'):
    flags+=['-g','-fsanitize=address,undefined','-fno-omit-frame-pointer','-fno-sanitize-recover=all']
includes=shlex.split(subprocess.check_output(['pkg-config','--cflags','lv2'],text=True))
with tempfile.TemporaryDirectory(prefix='eka-tape-peaks-') as name:
    executable=str(Path(name)/'check-peaks')
    subprocess.run(['g++',*flags,*includes,str(root/'tools/check-tape-peaks.cpp'),
                    *map(str,(root/'plugins/tape/core').glob('*.cpp')),'-lm',
                    *['-Wl,--wrap='+fn for fn in ('malloc','calloc','realloc','free')],'-o',executable],check=True)
    subprocess.run([executable],cwd=name,check=True)
    if not os.environ.get('SAN'):
        subprocess.run(['python3',str(root/'tools/check-tape-widget.py')],cwd=root,
                       env=dict(os.environ,EKA_TAPE_NATIVE_SERVER=executable),check=True)
