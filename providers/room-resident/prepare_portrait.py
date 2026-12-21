"""Build a private runtime from a trusted Portrait, Silk, Dance or Tempo export.

Run after restore.py, refine.py and export.py in the supplied source directory.
The room uses the exterior, both performances and the original live solvers.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import struct
import subprocess

ENTRY = """export {Mechanics,parts} from './mechanics.js'
export {JointPose} from './joints.js'
export {Editor,segments} from './editor.js'
export {whole,wardrobe} from './wardrobe.js'
"""
SILK = """export {dragPlane} from './drag18.js'
export {splitBase,jersey,applyLining} from './lining17.js'
export {poseReach,restoreReach,reachGrip,posePinch} from './reach15.js'
export {groupFor} from './contact15.js'
"""
INTERNAL = ('Fat','Bones','Muscles','Fibers','Tendons','Ligaments','Pulmonary')


def exterior(source):
    """Remap references without resampling, merging or reordering vertices."""
    magic, version, length, n, tag = struct.unpack_from('<4sIII4s', source)
    if (magic,version,length,tag) != (b'glTF',2,len(source),b'JSON'):
        raise ValueError('Expected Portrait GLB')
    doc = json.loads(source[20:20+n])
    buf = memoryview(source)[28+n:]
    keep = {}
    nodes = []
    for i,node in enumerate(doc['nodes']):
        if not node.get('extras',{}).get('system','').startswith(INTERNAL):
            keep[i] = len(nodes)
            nodes.append(node)
    doc['nodes'] = nodes
    for scene in doc['scenes']:
        scene['nodes'] = [keep[i] for i in scene['nodes'] if i in keep]
    for node in nodes:
        if 'children' in node: node['children']=[keep[i] for i in node['children']]
    for skin in doc['skins']:
        skin['joints'] = [keep[k] for k in skin['joints']]
        skin['skeleton'] = keep[skin['skeleton']]
    if len(doc['skins'][0]['joints']) != 29 or 'Surface_Expression' not in [n['name'] for n in nodes]:
        raise ValueError('Incompatible skeleton or facial channels')
    meshes = []
    refs = []
    for node in nodes:
        if 'mesh' not in node: continue
        m = doc['meshes'][node['mesh']]
        node['mesh'] = len(meshes)
        meshes.append(m)
        for p in m['primitives']:
            refs.append((p,'indices'))
            for attributes in [p['attributes'],*p.get('targets',[])]:
                refs.extend((attributes,k) for k in attributes)
    doc['meshes'] = meshes
    for a in doc['animations']:
        samplers, mapping, channels = [], {}, []
        for c in a['channels']:
            target=c['target']
            if target['node'] not in keep: continue
            target['node']=keep[target['node']]
            idx=c['sampler']
            if idx not in mapping:
                item=a['samplers'][idx]
                mapping[idx]=len(samplers)
                samplers.append(item)
                refs.extend([(item,'input'),(item,'output')])
            c['sampler']=mapping[idx]
            channels.append(c)
        a['samplers'],a['channels']=samplers,channels
    refs.extend((skin,'inverseBindMatrices') for skin in doc['skins'])
    acc, mapping=[],{}
    for obj, key in refs:
        i=obj[key]
        if i not in mapping:
            mapping[i]=len(acc)
            acc.append(doc['accessors'][i])
        obj[key]=mapping[i]
    doc['accessors']=acc
    views, binary, mapping = [], bytearray(), {}
    for item in acc+doc['images']:
        view=doc['bufferViews'][item['bufferView']]
        start=view.get('byteOffset',0)
        blob=buf[start:start+view['byteLength']]
        key=hashlib.sha256(blob).digest()
        if key not in mapping:
            mapping[key]=len(views)
            views.append(dict(view,byteOffset=len(binary)))
            binary.extend(blob)
            binary.extend(bytes((-len(binary))%4))
        item['bufferView']=mapping[key]
    doc['bufferViews']=views
    doc['buffers']=[dict(byteLength=len(binary))]
    header=json.dumps(doc,separators=(',',':')).encode()
    header+=b' '*((-len(header))%4)
    return (struct.pack('<4sIII4s',magic,2,len(header)+len(binary)+28,len(header),tag)
            +header+struct.pack('<I4s',len(binary),b'BIN\0')+binary)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--esbuild',default='node_modules/.bin/esbuild')
    args=parser.parse_args()
    folder=args.output.resolve()
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    entry=ENTRY
    arc24=False
    flags=[args.esbuild,'--bundle','--format=esm','--external:three']
    silk=(args.source/'hair18.js').is_file()
    if silk:
        brush = Path(__file__).resolve().parent/'web'/'brush.js'
        entry+='import {drawStrokes} from '+json.dumps(str(brush))+'\n'
        # The two moving passes need a head transform and the active key
        # light. Older grooms still bind their own one-argument shader.
        arc24 = (args.source/'arc24'/'fibres.js').is_file()
        entry += 'const roomArc24='+json.dumps(arc24)+';\n'
        jaw=arc24 and (args.source/'arc26'/'jaw.json').is_file()
        entry+='export const roomRigidJaw='+json.dumps(jaw)+';\n'
        if jaw:
            jaw_module=Path(__file__).resolve().with_name('jaw_motion.js')
            entry += 'import {bindMandible} from '+json.dumps(str(jaw_module))+'\n'
            oral_module=jaw_module.with_name('oral_contact.js')
            entry += 'import {createOralContact} from '+json.dumps(str(oral_module))+'\n'
            for module, exports in [('dermis','bindDermis'), ('chin','bindChin'), ('eyes','bindEyes'), ('nose','bindNose,softenNose'), ('skin','bindSkin,bindReplaySkin')]:
                module_path=jaw_module.with_name(module+'.js')
                entry += 'import {'+exports+'} from '+json.dumps(str(module_path))+'\n'
            entry += 'export {bindReplaySkin}\n'
            if (args.source/'arc28'/'nose.json').is_file():
                entry += "import noseProfile from './arc28/nose.json'\n"
            else:
                entry += 'const noseProfile=null;\n'
            if (args.source/'arc29'/'chin.json').is_file():
                entry += "import chinProfile from './arc29/chin.json'\n"
            else:
                entry += 'const chinProfile=null;\n'
            entry += "import jawProfile from './arc26/jaw.json'\n"
        if arc24:
            entry += "export {hairLight} from './shine18.js'\n"
            entry += "export {surfaceFibres} from './arc24/fibres.js'\n"
            if (args.source/'arc24'/'portrait.js').is_file():
                entry += "export {portraitRenderer} from './arc24/portrait.js'\n"
        muscles = Path(__file__).resolve().with_name('lip_muscles.js')
        if arc24:
            entry += "import {drive,displace} from './expression16.js'\n"
        entry += 'import {lipFields, bindLipRig, oralProgress} from '+json.dumps(str(muscles))+'\n'
        entry+=SILK+Path(__file__).with_name('portrait_face.js').read_text()
        if (args.source/'traction19.js').is_file():
            entry+="\nexport {materialPoint} from './drag18.js'\n"
        flags+=['--loader:.gz=base64','--loader:.png=base64','--minify-whitespace']
    runtime=subprocess.check_output(flags, input=entry.encode(),cwd=args.source)
    glb=exterior((args.source/'all.glb').read_bytes())
    field=(args.source/'field.dat').read_bytes()
    if len(runtime)<1000 or len(field)<1024: raise ValueError('Incomplete simulation')
    path=folder/'portrait.gz'
    with gzip.GzipFile(str(path),'wb',compresslevel=4,mtime=0) as archive:
        archive.write(struct.pack('<III',len(glb),len(field),len(runtime)))
        for block in [glb,field,runtime]: archive.write(block)
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    (folder/'portrait.sha256').write_text(digest+'\n')
    # Bind optional controls to this exact private kit, including on rollback.
    if silk:
        (folder/'face.png').write_bytes((args.source/'tex16'/'skin.png').read_bytes())
        (folder/'silk.sha256').write_text(digest+'\n')
    else:
        (folder/'silk.sha256').unlink(missing_ok=True)
    marker=folder/'lips.sha256'
    if arc24:
        marker.write_text(digest+'\n')
    else:
        marker.unlink(missing_ok=True)
    print(path.name,path.stat().st_size,digest)
    print('runtime',hashlib.sha256(runtime).hexdigest())


if __name__=='__main__':
    main()
