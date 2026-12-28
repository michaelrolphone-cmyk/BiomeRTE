"""Aligned camera control maps generated from actual geometry and depth pass."""
import json
import math
import struct
import zlib
import zipfile
from pathlib import Path

import numpy as np

VERSION='union-v1'
# OpenPose COCO-18 indices. Unavailable face landmarks remain missing; the
# complete actual projected rig (including the head and articulated digits)
# is retained in the JSON, not substituted with fabricated detector points.
JOINTS=('Nose','Neck','UpperArmR','ForearmR','HandR','UpperArmL','ForearmL','HandL',
        'ThighR','ShinR','FootR','ThighL','ShinL','FootL','EyeR','EyeL','EarR','EarL')
EDGES=((1,2),(1,5),(2,3),(3,4),(5,6),(6,7),(1,8),(8,9),(9,10),(1,11),(11,12),(12,13),
       (1,0),(0,14),(14,16),(0,15),(15,17))
# Ordered contour indices of the authored 468-vertex face rig. These are
# actual deformed points, not a detector or a fabricated openpose 70-point fit.
FACE_CONTOURS=(
 (234,93,132,58,172,136,150,149,176,148,152,377,400,378,379,365,397,288,361,323,454),
 (70,63,105,66,107),(336,296,334,293,300),
 (33,160,158,133,153,144),(362,385,387,263,373,380),
 (168,6,197,195,5,4,1,2,98,327),
 (61,40,37,0,267,270,291,321,314,17,84,91),
 (78,82,13,312,308,317,14,87),
)
COLORS=((255,0,0),(255,85,0),(255,170,0),(255,255,0),(170,255,0),(85,255,0),
        (0,255,0),(0,255,85),(0,255,170),(0,255,255),(0,170,255),(0,85,255),
        (0,0,255),(85,0,255),(170,0,255),(255,0,255),(255,0,170),(255,0,85))


def _chunk(kind,data):
    return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)


def png_bytes(image):
    """Lossless PNG without color transforms; also usable within Blender."""
    a=np.asarray(image)
    if a.ndim==2 and a.dtype==np.uint16:
        h,w=a.shape;bits,ctype=16,0;a=a.astype('>u2',copy=False)
    elif a.ndim==2 and a.dtype==np.uint8:
        h,w=a.shape;bits,ctype=8,0
    elif a.ndim==3 and a.shape[2]==3 and a.dtype==np.uint8:
        h,w=a.shape[:2];bits,ctype=8,2
    else:raise ValueError('Unsupported control image format')
    # PNG Sub filtering helps smooth depth ramps without third-party codecs.
    stride=2 if bits==16 else 3 if ctype==2 else 1
    rows=np.ascontiguousarray(a).view(np.uint8).reshape(h,-1)
    filtered=rows.copy()
    filtered[:,stride:]=rows[:,stride:]-rows[:,:-stride]
    raw=b''.join(b'\x01'+row.tobytes() for row in filtered)
    return b'\x89PNG\r\n\x1a\n'+_chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,bits,ctype,0,0,0))+_chunk(b'IDAT',zlib.compress(raw,3))+_chunk(b'IEND',b'')


def metric_depth_millimetres(metres,far):
    d=np.asarray(metres,dtype=np.float32)
    valid=np.isfinite(d)&(d>0)&(d<=far)&(d<65.535)
    result=np.zeros(d.shape,np.uint16)
    result[valid]=np.maximum(1,np.rint(d[valid]*1000)).astype(np.uint16)
    return result


def _keypoints(joints):
    source=dict(joints)
    # COCO neck is the midpoint of the actual shoulder joint centers.
    if 'Neck' not in source and all(x in source for x in ('UpperArmL','UpperArmR')):
        # The exact 3D neck is projected by the producer when available.
        # The COCO midpoint is defined on the image plane by the two joints.
        a,b=(source[k] for k in ('UpperArmL','UpperArmR'))
        if a['inFrame'] and b['inFrame']:
            source['Neck']={'pixel':[(a['pixel'][i]+b['pixel'][i])/2 for i in (0,1)],'inFrame':True}
    return [(*source[name]['pixel'],1.) if name in source and source[name].get('inFrame') else (0.,0.,0.) for name in JOINTS]


def _paint(canvas,a,b,color,radius):
    ax,ay=a;bx,by=b;h,w=canvas.shape[:2]
    x0=max(0,int(math.floor(min(ax,bx)-radius)));x1=min(w,int(math.ceil(max(ax,bx)+radius+1)))
    y0=max(0,int(math.floor(min(ay,by)-radius)));y1=min(h,int(math.ceil(max(ay,by)+radius+1)))
    if x0>=x1 or y0>=y1:return
    yy,xx=np.ogrid[y0:y1,x0:x1]
    dx,dy=bx-ax,by-ay;den=dx*dx+dy*dy
    t=np.clip(((xx-ax)*dx+(yy-ay)*dy)/den,0,1) if den else 0.
    mask=(xx-ax-t*dx)**2+(yy-ay-t*dy)**2<=radius*radius
    canvas[y0:y1,x0:x1][mask]=color


def pose_image(joints,width,height,reflections=()):
    image=np.zeros((height,width,3),np.uint8)
    radius=max(2,round(min(width,height)*4/512))
    people=[]
    for source in (joints,*[r['joints'] for r in reflections]):
        points=_keypoints(source)
        people.append(points)
        for i,(a,b) in enumerate(EDGES):
            if points[a][2] and points[b][2]:
                _paint(image,points[a][:2],points[b][:2],COLORS[i],radius)
        for i,(x,y,v) in enumerate(points):
            if v:_paint(image,(x,y),(x,y),COLORS[i],radius)
        # Keep facial landmarks as small white pose dots, letting the actual
        # depth map preserve the continuous dermis geometry between them.
        for index in {i for contour in FACE_CONTOURS for i in contour}:
            joint=source.get(f"Face{index:03d}")
            if joint and joint.get("inFrame"):
                xy=joint["pixel"];_paint(image,xy,xy,(255,255,255),max(1,radius//3))
    return image,people


def frame_path(folder,index,suffix):
    return Path(folder)/f'{index:06d}.{suffix}'


def frame_files(folder,index):
    return [frame_path(folder,index,suffix) for suffix in ('depth-mm.png','pose.png','pose.json')]


def write_frame(folder,index,doc,metres,width,height):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    if doc.get('index')!=index or not doc.get('pose') or metres.shape!=(height,width):
        raise ValueError('Missing aligned camera geometry or depth')
    joints=doc['pose']
    reflections=doc.get('reflectedPoses') or []
    image,people=pose_image(joints,width,height,reflections)
    depth=metric_depth_millimetres(metres,float(doc['camera']['far']))
    if not depth.any():raise ValueError('Renderer produced no valid depth')
    meta=dict(version=VERSION,frame=index,width=width,height=height,
              camera=doc['camera'],joints=joints,reflectedPoses=reflections,
              people=[{'pose_keypoints_2d':[float(v) for point in points for v in point]} for points in people if any(p[2] for p in points)],
              facialGeometry={'format':'authored 468-vertex face rig','contours':FACE_CONTOURS,'landmarks':{k:v for k,v in joints.items() if k.startswith('Face')}},
              keypointOrder=list(JOINTS),visibility='1 means projected inside the camera frustum; not an occlusion prediction. Missing landmarks are zero.')
    for dest,data in zip(frame_files(folder,index),(png_bytes(depth),png_bytes(image),json.dumps(meta,separators=(',',':'),allow_nan=False).encode())):
        tmp=dest.with_suffix(dest.suffix+'.tmp');tmp.write_bytes(data);tmp.replace(dest)


def _read_depth(path,width,height):
    from PIL import Image
    with Image.open(path) as image:
        pixels=np.asarray(image,dtype=np.uint16)
    if pixels.shape!=(height,width) or not pixels.any():
        raise ValueError('Invalid aligned depth frame')
    return pixels


def normalized_depth(depth,near,far):
    # Fixed across all frames in a shot to avoid brightness flicker. Near
    # surfaces are white; farther surfaces are black, invalid pixels black.
    valid=depth>0
    result=np.zeros(depth.shape,np.uint8)
    if near==far:result[valid]=255
    else:
        d=depth[valid].astype(np.float32)
        result[valid]=np.rint(np.clip((1/d-1/far)/(1/near-1/far),0,1)*255).astype(np.uint8)
    return np.repeat(result[:,:,None],3,axis=2)


def bundle(folder,plan,destination,*,ray_folder=None):
    """One complete, lossless, indexed sidecar archive; no renderer replay."""
    width,height,frames=plan['width'],plan['height'],plan['frames']
    near,far=65535,0
    for i in range(frames):
        files=frame_files(folder,i)
        if not all(f.is_file() for f in files):raise ValueError('Missing aligned controls for frame '+str(i))
        d=_read_depth(files[0],width,height)
        near=min(near,int(d[d>0].min()));far=max(far,int(d.max()))
        meta=json.loads(files[2].read_bytes())
        if (meta.get('frame'),meta.get('width'),meta.get('height'))!=(i,width,height):raise ValueError('Pose frame identity mismatch')
        from PIL import Image
        with Image.open(files[1]) as image:
            if image.size!=(width,height) or image.mode!='RGB':raise ValueError('Pose map size mismatch')
    manifest=dict(version=VERSION,width=width,height=height,frames=frames,fps=plan['fps'],
                  frameTime='index / fps',depth={'units':'millimetres','invalid':0,'rangeMm':[near,far],
                    'metric':'depth-mm/%06d.png','control':'depth/%06d.png','normalization':'fixed inverse-depth, near white, far black','surface':plan.get('depthSource','Cycles first-hit distance; mirror depth is the physical glass surface')},
                  pose={'control':'pose/%06d.png','data':'pose/%06d.json','format':'OpenPose COCO-18 with authored facial contour points, RGB'},
                  usage='Extract archive. Qwen Union accepts prepared RGB control images; Z-Image MFLUX CLI may preprocess inputs again. Use a prepared-hint interface for exact controls.')
    destination=Path(destination);temp=destination.with_suffix('.tmp')
    with zipfile.ZipFile(temp,'w',compression=zipfile.ZIP_STORED,allowZip64=True) as archive:
        if 'physicalReceipt' in plan:
            manifest['physicalReceipt']=plan['physicalReceipt']
            if plan.get('kind')=='video':
                from PIL import Image
                import hashlib
                if ray_folder is None:raise ValueError('Missing matching physical keyframe folder')
                rows=[]
                for row in plan['physicalReceipt']['frames']:
                    frame=row['frame'];source=Path(ray_folder)/f'{frame:06d}.png'
                    with Image.open(source) as image:
                        if image.format!='PNG' or image.size!=(width,height):raise ValueError('Physical ray keyframe size mismatch')
                        image.verify()
                    content=source.read_bytes()
                    if hashlib.sha256(content).hexdigest()!=row['sha256']:raise ValueError('Physical keyframe digest mismatch')
                    archive.writestr(f'appearance/{frame:06d}.png',content)
                    rows.append(dict(index=frame,sha256=row['sha256']))
                manifest.update(physicalKeyframes=rows,sourceCaptureId=plan['physicalReceipt']['requestId'],
                                sourceSha256=plan['sourceSha256'])
        archive.writestr('manifest.json',json.dumps(manifest,indent=2),compress_type=zipfile.ZIP_DEFLATED)
        for i in range(frames):
            d,p,j=frame_files(folder,i)
            archive.write(d,f'depth-mm/{i:06d}.png')
            archive.writestr(f'depth/{i:06d}.png',png_bytes(normalized_depth(_read_depth(d,width,height),near,far)))
            archive.write(p,f'pose/{i:06d}.png')
            archive.write(j,f'pose/{i:06d}.json',compress_type=zipfile.ZIP_DEFLATED)
    temp.replace(destination)
    return destination
