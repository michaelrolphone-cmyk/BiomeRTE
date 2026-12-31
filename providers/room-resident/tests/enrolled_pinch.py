"""Isolated, fixed-time enrolled hand/cloth contact experiment."""
import json, os
import textiles
s=dict(x=0,z=0,yaw=0.,posture="standing",silk=True,outfit="Pink",room={},physicalEpoch=1,
       roomRevision="test",hair="HairLoose",paused=True)
target=[-.17,.771,.28]
textiles.supply(s,dict(kind='table',center=[-.17,.762,.45]))
textiles.supply(s,dict(kind='panel',width=.04,length=.04,center=target))
states=[]
detail=os.environ.get('PINCH_TEST','full')
if detail not in ('full','take','quick'):raise ValueError('Expected full, take or quick')
i=0
def add(action,u,start,end):
    global i
    i+=1
    cmd=dict(action=action,id="cloth-2",hand="right",uv=[.02,.02],start=start,goal=end)
    frame=dict(s,action=action,actionId=action,physicalElapsed=i/45,progress=u,clock=1+i/45)
    textiles.apply_sample(frame,dict(textileOperation=cmd))
    states.append(frame)
for k in ([0,1] if detail=='quick' else range(55)):
    add("take_textile",k if detail=='quick' else k/54,target,target)
if detail=="full":
    moved=[target[0],target[1]+.01,target[2]]
    for k in range(55):add("move_textile",k/54,target,moved)
    for k in range(55):add("release_textile",k/54,moved,moved)
print(json.dumps(states))
