"""Admit offline scene packets only for the frozen exposure that owns them.

The Cycles packet index is compact for a sparse clip. The snapshot index is
always the original recording frame. No physics state enters these receipts.
"""
import hashlib
import json
import math
import os
import re


def _number(x):
    return type(x) in (float,int) and math.isfinite(x)


def same_projected_pose(ray, raster):
    """Allow half a pixel of rounding per axis only for identical 3D landmarks."""
    if not isinstance(ray,dict) or not ray or not isinstance(raster,dict) or ray.keys()!=raster.keys():
        return False
    for name, a in ray.items():
        b=raster[name]
        if not isinstance(a,dict) or not isinstance(b,dict) or a.keys()!=b.keys():
            return False
        if any(a[k]!=b[k] for k in a if k!='pixel'):
            return False
        if 'pixel' not in a:
            continue
        x,y=a['pixel'],b['pixel']
        if any(not isinstance(p,list) or len(p)!=2 or not all(map(_number,p)) for p in (x,y)):
            return False
        if x==y:
            continue
        # A legacy 2D-only landmark has no independent 3D proof. Keep
        # exact matching there. Never round the stored geometry packet.
        for point in (a,b):
            world=point.get('world')
            if (not isinstance(world,list) or len(world)!=3 or not all(map(_number,world))
                    or type(point.get('inFrame')) is not bool):
                return False
        if any(abs(u-v)>.5 for u,v in zip(x,y)):
            return False
    return True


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


def retained_allowed(plan):
    return (plan.get('kind')=='photo' and plan.get('frames')==1
            and 'capturePhysical' in plan and not plan.get('rawReplay')
            and _number(plan.get('stillRefinementDeadline')))


def _check(receipt,plan,row,*,allow_retained=False):
    expected=_identity(plan,row)
    if isinstance(receipt,dict) and receipt.get('status')=='incomplete' and allow_retained and retained_allowed(plan):
        expected['status']='incomplete'
        evidence='retained-source'
    else:evidence='resolved'
    if (not isinstance(receipt,dict) or any(receipt.get(k)!=v for k,v in expected.items())
            or any(not isinstance(receipt.get(k),dict) or receipt[k].get('status')!=evidence
                   for k in ('contact','material'))
            or not _number(receipt.get('refinementMs')) or receipt['refinementMs']<0):
        raise ValueError('Unresolved or mismatched physical exposure')


def admit(plan,frames,path,ordinal,frame,raster=None,*,retained=False,stamp_path=None):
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
        _check(proof,plan,source,allow_retained=retained)
        if retained!=(proof['status']=='incomplete'):raise ValueError('Wrong physical packet class')
        if meta.get('index')!=ordinal or not meta.get('meshes'):
            raise ValueError('Missing refined geometry')
        camera=meta.get('camera',{})
        if camera.get('lens')!=plan['lens']:
            raise ValueError('Physical capture lens mismatch')
        for expected in (source.get('camera'),plan.get('captureCamera'),raster and raster.get('camera')):
            if expected and any(camera.get(k)!=expected[k] for k in ('lens','matrix','fov','near','far','focus') if k in expected):
                raise ValueError('Physical capture camera mismatch')
        if raster is not None and not same_projected_pose(meta.get('pose'),raster.get('pose')):
            raise ValueError('Ray exposure pose differs from raster')
        # Exclude volatile measurements so an identical replay can resume.
        signature=hashlib.sha256(json.dumps(meta,sort_keys=True,separators=(',',':'),allow_nan=False).encode())
        for block in iter(lambda:stream.read(1<<20),b''):signature.update(block)
    stamp=stamp_path or path.parent/f'{ordinal}.physical.json'
    row=dict(_identity(plan,source),reused=bool(proof.get('reused')),refinementMs=proof['refinementMs'],
             geometrySha256=signature.hexdigest(), status=proof['status'])
    # Record numerical evidence only. In particular, never retain scene
    # payloads, contact points, error traces or paths in a public receipt.
    def metrics(values):
        result={k:v for k,v in values.items() if _number(v) or isinstance(v,bool)}
        for k in ('before','after','contact','metrics','reconstruction','placement','staticAttachments','auditStats'):
            if isinstance(values.get(k),dict):result[k]=metrics(values[k])
        for key,allowed in (
            ('status',('resolved','unresolved','retained-source')),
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
        row[key]=dict(metrics(proof[key]),status=proof[key]['status'])
    if stamp.exists():
        old=json.loads(stamp.read_bytes())
        _check(old,plan,source,allow_retained=retained)
        if old.get('geometrySha256')!=row['geometrySha256']:
            raise ValueError('Refined geometry changed during replay')
        return
    temp=stamp.with_suffix('.tmp')
    with temp.open('w') as out:
        json.dump(row,out,allow_nan=False);out.flush();os.fsync(out.fileno())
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
        _check(row,plan,frames[frame],allow_retained=retained_allowed(plan))
        ray=json.loads((folder/f'{ordinal}.render.json').read_bytes())
        if (ray['geometrySha256']!=row['geometrySha256'] or not _number(ray['renderMs']) or ray['renderMs']<0):
            raise ValueError('Rendered exposure identity differs')
        ext='.png' if sparse or plan['frames']>1 else '.jpg'
        with (folder/f'{ordinal:06d}{ext}').open('rb') as f:
            if hashlib.file_digest(f,'sha256').hexdigest()!=ray['sha256']:
                raise ValueError('Ray output differs from physical receipt')
        stages={}
        if _number(ray.get('workerSetupMs')):stages['workerSetupMs']=ray['workerSetupMs']
        if isinstance(ray.get('rayStages'),dict):
            stages['rayStages']={k:v for k,v in ray['rayStages'].items()
                                 if k in ('meshBuilds','meshUpdates','meshReuses','materialBuilds',
                                          'transformUpdates','groomUpdates','importMs','traceMs','controlsMs','pixelReuse')
                                 and (_number(v) or isinstance(v,bool))}
        rows.append(dict(row,renderMs=ray['renderMs'],sha256=ray['sha256'],**stages))
    incomplete=any(r['status']=='incomplete' for r in rows)
    reason={}
    if incomplete:
        selected=json.loads((folder/'retained-selection.json').read_bytes())
        if selected.get('reason') not in ('deadline','refinement-rejected','ray-reserve') or selected.get('deadline')!=plan['stillRefinementDeadline']:
            raise ValueError('Missing retained still selection receipt')
        reason=dict(reason=selected['reason'],deadline=selected['deadline'],
                    retainedRestoreMs=sum(r['refinementMs'] for r in rows))
        if _number(plan.get('stillRefinementStartedAt')):
            reason['refinementBudgetMs']=1000*(plan['stillRefinementDeadline']-plan['stillRefinementStartedAt'])
            if _number(selected.get('selectedAt')):
                reason['refinementWindowMs']=1000*max(0,selected['selectedAt']-plan['stillRefinementStartedAt'])
    return dict(version=1,status='incomplete' if incomplete else 'resolved',**reason,requestId=plan['capturePhysical']['requestId'],
                created=plan['capturePhysical']['created'],frames=rows,
                refinementMs=None if incomplete else sum(r['refinementMs'] for r in rows),renderMs=sum(r['renderMs'] for r in rows))


def validate_result(plan,*,allow_retained_still=False):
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
            or result.get('created')!=source['created'] or result.get('status') not in (('resolved','incomplete') if allow_retained_still and retained_allowed(plan) else ('resolved',))
            or [r.get('frame') for r in result.get('frames',[])]!=sorted(frames)):
        raise ValueError('Missing or unresolved physical exposure receipt')
    if result['status']=='incomplete' and (result.get('reason') not in ('deadline','refinement-rejected','ray-reserve') or result.get('deadline')!=plan.get('stillRefinementDeadline')):
        raise ValueError('Missing retained still deadline receipt')
    for row in result['frames']:
        expected=frames[row['frame']]
        _check(row,plan,expected,allow_retained=allow_retained_still)
        if row['status']!=result['status']:raise ValueError('Physical receipt status differs from rendered exposure')
        if (row.get('capturedAt')!=expected['capturedAt'] or not _number(row.get('renderMs'))
                or row['renderMs']<0 or not re.fullmatch('[0-9a-f]{64}',row.get('sha256',''))):
            raise ValueError('Invalid rendered physical exposure receipt')
    return result
