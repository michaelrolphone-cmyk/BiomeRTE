"""Durable, measured native motion observations; not a replay skill library.

A raw attempt and its outcome are retained independently of model training.
No inferred label, replay routine, or positive claim is manufactured from
accepted commands. The learning adapter takes explicit reviewed references.
"""
import json,zlib,math
from copy import deepcopy

def _pack(value):
    return zlib.compress(json.dumps(value,separators=(',',':'),allow_nan=False).encode(),6)
def _unpack(value):
    return json.loads(zlib.decompress(value))

def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS native_motion_samples(
        operation TEXT NOT NULL,clock REAL NOT NULL,progress REAL NOT NULL,body BLOB NOT NULL,
        PRIMARY KEY(operation,clock,progress))""")
    db.execute("""CREATE TABLE IF NOT EXISTS native_motion_outcomes(
        operation TEXT PRIMARY KEY,finished REAL NOT NULL,body BLOB NOT NULL)""")

def record(world,action,measurement):
    if not action.get('id') or action.get('action') in ('read','text','memory','wait','sleep','phone_result'):
        return False
    initialize(world.db)
    observation=dict(measurement,operationId=action['id'],action=action['action'],
                     target=action.get('target',''),started=action['start'],
                     phoneHeld=bool(world.s.get('phoneHeld')))
    world.db.execute("INSERT OR IGNORE INTO native_motion_samples VALUES(?,?,?,?)",
        (action['id'],measurement['clock'],measurement['progress'],_pack(observation)))
    return True

def finalize(world,action,now,error):
    operation=action.get('id')
    if not operation:return None
    initialize(world.db)
    n=world.db.execute("SELECT count(*) FROM native_motion_samples WHERE operation=?",(operation,)).fetchone()[0]
    if not n:return None
    actual=deepcopy(world.s.get('lastOutcome') or {})
    verified=(actual.get('articulation') or {}).get('requestedControlsReached') is True
    verified=verified or (actual.get('toolContact') or {}).get('verification')=='observed-contact'
    verified=verified or bool((action.get('fabricReceipt') or {}).get('ok'))
    verified=verified or (actual.get('face') or {}).get('requestedControlsReached') is True
    # Ordinary native plan completion is not automatically contact success.
    # Its actual sampled motion remains useful to inspect and explicitly label.
    status='failed' if error else 'verified' if verified else 'measured'
    outcome=dict(status=status,ok=not bool(error),error=error,receipt=actual,
                 operationId=operation,action=action['action'],target=action.get('target',''),
                 started=action['start'],finished=now,sampleCount=n)
    world.db.execute("INSERT OR REPLACE INTO native_motion_outcomes VALUES(?,?,?)",(operation,now,_pack(outcome)))
    return {k:outcome[k] for k in ('operationId','action','target','started','finished','status','sampleCount')}

def examples(world,operationIds):
    initialize(world.db)
    result=[]
    for op in dict.fromkeys(operationIds):
        row=world.db.execute("SELECT body FROM native_motion_outcomes WHERE operation=?",(op,)).fetchone()
        if not row:raise ValueError("No completed measured native operation with reference "+str(op))
        outcome=_unpack(row[0])
        samples=[_unpack(row[0]) for row in world.db.execute(
            "SELECT body FROM native_motion_samples WHERE operation=? ORDER BY clock,progress",(op,))]
        result.append(dict(operationId=op,action=outcome['action'],target=outcome['target'],started=outcome['started'],
                        finished=outcome['finished'],outcome=outcome,samples=samples))
    return result

def recent(world,byte_budget):
    """Only a transport page: the complete evidence remains queryable."""
    initialize(world.db)
    rows=[];used=0
    for r in world.db.execute("SELECT body FROM native_motion_outcomes ORDER BY finished DESC"):
        item=_unpack(r[0]);row={k:item[k] for k in ('operationId','action','target','started','finished','status','sampleCount','error')}
        size=len(json.dumps(row).encode())
        if rows and used+size>byte_budget:break
        used+=size;rows.append(row)
    return rows
