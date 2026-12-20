"""Build a private runtime from the trusted Portrait viewer export.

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
INTERNAL = ('Fat','Bones','Muscles','Fibers','Tendons','Ligaments')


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
    runtime=subprocess.check_output([args.esbuild,'--bundle','--format=esm','--external:three'],
                                    input=ENTRY.encode(),cwd=args.source)
    glb=exterior((args.source/'all.glb').read_bytes())
    field=(args.source/'field.dat').read_bytes()
    if len(runtime)<1000 or len(field)<1024: raise ValueError('Incomplete simulation')
    path=folder/'portrait.gz'
    with gzip.GzipFile(str(path),'wb',compresslevel=4,mtime=0) as archive:
        archive.write(struct.pack('<III',len(glb),len(field),len(runtime)))
        for block in [glb,field,runtime]: archive.write(block)
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    (folder/'portrait.sha256').write_text(digest+'\n')
    print(path.name,path.stat().st_size,digest)
    print('runtime',hashlib.sha256(runtime).hexdigest())


if __name__=='__main__':
    main()
