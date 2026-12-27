"""Durable, measured native motion observations; not a replay skill library.

A raw attempt and its outcome are retained independently of model training.
No inferred label, replay routine, or positive claim is manufactured from
accepted commands. New labels require explicit review. Existing policies can
update response estimates on a measured, voluntarily chosen invocation.
"""
import json,zlib
from copy import deepcopy

def _raw(value):
    return json.dumps(value,separators=(',',':'),allow_nan=False).encode()
def _pack(value):
    return zlib.compress(_raw(value),6)
def _unpack(value):
    return json.loads(zlib.decompress(value))

# Independently compressed observations remain randomly accessible and can
# recover without an earlier frame. A measured cross-frame dictionary/delta
# experiment saved negligible space, so no fragile dependency is retained.
def _samples(db,op):
    return [_unpack(r[0]) for r in db.execute(
        "SELECT body FROM native_motion_samples WHERE operation=? ORDER BY clock,progress",(op,))]

def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS native_motion_samples(
        operation TEXT NOT NULL,clock REAL NOT NULL,progress REAL NOT NULL,body BLOB NOT NULL,
        PRIMARY KEY(operation,clock,progress))""")
    db.execute("""CREATE TABLE IF NOT EXISTS native_motion_outcomes(
        operation TEXT PRIMARY KEY,finished REAL NOT NULL,body BLOB NOT NULL)""")

    db.execute("CREATE INDEX IF NOT EXISTS motion_recent_outcomes ON native_motion_outcomes(finished DESC)")


def record(world,action,measurement):
    if not action.get('id') or action.get('action') in ('read','text','memory','wait','sleep','phone_result'):
        return False
    initialize(world.db)
    if world.db.execute('SELECT 1 FROM native_motion_outcomes WHERE operation=?',(action['id'],)).fetchone():
        return False
    observation=dict(measurement,operationId=action['id'],action=action['action'],
                     target=action.get('target',''),started=action['start'],motionRig=world.s.get('motionRig'),
                     phoneHeld=bool(world.s.get('phoneHeld')))
    inserted=world.db.execute("INSERT OR IGNORE INTO native_motion_samples VALUES(?,?,?,?)",
        (action['id'],measurement['clock'],measurement['progress'],_pack(observation))).rowcount
    return bool(inserted)

def _summary(outcome):
    return {k:outcome[k] for k in ('operationId','action','target','started','finished','status','sampleCount',
            'modelSkill','modelVersion','modelRevision','practice') if k in outcome}


def finalize(world,action,now,error):
    operation=action.get('id')
    if not operation:return None
    initialize(world.db)
    existing=world.db.execute("SELECT body FROM native_motion_outcomes WHERE operation=?",(operation,)).fetchone()
    if existing:return _summary(_unpack(existing[0]))
    n=world.db.execute("SELECT count(*) FROM native_motion_samples WHERE operation=?",(operation,)).fetchone()[0]
    if not n:return None
    actual=deepcopy(world.s.get('lastOutcome') or {})
    if actual.get('id',operation)!=operation:actual={}
    art=actual.get('articulation') or {}
    verified=art.get('requestedControlsReached') is True and art.get('fittedBodyStatus')!='measured' and actual.get('receiptStatus')!='measured-partial'
    verified=verified or (actual.get('toolContact') or {}).get('verification')=='observed-contact'
    verified=verified or bool((action.get('fabricReceipt') or {}).get('ok'))
    verified=verified or ((actual.get('face') or {}).get('requestedControlsReached') is True and actual.get('receiptStatus')!='measured-partial')
    # Ordinary native plan completion is not automatically contact success.
    # Its actual sampled motion remains useful to inspect and explicitly label.
    unknown=bool(action.get('outcomeUncertain') or action.get('notExecuted') or not actual)
    status='failed' if error or actual.get('ok') is False else 'unknown' if unknown else 'verified' if verified else 'measured'
    outcome=dict(status=status,ok=status in ('measured','verified'),error=error,receipt=actual,
                 motionRig=world.s.get('motionRig'),
                 operationId=operation,action=action['action'],target=action.get('target',''),
                 started=action['start'],finished=now,sampleCount=n)
    plan=action.get('learnedMotion') or {}
    if plan.get('skill'):
        import motion_practice
        name=plan['skill']
        book=world.s.get('motorSkills',{})
        current=book.get(name)
        outcome.update(modelSkill=name,modelVersion=plan['version'],modelRevision=plan.get('revision'))
        if (current and current.get('version')==plan['version']
                and (not current.get('motionRig') or current['motionRig']==world.s.get('motionRig'))
                and (not plan.get('revision') or not hasattr(book,'catalog') or book.catalog.head(name)==plan['revision'])):
            # Persist in the same transaction as the immutable evidence.
            try:
                candidate=motion_practice.refine(current,plan,_samples(world.db,operation),outcome)
                if candidate:
                    if world.s.get('motionRig'):candidate['motionRig']=world.s['motionRig']
                    _raw(candidate)
                    book[name]=candidate
                    outcome['practice']=candidate['practice']
                    world.s['lastPractice']=dict(candidate['practice'],name=name,version=candidate['version'],runs=candidate['runs'])
            except (ArithmeticError,ValueError,TypeError,KeyError,IndexError) as exc:
                outcome['practice']={'status':'retained measurements only','reason':str(exc)}
        else:
            outcome['practice']={'status':'model changed during motion, retained measurements only'}
    world.db.execute("INSERT INTO native_motion_outcomes VALUES(?,?,?)",(operation,now,_pack(outcome)))
    return _summary(outcome)

def examples(world,operationIds):
    initialize(world.db)
    result=[]
    for op in dict.fromkeys(operationIds):
        row=world.db.execute("SELECT body FROM native_motion_outcomes WHERE operation=?",(op,)).fetchone()
        if not row:raise ValueError("No completed measured native operation with reference "+str(op))
        outcome=_unpack(row[0])
        samples=_samples(world.db,op)
        result.append(dict(operationId=op,action=outcome['action'],target=outcome['target'],started=outcome['started'],
                        finished=outcome['finished'],outcome=outcome,samples=samples))
    return result

def recent(world,byte_budget):
    """Only a transport page: the complete evidence remains queryable."""
    initialize(world.db)
    rows=[];used=0
    for r in world.db.execute("SELECT body FROM native_motion_outcomes ORDER BY finished DESC"):
        item=_unpack(r[0]);row={k:item[k] for k in ('operationId','action','target','started','finished','status','sampleCount','error')}
        if item.get('modelSkill'):
            row.update(modelSkill=item['modelSkill'],modelVersion=item['modelVersion'],
                       practiceStatus=(item.get('practice') or {}).get('status'))
        size=len(json.dumps(row).encode())
        if rows and used+size>byte_budget:break
        used+=size;rows.append(row)
    return rows

def recover(world,action,now):
    """Reconcile interrupted native articulation to the last actual frame.

    Wall time while the renderer was offline is not real physical movement.
    Preserve the operation/label, its requested motion, and measured data.
    """
    if not (action.get('articulationPlan') or action.get('facePlan') or action.get('learnedMotion')):return
    if action.get('articulationReceipt') or action.get('faceReceipt') or action.get('policyFailure'):return
    initialize(world.db)
    row=world.db.execute("SELECT body FROM native_motion_samples WHERE operation=? ORDER BY clock DESC,progress DESC LIMIT 1",(action['id'],)).fetchone()
    latest=_unpack(row[0]) if row else None
    phase=latest['progress'] if latest else 0.
    action['start']=now-phase*action['duration']
    world.s['time']=now
    if world.s.get('paused'):world.s['pauseTime']=now
    if latest:
        world.s['clock']=max(world.s['clock'],latest['clock'])
        if action.get('learnedMotion'):
            action['policyObservation']=latest
            action['policyGeneration']=max(action.get('policyGeneration',0),latest.get('policyGeneration',-1)+1)


def coupled_boundary(world,action,stage):
    """Persist with the state transaction. Keep raw geometry out of prompts.

    Initial and final material points, velocities and contact histories make
    an interrupted transfer inspectable without a live solver or an inferred
    target. Absence of an observed mesh is distinct from a rest mesh.
    """
    cmd=action.get('fabricOperation') or action.get('textileOperation')
    if not cmd:return
    world.db.execute("""CREATE TABLE IF NOT EXISTS native_motion_boundaries(
        operation TEXT NOT NULL,stage TEXT NOT NULL,body BLOB NOT NULL,
        PRIMARY KEY(operation,stage))""")
    s=world.s
    fields=('physicalEpoch','x','z','yaw','distance','posture','clock','objects',
            'physicalStop','fabricHold','quiltSurface','phoneHeld','outfit')
    if action.get('textileOperation'):fields+=('textiles',)
    data=dict(command=cmd,rootPath=action.get('poses'),frame=action.get('physicalFrame'),
              state={k:s[k] for k in fields if k in s})
    world.db.execute('INSERT OR IGNORE INTO native_motion_boundaries VALUES(?,?,?)',
                     (action['id'],stage,_pack(data)))
