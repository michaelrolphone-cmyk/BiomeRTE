"""Neutral 41,472-triangle packet benchmark, independent of enrolled measurements.

Run blender -b --factory-startup --disable-autoexec -t 3 --python-exit-code 1
-P tests/cycles_capture_profile.py. For interleaved import-only comparisons,
append -- /path/to/previous/room-resident. No private assets are used.
"""
import importlib.util
import json
from pathlib import Path
import statistics
import struct
import subprocess
import sys
import tempfile
import time

import bpy
import numpy as np


def packet(index, dx, moved):
    identity = np.eye(4).flatten().tolist()
    camera = identity.copy()
    camera[12] = dx
    parts, data = [], bytearray()

    def put(a):
        start = len(data)
        data.extend(a.tobytes())
        return [start, len(data) - start]

    n = 12
    xx, yy = np.meshgrid(np.arange(n+1, dtype=np.float32), np.arange(n+1, dtype=np.float32))
    xyz = np.column_stack([xx.flatten()/n, yy.flatten()/n, np.zeros(xx.size, '<f4')])
    norms = np.zeros_like(xyz)
    norms[:,2] = 1
    off = (xx[:-1,:-1]+yy[:-1,:-1]*(n+1)).astype(np.int32).flatten()
    indices = off[:,None] + np.array((0,1,n+2,0,n+2,n+1), np.int32)
    for i in range(144):
        p = xyz.copy()
        p[:,0] = (p[:,0]+i%12-6)*.235
        p[:,1] = (p[:,1]+i//12-6)*.235
        p[:,2] = -3+.05*np.sin(11*p[:,0]+2*p[:,1])
        if moved and i == 65:
            p[:,2] += .13
        item = dict(name='panel', id=i, position=put(p), normal=put(norms), matrix=identity)
        if not index:
            item['index'] = put(indices)
            item['material'] = dict(name='Neutral paint', character=False, map=None, mirror=False,
                unlit=False, opacity=1., metalness=0., roughness=.63, side='front',
                emissive=[0.,0.,0.], color=[.17+.13*(i%2),.25,.51])
        parts.append(item)
    doc = dict(index=index, meshes=parts, textures=[],
               camera=dict(lens='room', matrix=camera, near=.01, far=10, focus=3., fov=51),
               lights=[dict(name='LED', type='PointLight', position=[0.,.5,-1.25],
                            color=[1.,.94,.87], intensity=3.)])
    body = json.dumps(doc).encode()
    return struct.pack('<I', len(body)) + body + data


def load(name, folder):
    spec = importlib.util.spec_from_file_location(name, Path(folder)/'cycles_scene.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def profile(folder, module, trace):
    studio = module.Studio(624, 1024, 8, 'CPU', video=True, quality='photo', lip_amount=0.)
    times = []
    for i in range(3):
        source, image = folder/f'{i}.bin', folder/f'{i}.jpg'
        start = time.perf_counter()
        if trace:
            studio.render(source, image, i)
        else:
            studio.apply_frame(source, i)
        times.append((time.perf_counter()-start)*1000)
        if trace:
            # JPEG container metadata records time. Compare decoded RGB.
            rgb = subprocess.check_output(['ffmpeg','-loglevel','error','-threads','1','-i',str(image),
                                           '-pix_fmt','rgb24','-f','hash','-hash','sha256','-'])
            print('RGB', i, rgb.decode().strip(), getattr(studio, 'frame_stats', {}), flush=True)
    print(module.__name__, 'ms', times, 'materials',
          len({ob.data.materials[0] for ob in studio.objects.values()}), flush=True)
    return times


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    for i, (dx, moved) in enumerate(((0, False), (.2, False), (.2, True))):
        (folder/f'{i}.bin').write_bytes(packet(i, dx, moved))
    current = load('current', Path(__file__).resolve().parents[1])
    if '--' in sys.argv:
        previous = load('previous', sys.argv[sys.argv.index('--')+1])
        results = {'previous': [], 'current': []}
        for candidate in (previous, current, current, previous, previous, current):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            results[candidate.__name__].append(profile(folder, candidate, False))
        for name, rows in results.items():
            print(name, 'median import ms', [statistics.median(c) for c in zip(*rows)])
    else:
        profile(folder, current, True)
