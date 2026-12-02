#!/usr/bin/env python3
"""Run Bloom transport/protocol checks and a native C-to-widget fixture over pipes."""
import os
import re
from pathlib import Path
import shlex
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
# Fixed public API: additions may not renumber or rename any existing port.
ttl = (root / "plugins/bloom/lv2/eka_bloom.ttl").read_text()
ports = {int(index): symbol for index, symbol in re.findall(r'lv2:index (\d+) ; lv2:symbol "([^"]+)"', ttl)}
legacy = {30: 'midi_in', 31: 'midi_out', 0: 'rate', 1: 'gate', 2: 'order', 3: 'octaves', 4: 'latch', 15: 'transpose', 16: 'rpt', 17: 'rpt_mode', 18: 'swing', 19: 'swing_feel', 20: 'drunk', 21: 'accent', 5: 'len_prob', 6: 'len_shift', 7: 'len_vel', 8: 'len_gate', 24: 'len_ratch', 25: 'ratch_every', 26: 'fx', 27: 'density', 28: 'dynamics', 29: 'degree', 9: 'key', 10: 'scale', 22: 'passing', 23: 'pass_style', 11: 'mut_notes', 12: 'loop_len', 13: 'mut_steps', 14: 'reset', 32: 'step_count', 33: 'dev1', 34: 'dev2', 35: 'dev3', 36: 'dev4', 37: 'dev5', 38: 'dev6', 39: 'dev7', 40: 'dev8', 41: 'dev9', 42: 'dev10', 43: 'dev11', 44: 'dev12', 45: 'dev13', 46: 'dev14', 47: 'dev15', 48: 'dev16'}
assert all(ports.get(index) == symbol for index, symbol in legacy.items()), "Existing LV2 port API changed"
assert len(re.findall(r'a lv2:OutputPort\s*,\s*lv2:ControlPort', ttl)) == 64, "Monitor budget exceeded"
flags = ['-std=gnu11', '-O2', '-Wall', '-Wextra']
if os.environ.get('SAN'):
    flags += ['-g', '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-fno-sanitize-recover=all']
includes = shlex.split(subprocess.check_output(['pkg-config', '--cflags', 'lv2'], text=True))
with tempfile.TemporaryDirectory(prefix='eka-bloom-transport-') as name:
    executable = str(Path(name) / 'check-transport')
    subprocess.run(['gcc', *flags, *includes, str(root / 'tools/check-bloom-transport.c'),
                    str(root / 'plugins/bloom/src/arp_core.c'), '-lm',
                    *['-Wl,--wrap=' + fn for fn in ('malloc', 'calloc', 'realloc', 'free')], '-o', executable], check=True)
    subprocess.run([executable], cwd=name, check=True)
    if not os.environ.get('EKA_BLOOM_SKIP_WIDGET'):
        env = dict(os.environ, EKA_BLOOM_NATIVE_SERVER=executable)
        subprocess.run(['python3', str(root / 'tools/check-bloom-widget.py')], env=env, cwd=root, check=True)
