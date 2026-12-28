
"""One-time operator placement, outside resident action history.

Execute only under a managed stopped native renderer/world boundary.
The scoped snapshot is immutable; restoration is only allowed against the
exact replacement snapshot, never while an unrelated newer quilt is active.
"""
import argparse, hashlib, json, os, pathlib, sqlite3, subprocess, sys, time
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import room_fabric
def normalized(x):return json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def digest(x):return hashlib.sha256(normalized(x)).hexdigest()
def main():
 p=argparse.ArgumentParser()
 p.add_argument('db',type=pathlib.Path);p.add_argument('archive',type=pathlib.Path)
 p.add_argument('--apply',action='store_true');p.add_argument('--restore',action='store_true')
 p.add_argument('--expected');p.add_argument('--native-stopped',action='store_true')
 a=p.parse_args()
 db=sqlite3.connect(a.db,timeout=5)
 if a.apply or a.restore:
  if not a.native_stopped or not a.expected:raise ValueError('Exact expected quilt digest and stopped native boundary required')
  db.execute('BEGIN IMMEDIATE')
 s=json.loads(db.execute('SELECT data FROM state WHERE id=1').fetchone()[0]);q=s['quiltSurface']
 if s.get('activity') or s.get('fabricHold') or q.get('grip'):raise ValueError('Native action/grip is active')
 old=digest(q)
 if a.expected and old!=a.expected:raise ValueError('Persisted quilt changed: '+old)
 if a.restore:
  saved=json.loads(a.archive.read_text())
  if old!=saved['newSha256'] or digest(saved['old'])!=saved['oldSha256']:raise ValueError('Exact archived quilt mismatch')
  replacement=saved['old']
 else:
  result=json.loads(subprocess.check_output(['/usr/local/bin/node',str(ROOT/'tools/quilt-owner-placement.mjs')],input=normalized(s)))
  replacement=result['placement']
  if not room_fabric.valid_checkpoint(replacement) or not room_fabric.valid_mechanics(replacement['mechanics']):raise ValueError('Invalid native checkpoint')
  replacement['ownerPlacement']={'kind':'floor-recovery','at':time.time(),'priorSha256':old,'proof':result['proof']}
  assert replacement['materialClock']==q['materialClock'] and replacement['seq']==q['seq']
  print(json.dumps({'oldSha256':old,'oldSeq':q['seq'],'oldEnergyJ':q['mechanics']['totalJ'],'newSha256':digest(replacement),'proof':result['proof']},sort_keys=True),flush=True)
  if not a.apply:return
  a.archive.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
  with os.fdopen(os.open(a.archive,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as f:
   f.write(normalized({'oldSha256':old,'newSha256':digest(replacement),'old':q,'new':replacement}));f.flush();os.fsync(f.fileno())
 before=digest({k:v for k,v in s.items() if k!='quiltSurface'})
 s['quiltSurface']=replacement
 assert digest({k:v for k,v in s.items() if k!='quiltSurface'})==before
 db.execute('UPDATE state SET data=? WHERE id=1',(normalized(s).decode(),));db.commit()
 print(json.dumps({'appliedSha256':digest(replacement),'otherStateSha256':before,'archive':str(a.archive)}))
if __name__=='__main__':main()
