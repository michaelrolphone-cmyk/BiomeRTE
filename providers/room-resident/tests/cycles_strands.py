"""Run with blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P tests/cycles_strands.py"""

import json
from pathlib import Path
import struct
import sys
import tempfile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_scene import Studio


def frame(path, index, rows=3):
    data = bytearray()

    def put(values, dtype='<f4'):
        buf = np.array(values, dtype=dtype).tobytes()
        offset = len(data)
        data.extend(buf)
        return [offset, len(buf)]

    identity = np.eye(4).ravel().tolist()
    world = identity.copy()
    world[12] = 3 + index
    xyz = [(x, y, .02*index) for y in (0, .3, .6) for x in (-.01, .01)]
    ribbon = dict(id=9, name='HairLoose', position=put(xyz), matrix=world, toHead=identity)
    if not index:
        ribbon['index'] = put([0, 1, 2, 2, 1, 3, 2, 3, 4, 4, 3, 5], '<u4')
        ribbon['material'] = dict(name='HairLoose', system='HairLoose', character=True,
                                  mirror=False, map=None, unlit=False, color=[1, 1, 1],
                                  opacity=1, metalness=0, roughness=.5, emissive=[0, 0, 0])
        ribbon['strands'] = dict(points=7, guide=put([0, 2, rows, .5]),
                                 variation=put([.08, .7, .3, .1]), pigment=put([.5, .4, .2, 0]))
    camera = dict(matrix=identity, lens='rear', near=.01, far=35, fov=83, focus=.6)
    doc = dict(index=index, camera=camera, textures=[], lights=[], meshes=[ribbon])
    header = json.dumps(doc).encode()
    path.write_bytes(struct.pack('<I', len(header))+header+data)


with tempfile.TemporaryDirectory() as folder:
    packet = Path(folder)/'frame.bin'
    scene = Studio(64, 64, 1, 'CPU', video=True, subject_light_scale=2.)
    for i in (0, 1):
        frame(packet, i)
        scene.apply_frame(packet, i)
        obj = scene.grooms[9].obj
        assert set(scene.subject_receivers.objects)=={obj,scene.objects[9]}
        assert obj.matrix_world == scene.objects[9].matrix_world
        assert obj.matrix_world.translation.x == 3+i
        attr = obj.data.attributes
        radius = attr['radius'].data
        assert len(radius) == 7 and 0 < radius[-1].value < radius[0].value
        np.testing.assert_allclose(attr['pigment'].data[0].color, [.5, .4, .2, 1])
        # The first B-spline point is 5/6 row zero and 1/6 row one.
        np.testing.assert_allclose(attr['position'].data[0].vector, [0, .05, .02*i], atol=1.e-6)

    frame(packet, 0, rows=4)
    try:
        Studio(64, 64, 1, 'CPU').apply_frame(packet, 0)
    except ValueError as exc:
        assert 'outside its guide' in str(exc)
    else:
        raise AssertionError('Out-of-range hair guide was accepted')
