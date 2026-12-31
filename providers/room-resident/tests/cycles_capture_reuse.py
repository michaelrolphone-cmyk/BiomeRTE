"""Blender CPU regression for shutter receipt checks and in-job scene reuse.

Run from room-resident using blender -b --factory-startup --disable-autoexec
-t 3 --python-exit-code 1 -P tests/cycles_capture_reuse.py
"""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import capture_proof
import cycles_batch
from cycles_scene import Studio


def packet(folder, plan, i, *, camera_x=0., displacement=0., intensity=4., fov=50., normal_x=0.):
    parts, data = [], bytearray()
    def put(values):
        offset = len(data)
        data.extend(np.asarray(values, dtype='<f4').tobytes())
        return [offset, len(data) - offset]

    identity = np.eye(4).ravel().tolist()
    for j in range(3):
        dx = (j - 1) * .72 + (displacement if j == 1 else 0.)
        xyz = [[x+dx, y, -3.] for x,y in [(-.3,-.8),(.3,-.8),(.3,.8),(-.3,-.8),(.3,.8),(-.3,.8)]]
        m = dict(id=j, name='Neutral panel', matrix=identity, position=put(xyz),
                 normal=put([[normal_x if j == 1 else 0.,0.,1.]]*6))
        if not i:
            m['material'] = dict(name='Ivory jersey', system='Top', character=True, map=None,
                mirror=False, unlit=False, color=[.28,.4,.6], opacity=1., metalness=0.,
                roughness=.5, emissive=[0.,0.,0.], side='back' if j == 2 else 'front')
        parts.append(m)
    view = identity.copy()
    view[12] = camera_x
    camera = dict(lens='rear', matrix=view, near=.01, far=20., focus=3., fov=fov)
    row = plan['capturePhysical']['frames'][i]
    row['camera'] = camera
    proof = dict(capture_proof._identity(plan, row), reused=i > 0, refinementMs=0.,
                 contact=dict(status='resolved'), material=dict(status='resolved'))
    doc = dict(index=i, camera=camera, textures=[], meshes=parts, refinement=proof,
               lights=[dict(type='PointLight', name='lamp', intensity=intensity,
                            position=[0.,.5,-1.], color=[1.,1.,1.])])
    header = json.dumps(doc).encode()
    source = folder/f'{i}.bin'
    source.write_bytes(struct.pack('<I',len(header))+header+data)
    capture_proof.admit(plan, capture_proof.schedule(plan), source, i, i)


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    # Identical packet geometry, moving camera, changing shape, modified
    # shutter identity, emitter and optics must be distinguished separately.
    config = [{}, {}, dict(camera_x=.4), dict(camera_x=.4, displacement=.2)]
    config += [dict(config[-1]), dict(config[-1], intensity=.5), dict(config[-1], intensity=.5, fov=61.)]
    config += [dict(config[-1], normal_x=.25)]
    rows = [dict(frame=i, sourceFrame=0, capturedAt=1., clock=.5, digest='a'*64, bytes=1)
            for i in range(len(config))]
    rows[4]['digest'] = 'b'*64
    physical = dict(version=1, requestId='held', created=.2, indices=list(range(len(rows))), frames=rows)
    plan = dict(width=96, height=64, frames=len(rows), lens='rear', samples=4, device='CPU',
                resume=0, kind='video', retainPackets=True, renderProfile='v2',
                cyclesQuality='photo', subjectLightScale=2., capturePhysical=physical)
    for i, options in enumerate(config):
        packet(folder, plan, i, **options)
    (folder/'plan.json').write_text(json.dumps(plan))
    cycles_batch.main(folder)
    receipts = [json.loads((folder/f'{i}.render.json').read_bytes()) for i in range(len(rows))]
    stages = [r['rayStages'] for r in receipts]
    assert stages[0]['materialBuilds'] == 2 and stages[0]['meshBuilds'] == 3
    assert [i for i,s in enumerate(stages) if s['pixelReuse']] == [1]
    assert stages[2]['meshReuses'] == 3 and stages[2]['traceMs'] > 0
    assert stages[3]['meshUpdates'] == stages[7]['meshUpdates'] == 1
    hashes = [hashlib.sha256((folder/f'{i:06d}.png').read_bytes()).hexdigest() for i in range(len(rows))]
    assert hashes == [r['sha256'] for r in receipts]
    assert hashes[0] == hashes[1]
    assert hashes[1] != hashes[2] and hashes[2] != hashes[3]
    assert hashes[4] != hashes[5] and hashes[5] != hashes[6]
    print('Cycles accepted-frame timing', json.dumps(receipts), flush=True)

    # An existing packet plus its sidecar still has to belong to this job.
    rows[0]['clock'] = 2.
    (folder/'plan.json').write_text(json.dumps(plan))
    try:
        cycles_batch.main(folder)
    except ValueError as error:
        assert 'identity mismatch' in str(error)
    else:
        raise AssertionError('Accepted a different shutter with its sidecar')

    # A source damaged after admission must fail before mutating the scene.
    scene = Studio(96,64,4,'CPU',video=True)
    raw = (folder/'0.bin').read_bytes()
    proof = json.loads((folder/'0.physical.json').read_bytes())
    for bad, stamp in ((raw[:-1]+bytes([raw[-1]^1]), proof), (raw, dict(proof, clock=9.))):
        path = folder/'invalid.bin'
        path.write_bytes(bad)
        try:
            scene.apply_frame(path, 0, proof=stamp)
        except ValueError:
            assert scene.number == -1 and not scene.objects
        else:
            raise AssertionError('Accepted modified physical packet')
    print('Cycles capture reuse, camera, light, normal and admission checks passed', flush=True)
