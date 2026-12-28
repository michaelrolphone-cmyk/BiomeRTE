"""Admit offline scene packets only for the frozen exposure that owns them.

The Cycles packet index is compact for a sparse clip. The snapshot index is
always the original recording frame. No physics state enters these receipts.
"""
import hashlib
import json
import math
import re


def _number(x):
    return type(x) in (float,int) and math.isfinite(x)


def schedule(plan,*,all_frames=False):
    """Keep legacy captures replayable and fail closed on incomplete new ones."""
    if 'capturePhysical' not in plan:return {}
    source=plan['capturePhysical']
    if (not isinstance(source,dict) or source.get('version')!=1 or source.get('status')=='unresolved'
            or not isinstance(source.get('requestId'),str) or not source['requestId']
            or not _number(source.get('created')) or not isinstance(source.get('frames'),list)):
        raise ValueError('Invalid physical capture identity')
    frames={}
    for row in source['frames']:
        if (not isinstance(row,dict) or type(row.get('frame'))!=int or row['frame']<0
                or type(row.get('sourceFrame'))!=int or row['sourceFrame']<0
                or row['frame'] in frames or not _number(row.get('clock')) or not _number(row.get('capturedAt'))
                or type(row.get('bytes'))!=int or row['bytes']<=0
                or not isinstance(row.get('digest'),str) or not re.fullmatch('[0-9a-f]{64}',row['digest'])):
            raise ValueError('Invalid accepted snapshot reference')
        frames[row['frame']]=row
    indices=plan.get('traceIndices',plan.get('rayKeyframes',source.get('indices',[0])))
    raw_only=plan.get('rawReplay') and plan.get('traceIndices')==[]
    if (list(frames)!=list(range(plan['frames'])) or not frames or not isinstance(indices,list)
            or (not indices and not raw_only) or any(type(i)!=int or i not in frames for i in indices)
            or sorted(set(indices))!=indices or (plan.get('kind')=='photo' and list(frames)!=[0])):
        raise ValueError('Missing physical snapshot for selected exposure')
    return frames if all_frames else {i:frames[i] for i in indices}


def _identity(plan,row):
    return dict(version=1,requestId=plan['capturePhysical']['requestId'],frame=row['frame'],
                sourceFrame=row['sourceFrame'],capturedAt=row['capturedAt'],
                clock=row['clock'],digest=row['digest'],status='resolved')


def _check(receipt,plan,row):
    if (not isinstance(receipt,dict) or any(receipt.get(k)!=v for k,v in _identity(plan,row).items())
            or any(not isinstance(receipt.get(k),dict) or receipt[k].get('status')!='resolved'
                   for k in ('contact','material'))
            or not _number(receipt.get('refinementMs')) or receipt['refinementMs']<0):
        raise ValueError('Unresolved or mismatched physical exposure')


def admit(plan,frames,path,ordinal,frame,raster=None):
    """Run before atomically exposing the geometry packet to Cycles."""
    if frame not in frames:return
    source=frames[frame]
    with path.open('rb') as stream:
        size=int.from_bytes(stream.read(4),'little')
        if not 0<size<=4<<20:raise ValueError('Invalid physical scene header')
        meta=json.loads(stream.read(size))
        if not isinstance(meta,dict) or not isinstance(meta.get('camera'),dict):
            raise ValueError('Invalid physical scene header')
        proof=meta.pop('refinement',None)
        _check(proof,plan,source)
        if meta.get('index')!=ordinal or not meta.get('meshes'):
            raise ValueError('Missing refined geometry')
        camera=meta.get('camera',{})
        if camera.get('lens')!=plan['lens']:
            raise ValueError('Physical capture lens mismatch')
        for expected in (source.get('camera'),plan.get('captureCamera'),raster and raster.get('camera')):
            if expected and any(camera.get(k)!=expected[k] for k in ('lens','matrix','fov','near','far','focus') if k in expected):
                raise ValueError('Physical capture camera mismatch')
        if raster is not None and (not meta.get('pose') or meta['pose']!=raster.get('pose')):
            raise ValueError('Ray exposure pose differs from raster')
        # Exclude volatile measurements so an identical replay can resume.
        signature=hashlib.sha256(json.dumps(meta,sort_keys=True,separators=(',',':'),allow_nan=False).encode())
        for block in iter(lambda:stream.read(1<<20),b''):signature.update(block)
    stamp=path.parent/f'{ordinal}.physical.json'
    row=dict(_identity(plan,source),reused=bool(proof.get('reused')),refinementMs=proof['refinementMs'],
             geometrySha256=signature.hexdigest())
    # Record numerical evidence only. In particular, never retain scene
    # payloads, contact points, error traces or paths in a public receipt.
    def metrics(values):
        result={k:v for k,v in values.items() if _number(v) or isinstance(v,bool)}
        for k in ('before','after','contact','metrics','reconstruction','placement','staticAttachments'):
            if isinstance(values.get(k),dict):result[k]=metrics(values[k])
        for key,allowed in (
            ('status',('resolved','unresolved')),
            ('method',('zero-time-reconstruction','dynamic-refinement')),
            ('normalForceSource',('retained-source-only',)),
        ):
            if values.get(key) in allowed:result[key]=values[key]
        if isinstance(values.get('components'),list):
            # Preserve independent energy accounting without material names,
            # identifiers, contact positions or arbitrary renderer text.
            result['components']=[metrics(r) for r in values['components'] if isinstance(r,dict)]
        return result
    for key in ('material','contact'):
        row[key]=dict(metrics(proof[key]),status='resolved')
    if stamp.exists():
        old=json.loads(stamp.read_bytes())
        _check(old,plan,source)
        if old.get('geometrySha256')!=row['geometrySha256']:
            raise ValueError('Refined geometry changed during replay')
        return
    temp=stamp.with_suffix('.tmp')
    temp.write_text(json.dumps(row,allow_nan=False))
    temp.replace(stamp)


def receipt(work,plan):
    """Require geometry and rendered output from the same saved exposure."""
    frames=schedule(plan)
    if not frames:return None
    sparse='rayKeyframes' in plan
    folder=work/'rays' if sparse else work
    rows=[]
    for index,frame in enumerate(sorted(frames)):
        ordinal=index if sparse else frame
        row=json.loads((folder/f'{ordinal}.physical.json').read_bytes())
        _check(row,plan,frames[frame])
        ray=json.loads((folder/f'{ordinal}.render.json').read_bytes())
        if (ray['geometrySha256']!=row['geometrySha256'] or not _number(ray['renderMs']) or ray['renderMs']<0):
            raise ValueError('Rendered exposure identity differs')
        ext='.png' if sparse or plan['frames']>1 else '.jpg'
        with (folder/f'{ordinal:06d}{ext}').open('rb') as f:
            if hashlib.file_digest(f,'sha256').hexdigest()!=ray['sha256']:
                raise ValueError('Ray output differs from physical receipt')
        rows.append(dict(row,renderMs=ray['renderMs'],sha256=ray['sha256']))
    return dict(version=1,status='resolved',requestId=plan['capturePhysical']['requestId'],
                created=plan['capturePhysical']['created'],frames=rows,
                refinementMs=sum(r['refinementMs'] for r in rows),renderMs=sum(r['renderMs'] for r in rows))


def validate_result(plan):
    """Do not admit an unqualified render as an inference source."""
    result=plan.get('physicalReceipt') or {}
    if 'capturePhysical' not in plan and plan.get('rawDeleted'):
        # The owner may keep the verified ray images while deleting the
        # original material snapshots. Verify against the saved output rows.
        source=result
        frames={r['frame']:r for r in result.get('frames',[])}
        if plan.get('kind')=='video' and 'rayKeyframes' not in plan:
            from native_video_test import keyframe_indices
            expected=keyframe_indices(plan['frames'])
        else:expected=plan.get('rayKeyframes',[0])
        if not frames or sorted(frames)!=expected:
            raise ValueError('Missing retained physical exposures')
        plan=dict(plan,capturePhysical=source)
    else:
        source=plan['capturePhysical']
        frames=schedule(plan)
    if (result.get('version')!=1 or result.get('requestId')!=source['requestId']
            or result.get('created')!=source['created'] or result.get('status')!='resolved'
            or [r.get('frame') for r in result.get('frames',[])]!=sorted(frames)):
        raise ValueError('Missing or unresolved physical exposure receipt')
    for row in result['frames']:
        expected=frames[row['frame']]
        _check(row,plan,expected)
        if (row.get('capturedAt')!=expected['capturedAt'] or not _number(row.get('renderMs'))
                or row['renderMs']<0 or not re.fullmatch('[0-9a-f]{64}',row.get('sha256',''))):
            raise ValueError('Invalid rendered physical exposure receipt')
    return result
