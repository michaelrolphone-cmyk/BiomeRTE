from pathlib import Path
import json,math,sys
address=json.loads(Path('controlled-address.json').read_text())
topo=json.loads(Path('half-.25-dense-0.json').read_text())
ids=next(m for m in topo if m['id']==address['id'])['faces'][address['faceIndex']]
def read(label,key):return {m['id']:m['p'] for m in json.loads(Path(label+'-dense-'+str(key)+'.json').read_text())}
def sub(a,b):return [x-y for x,y in zip(a,b)]
def dot(a,b):return sum(x*y for x,y in zip(a,b))
def norm(a):return math.sqrt(dot(a,a))
def center(points):return [sum(points[i][k] for i in ids)/3 for k in range(3)]
full='controlled-1'
for p in sorted(Path('.').glob('controlled-*.jsonl')):
 label=p.name[:-6]
 if not Path(label+'-dense-initial.json').exists():continue
 baseline=read(label,'initial');initial=center(baseline[address['id']]);tangent=sub(baseline[address['id']][ids[1]],baseline[address['id']][ids[0]]);tangent=[v/norm(tangent) for v in tangent]
 for i in (0,1):
  if not Path(label+'-dense-'+str(i)+'.json').exists():continue
  row=next((x for l in p.read_text().splitlines() if (x:=json.loads(l)).get('type')=='loaded' and x.get('i')==i),{})
  current=read(label,i);delta=sub(center(current[address['id']]),initial);requested=(i+1)*.001;achieved=dot(delta,tangent)
  print(label,i,'patch displacement mm',round(norm(delta)*1000,6),'along requested mm',round(achieved*1000,6),'relative lag mm',round((requested-achieved)*1000,6),'capacity N',row.get('capacityN'))
  if label!=full and Path(full+'-dense-'+str(i)+'.json').exists():
   target=read(full,i)
   for article in current:
    d=sorted(math.dist(a,b)*1000 for a,b in zip(current[article],target[article]))
    print('  ',article,'full-reference dense drift rms/p95/max mm',round(math.sqrt(sum(x*x for x in d)/len(d)),6),round(d[round(.95*(len(d)-1))],6),round(d[-1],6))
