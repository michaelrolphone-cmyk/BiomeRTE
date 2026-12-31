"""Run in background Blender. Exercise real Principled nodes and landmark masks."""
import sys
from pathlib import Path
import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_scene import _LIPS, _LIDS, _mesh, _material, _moisture

images = {}
xyz = np.array([[0.,0.,0.],[.02,0.,.02],[0.,.01,0.]],np.float32)
def build(name, system='', amount=.7, **options):
    m = dict(name=name, character=True, map=None, unlit=False, mirror=False,
             color=[.54,.32,.18], metalness=0., opacity=1., roughness=.62,
             emissive=[0.,0.,0.],system=system)
    m.update(options)
    part = dict(name='Model/'+name,material=m,matrix=np.eye(4).ravel().tolist())
    mesh = _mesh(part, b'', images, xyz, .00042, amount)
    tree = mesh.materials[0].node_tree
    inputs = tree.nodes['Principled BSDF'].inputs
    assert inputs['Alpha'].default_value == 1 and not inputs['Alpha'].is_linked
    return tree, inputs

for eye in ['Globe.L','Globe.R']:
    tree, inputs = build(eye)
    assert inputs['Coat Weight'].default_value == 1.
    assert inputs['Coat Roughness'].default_value < .05
    assert inputs['Emission Strength'].default_value == 0.
    assert inputs['Transmission Weight'].default_value == 0.
    assert not inputs['Normal'].is_linked
    for lid in ['Upper waterline.','Lower waterline.']:
        _, water = build(lid+eye[-1])
        assert water['Coat Roughness'].default_value > inputs['Coat Roughness'].default_value
    _, old = build(eye, amount=None)
    assert .59 < old['Coat Weight'].default_value < .61
for tissue in ('Surface_HandR','Surface_HandL','Surface_Head'):
    tree, inputs = build(tissue,'Surface')
    assert inputs['Subsurface Weight'].default_value > .30
    assert inputs['Normal'].is_linked
    assert tree.nodes['Material Output'].inputs['Surface'].links[0].from_node.type == 'MIX_SHADER'
    assert len([n for n in tree.nodes if n.type=='BSDF_TRANSLUCENT']) == 1
    assert inputs['Emission Strength'].default_value == 0.
for layer in ('Surface','Arms','CoveredL','SkinR','Foundation'):
    tree, inputs = build(layer+' plain',layer)
    radius = inputs['Subsurface Radius'].default_value
    assert radius[0]>radius[1]>radius[2]>0
    assert inputs['Subsurface Weight'].default_value > .30
    assert inputs['Normal'].is_linked and not inputs['Emission Strength'].default_value
    assert tree.nodes['Material Output'].inputs['Surface'].links[0].from_node.type == 'BSDF_PRINCIPLED'
_, jersey = build('Ivory jersey','Foundation')
assert jersey['Subsurface Weight'].default_value == 0
assert jersey['Sheen Weight'].default_value > 0
_, off = build('Ring diffuser',character=False)
_, on = build('Ring diffuser',character=False,emissive=[1.2,.84,.4])
assert not off['Emission Strength'].is_linked and not off['Emission Strength'].default_value
assert on['Emission Strength'].links[0].from_node.inputs[0].links[0].from_socket.name=='Is Glossy Ray'

# Simulated landmark layout, with samples inside each lip and beyond the pigment border.
uv = np.full((13882,2),.96,np.float32)
for ids, cx, cy in [(_LIPS,.50,.66),(_LIDS[0],.30,.27),(_LIDS[1],.70,.27)]:
    t = np.arange(len(ids))*(2*np.pi/len(ids))
    uv[ids,0] = cx-.16*np.cos(t)
    uv[ids,1] = cy-.055*np.sin(t)
uv[-5:]=[(.50,.63),(.50,.69),(.50,.77),(.30,.27),(.5,.606)]
uv[4],uv[10],uv[168] = [.5,.45],[.5,.11],[.5,.31]
def face(amount):
    mesh = bpy.data.meshes.new('Face')
    mesh.vertices.add(len(uv))
    assert _moisture(mesh,uv,amount)
    return mesh
def values(mesh,key):
    buf = np.empty(len(uv),np.float32)
    mesh.attributes[key].data.foreach_get('value',buf)
    assert np.all((buf>=0)&(buf<=1))
    return buf
natural, made = face(0.), face(1.)
bare, gloss = [values(mesh,'wetness') for mesh in (natural,made)]
assert 0 < bare[-5] < gloss[-5] < gloss[-4] and gloss[-3]==0
assert 0 < gloss[-1] < gloss[-5] and bare[-2]==gloss[-2]
assert values(natural,'filmRoughness')[-4] > values(made,'filmRoughness')[-4]
assert values(natural,'skinRoughness')[4] < values(natural,'skinRoughness')[-3]
assert not _moisture(bpy.data.meshes.new('Unknown'),uv[:30],.7)
assert 'skinDiffusion' not in face(None).attributes
print('Portrait diffusion, backlighting, real reflection sources, cosmetics and compatibility passed')
