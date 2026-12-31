"""Build a private Cycles scene directly from the live renderer's triangle stream.

Runs inside a dedicated background Blender process. World coordinates stay in
the room's Y-up basis. Both Three cameras and Blender cameras look along -Z,
with local +Y up. No position, room color or joint values are inferred from RGB.
"""

import hashlib
import json
import math
from pathlib import Path
import struct
import tempfile
import time

import bpy
import numpy as np
from mathutils import Matrix, Vector


def _matrix(values):
    a = np.asarray(values, dtype=np.float32).reshape(4, 4).T
    if not np.isfinite(a).all() or not np.allclose(a[3], (0, 0, 0, 1)):
        raise ValueError("Invalid transform")
    return Matrix(a.tolist())


def _block(data, location):
    start, length = location
    if (type(start) is not int or type(length) is not int or start < 0
            or length <= 0 or start + length > len(data)):
        raise ValueError("Invalid frame buffer range")
    return data[start:start + length]


def _array(data, location, width=3, indices=False):
    array = np.frombuffer(_block(data, location), dtype='<i4' if indices else '<f4')
    if not indices and not np.isfinite(array).all():
        raise ValueError("Nonfinite vertex data")
    return np.require(array.reshape(-1, width), requirements=['C', 'A'])


def _textures(specs, data, folder):
    images = {}
    packed = {}
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        for i, spec in enumerate(specs):
            raw = bytes(_block(data, spec['data']))
            if (not raw.startswith(b'\x89PNG\r\n\x1a\n') or len(raw) < 24
                    or max(struct.unpack_from('>II', raw, 16)) > 8192):
                raise ValueError("Invalid PNG texture")
            # Texture IDs are packet-local and may change on workshop rebuilds.
            # A repeated encoded image can share storage even with different UVs.
            digest = hashlib.sha256(raw).digest()
            if digest in packed:
                images[spec['id']] = (packed[digest], spec['flipY'])
                continue
            # Blender needs a path hint for encoded image data. Pack a copy
            # immediately so later frames need no prior frame's files.
            name = Path(tmp) / ('tex%d.png' % i)
            name.write_bytes(raw)
            image = bpy.data.images.load(str(name), check_existing=False)
            image.pack()
            image.colorspace_settings.name = 'sRGB'
            packed[digest] = image
            images[spec['id']] = (image, spec['flipY'])
    return images


_LIDS = ([33,246,161,160,159,158,157,173,133,155,154,153,145,144,163,7],
         [362,398,384,385,386,387,388,466,263,249,390,373,374,380,381,382])
_LIPS = [61,185,40,39,37,0,267,269,270,409,291,375,321,405,314,17,84,181,91,146]


def _contour(uv, indices, feather=0.):
    """Coverage inside a landmark loop, feathered toward its interior."""
    x, y = uv.T
    inside = np.zeros(len(uv), bool)
    distance2 = np.full(len(uv), np.inf, dtype=np.float32)
    x0, y0 = uv[indices[-1]]
    for i in indices:
        x1, y1 = uv[i]
        dx, dy = x1-x0, y1-y0
        if dy != 0:
            inside ^= ((y0 > y) != (y1 > y)) & (x < dx*(y-y0)/dy+x0)
        if feather and dx*dx+dy*dy > 1.e-14:
            t = np.clip(((x-x0)*dx+(y-y0)*dy)/(dx*dx+dy*dy), 0., 1.)
            distance2 = np.minimum(distance2, (x-x0-t*dx)**2+(y-y0-t*dy)**2)
        x0, y0 = x1, y1
    if not feather:
        return inside
    amount = np.clip(np.sqrt(distance2)/feather, 0., 1.)
    return inside * amount**2 * (3.-2.*amount)


def _field(mesh, name, values):
    field = mesh.attributes.new(name, 'FLOAT', 'POINT')
    field.data.foreach_set('value', np.ascontiguousarray(values, np.float32))


def _moisture(mesh, uv, lip_amount=None):
    """Interpolated clearcoat on the actual lid and lip outlines of Portrait."""
    # Only this facial topology has the landmark layout. Other meshes keep
    # their authored base textures without any landmark assumptions.
    if len(uv) not in (7257, 13882):
        return False
    lids = _contour(uv, _LIDS[0]) | _contour(uv, _LIDS[1])
    span = np.linalg.norm(uv[291]-uv[61])
    if lip_amount is None or span <= 1.e-6:
        values = np.where(lids, .64, 0.)
        values[_contour(uv, _LIPS)] = .18
        _field(mesh, 'wetness', values)
        return True
    # Use original, unflipped face UVs. The mouth lining, teeth and tongue
    # have separate geometry. The outer loop includes the moving lip rim.
    lip = _contour(uv, _LIPS, .029*span)
    axis = uv[17]-uv[0]
    lower = np.clip(((uv-uv[0]) @ axis)/max(float(axis @ axis), 1.e-10), 0., 1.)
    def patch(index, width, height):
        u, v = ((uv-uv[index])/span).T
        return np.exp(-((u/width)**2 + (v/height)**2))
    # A more reflective forehead and nose, softer cheeks, and a wet coat
    # distinct from the colour of the applied cosmetics.
    oil = np.maximum.reduce([patch(10,.62,.42),patch(168,.21,.56),patch(4,.29,.28)])
    wet = np.maximum(.64*lids, lip*(.35+.48*lip_amount)*(.84+.16*lower))
    _field(mesh, 'wetness', wet)
    _field(mesh, 'skinRoughness', .51-.113*oil-.195*lip-.18*lids)
    _field(mesh, 'filmRoughness', .25-.17*lids-lip*(.098+.055*lip_amount+.017*lower))
    _field(mesh, 'skinDiffusion', .35+.10*patch(4,.32,.29)+.09*lip-.07*oil)
    return True


def _thin_scatter(tree, shader, color, pigment, weight):
    """Transmit a little warm diffuse light at thin tissue, never camera rays."""
    new, link = tree.nodes.new, tree.links.new
    tint = new('ShaderNodeMixRGB')
    tint.blend_type = 'MULTIPLY'
    tint.inputs[0].default_value = 1.
    tint.inputs[1].default_value = color
    if pigment is not None:
        link(pigment, tint.inputs[1])
    tint.inputs[2].default_value = (1., .35, .17, 1.)
    back = new('ShaderNodeBsdfTranslucent')
    link(tint.outputs[0], back.inputs['Color'])
    mix = new('ShaderNodeMixShader')
    mix.inputs[0].default_value = weight
    link(shader.outputs[0], mix.inputs[1])
    link(back.outputs[0], mix.inputs[2])
    link(mix.outputs[0], tree.nodes.get('Material Output').inputs['Surface'])


def _strand_uv(mesh, indices):
    """Align the anisotropic lobe with the deformed Portrait hair ribbons."""
    # Each quad has two triangles. Its vertices, sorted by their index,
    # are a,b on one cross section and c,d on the next. Check every pair
    # before inferring a direction. Other topologies keep their own shading.
    if len(indices) % 6:
        return
    strips = indices.reshape(-1, 6)
    a, b, c = np.sort(strips[:, :3], axis=1).T
    e, f, d = np.sort(strips[:, 3:], axis=1).T
    if not np.all((a+1 == b) & (b == e) & (b < c) & (c == f) & (c+1 == d)):
        return
    uv = np.empty((*strips.shape, 2), np.float32)
    uv[..., 0] = strips >= c[:, None]
    uv[..., 1] = (strips == b[:, None]) | (strips == d[:, None])
    layer = mesh.uv_layers.new(name='Strand', do_init=False)
    layer.uv.foreach_set('vector', uv.ravel())


# Millimetre-scale repeat cells. The tile is shared by every material of its
# kind throughout a shot. Only the shading normal changes, never silhouettes.
# (cell pitch in metres, relief depth in metres, strength)
_FINISH = {'pores': (.00072, .000049, .61),
           'weave': (.00105, .000135, .58),
           'twill': (.00125, .00019, .64)}
_CELLS = 32


def _finish_kind(m):
    if not m['character'] or m['unlit'] or m['mirror']:
        return None
    name = m['name']
    if name.startswith(('Globe.', 'Upper waterline.', 'Lower waterline.', 'Upper lashes.',
                        'Lower lashes.', 'Lash line.', 'Android handset')) or name in (
            'Upper teeth','Lower teeth','Upper gum','Lower gum','Tongue','Mouth lining'):
        return None
    layer = (m.get('system') or name).lower().split(' ')[0]
    if name == 'Ivory jersey':
        return 'weave'
    if layer in ('denim', 'cargo', 'darkpants'):
        return 'twill'
    if layer in ('jersey', 'top', 'band', 'trousers', 'shorts', 'base', 'lime',
                 'pullover', 'berrytop', 'tee', 'ivory', 'sport', 'swim', 'lace'):
        return 'weave'
    if layer.startswith(('surface', 'skin', 'covered', 'arms', 'foundation')):
        return 'pores'
    return None


def _height_tile(kind, images):
    key = ('height', kind)
    if key in images:
        return images[key]
    size = 256
    y, x = (np.indices((size, size), dtype=np.float32)+.5)*(_CELLS/size)
    rng = np.random.default_rng(217)
    if kind == 'pores':
        # Irregular shallow pits with a slight raised rim. Keep every pit
        # inside its cell for seamless wrap and vary its size and depth.
        cx, cy, width, depth = rng.random((4, _CELLS, _CELLS), dtype=np.float32)
        i, j = y.astype(int), x.astype(int)
        dx = x % 1 - .5 + (cx[i,j]-.5)*.50
        dy = y % 1 - .5 + (cy[i,j]-.5)*.50
        radius = (dx*dx+1.2*dy*dy)/(.105+.075*width[i,j])**2
        relief = .66 + (.15*np.exp(-.65*radius)-.80*np.exp(-1.85*radius))*(.54+.46*depth[i,j])
        relief += .035*np.sin(np.pi*(x+y*.5)) + .025*np.cos(np.pi*(y-x*.25))
    else:
        # Alternate which rounded yarn passes over the other. Denim uses
        # three over, one under with a one-thread offset on successive rows.
        a, b = np.sin(np.pi*x)**2, np.sin(np.pi*y)**2
        if kind == 'twill':
            over = (np.floor(x)-np.floor(y)) % 4 != 0
        else:
            over = (np.floor(x)+np.floor(y)) % 2 == 0
        relief = .10 + .49*np.maximum(a,b) + .27*np.where(over,a,b)
        relief += .045*np.sin(np.pi*(4*x+y))*a + .045*np.sin(np.pi*(4*y-x))*b
    image = bpy.data.images.new('Microrelief • '+kind, width=size, height=size, alpha=False)
    image.colorspace_settings.name = 'Non-Color'
    rgba = np.ones((size, size, 4), np.float32)
    rgba[:, :, :3] = np.clip(relief, 0, 1)[:, :, None]
    image.pixels.foreach_set(rgba.ravel())
    image.update()
    images[key] = image
    return image


def _finish_uv(mesh, spec, data, xyz, indices, kind):
    # Bind metric coordinates to face corners once. A hidden pattern triangle
    # can be collapsed to a point at the shutter and open later in a video.
    rest = _array(data, spec['rest']) if 'rest' in spec else xyz
    if len(rest) != len(xyz):
        raise ValueError("Wrong rest positions for surface relief")
    matrix = np.asarray(spec['matrix'], np.float32).reshape(4, 4)
    points = rest * np.linalg.norm(matrix[:3,:3], axis=1)
    corners = points[indices].reshape(-1, 3, 3)
    normals = np.cross(corners[:,1]-corners[:,0], corners[:,2]-corners[:,0])
    # Keep the face and lace UV seams. Estimate metres per UV unit from
    # physical and UV area, leaving the existing colour map untouched.
    if mesh.uv_layers:
        uv = np.empty((len(indices), 2), np.float32)
        mesh.uv_layers[0].uv.foreach_get('vector', uv.ravel())
        p = uv.reshape(-1, 3, 2)
        a, b = p[:,1]-p[:,0], p[:,2]-p[:,0]
        area = np.abs(a[:,0]*b[:,1] - a[:,1]*b[:,0]).sum()
        if area>1.e-8:
            uv *= math.sqrt(np.linalg.norm(normals,axis=1).sum()/area)
        else:
            uv = None
    else:
        uv = None
    if uv is None:
        # Many authored garments have only vertex colours. Project along
        # each triangle's dominant rest axis, keeping the warp vertical on
        # both front and side panels. Coordinates follow the cloth thereafter.
        axis = np.abs(normals).argmax(axis=1)[:,None]
        u = np.where(axis == 0, corners[:,:,2], corners[:,:,0])
        v = np.where(axis == 1, corners[:,:,2], corners[:,:,1])
        uv = np.stack((u,v), axis=-1)
    uv /= _CELLS*_FINISH[kind][0]
    layer = mesh.uv_layers.new(name='Relief', do_init=False)
    layer.uv.foreach_set('vector', uv.ravel())
    mesh.uv_layers.active_index = 0
    mesh.uv_layers[0].active_render = True


def _relief(tree, inputs, images, kind, pixel_angle, wetness):
    new, link = tree.nodes.new, tree.links.new
    pitch, depth, strength = _FINISH[kind]
    uv = new('ShaderNodeUVMap')
    uv.uv_map = 'Relief'
    height = new('ShaderNodeTexImage')
    height.image = _height_tile(kind, images)
    height.interpolation = 'Linear'
    height.extension = 'REPEAT'
    link(uv.outputs['UV'], height.inputs['Vector'])
    # Ease out subpixel relief instead of letting it sparkle during motion.
    fade = new('ShaderNodeMapRange')
    fade['filmPitch'] = pitch
    fade.inputs['From Min'].default_value = .32*pitch/pixel_angle
    fade.inputs['From Max'].default_value = 1.15*pitch/pixel_angle
    fade.inputs['To Min'].default_value = strength
    fade.inputs['To Max'].default_value = 0
    fade.clamp = True
    link(new('ShaderNodeCameraData').outputs['View Distance'], fade.inputs['Value'])
    weight = fade.outputs['Result']
    if wetness is not None:
        mask = new('ShaderNodeMapRange')
        mask.inputs['From Max'].default_value = .18
        mask.inputs['To Max'].default_value = 0
        mask.clamp = True
        link(wetness, mask.inputs['Value'])
        link(weight, mask.inputs['To Min'])
        weight = mask.outputs['Result']
    bump = new('ShaderNodeBump')
    bump.inputs['Distance'].default_value = depth
    link(weight, bump.inputs['Strength'])
    link(height.outputs['Color'], bump.inputs['Height'])
    link(bump.outputs['Normal'], inputs['Normal'])


HAIR_OPTICS_PROFILE = "strand-response-v1"
HAIR_PIGMENT_PROFILE = "strand-response-v2"
# Measured source materials of the enrolled light-blonde portrait. The asset
# has no named colour palette or dye control; its glTF COLOR_0 is baked linear
# pigment. Content fingerprints identify the exact pigment fields across the
# resident's face/wardrobe/style versions, without recolouring another avatar
# or a different authored dye.  The braid's three named Hair tie ranges are
# not hair (verified glTF extras/ranges); leave their colours unchanged.
# Optical-density factors lighten the actual reflecting material, not pixels,
# keeping variation, darker roots, strand geometry and genuine shadows.
HAIR_PIGMENT_CALIBRATION = {
    "fc844e0729aa196f3aec667ae9ff2f85f900890ea813a64eb396711988b3a334": ("HairCommon", (.08,.19,.32), ()),
    "9d2194209af476fad15cce2e272ef57ace78bc77645315aa490051576f58aa7f": ("HairLoose", (.08,.19,.32), ()),
    "70cd47fed28c3ddd213447f7b76e5130e629e3818e5c262dafbe8e8ed298ddb8": ("HairBraid", (.08,.19,.32), ((44256,44760),)),
    "9e2df512e77e80a499d04e49be3d51572c3613a9e2e77d02194fe3d2d7dc6f0b": ("HairCommon", (.08,.19,.32), ()),
}


def _pigment_calibration(spec,data,profile):
    m=spec["material"]
    if profile!=HAIR_PIGMENT_PROFILE or not m.get("character") or not m.get("system","").startswith("Hair") or "color" not in spec:return None
    start,size=spec["color"]
    key=hashlib.sha256(data[start:start+size]).hexdigest()
    record=HAIR_PIGMENT_CALIBRATION.get(key)
    if record is None or record[0]!=m["system"]:return None
    return record[1:]


def _pigment_response(colors, calibration, *, accessory=True):
    exponent,exclude=calibration
    colors=np.asarray(colors,dtype=np.float32)
    if not np.isfinite(colors).all() or np.any(colors<0) or np.any(colors>1):
        raise ValueError("Hair pigment must be linear reflectance in [0,1]")
    calibrated=colors.copy()
    calibrated[:,:3]=np.power(colors[:,:3],np.asarray(exponent,dtype=np.float32))
    if accessory:
        for start,end in exclude:
            if not 0<=start<end<=len(colors):raise ValueError("Hair pigment accessory range differs")
            calibrated[start:end]=colors[start:end]
    return calibrated


def _hair_optics(spec,data,vertices,profile):
    """Read authored relative light response separately from linear pigment."""
    optics=spec.get("hairOptics")
    if profile not in (HAIR_OPTICS_PROFILE,HAIR_PIGMENT_PROFILE) or optics is None:return None
    if optics.get("profile")!=HAIR_OPTICS_PROFILE:raise ValueError("Captured hair optical profile differs")
    gain=_array(data,optics["gain"],width=1).ravel()
    mask=_array(data,optics["mask"],width=1).ravel()
    if len(gain)!=vertices or len(mask)!=vertices or not np.isfinite(gain).all() or np.any(gain<1) or not np.isin(mask,(0.,1.)).all():
        raise ValueError("Invalid captured hair optical response")
    return gain,mask


def _hair_reflectance(tree, base, color):
    """Scale in scene-linear space, preserving relative RGB ratios and
    physical reflectance <=1. Never reinterpret linear glTF colors as sRGB."""
    new,link=tree.nodes.new,tree.links.new
    if base is None:
        shade=new("ShaderNodeRGB");shade.outputs["Color"].default_value=color;base=shade.outputs["Color"]
    gain=new("ShaderNodeAttribute");gain.attribute_name="filmHairGain"
    sep=new("ShaderNodeSeparateColor");link(base,sep.inputs[0])
    maximum=new("ShaderNodeMath");maximum.operation="MAXIMUM";link(sep.outputs[0],maximum.inputs[0]);link(sep.outputs[1],maximum.inputs[1])
    peak=new("ShaderNodeMath");peak.operation="MAXIMUM";link(maximum.outputs[0],peak.inputs[0]);link(sep.outputs[2],peak.inputs[1])
    eps=new("ShaderNodeMath");eps.operation="MAXIMUM";link(peak.outputs[0],eps.inputs[0]);eps.inputs[1].default_value=1e-6
    bound=new("ShaderNodeMath");bound.operation="DIVIDE";bound.inputs[0].default_value=1.;link(eps.outputs[0],bound.inputs[1])
    scale=new("ShaderNodeMath");scale.operation="MINIMUM";link(gain.outputs["Fac"],scale.inputs[0]);link(bound.outputs[0],scale.inputs[1])
    result=new("ShaderNodeVectorMath");result.operation="SCALE";link(base,result.inputs[0]);link(scale.outputs[0],result.inputs["Scale"])
    return result.outputs["Vector"]


def _material(spec, mesh, images, wet, kind=None, pixel_angle=None, lip_amount=None):
    m = spec['material']
    label = m['name'] or spec['name']
    portrait = lip_amount is not None
    mat = bpy.data.materials.new(label)
    mat.use_nodes = True
    tree = mat.node_tree
    new, link = tree.nodes.new, tree.links.new
    shader = tree.nodes.get('Principled BSDF')
    inputs = shader.inputs

    def assign(name, value):
        inputs[name].default_value = value

    if m['mirror']:
        assign('Metallic', 1)
        assign('Base Color', (.945, .958, .97, 1))
        assign('Roughness', .012)
        return mat

    color = (*m['color'], 1)
    assign('Metallic', m['metalness'])
    assign('Roughness', m['roughness'])
    assign('Alpha', m['opacity'])
    assign('Base Color', color)
    # Multiply in linear space. Three's vertex color includes the editable
    # room tints, ambient occlusion and makeup from the current pose.
    base = None
    if 'color' in spec:
        vertex = new('ShaderNodeVertexColor')
        vertex.layer_name = 'filmHairPigment' if 'filmHairPigment' in mesh.color_attributes else 'filmColor'
        base = vertex.outputs['Color']
    texture = None
    if m['map'] is not None:
        texture = new('ShaderNodeTexImage')
        texture.image = images[m['map']][0]
        texture.interpolation = 'Linear'
        if base is None:
            base = texture.outputs['Color']
        else:
            mult = new('ShaderNodeMixRGB')
            mult.blend_type = 'MULTIPLY'
            mult.inputs[0].default_value = 1
            link(base, mult.inputs[1])
            link(texture.outputs['Color'], mult.inputs[2])
            base = mult.outputs[0]
    if base and any(x != 1 for x in m['color']):
        mult = new('ShaderNodeMixRGB')
        mult.blend_type = 'MULTIPLY'
        mult.inputs[0].default_value = 1
        mult.inputs[2].default_value = color
        link(base, mult.inputs[1])
        base = mult.outputs[0]

    if "filmHairGain" in mesh.attributes:
        base=_hair_reflectance(tree,base,color)
    # Alpha in a glTF base map can be unused data. Apply it only for
    # authored blending/cutouts or the translucent sky overlay.
    cutoff = m.get('alphaTest', 0)
    if texture and (m.get('transparent', m['unlit']) or cutoff > 0):
        opacity = new('ShaderNodeMath')
        opacity.operation = 'MULTIPLY'
        opacity.inputs[1].default_value = m['opacity']
        link(texture.outputs['Alpha'], opacity.inputs[0])
        alpha = opacity.outputs[0]
        if cutoff > 0:
            reject = new('ShaderNodeMath')
            reject.operation = 'LESS_THAN'
            reject.inputs[1].default_value = cutoff
            link(alpha, reject.inputs[0])
            accept = new('ShaderNodeMath')
            accept.operation = 'SUBTRACT'
            accept.inputs[0].default_value = 1
            link(reject.outputs[0], accept.inputs[1])
            alpha = accept.outputs[0]
        link(alpha, inputs['Alpha'])

    if m['unlit']:
        # Window planes: the sky is a luminous backdrop, the night sky's
        # transparent texels must reveal the landscape behind it.
        assign('Base Color', (0, 0, 0, 1))
        assign('Specular IOR Level', 0)
        assign('Emission Color', color)
        assign('Emission Strength', 2 if texture else .6)
        if base:
            link(base, inputs['Emission Color'])
        return mat

    if base:
        link(base, inputs['Base Color'])
    if max(m['emissive']) > 0:
        assign('Emission Color', (*m['emissive'], 1))
        assign('Emission Strength', 1)
        if portrait and label == 'Ring diffuser':
            # The spot supplies diffuse illumination. Recover the small LED
            # emitter's radiance on specular paths without a second fill light.
            gain = new('ShaderNodeMath')
            gain.operation = 'MULTIPLY_ADD'
            gain.inputs[1].default_value = 11.
            gain.inputs[2].default_value = 1.
            link(new('ShaderNodeLightPath').outputs['Is Glossy Ray'], gain.inputs[0])
            link(gain.outputs[0], inputs['Emission Strength'])
    if label == 'Wardrobe glass':
        # The sliding pane has thickness. Replace the preview's alpha blend
        # with a dielectric interface and retain the original subtle tint.
        assign('Alpha', 1)
        assign('IOR', 1.51)
        assign('Transmission Weight', 1)
        assign('Roughness', .07)
        assign('Base Color', (*[1-(1-v)*m['opacity'] for v in m['color']], 1))
        return mat
    if label == 'Floorboards':
        assign('Coat Weight', .24)
        assign('Coat Roughness', .33)
        assign('Coat IOR', 1.47)
        return mat
    if label != 'Rug' and (not m['character'] or 'Android handset' in spec['name'] or label == 'Android handset'):
        return mat

    layer = (m.get('system') or label).lower()
    # Silk splits out the oral cavity, eyes, lids and enamel. Keep their
    # vertex tint and authored smooth surfaces out of the woven-cloth finish.
    if label == 'Ivory jersey':
        layer = 'jersey'
    if portrait and label.startswith(('Globe.', 'Upper waterline.', 'Lower waterline.')):
        # A smooth curved tear film produces real reflections of the room.
        # Keep the iris, pupil, sclera and lid pigment below it opaque.
        globe = label.startswith('Globe.')
        assign('IOR', 1.376)
        assign('Specular IOR Level', .16 if globe else .28)
        assign('Roughness', .32 if globe else .39)
        assign('Coat IOR', 1.336)
        assign('Coat Weight', 1. if globe else .78)
        assign('Coat Roughness', .035 if globe else .094)
        return mat
    if label.startswith(('Globe.', 'Upper waterline.', 'Lower waterline.')):
        assign('IOR', 1.376)
        assign('Roughness', .16)
        assign('Coat Weight', .6)
        assign('Coat Roughness', .08)
        return mat
    if label.startswith(('Upper lashes.', 'Lower lashes.', 'Lash line.')):
        assign('Roughness', .46)
        return mat
    if label in ('Upper teeth','Lower teeth','Upper gum','Lower gum','Tongue','Mouth lining'):
        enamel = label.endswith('teeth')
        assign('IOR', 1.54 if enamel else 1.4)
        assign('Roughness', .29 if enamel else .42)
        assign('Subsurface Weight', .1 if enamel else .2)
        assign('Subsurface Scale', .00055 if enamel else .0012)
        shader.subsurface_method = 'BURLEY'
        assign('Coat Weight', .24)
        assign('Coat Roughness', .18)
        return mat
    if layer.startswith('hair'):
        assign('Roughness', .43)
        if 'Strand' in mesh.uv_layers:
            tangent = new('ShaderNodeTangent')
            tangent.direction_type = 'UV_MAP'
            tangent.uv_map = 'Strand'
            link(tangent.outputs['Tangent'], inputs['Tangent'])
            assign('Anisotropic', .52)
        assign('Sheen Weight', .12)
        assign('Sheen Roughness', .56)
        if "filmHairMask" in mesh.attributes:
            # The authored fibre shader contains a small warm-rim transmission
            # response (.057). Use actual ray translucency, not a baked color
            # or light-facing emissive outline. Non-fibre ties stay unchanged.
            mask=new("ShaderNodeAttribute");mask.attribute_name="filmHairMask"
            weight=new("ShaderNodeMath");weight.operation="MULTIPLY";weight.inputs[1].default_value=.057
            link(mask.outputs["Fac"],weight.inputs[0])
            scatter=new("ShaderNodeBsdfTranslucent")
            if base:link(base,scatter.inputs["Color"])
            else:scatter.inputs["Color"].default_value=color
            surface=tree.nodes["Material Output"].inputs["Surface"]
            original=surface.links[0].from_socket
            mix=new("ShaderNodeMixShader");link(weight.outputs[0],mix.inputs[0])
            link(original,mix.inputs[1]);link(scatter.outputs[0],mix.inputs[2]);link(mix.outputs[0],surface)
        return mat
    moisture = None
    if layer.startswith(('surface', 'skin', 'covered', 'arms', 'foundation')):
        assign('Roughness', .51)
        assign('IOR', 1.42)
        if portrait:
            # Red spreads farther than blue. Keep the pigment and pore
            # normals on the surface, with no self-emission or alpha fade.
            ears = spec['name'].endswith('/Surface_Head')
            fingers = spec['name'].endswith(('/Surface_HandL', '/Surface_HandR'))
            assign('Subsurface Weight', .44 if ears else .32)
            assign('Subsurface Radius', (1., .43, .22))
            assign('Subsurface Scale', .0023 if ears else .00185)
            if ears or fingers:
                _thin_scatter(tree, shader, color, base, .115 if ears else .035)
        else:
            assign('Subsurface Weight', .18)
            assign('Subsurface Radius', (1., .49, .27))
            assign('Subsurface Scale', .0016)
        # Diffusion on the narrow facial patch avoids random walks into
        # unrelated shell layers where the character mesh is open.
        shader.subsurface_method = 'BURLEY'
        if wet:
            mask = new('ShaderNodeAttribute')
            mask.attribute_name = 'wetness'
            moisture = mask.outputs['Fac']
            link(mask.outputs['Fac'], inputs['Coat Weight'])
            if portrait and 'skinRoughness' in mesh.attributes:
                assign('Coat IOR', 1.43)
                for name, socket in [('skinRoughness','Roughness'),
                                     ('filmRoughness','Coat Roughness'),
                                     ('skinDiffusion','Subsurface Weight')]:
                    attr = new('ShaderNodeAttribute')
                    attr.attribute_name = name
                    link(attr.outputs['Fac'], inputs[socket])
            else:
                assign('Coat Roughness', .16)
                assign('Coat IOR', 1.36)
                surface = new('ShaderNodeMapRange')
                surface.inputs['From Max'].default_value = .64
                surface.inputs['To Min'].default_value = .51
                surface.inputs['To Max'].default_value = .25
                link(mask.outputs['Fac'], surface.inputs['Value'])
                link(surface.outputs['Result'], inputs['Roughness'])
        scale, strength, depth = 380., .14, .000035
    elif label == 'Rug':
        assign('Sheen Weight', .33)
        assign('Sheen Roughness', .82)
        assign('Roughness', .88)
        scale, strength, depth = 540., .35, .001
    else:
        assign('Sheen Weight', .24)
        assign('Sheen Roughness', .68)
        scale, strength, depth = 265., .23, .00011
    if kind:
        _relief(tree, inputs, images, kind, pixel_angle, moisture)
        return mat
    # Anchor the finish in rest coordinates to prevent texture swimming.
    coord = new('ShaderNodeTexCoord')
    noise = new('ShaderNodeTexNoise')
    noise.inputs['Scale'].default_value = scale
    noise.inputs['Detail'].default_value = 1.8
    if mesh.uv_layers:
        link(coord.outputs['UV'], noise.inputs['Vector'])
    else:
        anchor = new('ShaderNodeAttribute')
        anchor.attribute_name = 'filmRest'
        link(anchor.outputs['Vector'], noise.inputs['Vector'])
    bump = new('ShaderNodeBump')
    bump.inputs['Strength'].default_value = strength
    bump.inputs['Distance'].default_value = depth
    link(noise.outputs['Fac'], bump.inputs['Height'])
    link(bump.outputs['Normal'], inputs['Normal'])
    return mat



def _view_sidedness(mat, side):
    # Old recorded packets did not specify sidedness. Preserve their original
    # shading; never guess which surfaces were single-sided.
    if side not in ('front', 'back'):
        return mat
    tree = mat.node_tree
    new, link = tree.nodes.new, tree.links.new
    surface = tree.nodes.get('Material Output').inputs['Surface']
    original = surface.links[0].from_socket
    backface = new('ShaderNodeNewGeometry').outputs['Backfacing']
    # Primary and reflected views follow authored face visibility. Other
    # paths keep the physical shading and shadowing of the original scene.
    rays = new('ShaderNodeLightPath').outputs
    view = new('ShaderNodeMath')
    view.operation = 'MAXIMUM'
    link(rays['Is Camera Ray'], view.inputs[0])
    link(rays['Is Glossy Ray'], view.inputs[1])
    culled = backface
    if side == 'back':
        invert = new('ShaderNodeMath')
        invert.operation = 'SUBTRACT'
        invert.inputs[0].default_value = 1
        link(backface, invert.inputs[1])
        culled = invert.outputs[0]
    mask = new('ShaderNodeMath')
    mask.operation = 'MULTIPLY'
    link(view.outputs[0], mask.inputs[0])
    link(culled, mask.inputs[1])
    mix = new('ShaderNodeMixShader')
    link(mask.outputs[0], mix.inputs[0])
    link(original, mix.inputs[1])
    link(new('ShaderNodeBsdfTransparent').outputs[0], mix.inputs[2])
    link(mix.outputs[0], surface)
    return mat


def _mesh(spec, data, images, xyz, pixel_angle=None, lip_amount=None, hair_optics_profile=None,
          pigment_calibration=None, materials=None):
    mesh = bpy.data.meshes.new(spec['name'] or 'Part')
    indices = (_array(data, spec['index'], indices=True).ravel() if 'index' in spec
               else np.arange(len(xyz), dtype=np.int32))
    if len(indices) % 3 or indices.min() < 0 or indices.max() >= len(xyz):
        raise ValueError("Invalid triangle references")
    mesh.vertices.add(len(xyz))
    mesh.vertices.foreach_set('co', xyz.ravel())
    mesh.loops.add(len(indices))
    mesh.loops.foreach_set('vertex_index', indices)
    mesh.polygons.add(len(indices)//3)
    mesh.polygons.foreach_set('loop_start', np.arange(0, len(indices), 3, dtype=np.int32))
    mesh.polygons.foreach_set('use_smooth', np.ones(len(indices)//3, dtype=bool))
    mesh.update(calc_edges=True)

    if 'color' in spec:
        colors = _array(data, spec['color'])
        rgba = np.ones((len(xyz), 4), np.float32)
        rgba[:, :3] = colors
        attr = mesh.color_attributes.new(name='filmColor', type='FLOAT_COLOR', domain='POINT')
        attr.data.foreach_set('color', rgba.ravel())
        # Keep source material evidence intact; the selected dye response is
        # a separate scene-linear reflectance attribute before native shading.
        if pigment_calibration is not None:
            calibrated=_pigment_response(rgba,pigment_calibration)
            attr=mesh.color_attributes.new(name='filmHairPigment',type='FLOAT_COLOR',domain='POINT')
            attr.data.foreach_set('color',calibrated.ravel())
    optics=_hair_optics(spec,data,len(xyz),hair_optics_profile)
    if optics is not None:
        for name,values in zip(("filmHairGain","filmHairMask"),optics):
            attr=mesh.attributes.new(name=name,type="FLOAT",domain="POINT")
            attr.data.foreach_set("value",values)
    wet = False
    m = spec['material']
    kind = _finish_kind(m) if pixel_angle else None
    if m['map'] is not None:
        uv = _array(data, spec['uv'], width=2).copy()
        if 'face.png' in m['name'] or (m.get('system') == 'Surface' and
                                      spec['name'].endswith('_Expression')):
            wet = _moisture(mesh, uv, lip_amount)
        if not images[m['map']][1]:
            uv[:, 1] = 1 - uv[:, 1]
        layer = mesh.uv_layers.new(name='UVMap', do_init=False)
        layer.uv.foreach_set('vector', uv[indices].ravel())
    elif (m.get('system') or m['name']).lower().startswith('hair'):
        _strand_uv(mesh, indices)
    elif m['character'] and not kind:
        attr = mesh.attributes.new('filmRest', 'FLOAT_VECTOR', 'POINT')
        attr.data.foreach_set('vector', xyz.ravel())
    if kind:
        _finish_uv(mesh, spec, data, xyz, indices, kind)
    # The graph reads finite per-mesh attributes by name. Only share graphs
    # inside this single texture table, including every name-sensitive shader
    # branch, UV layout and attribute choice. Coordinates stay per object.
    if materials is None:
        materials = {}
    signature = (json.dumps(m, sort_keys=True, allow_nan=False),
                 spec['name'] if m['character'] or not m['name'] else None,
                 'color' in spec, 'filmHairPigment' in mesh.color_attributes,
                 'filmHairGain' in mesh.attributes, 'filmHairMask' in mesh.attributes,
                 'skinRoughness' in mesh.attributes, tuple(mesh.uv_layers.keys()),
                 wet, kind, pixel_angle, lip_amount)
    if signature not in materials:
        mat = _material(spec, mesh, images, wet, kind, pixel_angle, lip_amount)
        materials[signature] = _view_sidedness(mat, m.get('side'))
    mesh.materials.append(materials[signature])
    return mesh


def _configure_devices(scene, device):
    mode = device.upper()
    if mode not in ('AUTO', 'METAL', 'CUDA', 'OPTIX', 'CPU'):
        raise ValueError("Expected AUTO, METAL, CUDA, OPTIX or CPU")
    if mode != 'CPU':
        preferences = bpy.context.preferences.addons['cycles'].preferences
        # Preserve existing Mac AUTO. A rented GPU must explicitly acquire
        # the requested GPU, never silently substitute CPU rendering.
        selected = 'METAL' if mode == 'AUTO' else mode
        if selected in {kind[0] for kind in preferences.get_device_types(bpy.context)}:
            preferences.compute_device_type = selected
            preferences.refresh_devices()
            for adapter in preferences.devices:
                adapter.use = adapter.type == selected
            if any(d.use and d.type == selected for d in preferences.devices):
                scene.cycles.device = 'GPU'
                return selected
        if mode != 'AUTO':
            raise RuntimeError("No "+selected+" device available")
    scene.cycles.device = 'CPU'
    return 'CPU'


def _filter_without_oidn(scene):
    """An edge-guided fallback for Blender 4 distributions built without OIDN."""
    layer = scene.view_layers[0]
    layer.use_pass_normal = True
    layer.use_pass_diffuse_color = True
    scene.use_nodes = True
    tree = scene.node_tree
    new, link = tree.nodes.new, tree.links.new
    source = tree.nodes['Render Layers']
    source.scene = scene
    guide = new('CompositorNodeMixRGB')
    guide.blend_type = 'ADD'
    guide.inputs[0].default_value = .16
    link(source.outputs['DiffCol'], guide.inputs[1])
    link(source.outputs['Normal'], guide.inputs[2])
    # The front surface of a mirror has constant normal and reflectance.
    # Include a small contribution from the reflection in the guide.
    blurred = new('CompositorNodeBlur')
    blurred.filter_type = 'GAUSS'
    blurred.size_x = blurred.size_y = 3
    link(source.outputs['Image'], blurred.inputs[0])
    reflect = new('CompositorNodeMixRGB')
    reflect.blend_type = 'ADD'
    reflect.inputs[0].default_value = .12
    link(guide.outputs[0], reflect.inputs[1])
    link(blurred.outputs[0], reflect.inputs[2])
    denoise = new('CompositorNodeBilateralblur')
    denoise.sigma_space = 1.55
    denoise.sigma_color = .135
    denoise.iterations = 1
    link(source.outputs['Image'], denoise.inputs[0])
    link(reflect.outputs[0], denoise.inputs[1])
    link(denoise.outputs[0], tree.nodes['Composite'].inputs[0])


def _unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1.e-10)


def _smooth(x):
    u = np.clip(x, 0., 1.)
    return u*u*(3.-2.*u)


class _Strands:
    """Replay a captured groom on the live solver ribbons, including on resume.

    The room transmits the per-strand recipe once. Each subsequent frame
    reuses its normal ribbon positions, not an additional dense hair mesh.
    Cycles traces actual curves so a reflected view sees the same strands.
    """

    def __init__(self, add, name, recipe, data, vertices, optics=None, pigment_calibration=None):
        points = recipe['points']
        guide = _array(data, recipe['guide'], 4)
        variation = _array(data, recipe['variation'], 4)
        pigment = _array(data, recipe['pigment'], 4)
        if (type(points) is not int or not 3 <= points <= 64 or
                len(guide)*points > 1_000_000 or len(guide) != len(variation)
                or len(guide) != len(pigment)):
            raise ValueError("Invalid strand dimensions")
        start, width, rows, column = guide.T
        if (np.any(guide[:, :3] != np.floor(guide[:, :3])) or np.any(start < 0)
                or np.any(width < 2) or np.any(rows < 2) or np.any(column < 0)
                or np.any(column >= width-1) or np.any(start+width*rows > vertices)):
            raise ValueError("Strand outside its guide")
        radius, phase, offset, tip = variation.T[:, :, None]
        if (np.any(radius <= 0) or np.any(radius > 1) or np.any(abs(offset) > 10)
                or np.any(tip < 0) or np.any(tip >= 1)):
            raise ValueError("Invalid strand dimensions")
        t = np.linspace(0, 1, points, dtype=np.float32)
        # Precompute the transverse interpolation and cubic B-spline basis.
        # A hair may end partway along its parent strip.
        u = t*(1-tip)*(rows[:, None]-1)
        k = np.floor(u)
        h = u-k
        l = 1.-h
        self.weights = (l**3/6, (3*h**3-6*h*h+4)/6,
                        (-3*h**3+3*h*h+3*h+1)/6, h**3/6)
        self.tangents = (-.5*l*l, .5*(3*h*h-4*h),
                         .5*(-3*h*h+2*h+1), .5*h*h)
        self.indices = [(start[:, None] + np.clip(k+j, 0, rows[:, None]-1)
                         *width[:, None] + np.floor(column[:, None])).astype(np.int32)
                        for j in (-1, 0, 1, 2)]
        self.cross = (column-np.floor(column))[:, None, None]
        bend = np.sin(phase+11*t+2.1*np.sin(4.2*t))+.41*np.cos(phase+19*t)
        grow = .0024*_smooth(t/.14)
        self.lift = (grow*offset*(.99+.32*np.sin(10*t+phase)))[..., None]
        self.wave = (grow*bend*(.27+offset*.91))[..., None]
        widths = (.0012*radius*(1-.58*_smooth((t-.77)/.23)) *
                  (1-.55*_smooth((offset-1.4)/3.1)))
        curves = bpy.data.hair_curves.new(name)
        curves.add_curves([points]*len(guide))
        curves.attributes.new('radius', 'FLOAT', 'POINT').data.foreach_set(
            'value', widths.astype(np.float32).ravel())
        color = pigment.copy()
        color[:, 3] = 1
        curves.attributes.new('pigment', 'FLOAT_COLOR', 'CURVE').data.foreach_set(
            'color', color.ravel())
        response="pigment"
        calibrated=_pigment_response(color,pigment_calibration,accessory=False) if pigment_calibration is not None else color.copy()
        if optics is not None:
            # Source pigment24 uses the parent ribbon around 43% along its
            # guide. Sample the same authored relative response at that point.
            gains,_=optics
            row=np.floor(.43*rows).astype(np.int32)
            col=np.floor(column).astype(np.int32)
            idx=(start+row*width+col).astype(np.int32)
            factor=gains[idx]+(gains[idx+1]-gains[idx])*(column-col)
            peak=np.maximum(calibrated[:,:3].max(axis=1),1.e-6)
            calibrated[:,:3]*=np.minimum(factor,1./peak)[:,None]
        if optics is not None or pigment_calibration is not None:
            response="pigmentResponse"
            curves.attributes.new(response,'FLOAT_COLOR','CURVE').data.foreach_set('color',calibrated.ravel())
        material = bpy.data.materials.new(name)
        material.use_nodes = True
        tree = material.node_tree
        tint = tree.nodes.new('ShaderNodeAttribute')
        tint.attribute_name = response
        shader = tree.nodes.new('ShaderNodeBsdfHairPrincipled')
        shader.parametrization = 'COLOR'
        shader.inputs['Roughness'].default_value = .4
        tree.links.new(tint.outputs['Color'], shader.inputs['Color'])
        tree.links.new(shader.outputs[0], tree.nodes['Material Output'].inputs['Surface'])
        curves.materials.append(material)
        self.obj = add(name, curves)

    def update(self, xyz, to_head, world):
        # The radial lift follows the head while bends follow the local
        # tangent of the currently solved locks. Apply the room pose once.
        head = np.asarray(_matrix(to_head), dtype=np.float32)
        p = np.zeros((*self.indices[0].shape, 3), np.float32)
        tangent = np.zeros_like(p)
        for ids, weight, derivative in zip(self.indices, self.weights, self.tangents):
            a = xyz[ids]
            row = a+self.cross*(xyz[ids+1]-a)
            p += weight[..., None]*row
            tangent += derivative[..., None]*row
        local = p @ head[:3, :3].T + head[:3, 3]
        local -= (1., 622., -1.)
        local[..., 1] = np.maximum(local[..., 1], 0.)
        outward = _unit(local @ head[:3, :3])
        lateral = _unit(np.cross(_unit(tangent+1.e-7), outward)+1.e-5)
        p += self.lift*outward + self.wave*lateral
        self.obj.matrix_world = world
        curves = self.obj.data
        curves.attributes['position'].data.foreach_set('vector', p.ravel())
        curves.update_tag()


def _frame_geometry(spec, data, patterns, index):
    """Expand solver vertices in the keyframe's fixed garment corner order."""
    key = spec['id']
    xyz = _array(data, spec['position']) if 'position' in spec else None
    normals = _array(data, spec['normal']) if 'normal' in spec else None
    if normals is not None and (xyz is None or len(normals) != len(xyz)):
        raise ValueError("Invalid normals")
    if 'pattern' in spec:
        count = spec['patternVertices']
        faces = _array(data, spec['pattern'], indices=True)
        if (index or xyz is None or type(count) is not int or not 0 < count < len(xyz)
                or faces.size != len(xyz) or faces.min() < 0 or faces.max() >= count):
            raise ValueError("Invalid garment pattern")
        # Do not retain the entire first packet, which also contains all textures.
        patterns[key] = count, faces.copy()
    if spec.get('compact'):
        if not index or key not in patterns or xyz is None:
            raise ValueError("Missing garment keyframe")
        count, faces = patterns[key]
        if len(xyz) != count:
            raise ValueError("Garment vertex count changed")
        xyz = xyz[faces.ravel()]
        if normals is not None:
            normals = normals[faces.ravel()]
        if 'collapsed' in spec:
            hidden = _array(data, spec['collapsed'], width=1, indices=True).ravel()
            if hidden.min() < 0 or hidden.max() >= len(faces):
                raise ValueError("Invalid hidden garment faces")
            # Degenerate only positions. Preserve normals for reopening seams.
            triangles = xyz.reshape(-1, 3, 3)
            triangles[hidden, 1:] = triangles[hidden, :1]
    return xyz, normals


def _verify_packet(doc, data, proof):
    """Check the bytes actually imported, including on resume after admission."""
    meta = doc.copy()
    source = meta.pop('refinement', None)
    fields = ('version', 'requestId', 'frame', 'sourceFrame', 'capturedAt', 'clock', 'digest', 'status')
    if not isinstance(source, dict) or any(source.get(k) != proof[k] for k in fields):
        raise ValueError("Cycles packet differs from shutter receipt")
    # Identical to capture_proof.admit. The header carries the camera and
    # pose. Its refinement timings can legitimately differ after a restart.
    digest = hashlib.sha256(json.dumps(meta, sort_keys=True, separators=(',', ':'), allow_nan=False).encode())
    digest.update(data)
    if digest.hexdigest() != proof['geometrySha256']:
        raise ValueError("Cycles geometry changed after admission")


class Studio:
    """One scene and one persistent BVH per job, with in-place frame updates."""

    def __init__(self, width, height, samples, device, video=False, legacy=False, lip_amount=None, quality=None, control_projection=None, subject_light_scale=1., hair_optics_profile=None):
        if not bpy.app.background:
            raise RuntimeError("Launch the studio in an independent background process")
        if quality not in (None, 'video', 'photo'):
            raise ValueError("Unknown Cycles quality profile")
        fast_video = video and quality != 'photo'
        if hair_optics_profile not in (None,HAIR_OPTICS_PROFILE,HAIR_PIGMENT_PROFILE):raise ValueError('Unknown hair optical profile')
        self.hair_optics_profile=hair_optics_profile
        self.hair_optics_receivers=0
        self.hair_pigment_receivers=0
        self.subject_light_scale=float(subject_light_scale)
        if not math.isfinite(self.subject_light_scale) or self.subject_light_scale<1.:
            raise ValueError("Invalid added subject-light multiplier")
        self.subject_receivers=None
        self.subject_lights=[]
        self.capture_lights=[]
        self.control_projection=tuple(control_projection) if control_projection is not None else (width,height)
        if len(self.control_projection)!=2 or min(self.control_projection)<=0 or self.control_projection[0]*height!=self.control_projection[1]*width:
            raise ValueError("Invalid original control projection dimensions")
        self.scene = scene = bpy.data.scenes.new('Resident studio')
        scene.render.engine = 'CYCLES'
        self.device = _configure_devices(scene, device)
        scene.render.resolution_x = width
        scene.render.resolution_y = height
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = 'JPEG'
        scene.render.image_settings.color_mode = 'RGB'
        scene.render.image_settings.quality = 97
        scene.render.use_file_extension = False
        scene.render.use_persistent_data = video
        scene.view_settings.view_transform = 'AgX'
        scene.view_settings.look = 'AgX - Medium High Contrast'
        scene.view_settings.exposure = .05
        scene.view_settings.use_white_balance = True
        scene.view_settings.white_balance_temperature = 4600
        scene.view_settings.white_balance_tint = -7
        scene.world = bpy.data.worlds.new('Interior')
        scene.world.color = (.010, .013, .018)
        cycles = scene.cycles
        # Large Cycles tiles can monopolize several GiB of unified memory
        # needed by the live camera. Keep resolution and sampling unchanged.
        if not video and max(width,height)>2048 and hasattr(cycles,'tile_size') and hasattr(cycles,'use_auto_tile'):
            cycles.use_auto_tile = True
            cycles.tile_size = 512
        cycles.samples = samples
        # Save work on long indirect paths. Keep glass and mirror paths,
        # fixed noise seed and normal/albedo-guided denoising for moving shots.
        cycles.max_bounces = (6 if fast_video else 8) if legacy else (5 if fast_video else 6)
        cycles.glossy_bounces = 4 if legacy else (2 if fast_video else 3)
        # The room relies on indirect fill. Further cuts here darken faces.
        cycles.diffuse_bounces = 3 if fast_video else 4
        cycles.transmission_bounces = 3
        cycles.caustics_reflective = cycles.caustics_refractive = False
        cycles.sample_clamp_direct = 7
        cycles.sample_clamp_indirect = 2.6
        cycles.use_animated_seed = False
        cycles.seed = 117
        cycles.use_adaptive_sampling = samples >= (16 if legacy else 8)
        cycles.adaptive_threshold = (.037 if fast_video else .019) if legacy else (.065 if fast_video else .038)
        minimum = (8 if fast_video else 16) if legacy else (4 if fast_video else 8)
        cycles.adaptive_min_samples = min(samples, minimum)
        # Some distributor builds lack OIDN even with Cycles enabled.
        import _cycles
        cycles.use_denoising = bool(getattr(_cycles, 'with_openimagedenoise', True))
        if cycles.use_denoising:
            cycles.denoiser = 'OPENIMAGEDENOISE'
            cycles.denoising_input_passes = 'RGB_ALBEDO_NORMAL'
            cycles.denoising_prefilter = 'FAST' if fast_video and not legacy else 'ACCURATE'
            cycles.denoising_quality = 'HIGH'
        elif (4, 3) <= bpy.app.version[:2] < (4, 5):
            _filter_without_oidn(scene)
        print('Cycles device', self.device, 'OIDN', cycles.use_denoising, flush=True)
        self.objects = {}
        self.legacy = legacy
        self.lip_amount = None if legacy else lip_amount
        self.patterns = {}
        self.grooms = {}
        # Retain fingerprints only. A slice of a memoryview would keep an
        # entire previous packet, including all source textures, alive.
        self.geometry = {}
        self.transforms = {}
        self.head_transforms = {}
        self.view = None
        self.lights = None
        self.pose = None
        self.camera = self._add('Handset', bpy.data.cameras.new('Handset'))
        scene.camera = self.camera
        self.number = -1

    def _add(self, name, data):
        obj = bpy.data.objects.new(name or 'Part', data)
        self.scene.collection.objects.link(obj)
        return obj

    def _light(self, spec):
        # The window is a painted single-sided plane against a solid wall.
        # A rectangular emitter just inside the glazing supplies daylight
        # through its aperture without allowing sunlight through other walls.
        name = spec['name']
        energy = spec['intensity']
        pos = spec['position']
        if spec['type'] == 'PointLight':
            light = bpy.data.lights.new(name, 'POINT')
            light.energy = energy * 4 * math.pi
            light.shadow_soft_size = {'ceiling': .30, 'vanity': .27}.get(name, .11)
            obj = self._add(name, light)
            obj.location = pos
        elif spec['type'] == 'SpotLight':
            # The ring's mesh provides the visible diffuser and catchlights.
            # Keep its soft beam on the same optical axis as the live preview.
            light = bpy.data.lights.new(name, 'SPOT')
            light.energy = energy * 4 * math.pi
            light.shadow_soft_size = .14
            light.spot_size = 2 * spec['angle']
            light.spot_blend = spec['penumbra']
            obj = self._add(name, light)
            obj.location = pos
            obj.rotation_euler = (Vector(spec['target'])-Vector(pos)).to_track_quat('-Z', 'Y').to_euler()
        else:
            light = bpy.data.lights.new(name or 'Bounce', 'AREA')
            light.shape = 'RECTANGLE'
            if name == 'window':
                pos, target = (-2.81, 1.72, 1.22), (0, 1.32, .55)
                light.size, light.size_y, light.energy = 1.88, 1.62, 42 * energy
            elif spec['type'] == 'HemisphereLight':
                pos, target = (0, 2.87, 0), (0, 0, 0)
                light.size, light.size_y, light.energy = 4, 3.7, 15 * energy
            else:
                pos, target = (1., 2.20, 2.30), (0, 1.38, 0)
                light.size, light.size_y, light.energy = 2.8, 1.9, 40 * energy
            obj = self._add(name, light)
            obj.location = pos
            obj.rotation_euler = (Vector(target)-Vector(pos)).to_track_quat('-Z', 'Y').to_euler()
        light.color = spec['color']
        # Imported fixtures supply their own emissive bulb geometry. Hiding
        # the broad photometric proxies from glossy rays prevents a false
        # lamp or rectangular softbox covering the face in mirror captures.
        obj.visible_glossy = False
        self.capture_lights.append(obj)

    def _add_subject_lights(self, receivers):
        """One extra copy of captured emitters, linked only to photographed
        character geometry. The room retains its original lighting, and normal
        ray occlusion, direction, color, reflections and material shaders apply.
        Never use a camera-facing flat fill or screen-space exposure mask."""
        if self.subject_light_scale==1.:return
        if self.subject_receivers is None:
            if not receivers:return
            self.subject_receivers=bpy.data.collections.new("Photographed subject light receivers")
            for obj in receivers:self.subject_receivers.objects.link(obj)
        collection=self.subject_receivers
        for original in self.capture_lights:
            extra=original.copy()
            extra.data=original.data.copy()
            extra.name=original.name+" · subject light"
            extra.data.energy=original.data.energy*(self.subject_light_scale-1.)
            # Native Blender/Cycles light linking; do not make the receiver
            # collection a second scene root or duplicate any geometry.
            extra.light_linking.receiver_collection=collection
            self.scene.collection.objects.link(extra)
            self.subject_lights.append(extra)

    def _lighting(self, lights, front):
        for obj in self.subject_lights + self.capture_lights:
            lamp = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.lights.remove(lamp)
        self.subject_lights.clear()
        self.capture_lights.clear()
        for spec in lights:
            self._light(spec)
        if front:
            # The front display illuminates the subject from just below
            # the lens. Model the luminous panel without importing its UI.
            screen = bpy.data.lights.new('Phone screen', 'AREA')
            screen.shape = 'RECTANGLE'
            screen.size, screen.size_y = .068, .142
            screen.energy = .42
            screen.color = (.82, .91, 1.)
            panel = self._add('Phone screen', screen)
            panel.parent = self.camera
            panel.location = (0, -.068, -.009)
            self.capture_lights.append(panel)

    def _view(self, view):
        self.camera.matrix_world = _matrix(view['matrix'])
        lens = self.camera.data
        lens.sensor_fit = 'VERTICAL'
        lens.sensor_height = 36
        lens.lens = 18 / math.tan(math.radians(view['fov']) / 2)
        lens.clip_start = view['near']
        lens.clip_end = view['far']
        lens.dof.use_dof = True
        lens.dof.focus_distance = view['focus']
        lens.dof.aperture_fstop = 8 if view['focus'] < .6 else 4.5
        lens.dof.aperture_blades = 9

    def apply_frame(self, path, index, *, proof=None):
        """Apply a keyframe or a delta, including when resuming an existing clip."""
        start = time.perf_counter()
        path = Path(path)
        with path.open('rb') as frame:
            size, = struct.unpack('<I', frame.read(4))
            if not 1 <= size <= 4 << 20:
                raise ValueError("Invalid scene header")
            doc = json.loads(frame.read(size))
            if doc['index'] != index or index != self.number + 1:
                raise ValueError("Out-of-order scene frame")
            data = memoryview(frame.read())
        if proof is not None:
            _verify_packet(doc, data, proof)
        stats = self.frame_stats = dict(meshBuilds=0, materialBuilds=0, meshReuses=0,
                                        meshUpdates=0, transformUpdates=0, groomUpdates=0,
                                        pixelReuse=False)
        replacing = bool(index and doc.get('replaceTextiles'))
        if replacing:
            for key in list(self.objects):
                if isinstance(key,str) and key.startswith('workshop-'):
                    ob = self.objects.pop(key)
                    self.geometry.pop(key, None)
                    self.transforms.pop(key, None)
                    self.patterns.pop(key, None)
                    mesh = ob.data
                    bpy.data.objects.remove(ob, do_unlink=True)
                    bpy.data.meshes.remove(mesh)
        if index == 0 or replacing:
            images = _textures(doc['textures'], data, path.parent)
            materials = {}
            pixel_angle = None if self.legacy else (
                2 * math.tan(math.radians(doc['camera']['fov']) / 2) / self.scene.render.resolution_y)
        camera = doc['camera']
        lights = doc.get('lights', self.lights)
        front = camera.get('lens') == 'front'
        relight = self.view is None or self.lights != lights or front != (self.view.get('lens') == 'front')
        if relight:
            self._lighting(lights, front)
        pose = (doc.get('pose'), doc.get('reflectedPoses'))
        self.unchanged = not replacing and self.view == camera and self.pose == pose and not relight
        self.pose = pose
        if self.view != camera:
            self._view(camera)
            if self.view and self.view['fov'] != camera['fov'] and not self.legacy:
                # Filtering of seam/skin relief depends on angular pixel size.
                angle = 2 * math.tan(math.radians(camera['fov']) / 2) / self.scene.render.resolution_y
                for mat in {obj.data.materials[0] for obj in self.objects.values()}:
                    for node in mat.node_tree.nodes:
                        if 'filmPitch' in node:
                            node.inputs['From Min'].default_value = .32 * node['filmPitch'] / angle
                            node.inputs['From Max'].default_value = 1.15 * node['filmPitch'] / angle
        self.view = camera
        self.lights = lights
        receivers=[]
        for spec in doc['meshes']:
            key = spec['id']
            xyz, normals = _frame_geometry(spec, data, self.patterns, index)
            if index == 0 or (replacing and isinstance(key,str) and key.startswith('workshop-')):
                if key in self.objects or xyz is None:
                    raise ValueError("Missing or duplicated mesh")
                pigment_calibration=_pigment_calibration(spec,data,self.hair_optics_profile)
                if pigment_calibration is not None:self.hair_pigment_receivers+=1
                mesh = _mesh(spec, data, images, xyz, pixel_angle, self.lip_amount,
                             self.hair_optics_profile, pigment_calibration, materials)
                stats['meshBuilds'] += 1
                stats['materialBuilds'] = len(materials)
                optics=_hair_optics(spec,data,len(xyz),self.hair_optics_profile)
                if optics is not None:self.hair_optics_receivers+=1
                self.objects[key] = self._add(spec['name'], mesh)
                if 'strands' in spec:
                    self.grooms[key] = _Strands(self._add, spec['name']+' strands',
                                                 spec['strands'], data, len(xyz), optics,pigment_calibration)
                if spec['material'].get('character'):
                    receivers.append(self.objects[key])
                    if key in self.grooms:receivers.append(self.grooms[key].obj)
            obj = self.objects[key]
            # Do not tag an unchanged Blender datablock for synchronization.
            # The persistent Cycles scene can keep its existing acceleration
            # structures while a different camera is evaluated independently.
            groom = self.grooms.get(key)
            if self.transforms.get(key) != spec['matrix']:
                obj.matrix_world = _matrix(spec['matrix'])
                self.transforms[key] = spec['matrix']
                stats['transformUpdates'] += 1
                if groom is not None:
                    groom.obj.matrix_world = obj.matrix_world
            mesh = obj.data
            moved = False
            if xyz is not None:
                if len(mesh.vertices) != len(xyz):
                    raise ValueError("Topology changed during recording")
                # Hash expanded corner order including collapsed faces. A
                # garment reusing the same solver positions may have opened.
                xyz_key = hashlib.sha256(xyz).digest()
                normal_key = hashlib.sha256(normals).digest() if normals is not None else None
                previous = self.geometry.get(key)
                moved = previous is None or xyz_key != previous[0]
                if moved and previous is not None:
                    mesh.vertices.foreach_set('co', xyz.ravel())
                    mesh.update()
                if normals is not None and (moved or normal_key != previous[1]):
                    mesh.normals_split_custom_set_from_vertices(normals)
                self.geometry[key] = (xyz_key, normal_key)
                if previous is not None:
                    stats['meshReuses' if previous == self.geometry[key] else 'meshUpdates'] += 1
            if groom is not None and (moved or spec['toHead'] != self.head_transforms[key]):
                if xyz is None:
                    xyz = np.empty((len(mesh.vertices), 3), dtype=np.float32)
                    mesh.vertices.foreach_get('co', xyz.ravel())
                groom.update(xyz, spec['toHead'], obj.matrix_world)
                self.head_transforms[key] = spec['toHead']
                stats['groomUpdates'] += 1
        if relight:self._add_subject_lights(receivers)
        self.unchanged &= not any(stats[k] for k in ('meshBuilds', 'meshUpdates', 'transformUpdates', 'groomUpdates'))
        stats['importMs'] = (time.perf_counter() - start) * 1000
        self.number = index
        return doc

    def _depth_pass(self,folder):
        # Same Cycles sample and same camera: no separate ray-tracing pass.
        scene=self.scene
        if not hasattr(self,'control_depth_output'):
            scene.view_layers[0].use_pass_z=True
            scene.use_nodes=True
            tree=scene.node_tree
            tree.nodes.clear()
            layers=tree.nodes.new('CompositorNodeRLayers')
            layers.scene=scene
            layers.layer=scene.view_layers[0].name
            composite=tree.nodes.new('CompositorNodeComposite')
            tree.links.new(layers.outputs['Image'],composite.inputs['Image'])
            output=tree.nodes.new('CompositorNodeOutputFile')
            output.format.file_format='OPEN_EXR'
            output.format.color_mode='RGB'
            output.format.color_depth='32'
            output.format.exr_codec='ZIP'
            output.file_slots[0].path='depth-'
            tree.links.new(layers.outputs['Depth'],output.inputs[0])
            self.control_depth_output=output
        self.control_depth_output.base_path=str(Path(folder).resolve())

    def _read_depth_pass(self,folder):
        paths=list(Path(folder).glob('depth-*'))
        if len(paths)!=1 or not paths[0].is_file():raise RuntimeError('Expected exactly one Cycles depth pass')
        path=paths[0]
        if path.suffix!='.exr':path=path.rename(path.with_suffix('.exr'))
        image=bpy.data.images.load(str(path),check_existing=False)
        try:
            width,height=map(int,image.size)
            if (width,height)!=(self.scene.render.resolution_x,self.scene.render.resolution_y):
                raise RuntimeError('Depth pass resolution differs from camera')
            values=np.empty(width*height*4,np.float32)
            image.pixels.foreach_get(values)
            # Blender image buffers are bottom-up; PNG and projected points
            # are top-down, matching the RGB master.
            return values.reshape(height,width,4)[::-1,:,0].copy()
        finally:bpy.data.images.remove(image)

    def _aligned_control_doc(self, doc):
        # A frozen camera's projection scales linearly at identical aspect.
        # Reproject only the already-authored 2D coordinates, retaining world
        # joints, frustum visibility and actual depth at fallback resolution.
        width,height=self.scene.render.resolution_x,self.scene.render.resolution_y
        original=self.control_projection
        if (width,height)==original:return doc
        sx,sy=width/original[0],height/original[1]
        def joints(source):
            result={}
            for name,point in source.items():
                point=dict(point);pixel=point.get('pixel')
                if isinstance(pixel,(tuple,list)) and len(pixel)==2:
                    point['pixel']=[pixel[0]*sx,pixel[1]*sy]
                result[name]=point
            return result
        return dict(doc,pose=joints(doc.get('pose') or {}),
                    reflectedPoses=[dict(r,joints=joints(r['joints'])) for r in doc.get('reflectedPoses') or []])

    def render(self, path, output, index, controls=None, *, proof=None, held=None):
        doc=self.apply_frame(path,index,proof=proof)
        if held and proof and self.unchanged and controls is None:
            # One adjacent verified held exposure. Never reference a future
            # frame, a prior job, or a file left over from before a restart.
            previous, digest = held
            if previous.is_file():
                pixels = previous.read_bytes()
                if hashlib.sha256(pixels).hexdigest() == digest:
                    Path(output).write_bytes(pixels)
                    self.frame_stats.update(pixelReuse=True, traceMs=0.)
                    return
        self.scene.render.filepath = str(Path(output).resolve())
        start = time.perf_counter()
        if controls is None:
            result=bpy.ops.render.render(write_still=True,scene=self.scene.name)
            if 'FINISHED' not in result:raise RuntimeError('Cycles failed to write the frame')
            self.frame_stats['traceMs'] = (time.perf_counter() - start) * 1000
            return
        import capture_control
        with tempfile.TemporaryDirectory(prefix='depth-',dir=Path(output).parent) as temp:
            self._depth_pass(temp)
            result=bpy.ops.render.render(write_still=True,scene=self.scene.name)
            if 'FINISHED' not in result:raise RuntimeError('Cycles failed to write the frame')
            self.frame_stats['traceMs'] = (time.perf_counter() - start) * 1000
            start = time.perf_counter()
            depth=self._read_depth_pass(temp)
            capture_control.write_frame(controls,index,self._aligned_control_doc(doc),depth,self.scene.render.resolution_x,self.scene.render.resolution_y)
            self.frame_stats['controlsMs'] = (time.perf_counter() - start) * 1000
