#!/usr/bin/env python3
"""Check relocated bundles with lilv and exercise source install/uninstall in a temporary tree.
Run after tools/package.sh. Uses only Python's standard library and the existing liblilv runtime.
"""
import ctypes as C
import ctypes.util
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
lib = C.CDLL(ctypes.util.find_library('lilv-0'))
ptr = C.c_void_p

def api(name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, list(args)
    return fn

world_new = api('lilv_world_new', ptr)
world_free = api('lilv_world_free', None, ptr)
new_uri = api('lilv_new_uri', ptr, ptr, C.c_char_p)
node_free = api('lilv_node_free', None, ptr)
load_bundle = api('lilv_world_load_bundle', None, ptr, ptr)
load_resource = api('lilv_world_load_resource', C.c_int, ptr, ptr)
world_get = api('lilv_world_get', ptr, ptr, ptr, ptr, ptr)
node_as_uri = api('lilv_node_as_uri', C.c_char_p, ptr)
node_as_string = api('lilv_node_as_string', C.c_char_p, ptr)
all_plugins = api('lilv_world_get_all_plugins', ptr, ptr)
plugin_by_uri = api('lilv_plugins_get_by_uri', ptr, ptr, ptr)
num_ports = api('lilv_plugin_get_num_ports', C.c_uint32, ptr)
port_by_index = api('lilv_plugin_get_port_by_index', ptr, ptr, C.c_uint32)
port_is_a = api('lilv_port_is_a', C.c_bool, ptr, ptr, ptr)
port_symbol = api('lilv_port_get_symbol', ptr, ptr, ptr)
port_range = api('lilv_port_get_range', None, ptr, ptr, C.POINTER(ptr), C.POINTER(ptr), C.POINTER(ptr))
new_state = api('lilv_state_new_from_world', ptr, ptr, ptr, ptr)
state_string = api('lilv_state_to_string', ptr, ptr, ptr, ptr, ptr, C.c_char_p, C.c_char_p)
state_free = api('lilv_state_free', None, ptr)
lilv_free = api('lilv_free', None, ptr)
MAP = C.CFUNCTYPE(C.c_uint32, ptr, C.c_char_p)
UNMAP = C.CFUNCTYPE(ptr, ptr, C.c_uint32)
uris = [None]
buffers = {}
@MAP
def map_uri(handle, uri):
    if uri not in uris:
        uris.append(uri)
        buffers[len(uris)-1] = C.create_string_buffer(uri)
    return uris.index(uri)
@UNMAP
def unmap_uri(handle, urid):
    return C.addressof(buffers[urid]) if urid in buffers else None
class Map(C.Structure):
    _fields_ = [('handle', ptr), ('map', MAP)]
class Unmap(C.Structure):
    _fields_ = [('handle', ptr), ('unmap', UNMAP)]
mapper, unmapper = Map(None, map_uri), Unmap(None, unmap_uri)

class HelpFragment(HTMLParser):
    """Help screens supply their own document and stylesheet."""
    def handle_starttag(self, tag, attrs):
        assert tag not in {'html', 'head', 'body', 'script', 'style'}, tag

for entry in sorted((ROOT / 'package/Plugins').iterdir()):
    info = (entry / 'info.yml').read_text()
    icon = re.search(r'^icon: "([^"]+)"$', info, re.M)
    assert icon and (entry / icon.group(1)).is_file(), f'Missing catalog screenshot: {entry}'
print('Catalog: every package has its required screenshot')

with tempfile.TemporaryDirectory(prefix='eka bundle relocation ') as tmp:
    tmp = Path(tmp)
    relocated = tmp / 'lv2'
    shutil.copytree(ROOT / 'dist/lv2', relocated)
    env = dict(os.environ, LV2_PATH=str(relocated), LV2_DIR=str(tmp / 'installed'),
               ZYNTHIAN_UI_DIR=str(tmp / 'ui'), ZYNTHIAN_MY_DATA_DIR=str(tmp / 'user'),
               ZYNTHIAN_CONFIG_DIR=str(tmp / 'config'))
    for bundle in sorted(relocated.glob('*.lv2')):
        manifest = (bundle / 'manifest.ttl').read_text()
        uri = re.search(r'<([^>]+)>\s+a lv2:Plugin', manifest).group(1)
        info = subprocess.check_output(['lv2info', uri], env=env, text=True, stderr=subprocess.PIPE)
        assert 'zyngui#widget' in info, bundle
        widget = re.search(r'ui#binary> <([^>]+)>', manifest).group(1)
        assert (bundle / widget).is_file(), bundle
        help_page = re.search(r'zyngui#help> <([^>]+)>', manifest).group(1)
        assert help_page == Path(widget).with_suffix('.html').name, bundle
        help_text = (bundle / help_page).read_text()
        assert '<h1>' in help_text and '<h2>' in help_text, bundle
        parser = HelpFragment()
        parser.feed(help_text)
        parser.close()
        # lilv must resolve the help URI inside the relocated bundle, including spaces.
        help_world = world_new()
        bundle_uri = new_uri(help_world, (bundle.as_uri() + '/').encode())
        load_bundle(help_world, bundle_uri)
        widget_uri = new_uri(help_world, (uri + '#zyngui').encode())
        predicate = new_uri(help_world, b'http://zynthian.org/ns/lv2/zyngui#help')
        help_uri = world_get(help_world, widget_uri, predicate, None)
        assert help_uri and node_as_uri(help_uri).decode() == (bundle / help_page).as_uri(), bundle
        for node in (help_uri, predicate, widget_uri, bundle_uri):
            node_free(node)
        world_free(help_world)
        assert not any(p.is_symlink() for p in bundle.rglob('*')), bundle
        plugin = bundle.name.removeprefix('eka-').removesuffix('.lv2')
        helper = ['python3', str(ROOT / 'tools/source-install.py')]
        subprocess.run(helper + ['install', plugin], env=env, check=True, stdout=subprocess.DEVNULL)
        # Upgrade an old checkout symlink and verify a second install is safe.
        installed = tmp / 'installed' / bundle.name
        shutil.rmtree(installed)
        installed.symlink_to(ROOT / 'plugins' / plugin / 'build' / bundle.name)
        subprocess.run(helper + ['install', plugin], env=env, check=True, stdout=subprocess.DEVNULL)
        assert not installed.is_symlink()
        assert (installed / help_page).read_text() == help_text
        subprocess.run(helper + ['uninstall', plugin], env=env, check=True, stdout=subprocess.DEVNULL)
        assert not installed.exists()
        assert not (tmp / 'ui').exists() and not (tmp / 'user').exists()
        print(f'{plugin}: relocated LV2/widget/help + install/upgrade/uninstall OK')

    bundle = relocated / 'eka-mist.lv2'
    world = world_new()
    node = new_uri(world, (bundle.as_uri() + '/').encode())
    load_bundle(world, node)
    node_free(node)
    presets = re.findall(r'<([^>]+)>\s*\n\s*a pset:Preset', (bundle / 'presets.ttl').read_text())
    assert len(presets) == 18
    for uri in presets:
        node = new_uri(world, uri.encode())
        load_resource(world, node)
        state = new_state(world, C.byref(mapper), node)
        assert state, uri
        text_ptr = state_string(world, C.byref(mapper), C.byref(unmapper), state,
                                b'urn:eka:test', None)
        assert text_ptr, uri
        text = C.string_at(text_ptr).decode()
        # lilv has to resolve the preset's sample relative to the moved bundle, including spaces.
        from urllib.parse import unquote
        assert str(bundle / 'samples') in unquote(text), text
        assert '/zynthian/zynthian-my-data' not in text
        lilv_free(text_ptr)
        state_free(state)
        node_free(node)
    world_free(world)
    print('Mist: all 18 factory states resolve samples inside the relocated bundle')

    # Minimal host: restore a mapped sample into the relocated Pads binary and save it again.
    # This exercises the actual LV2 State callbacks without JACK or a GUI.
    class Feature(C.Structure):
        _fields_ = [('URI', C.c_char_p), ('data', ptr)]
    class Descriptor(C.Structure):
        _fields_ = [('URI', C.c_char_p), ('instantiate', ptr), ('connect_port', ptr),
                    ('activate', ptr), ('run', ptr), ('deactivate', ptr), ('cleanup', ptr),
                    ('extension_data', ptr)]
    class StateInterface(C.Structure):
        _fields_ = [('save', ptr), ('restore', ptr)]
    PATH = C.CFUNCTYPE(ptr, ptr, C.c_char_p)
    FREE = C.CFUNCTYPE(None, ptr, ptr)
    SCHEDULE = C.CFUNCTYPE(C.c_int, ptr, C.c_uint32, ptr)
    class PathMap(C.Structure):
        _fields_ = [('handle', ptr), ('abstract_path', PATH), ('absolute_path', PATH)]
    class FreePath(C.Structure):
        _fields_ = [('handle', ptr), ('free_path', FREE)]
    class Worker(C.Structure):
        _fields_ = [('handle', ptr), ('schedule_work', SCHEDULE)]
    libc = C.CDLL(None)
    libc.strdup.argtypes, libc.strdup.restype = [C.c_char_p], ptr
    libc.free.argtypes = [ptr]
    sample = str(relocated / 'eka-pads.lv2/samples/01_kick.wav').encode()
    calls = []
    @PATH
    def abstract_path(handle, path):
        assert path == sample, path
        calls.append('abstract')
        return libc.strdup(b'saved/kick.wav')
    @PATH
    def absolute_path(handle, path):
        assert path == b'saved/kick.wav', path
        calls.append('absolute')
        return libc.strdup(sample)
    @FREE
    def free_path(handle, path):
        calls.append('free')
        libc.free(path)
    @SCHEDULE
    def schedule(handle, size, data):
        return 0
    pathmap = PathMap(None, abstract_path, absolute_path)
    freepath = FreePath(None, free_path)
    worker = Worker(None, schedule)
    ns = 'http://lv2plug.in/ns/ext/'
    features = [Feature((ns + 'urid#map').encode(), C.cast(C.pointer(mapper), ptr)),
                Feature((ns + 'worker#schedule').encode(), C.cast(C.pointer(worker), ptr)),
                Feature((ns + 'state#mapPath').encode(), C.cast(C.pointer(pathmap), ptr)),
                Feature((ns + 'state#freePath').encode(), C.cast(C.pointer(freepath), ptr))]
    feature_array = (C.POINTER(Feature) * 5)(*[C.pointer(f) for f in features], None)
    plugin = C.CDLL(str(relocated / 'eka-pads.lv2/eka_pads.so'))
    plugin.lv2_descriptor.argtypes, plugin.lv2_descriptor.restype = [C.c_uint32], C.POINTER(Descriptor)
    descriptor = plugin.lv2_descriptor(0)
    instantiate = C.CFUNCTYPE(ptr, C.POINTER(Descriptor), C.c_double, C.c_char_p,
                             C.POINTER(C.POINTER(Feature)))(descriptor.contents.instantiate)
    instance = instantiate(descriptor, 48000, str(relocated / 'eka-pads.lv2').encode(), feature_array)
    assert instance
    extension = C.CFUNCTYPE(ptr, C.c_char_p)(descriptor.contents.extension_data)
    interface = C.cast(extension((ns + 'state#interface').encode()), C.POINTER(StateInterface)).contents
    STORE = C.CFUNCTYPE(C.c_int, ptr, C.c_uint32, ptr, C.c_size_t, C.c_uint32, C.c_uint32)
    RETRIEVE = C.CFUNCTYPE(ptr, ptr, C.c_uint32, C.POINTER(C.c_size_t),
                          C.POINTER(C.c_uint32), C.POINTER(C.c_uint32))
    key = map_uri(None, b'http://dmtry3.github.io/zynthian-eka/pads#sample1')
    atom_path = map_uri(None, (ns + 'atom#Path').encode())
    value = C.create_string_buffer(b'saved/kick.wav')
    @RETRIEVE
    def retrieve(handle, prop, size, kind, flags):
        if prop != key:
            return None
        size[0], kind[0], flags[0] = len(value), atom_path, 3
        return C.addressof(value)
    saved = {}
    @STORE
    def save(handle, prop, data, size, kind, flags):
        saved[prop] = (C.string_at(data, size), kind, flags)
        return 0
    restore_fn = C.CFUNCTYPE(C.c_int, ptr, RETRIEVE, ptr, C.c_uint32,
                            C.POINTER(C.POINTER(Feature)))(interface.restore)
    save_fn = C.CFUNCTYPE(C.c_int, ptr, STORE, ptr, C.c_uint32,
                         C.POINTER(C.POINTER(Feature)))(interface.save)
    assert restore_fn(instance, retrieve, None, 0, feature_array) == 0
    assert save_fn(instance, save, None, 0, feature_array) == 0
    assert saved[key] == (b'saved/kick.wav\0', atom_path, 3), saved.get(key)
    assert calls == ['absolute', 'free', 'abstract', 'free'], calls
    C.CFUNCTYPE(None, ptr)(descriptor.contents.cleanup)(instance)
    print('Pads: relocated sample restored/saved through mapPath and freed through freePath')

    # Exercise the distributed binaries, without JACK or the development-only test trees.
    # Three effects expose enabled through patch:Set to keep every existing port index stable.
    for name in ('grainflow', 'pulse', 'tape', 'weave4'):
        bundle = relocated / f'eka-{name}.lv2'
        plugin_uri = f'http://dmtry3.github.io/zynthian-eka/{name}'
        test_world = world_new()
        bundle_node = new_uri(test_world, (bundle.as_uri() + '/').encode())
        load_bundle(test_world, bundle_node)
        uri_node = new_uri(test_world, plugin_uri.encode())
        metadata = plugin_by_uri(all_plugins(test_world), uri_node)
        assert metadata, name
        types = {t: new_uri(test_world, ('http://lv2plug.in/ns/' + suffix).encode()) for t, suffix in {
            'input': 'lv2core#InputPort', 'audio': 'lv2core#AudioPort',
            'control': 'lv2core#ControlPort', 'atom': 'ext/atom#AtomPort'}.items()}
        binary = C.CDLL(str(bundle / f'eka_{name}.so'))
        binary.lv2_descriptor.argtypes, binary.lv2_descriptor.restype = [C.c_uint32], C.POINTER(Descriptor)
        desc = binary.lv2_descriptor(0)
        inst_fn = C.CFUNCTYPE(ptr, C.POINTER(Descriptor), C.c_double, C.c_char_p,
                             C.POINTER(C.POINTER(Feature)))(desc.contents.instantiate)
        test_features = (C.POINTER(Feature) * 3)(C.pointer(features[0]), C.pointer(features[1]), None)
        handle = inst_fn(desc, 48000, str(bundle).encode(), test_features)
        assert handle, name
        connect = C.CFUNCTYPE(None, ptr, C.c_uint32, ptr)(desc.contents.connect_port)
        process = C.CFUNCTYPE(None, ptr, C.c_uint32)(desc.contents.run)
        bindings, controls = {}, {}
        inputs, outputs, atom_inputs, atom_outputs = [], [], [], []
        frames = 256
        for i in range(num_ports(metadata)):
            port = port_by_index(metadata, i)
            symbol = node_as_string(port_symbol(metadata, port)).decode()
            is_input = port_is_a(metadata, port, types['input'])
            if port_is_a(metadata, port, types['control']):
                default, lo, hi = ptr(), ptr(), ptr()
                port_range(metadata, port, C.byref(default), C.byref(lo), C.byref(hi))
                binding = C.c_float(float(node_as_string(default)) if default else 0)
                for node in (default, lo, hi):
                    if node: node_free(node)
                if is_input: controls[symbol] = binding
            elif port_is_a(metadata, port, types['audio']):
                binding = (C.c_float * frames)()
                (inputs if is_input else outputs).append((i, binding))
            else:
                assert port_is_a(metadata, port, types['atom']), (name, symbol)
                binding = (C.c_uint8 * 65536)()
                (atom_inputs if is_input else atom_outputs).append(binding)
            bindings[i] = binding
            connect(handle, i, C.byref(binding))
        if desc.contents.activate:
            C.CFUNCTYPE(None, ptr)(desc.contents.activate)(handle)
        if name == 'weave4':
            controls['dry'].value = controls['wet'].value = -60
        elif name == 'grainflow':
            controls['mix'].value = 100

        def patch_event(symbol, value):
            prop = map_uri(None, (plugin_uri + '#' + symbol).encode())
            def field(key, kind, value):
                return struct.pack('<IIII', map_uri(None, key), 0, 4, map_uri(None, kind)) + value + bytes(4)
            body = struct.pack('<II', 0, map_uri(None, b'http://lv2plug.in/ns/ext/patch#Set'))
            body += field(b'http://lv2plug.in/ns/ext/patch#property', b'http://lv2plug.in/ns/ext/atom#URID', struct.pack('<I', prop))
            body += field(b'http://lv2plug.in/ns/ext/patch#value', b'http://lv2plug.in/ns/ext/atom#Float', struct.pack('<f', value))
            return struct.pack('<qII', 0, len(body), map_uri(None, b'http://lv2plug.in/ns/ext/atom#Object')) + body

        def audio_block(enabled=None, settings=()):
            events = b''.join(patch_event(s, v) for s, v in settings)
            if enabled is not None:
                if 'lv2_enabled' in controls: controls['lv2_enabled'].value = enabled
                else: events += patch_event('lv2_enabled', enabled)
            sequence = map_uri(None, b'http://lv2plug.in/ns/ext/atom#Sequence')
            data = struct.pack('<IIII', 8 + len(events), sequence, 0, 0) + events
            for binding in atom_inputs: C.memmove(binding, data, len(data))
            for binding in atom_outputs: C.memmove(binding, struct.pack('<IIII', 65528, sequence, 0, 0), 16)
            for channel, (_, binding) in enumerate(inputs):
                for i in range(frames): binding[i] = 1.25 if channel == 0 else -.75
            process(handle, frames)
            return [list(binding) for _, binding in outputs]

        settings = [('lev1', -60)] if name == 'tape' else []
        if name == 'grainflow': settings = [('s1_on', 0), ('s2_on', 0), ('s3_on', 0)]
        audio_block(1, settings)
        for _ in range(31): before = audio_block()
        dry = [1.25] * len(outputs) if len(inputs) == 1 else [1.25, -.75]
        assert any(abs(before[ch][-1] - dry[ch]) > .05 for ch in range(len(outputs))), name
        first = audio_block(0)
        assert abs(first[0][0] - dry[0]) > .05, f'{name}: bypass must fade'
        assert abs(first[0][-1] - dry[0]) > .01, f'{name}: fade must last about 10 ms'
        second = audio_block()
        assert all(channel[-1] == dry[ch] for ch, channel in enumerate(second)), name
        for _ in range(5): bypassed = audio_block()
        assert all(v == dry[ch] for ch, channel in enumerate(bypassed) for v in channel), name
        if name != 'weave4':
            ext = C.CFUNCTYPE(ptr, C.c_char_p)(desc.contents.extension_data)
            state_api = C.cast(ext(b'http://lv2plug.in/ns/ext/state#interface'), C.POINTER(StateInterface)).contents
            state_values = {}
            @STORE
            def capture_state(handle, key, data, size, kind, flags):
                state_values[key] = (C.create_string_buffer(C.string_at(data, size)), size, kind, flags)
                return 0
            @RETRIEVE
            def supply_state(handle, key, size, kind, flags):
                if key not in state_values: return None
                data, size[0], kind[0], flags[0] = state_values[key]
                return C.addressof(data)
            saver = C.CFUNCTYPE(C.c_int, ptr, STORE, ptr, C.c_uint32, C.POINTER(C.POINTER(Feature)))(state_api.save)
            restorer = C.CFUNCTYPE(C.c_int, ptr, RETRIEVE, ptr, C.c_uint32, C.POINTER(C.POINTER(Feature)))(state_api.restore)
            assert saver(handle, capture_state, None, 0, None) == 0
            enabled_id = map_uri(None, (plugin_uri + '#lv2_enabled').encode())
            assert struct.unpack('<i', state_values[enabled_id][0].raw[:4])[0] == 0, name
            audio_block(1)
            assert restorer(handle, supply_state, None, 0, None) == 0
            for _ in range(6): restored = audio_block()
            assert all(v == dry[ch] for ch, channel in enumerate(restored) for v in channel), name
            del state_values[enabled_id]  # legacy presets omit enabled: default to processing
            assert restorer(handle, supply_state, None, 0, None) == 0
            for _ in range(6): resumed = audio_block()
        else:
            for _ in range(6): resumed = audio_block(1)
        assert any(abs(resumed[ch][-1] - dry[ch]) > .05 for ch in range(len(outputs))), name
        for _ in range(6): audio_block(0)
        process(handle, 0)
        for ch, (index, _) in enumerate(outputs):
            binding = inputs[min(ch, len(inputs) - 1)][1]
            connect(handle, index, C.byref(binding))
        audio_block()
        assert all(v == (1.25 if ch == 0 else -.75) for ch, (_, binding) in enumerate(inputs) for v in binding), name
        if name == 'weave4':
            connect(handle, 428, None)  # legacy hosts leave the new optional port disconnected
            for _ in range(6): audio_block()
            assert abs(inputs[0][1][-1] - 1.25) > .05, name
        C.CFUNCTYPE(None, ptr)(desc.contents.cleanup)(handle)
        for node in (bundle_node, uri_node, *types.values()): node_free(node)
        world_free(test_world)
        print(f'{name}: native bypass fade, dry stereo, state compatibility and in-place audio OK')
