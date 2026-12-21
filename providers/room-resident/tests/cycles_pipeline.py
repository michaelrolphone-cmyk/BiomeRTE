"""Run in background Blender. Check sampling and compact garment reconstruction."""
import sys
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_scene import Studio, _frame_geometry


for video, legacy, samples, minimum, depth, glossy in [
        (False,False,32,8,6,3), (True,False,12,4,5,2), (True,True,32,8,6,4)]:
    scene = Studio(360,640,samples,'CPU',video,legacy).scene
    c = scene.cycles
    assert c.use_adaptive_sampling and c.samples == samples and c.adaptive_min_samples == minimum
    assert (c.max_bounces,c.glossy_bounces,c.transmission_bounces) == (depth,glossy,3)
    assert c.diffuse_bounces == (3 if video else 4)
    assert not c.use_animated_seed and c.seed == 117
    assert bool(scene.render.use_persistent_data) == video

packet = bytearray()
def put(values):
    data = values.tobytes()
    offset = len(packet)
    packet.extend(data)
    return (offset,len(data))

pattern = np.array([0,1,2,2,1,3],np.int32)
vertices = np.arange(12,dtype=np.float32).reshape(4,3)
normals = -vertices
base = dict(id=1,position=put(vertices[pattern]),pattern=put(pattern),patternVertices=4)
delta = dict(id=1,position=put(vertices),normal=put(normals),compact=True)
hidden = put(np.array([1],np.int32))
invalid = put(np.array([-1],np.int32))
bad = put(pattern+1)
patterns = {}
xyz, _ = _frame_geometry(base,packet,patterns,0)
assert np.array_equal(xyz,vertices[pattern])
xyz, n = _frame_geometry(dict(delta,collapsed=hidden),packet,patterns,1)
assert np.array_equal(xyz,vertices[[0,1,2,2,2,2]]) and np.array_equal(n,normals[pattern])
xyz, n = _frame_geometry(delta,packet,patterns,2)
assert np.array_equal(xyz,vertices[pattern]) and np.array_equal(n,normals[pattern])
for spec, index in [(dict(delta,id=2),1), (dict(delta,collapsed=invalid),1),
                    (dict(base,pattern=bad),0), (dict(delta,position=base['position']),2)]:
    try:
        _frame_geometry(spec,packet,patterns,index)
    except ValueError:
        continue
    raise AssertionError("Malformed garment accepted")
print('Sampling, immutable pattern, seam replay and invalid references passed')
