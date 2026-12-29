"""Immutable shutter records. The Android receipt and its render request commit together."""
from copy import deepcopy
import capture_refinement
import json
import os
import re
import stat
import shutil
import time
from pathlib import Path

CAPTURES = ('photo', 'video')
FPS = 24
SUBJECT_LIGHT_SCALE = 2.
HAIR_OPTICS_PROFILE = 'strand-response-v2'
# Nothing from the conversation, screen, task or inference needs to leave the room.
FIELDS = ('x','z','yaw','distance','posture','phoneHeld','closetOpen','outfit','outfitPatternVersion','wardrobeFitScales','hair','hairSet',
          'makeup','room','roomRevision','lamp','hour','clock','portrait','silk',
          'objects','grip','quiltSurface','textiles','platform','motionTrack','ringLight','roomInventoryVersion','toolContact',
          'expression','expressionStrength','faceChannels','makeupLayers','makeupStrokes','jointOffsets','nativeBodyPose','nativeBodyPosture')


def exposure(frame, action, digest, models):
    kind = action['action']
    video = kind == 'video'
    state = {k:deepcopy(frame[k]) for k in FIELDS if k in frame}
    state.setdefault('objects',{})
    if video:
        # The shutter receipt is for the final recorded frame. Replay the
        # interval at the simulation's clock, independent of viewfinder FPS.
        state['clock'] -= action['seconds'] - 1/FPS
    return dict(lens=action.get('target') or 'rear',kind=kind,
                frames=action['seconds']*FPS if video else 1, fps=FPS,
                width=1080 if video else 2160,height=1920 if video else 3840,
                renderProfile='v2',subjectLightScale=SUBJECT_LIGHT_SCALE,hairOpticsProfile=HAIR_OPTICS_PROFILE,controlData='union-v1',samples=12 if video else 32,state=state,portraitDigest=digest,
                models=models)


# A recording uses the observed simulation timeline, independent of the body slot.
# Deltas avoid copying an entire motion track or object layout for each frame.
MOTION_FIELDS=('action','target','actionId','progress','moving','walkSegment','joints','directArticulation','directExpression','policyBodyPose',
               'performed','sequence','motor','hairMotion','fitDelta','fitHand','fitMotion',
               'roomTarget','lampTarget','expressionTarget','expressionStrengthTarget',
               'faceChannelsTarget','makeupTarget','makeupLayersTarget','makeupStrokesTarget','touch')

def recording_frame(frame):
    return {k:deepcopy(frame[k]) for k in (*FIELDS,*MOTION_FIELDS) if k in frame}

def record_frame(record,frame):
    current=recording_frame(frame)
    if not record['timeline']:
        record['state']=current
        record['lastFrame']=current
        record['timeline'].append(dict(set={},remove=[]))
        return
    last=record['lastFrame']
    record['timeline'].append(dict(set={k:v for k,v in current.items() if k not in last or last[k]!=v},
                                   remove=sorted(last.keys()-current.keys())))
    record['lastFrame']=current

def recording_recipe(record,interrupted=False):
    if not record['timeline']:return None
    return dict(lens=record['lens'],kind='video',fps=FPS,frames=len(record['timeline']),
                width=1080,height=1920,renderProfile='v2',subjectLightScale=SUBJECT_LIGHT_SCALE,hairOpticsProfile=HAIR_OPTICS_PROFILE,controlData='union-v1',samples=12,
                state=record['state'],timeline=record['timeline'],
                portraitDigest=record.get('portraitDigest'),models=record.get('models',[]),
                recordedStart=record['start'],interrupted=interrupted)


def init(db):
    import auto_media_pipeline
    auto_media_pipeline.init(db)
    capture_refinement.init(db)
    # One pending Android command per world. Persist its exact JPEG with
    # issue so retries after a service restart see the same scene.
    db.execute("CREATE TABLE IF NOT EXISTS shutter(id TEXT PRIMARY KEY, image BLOB NOT NULL)")
    db.execute("""CREATE TABLE IF NOT EXISTS renders(
        id TEXT PRIMARY KEY REFERENCES photos(id), created REAL, recipe TEXT NOT NULL,
        status TEXT NOT NULL, completed INTEGER DEFAULT 0, attempt INTEGER DEFAULT 0,
        error TEXT DEFAULT '', phone INTEGER DEFAULT 0, next_copy REAL DEFAULT 0)""")
    db.execute("CREATE TABLE IF NOT EXISTS resident_media_receipts(source TEXT PRIMARY KEY,state TEXT NOT NULL)")
    if "priority" not in {x[1] for x in db.execute("PRAGMA table_info(renders)")}:
        db.execute("ALTER TABLE renders ADD COLUMN priority INTEGER NOT NULL DEFAULT 0")


def enqueue(db, uid, when, recipe):
    import auto_media_pipeline
    recipe=auto_media_pipeline.prepare(db,uid,recipe)
    if recipe.get('physicalRequest'):
        if recipe['physicalRequest']!=uid:raise ValueError('Wrong shutter request')
        physical=capture_refinement.manifest(db,uid,recipe.get('requestedAt',when),recipe)
        if recipe['kind']=='video' and recipe['frames']>1:
            indices=recipe.get('rayKeyframes')
            if not indices:
                from native_video_test import keyframe_indices,CONTINUITY_WINDOW_POLICY
                from adaptive_keyframes import select_keyframes
                indices=select_keyframes(recipe,keyframe_indices(recipe['frames'],CONTINUITY_WINDOW_POLICY))
            physical['indices']=indices
        recipe=dict(recipe,capturePhysical=physical)
        if recipe['kind']=='photo' and physical['frames']:when=physical['frames'][0]['capturedAt']
    db.execute("INSERT INTO renders(id,created,recipe,status) VALUES(?,?,?,'queued')",
               (uid,when,json.dumps(recipe,allow_nan=False,separators=(',',':'))))


def describe(row):
    plan=json.loads(row['recipe'])
    physical={'physicalStatus':'unresolved'} if plan.get('physicalStatus')=='unresolved' else ({'physicalStatus':'incomplete'} if plan.get('physicalReceipt',{}).get('status')=='incomplete' else {})
    if 'capturePhysical' in plan:
        source=plan['capturePhysical']
        state=('unresolved' if row['status']=='failed' or source.get('status')=='unresolved'
               else plan['physicalReceipt']['status'] if plan.get('physicalReceipt',{}).get('status') in ('resolved','incomplete')
               else row['status'])
        physical=dict(physicalStatus=state,acceptedExposures=source.get('accepted',0),
                      leadingFrames=source.get('leadingFrames',0))
    return dict(id=row['id'],created=row['created'],status=row['status'],**physical,
                completed=row['completed'],error=row['error'],phone=bool(row['phone']),
                **({'controlData':plan['controlData']} if plan.get('controlData') else {}),
                 **({'renderSamples':plan['samples']} if plan.get('samples') else {}),
                 **({'subjectLightScale':plan['subjectLightScale']} if 'subjectLightScale' in plan else {}),
                 **({'hairOpticsProfile':plan['hairOpticsProfile']} if 'hairOpticsProfile' in plan else {}),
                **{key:plan[key] for key in ('physicalReceipt','sourcePhysicalStatus','sourcePhysicalReason','inferenceMs','variant','sourceCaptureId','sourceVariant','model','lora','importedLoras','trainedAdapterWeight','adapterStack','appearanceAdapterStack','appearancePrimaryModel','appearanceCheckpointTrain','appearanceCheckpointSteps','triggerPrefix','appearanceTriggerPrefix','appearanceGenerationPrompt','checkpointTrain','checkpointSteps','generationPrompt','sceneDescription','rawOnly','depthSource','controlsUsed','faceCount','autoPipelineJob','autoPipelineQueued','autoPipelineError','pipelineFinal','rawDeleted','renderedDeleted','videoBackend','actualVideoBackend','actualPhotoBackend','executionBackend','remoteGPU','remoteFailure','remoteDurationSeconds','remoteLeaseSeconds','remoteComputeCostEstimate','remoteLeaseReleased','rayBackend','rayReceipt','raySourceJob','referenceReceipt','referenceInferenceVerified','referenceMotion','anchorInferenceVerified','productionVideo','appearanceSeedReceipt','appearanceKeyframes','keyframeReceipt','keyframeInferenceVerified','wanWindowPolicy','rayKeyframes','wanMemoryMode','wanOomFallback') if key in plan},
                **{key:plan[key] for key in ('kind','lens','frames','fps','width','height')})


def _pipeline_progress(data,source_id,job_id):
    """Read only the matching durable worker receipt, not prompts or media."""
    if data is None or not re.fullmatch(r'[a-f0-9]{32}',job_id):return {}
    root=Path(data)/'Gallery'/'.mflux-transforms'/'jobs'/job_id
    try:
        if any(x.is_symlink() for x in (root,root.parent,root.parent.parent)):return {}
        job=json.loads((root/'manifest.json').read_text())
        if job.get('id')!=job_id or job.get('sourceCaptureId')!=source_id:return {}
    except (OSError,ValueError):return {}
    result={k:job[k] for k in ('status','stepsCompleted','totalSteps') if k in job}
    if job.get('transformKind')=='video':
        generated=root/'generated'
        count=sum(1 for f in generated.glob('??????.png') if f.stem.isdigit()) if not generated.is_symlink() else 0
        result['stepsCompleted']=max(count,int(job.get('remoteFramesCompleted') or 0),int(job.get('stepsCompleted') or 0))
        result['totalSteps']=job.get('frames',result.get('totalSteps'))
    return result


def media_readiness(db,selection,data=None):
    """A shutter receipt is distinct from downstream render/inference/delivery."""
    if not isinstance(selection,str):return None
    match=re.fullmatch(r'([a-f0-9]{32})(?:\.(jpg|mp4))?',selection)
    if not match:return None
    row=db.execute("SELECT * FROM renders WHERE id=?",(match[1],)).fetchone()
    if not row:row=db.execute("SELECT * FROM renders WHERE json_extract(recipe,'$.autoPipelineJob')=?",(match[1],)).fetchone()
    if not row:return None
    source=describe(row)
    if source.get('pipelineFinal') and source.get('sourceCaptureId'):
        upstream=db.execute("SELECT * FROM renders WHERE id=?",(source['sourceCaptureId'],)).fetchone()
        if upstream and json.loads(upstream['recipe']).get('autoPipelineJob')==source['id']:source=describe(upstream)
    final_id=source.get('autoPipelineJob') or source['id']
    final_row=db.execute("SELECT * FROM renders WHERE id=?",(final_id,)).fetchone()
    final=describe(final_row) if final_row else None
    result=dict(sourceCaptureId=source['id'],finalCaptureId=final_id,kind=source['kind'],lens=source['lens'],
                capturedAt=source['created'],receiptStatus='processing',processingStage='ray render',
                recorded=True,rayRender=dict(status=source['status'],framesCompleted=source['completed'],framesTotal=source['frames']),
                finalInference=dict(status='not started' if final_id!=source['id'] else 'not required'),
                phoneSync=dict(status='not ready'),syncedToPhone=False)
    if source['status']=='cancelled' or (source.get('renderedDeleted') and (not final or final_id==source['id'])):
        result.update(receiptStatus='cancelled',processingStage='capture removed')
    elif source['status']=='failed':
        result.update(receiptStatus='failed',failure=source.get('error') or 'Ray render failed')
    elif source['status']!='ready':
        pass
    elif final_id!=source['id'] and (not final or final['status']!='ready'):
        inference=_pipeline_progress(data,source['id'],final_id)
        if not inference:inference=dict(status='queued' if source.get('autoPipelineQueued') else 'awaiting queue')
        result.update(processingStage='final inference',finalInference=inference)
        if source.get('autoPipelineError') or inference.get('status') in ('failed','stopped') or (final and final['status']=='failed'):
            result.update(receiptStatus='failed',failure=source.get('autoPipelineError') or (final or {}).get('error') or 'Final inference failed')
            result['finalInference']['status']='failed'
    elif final and final.get('renderedDeleted'):
        result.update(receiptStatus='cancelled',processingStage='capture removed')
    elif final:
        if final_id!=source['id']:result['finalInference']=dict(status='complete',framesCompleted=final['completed'],framesTotal=final['frames'])
        result['processingStage']='phone sync'
        result['phoneSync']=dict(status='delivered' if final['phone'] else 'pending')
        if final['phone']:
            result.update(receiptStatus='ready',processingStage='complete',syncedToPhone=True,
                          file=final_id+('.mp4' if final['kind']=='video' else '.jpg'))
    return result


def tracked_media(db,source_id):
    db.execute("INSERT OR IGNORE INTO resident_media_receipts(source,state) VALUES(?,?)",(source_id,''))


def media_changes(db,data=None):
    """Persist stage transitions once; progress comes directly from live receipts."""
    changes=[]
    for row in db.execute("SELECT source,state FROM resident_media_receipts").fetchall():
        status=media_readiness(db,row[0],data)
        if not status:continue
        identity=json.dumps([status['receiptStatus'],status['processingStage'],status['finalCaptureId'],
                             status['rayRender']['status'],status['finalInference']['status'],status['phoneSync']['status']])
        if row[1]==identity:continue
        db.execute("UPDATE resident_media_receipts SET state=? WHERE source=?",(identity,row[0]))
        changes.append(status)
    return changes


def synced_filename(db,selection):
    """Resolve a stable exact capture identity to its actual delivered filename."""
    if not isinstance(selection,str):
        raise ValueError('Choose an exact synced capture ID or filename')
    match=re.fullmatch(r'([a-f0-9]{32})(?:\.(jpg|mp4))?',selection)
    if not match:
        raise ValueError('Choose an exact synced capture ID or filename')
    row=db.execute("SELECT id,recipe,status,phone FROM renders WHERE id=?",(match[1],)).fetchone()
    if row and json.loads(row['recipe']).get('autoPipelineJob'):
        final=json.loads(row['recipe'])['autoPipelineJob']
        row=db.execute("SELECT id,recipe,status,phone FROM renders WHERE id=?",(final,)).fetchone()
    if not row or row['status']!='ready' or not row['phone']:
        raise ValueError('That exact capture is not synced to the phone')
    kind=json.loads(row['recipe'])['kind']
    if kind not in CAPTURES:
        raise ValueError('Capture is not a photo or video')
    ext='mp4' if kind=='video' else 'jpg'
    if match[2] and match[2]!=ext:
        raise ValueError('That capture has a different actual file type')
    return row['id']+'.'+ext


def items(db,uid=None):
    if uid is not None:
        row=db.execute("SELECT * FROM renders WHERE id=? AND status!='cancelled'",(uid,)).fetchone()
        return describe(row) if row else None
    # The gallery lazily loads visible previews. Return every non-cancelled
    # capture in date order so older items remain accessible.
    return [describe(row) for row in db.execute("""SELECT * FROM renders
        WHERE status!='cancelled' ORDER BY created DESC,rowid DESC""")]


_TILES = re.compile(rb'\bRendered (\d{1,7})/(\d{1,7}) Tiles?\b')
_SAMPLES = re.compile(rb'\bSample (\d{1,7})/(\d{1,7})\b')


def _render_progress(data,item):
    """Read only the tail of this capture's current worker log. Never expose log text."""
    uid=item['id']
    if not re.fullmatch('[a-f0-9]{32}',uid): return
    root=gallery(data)
    folder=root/'.frames'/uid
    try:
        if any(p.is_symlink() for p in (root,folder.parent,folder)):return
        def log_reader(name,flags):
            return os.open(name,flags|os.O_NOFOLLOW|os.O_NONBLOCK)
        with open(folder/'render.log','rb',opener=log_reader) as log:
            info=os.fstat(log.fileno())
            if not stat.S_ISREG(info.st_mode):return
            # A retry may briefly see the old log before Blender starts.
            plan=folder/'plan.json'
            if plan.exists() and info.st_mtime_ns<plan.stat().st_mtime_ns:return
            log.seek(max(0,info.st_size-16384))
            tail=log.read(16384)
    except OSError:
        # Work is removed as soon as the master and poster have been published.
        return
    item['logAge']=max(0,int(time.time()-info.st_mtime))
    if item['frames']!=1 or item['completed']:return
    for line in reversed(tail.splitlines()):
        tiles=_TILES.search(line)
        sample=_SAMPLES.search(line)
        if not (tiles or sample):continue
        for match,key,total in ((tiles,'tilesDone','tilesTotal'),(sample,'sample','samples')):
            if match:
                n,m=map(int,match.groups())
                if n<=m and m>0:
                    item[key],item[total]=n,m
        break


def _queue_positions(db,items):
    """Include captures outside the gallery page when reporting queue positions."""
    queued={item['id']:item for item in items if item['status']=='queued'}
    if queued:
        # Match studio.claim, including its still-photo priority and tie breaker.
        rows=db.execute("""SELECT id FROM renders WHERE status='queued'
                    ORDER BY priority DESC,CASE WHEN json_extract(recipe,'$.frames')=1 THEN 0 ELSE 1 END,
                             created,rowid""")
        for rank,(uid,) in enumerate(rows,1):
            if uid in queued:
                queued.pop(uid)['queuePosition']=rank
                if not queued:break
    return items


def progress(db,data,items):
    _queue_positions(db,items)
    for item in items:
        if item['status']=='rendering':_render_progress(data,item)
    return items


def resident_pending(db,data=None):
    """All unfinished captures, including rendered items awaiting phone delivery."""
    rows=db.execute("""SELECT r.* FROM renders r WHERE r.status!='cancelled' AND (r.status!='ready' OR r.phone=0)
                          AND NOT coalesce(json_extract(r.recipe,'$.renderedDeleted'),0)
                          AND NOT EXISTS (SELECT 1 FROM renders f WHERE f.id=json_extract(r.recipe,'$.autoPipelineJob') AND f.status='ready' AND f.phone=1)
                       ORDER BY r.created,r.rowid""")
    items=_queue_positions(db,[describe(row) for row in rows])
    result=[]
    for item in items:
        fact={k:item[k] for k in ('id','kind','lens','status','frames','fps','width','height','queuePosition') if k in item}
        fact.update(capturedAt=item['created'],framesCompleted=item['completed'],syncedToPhone=item['phone'])
        if item.get('autoPipelineJob') and item['status']=='ready':
            fact.update(status='final inference failed' if item.get('autoPipelineError') else 'final inference pending',finalCaptureId=item['autoPipelineJob'])
        if item['kind']=='video':fact['durationSeconds']=item['frames']/item['fps']
        readiness=media_readiness(db,item['id'],data)
        if readiness:
            fact.update({k:readiness[k] for k in ('sourceCaptureId','finalCaptureId','receiptStatus','processingStage','rayRender','finalInference','phoneSync','syncedToPhone')})
            if readiness.get('failure'):fact['failure']=readiness['failure']
        result.append(fact)
    return result


def cancel(db,uid):
    # Atomic with the worker claim; do not throw away an existing capture or
    # interrupt a job that has already been claimed by the active renderer.
    changed=db.execute("UPDATE renders SET status='cancelled',error='' WHERE id=? AND status='queued'",(uid,)).rowcount
    row=db.execute("SELECT status FROM renders WHERE id=?",(uid,)).fetchone()
    return bool(changed or (row and row[0]=='cancelled'))


def prioritize(db,uid):
    row=db.execute("SELECT status,priority FROM renders WHERE id=?",(uid,)).fetchone()
    if not row or row[0]!="queued":return False
    first=db.execute("SELECT id FROM renders WHERE status='queued' ORDER BY priority DESC,CASE WHEN json_extract(recipe,'$.frames')=1 THEN 0 ELSE 1 END,created,rowid LIMIT 1").fetchone()
    if first and first[0]==uid:return True
    priority=db.execute("SELECT COALESCE(MAX(priority),0)+1 FROM renders").fetchone()[0]
    return bool(db.execute("UPDATE renders SET priority=? WHERE id=? AND status='queued'",(priority,uid)).rowcount)



def variants(db, item):
    row=db.execute("SELECT r.recipe,p.image IS NOT NULL AND length(p.image)>0 FROM renders r LEFT JOIN photos p USING(id) WHERE r.id=?", (item['id'],)).fetchone()
    plan=json.loads(row[0]) if row else {}
    derived=plan.get('variant')=='photorealistic'
    if derived:
        return dict(raw=False,rendered=False,result=True)
    if plan.get('kind')=='video':
        state=plan.get('state')
        timeline=plan.get('timeline')
        raw=bool(isinstance(state,dict) and isinstance(state.get('clock'),(int,float)) and (timeline is None or len(timeline)==plan['frames']))
    else:
        raw=bool(row and row[1])
    return dict(raw=raw and not plan.get('rawDeleted'),
                rendered=not plan.get('rawOnly') and not plan.get('renderedDeleted'),
                result=False)


def delete_variant(db,uid,variant=None):
    item=items(db,uid)
    if not item:
        row=db.execute("SELECT status FROM renders WHERE id=?",(uid,)).fetchone()
        return (variant or 'capture',True) if row and row[0]=='cancelled' else (variant,False)
    available=variants(db,item)
    if variant is None:
        # Existing clients display the master by default. Never silently
        # interpret deletion of a displayed lighting pass as both variants.
        variant='result' if item.get('variant')=='photorealistic' else 'raw' if item.get('rawOnly') else 'rendered'
    if variant not in available:raise ValueError('Unknown media variant')
    if not available[variant]:return variant,True
    if variant=='result' or not any(v for k,v in available.items() if k!=variant):
        return variant,delete_capture(db,uid)
    text,status=db.execute("SELECT recipe,status FROM renders WHERE id=?",(uid,)).fetchone()
    plan=json.loads(text)
    if variant=='raw':
        plan['rawDeleted']=True
        if not db.execute("SELECT 1 FROM messages WHERE photo=? LIMIT 1",(uid,)).fetchone():
            db.execute("UPDATE photos SET image=NULL WHERE id=?",(uid,))
        db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(plan,separators=(',',':')),uid))
    else:
        plan['renderedDeleted']=True
        # A not-yet-queued automatic conversion must not recreate this
        # output. Existing independent transform receipts remain intact.
        for key in ('autoPipelineJob','autoPipelineQueued','autoPipelineError','autoPipelineControls'):
            plan.pop(key,None)
        if plan.get('kind')=='video' and plan.get('timeline') and status=='ready':
            if not db.execute("SELECT 1 FROM messages WHERE photo=? LIMIT 1",(uid,)).fetchone():
                db.execute("UPDATE photos SET image=NULL WHERE id=?",(uid,))
        db.execute("UPDATE renders SET recipe=?,status='ready',completed=0,error='',phone=0,next_copy=0 WHERE id=?",(json.dumps(plan,separators=(',',':')),uid))
    return variant,True


def cleanup_deleted_variants(world,data,uid=None):
    # Only erase files for the named variant, after an active renderer has
    # released its scene dependencies. Never touch separately identified copies.
    with world.lock,world.db:
        query="SELECT id,recipe,status FROM renders WHERE status!='cancelled' AND (json_extract(recipe,'$.rawDeleted') OR json_extract(recipe,'$.renderedDeleted'))"
        rows=world.db.execute(query+(" AND id=?" if uid is not None else ""), (uid,) if uid is not None else ()).fetchall()
        root=gallery(data)
        if root.is_symlink():return
        for row in rows:
            key=row['id']
            if key==getattr(world,'active_render_id',None) or not re.fullmatch('[a-f0-9]{32}',key):continue
            plan=json.loads(row['recipe'])
            if plan.get('rawDeleted'):
                try:(root/(key+'.raw.controls.zip')).unlink(missing_ok=True)
                except OSError:pass
                if row['status']=='ready':
                    try:(root/'.view-scenes'/(key+'.bin')).unlink(missing_ok=True)
                    except OSError:pass
                    # A completed lighting pass no longer depends on its
                    # original replay recipe. Keep metadata and result bytes.
                    capture_refinement.discard(world.db,data,key)
                    for field in ('capturePhysical','timeline','state','ownerViewPacket','captureCamera','portraitDigest','models'):
                        plan.pop(field,None)
                    world.db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(plan,separators=(',',':')),key))
            if plan.get('renderedDeleted'):
                for suffix in ('.jpg','.mp4','.poster.jpg','.controls.zip'):
                    try:(root/(key+suffix)).unlink(missing_ok=True)
                    except OSError:pass
                folder=root/'.frames'/key
                if not folder.parent.is_symlink() and not folder.is_symlink():
                    shutil.rmtree(folder,ignore_errors=True)

def delete_capture(db,uid):
    """Remove exactly the selected photo or video, at any lifecycle stage."""
    changed=db.execute("UPDATE renders SET status='cancelled',error='' WHERE id=? AND status!='cancelled'",(uid,)).rowcount
    row=db.execute("SELECT status FROM renders WHERE id=?",(uid,)).fetchone()
    return bool(changed or (row and row[0]=='cancelled'))


def cleanup_cancelled(world,data,uid=None):
    cleanup_deleted_variants(world,data,uid)
    # Cancellation is a durable receipt, not a gallery item. Clear only
    # cancelled material; an existing conversation's attachment is immutable.
    with world.lock:
        with world.db:
            query="SELECT id FROM renders WHERE status='cancelled'"
            args=()
            if uid is not None:query+=" AND id=?";args=(uid,)
            rows=world.db.execute(query,args).fetchall()
            # A cancelled active render must relinquish its files before cleanup.
            rows=[row for row in rows if row['id']!=getattr(world,'active_render_id',None)]
            ids={row['id'] for row in rows}
            if not ids:return
            changed=False
            if world.s.get('photoId') in ids:
                world.s['photoId']=None
                world.s.pop('photoSource',None)
                changed=True
            if (world.s.get('lastRecording') or {}).get('id') in ids:
                world.s.pop('lastRecording',None)
                changed=True
            removable=[]
            for row in rows:
                key=row['id']
                if world.db.execute('SELECT 1 FROM messages WHERE photo=? LIMIT 1',(key,)).fetchone():continue
                # Keep the photo identity to satisfy renders' foreign key;
                # the cancelled render keeps only its idempotent receipt.
                world.db.execute('UPDATE photos SET image=NULL WHERE id=? AND image IS NOT NULL',(key,))
                world.db.execute("UPDATE renders SET recipe='{}',completed=0,phone=0,next_copy=0 WHERE id=? AND status='cancelled' AND (recipe!='{}' OR completed!=0 OR phone!=0 OR next_copy!=0)",(key,))
                capture_refinement.discard(world.db,data,key)
                removable.append(key)
            if changed:world.persist()
        # Only exact capture paths under the private gallery. A failed cleanup
        # is retried on the next startup or idempotent cancellation.
        root=gallery(data)
        if root.is_symlink():return
        for key in removable:
            if not re.fullmatch('[a-f0-9]{32}',key):continue
            for ext in ('.jpg','.mp4','.poster.jpg','.controls.zip','.raw.controls.zip'):
                candidate=root/(key+ext)
                try:candidate.unlink(missing_ok=True)
                except OSError:pass
            (root/'.view-scenes'/(key+'.bin')).unlink(missing_ok=True)
            folder=root/'.frames'/key
            if not folder.parent.is_symlink() and not folder.is_symlink():
                try:shutil.rmtree(folder)
                except OSError:pass


def retry(db,uid):
    if not db.execute("""UPDATE renders SET status='queued',error='',attempt=attempt+1
                          WHERE id=? AND status='failed'""",(uid,)).rowcount:
        raise ValueError('No failed render')


def gallery(data):
    return Path(data)/'Gallery'


def path(data,item,preview=False):
    uid=item['id']
    if not re.fullmatch('[a-f0-9]{32}',uid): raise ValueError('Invalid camera identity')
    ext='.poster.jpg' if preview else '.mp4' if item['kind']=='video' else '.jpg'
    return gallery(data)/(uid+ext)


def control_path(data,item):
    uid=item['id']
    if not re.fullmatch('[a-f0-9]{32}',uid):raise ValueError('Invalid camera identity')
    return gallery(data)/(uid+'.controls.zip')


def thread(db,rows):
    # Stable capture IDs allow a bubble opened before completion to acquire
    # its own master even after another shutter release.
    for msg in rows:
        if not msg['photo']: continue
        row=db.execute("""SELECT renders.* FROM renders JOIN messages ON messages.photo=renders.id
                          WHERE messages.id=? AND renders.status!='cancelled'""",(msg['id'],)).fetchone()
        if row:
            item=describe(row)
            if item.get('autoPipelineJob'):
                final=items(db,item['autoPipelineJob'])
                if final and final['status']=='ready':item=final
                elif item['status']=='ready':item=dict(item,status='converting')
            msg.update(mediaId=item['id'],kind=item['kind'],quality=item['status'])
    return rows

