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
