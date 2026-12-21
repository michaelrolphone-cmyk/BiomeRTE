"""Run with blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P tests/cycles_finish.py"""
from pathlib import Path
import sys
import numpy as np
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_scene import _finish_kind, _mesh, _material

images = {}
xyz = np.array([[0.,0.,0.],[.02,0.,.02],[0.,.01,0.]], np.float32)
uv = np.array([[0.,0.],[1.,0.],[0.,1.]], np.float32)

def spec(layer, name, **extra):
    mat = dict(name=name, system=layer, character=True,
               mirror=False, map=None, unlit=False, color=[1, 1, 1],
               opacity=1, metalness=0, roughness=.5, emissive=[0, 0, 0])
    mat.update(extra)
    return dict(name=layer, material=mat, matrix=np.eye(4).ravel().tolist())


def build(part, positions=xyz, pixels=.0004, data=b''):
    mesh = _mesh(part, data, images, positions, pixels)
    tree = mesh.materials[0].node_tree
    return mesh, tree, tree.nodes['Principled BSDF'].inputs


def read(layer):
    result = np.empty((len(layer.uv),2), np.float32)
    layer.uv.foreach_get('vector', result.ravel())
    return result


# Avoid all new shading work on optics, props, hair, and legacy clips.
for fixture in [spec('Surface', 'Globe.L'), spec('HairCommon','HairCommon plain'),
                spec('Surface','Lower teeth'), spec('SkinL','Android handset'),
                spec('', 'Shade', character=False), spec('Surface','Tongue')]:
    _, tree, inputs = build(fixture)
    assert not inputs['Normal'].is_linked
assert not images
legacy, tree, inputs = build(spec('Top','Top plain'), pixels=None)
assert 'filmRest' in legacy.attributes and not images
assert tree.nodes.get('Noise Texture')

# Skin and two textile patterns use independent height maps. All meshes
# reuse the textures, and a folded panel retains its opening geometry UVs.
for layer, label, kind in [('Surface','Surface plain','pores'), ('SkinL','SkinL plain','pores'),
                           ('Arms','Arms plain','pores'), ('Pullover','Pullover plain','weave'),
                           ('Foundation','Ivory jersey','weave'), ('Tee','Tee plain','weave'),
                           ('Cargo','Cargo plain','twill'), ('Denim','Denim plain','twill')]:
    part = dict(spec(layer,label), rest=[0,xyz.nbytes])
    mesh, tree, inputs = build(part, np.zeros_like(xyz), data=xyz.tobytes())
    original = read(mesh.uv_layers['Relief'])
    assert np.ptp(original[:,0])>.25 and np.ptp(original[:,1])>.2
    mesh.vertices.foreach_set('co', xyz.ravel())
    mesh.update()
    np.testing.assert_equal(original, read(mesh.uv_layers['Relief']))
    assert not inputs['Base Color'].is_linked
    bump = inputs['Normal'].links[0].from_node
    assert bump.type=='BUMP'
    assert bump.inputs['Strength'].links[0].from_node.clamp
    tile = bump.inputs['Height'].links[0].from_node
    assert tile.image==images['height',kind] and tile.extension=='REPEAT'
    assert tile.image.colorspace_settings.name=='Non-Color'
    assert tile.inputs['Vector'].links[0].from_node.uv_map=='Relief'
assert len(images)==3
tiles = [np.array(tile.pixels[:])[::4] for tile in images.values()]
assert all(np.ptp(tile)>.4 for tile in tiles)
assert np.abs(tiles[1]-tiles[2]).mean()>.05

# Existing face texture coordinates remain available to the dye/colour
# layer. The separate height path respects original wetness landmarks.
images[1] = bpy.data.images.new('face.png', width=4, height=4), True
face=spec('Surface','Silk face.png',map=1)
face['uv']=[0,uv.nbytes]
mesh, tree, inputs = build(face,data=uv.tobytes())
assert mesh.uv_layers.active.name=='UVMap' and mesh.uv_layers[0].active_render
np.testing.assert_allclose(read(mesh.uv_layers[0]),uv)
assert inputs['Base Color'].links[0].from_node.image==images[1][0]
wet = _material(face,mesh,images,True,'pores',.0004)
inputs=wet.node_tree.nodes['Principled BSDF'].inputs
bump=inputs['Normal'].links[0].from_node
mask=bump.inputs['Strength'].links[0].from_node
assert mask.inputs['Value'].links[0].from_node.attribute_name=='wetness'
assert mask.inputs['To Max'].default_value==0 and mask.clamp
print('Surface relief, masks, metric projection, scene caching and replay verified')
