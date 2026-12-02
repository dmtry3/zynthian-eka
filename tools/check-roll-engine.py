#!/usr/bin/env python3
import os,re,shlex,subprocess,tempfile
from pathlib import Path
root=Path(__file__).resolve().parents[1]
ttl=(root/'plugins/roll/lv2/eka_roll.ttl').read_text()
ports={int(i):s for i,s in re.findall(r'lv2:index\s+(\d+)\s*;\s*lv2:symbol\s+"([^"]+)"',ttl)}
legacy={0: 'midi_in', 1: 'midi_out', 2: 'rec', 3: 'play', 4: 'undo', 5: 'clear', 6: 'layer', 7: 'lmute', 8: 'ldel', 9: 'redo', 10: 'length', 11: 'launch', 12: 'half', 13: 'double', 14: 'qgrid', 15: 'qstr', 16: 'qtarget', 17: 'qapply', 18: 'elayer', 19: 'transp', 20: 'eapply', 21: 'slot', 22: 'save', 23: 'load', 24: 'sdel', 25: 'qmask', 26: 'export', 27: 'ccm0', 28: 'ccm1', 29: 'ccm2', 30: 'ccm3', 31: 'ccm4', 32: 'ccm5', 33: 'ccm6', 34: 'ccm7', 35: 'state', 36: 'pos', 37: 'bars', 38: 'layers', 39: 'mute', 40: 'confirm', 41: 'bpm', 42: 'beat', 43: 'run', 44: 'slots', 45: 'msg', 46: 'shift', 47: 'lvel'}
assert all(ports.get(i)==s for i,s in legacy.items()),'Legacy ports changed'
assert len(re.findall(r'a lv2:OutputPort\s*,\s*lv2:ControlPort',ttl))==64
flags=['-std=gnu11','-O2','-Wall','-Wextra']
if os.environ.get('SAN'):flags+=['-g','-fsanitize=address,undefined','-fno-omit-frame-pointer','-fno-sanitize-recover=all']
includes=shlex.split(subprocess.check_output(['pkg-config','--cflags','lv2'],text=True))
with tempfile.TemporaryDirectory(prefix='eka-roll-check-') as name:
    executable=str(Path(name)/'check-roll')
    subprocess.run(['gcc',*flags,*includes,str(root/'tools/check-roll-engine.c'),'-lm',*['-Wl,--wrap='+fn for fn in ('malloc','calloc','realloc','free')],'-o',executable],check=True)
    env=dict(os.environ,ZYNTHIAN_MY_DATA_DIR=name)
    subprocess.run([executable],cwd=name,env=env,check=True)
    # Parse the worker's actual MIDI file, including single-byte channel messages.
    import struct
    files=list((Path(name)/'capture').glob('*.mid'))
    assert len(files)==1,'Expected one headless MIDI export'
    blob=files[0].read_bytes()
    assert blob[:4]==b'MThd' and struct.unpack('>IHHH',blob[4:14])==(6,0,1,960)
    assert blob[14:18]==b'MTrk' and int.from_bytes(blob[18:22],'big')==len(blob)-22
    offset=22;tick=0;events=[]
    while offset<len(blob):
        delta=0
        while True:
            byte=blob[offset];offset+=1;delta=(delta<<7)|(byte&127)
            if byte<128:break
        tick+=delta;status=blob[offset];offset+=1
        if status==255:
            kind=blob[offset];offset+=1
            length=0
            while True:
                byte=blob[offset];offset+=1;length=(length<<7)|(byte&127)
                if byte<128:break
            offset+=length
            if kind==47:assert tick==3840
        else:
            count=1 if status&240 in (192,208) else 2
            data=tuple(blob[offset:offset+count]);offset+=count
            events.append((tick,status,*data))
    assert (960,0x92,63,75) in events and (1200,0x82,63,0) in events
    assert sum(1 for event in events if event[1]&240==144)==1,'Muted layer leaked into MIDI file'
    assert (240,0xB2,74,99) in events and (480,0xE2,1,65) in events and (720,0xD2,85) in events
    print('OK: worker SMF timing, MIDI channel, velocity, transpose, mute, CC/bend/pressure')
    if not os.environ.get('SAN'):
        subprocess.run(['python3',str(root/'tools/check-roll-widget.py')],cwd=root,
                       env=dict(env,EKA_ROLL_NATIVE_SERVER=executable),check=True)
