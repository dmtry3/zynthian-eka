#!/usr/bin/env python3
"""Compile and run the real Mist worker/page test in a disposable directory."""
import os
import re
from pathlib import Path
import shlex
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
# Fixed public API: additions may not renumber or rename any existing port.
ttl = (root / "plugins/mist/lv2/eka_mist.ttl").read_text()
ports = {int(index): symbol for index, symbol in re.findall(r'lv2:index (\d+) ; lv2:symbol "([^"]+)"', ttl)}
legacy = {0: 'position', 1: 'scan', 2: 'spray', 3: 'window', 4: 'size', 5: 'density', 6: 'shape', 7: 'chaos', 8: 'pitch', 9: 'pitch_spray', 10: 'reverse', 11: 'quantize', 12: 'attack', 13: 'release', 14: 'spread', 15: 'level', 16: 'cutoff', 17: 'resonance', 18: 'ftype', 19: 'keytrack', 20: 'lfo1_rate', 21: 'lfo2_rate', 22: 'env1_time', 23: 'env2_time', 24: 'midi_in', 25: 'out_l', 26: 'out_r', 27: 'notify', 28: 'status', 29: 'seconds', 30: 'playhead', 31: 'grain1', 32: 'grain2', 33: 'grain3', 34: 'grain4', 35: 'grain5', 36: 'grain6', 37: 'grain7', 38: 'grain8', 39: 'grain9', 40: 'grain10', 41: 'grain11', 42: 'grain12', 43: 'grain13', 44: 'grain14', 45: 'grain15', 46: 'grain16', 47: 'note1', 48: 'note2', 49: 'note3', 50: 'note4', 51: 'note5', 52: 'note6', 53: 'note7', 54: 'note8', 55: 'detected', 56: 'peak', 57: 'last_pitch', 58: 'filter_fc'}
assert all(ports.get(index) == symbol for index, symbol in legacy.items()), "Existing LV2 port API changed"
assert len(re.findall(r'a lv2:OutputPort\s*,\s*lv2:ControlPort', ttl)) == 64, "Monitor budget exceeded"
flags = ['-std=gnu11', '-O2', '-Wall', '-Wextra']
if os.environ.get('SAN'):
    flags += ['-g', '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-fno-sanitize-recover=all']
libs = shlex.split(subprocess.check_output(['pkg-config', '--cflags', '--libs', 'sndfile', 'lv2'], text=True))
with tempfile.TemporaryDirectory(prefix='eka-mist-waveform-') as name:
    executable = str(Path(name) / 'check-waveform')
    subprocess.run(['gcc', *flags, str(root / 'tools/check-mist-waveform.c'),
                    str(root / 'plugins/mist/src/sample.c'), str(root / 'plugins/mist/src/grain_core.c'),
                    *libs, '-lm', *['-Wl,--wrap=' + fn for fn in ('malloc', 'calloc', 'realloc', 'free')],
                    '-o', executable], check=True)
    subprocess.run([executable], cwd=name, check=True)
