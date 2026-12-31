"""Shared native context accounting for the resident's independent thoughts."""
import base64,contextlib,io,json,math,os,shutil,subprocess,threading
from pathlib import Path

# Reasoning-only starting budgets. A resident can suggest any other budget
# within actual resource capacity; these do not limit final output.
STARTING={'quick':0,'reflect':256,'critical':768,'deep':2048}
DEPTHS=tuple(STARTING)
FINAL_RESERVE=768 # space reserved for a complete structured decision, not a cutoff
SDK_SCRIPT=r'''
import fs from 'node:fs';import os from 'node:os';import path from 'node:path';import {createRequire} from 'node:module';import {pathToFileURL} from 'node:url';
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const roots=[process.env.ROOM_LMSTUDIO_SDK_ROOT,input.root,path.join(os.homedir(),'.lmstudio/extensions/plugins/lmstudio/rag-v1')].filter(Boolean);
let sdk;
for(const root of roots){try{sdk=await import(pathToFileURL(createRequire(path.join(root,'package.json')).resolve('@lmstudio/sdk')).href);break;}catch(e){}}
if(!sdk)throw Error('The local LM Studio token-count capability is unavailable');
const apiToken=fs.readFileSync(path.join(os.homedir(),'.local/share/biome-lmstudio/api-token'),'utf8').trim();
const c=new sdk.LMStudioClient({baseUrl:'ws://127.0.0.1:1234',apiToken});
try{
 const m=(await c.llm.listLoaded()).find(x=>x.identifier===input.model);
 if(!m)throw Error('The requested inference instance is not loaded');
 const template=input.generated ?? await m.applyPromptTemplate(sdk.Chat.from(input.messages));
 if(input.audit){
   const tokens=Array.from(await m.tokenize(template));
   console.log(JSON.stringify({context:await m.getContextLength(),tokens}));
 }else{
   console.log(JSON.stringify({context:await m.getContextLength(),textTokens:await m.countTokens(template)}));
 }
}finally{await c[Symbol.asyncDispose]();}
'''

def measure(body):
    # Use the actual loaded model's tokenizer and context length, not a
    # character-count heuristic or a second inference. The current Qwen3.5
    # vision grid uses 32-pixel merged patches; ceil plus marker allowance
    # conservatively matches live 360x640 frames (observed 222 image tokens).
    from PIL import Image
    messages=[];visual=0
    for m in body['messages']:
        c=m['content']
        if isinstance(c,list):
            text=[]
            for part in c:
                if part.get('type')=='text':text.append(part['text'])
                elif part.get('type')=='image_url':
                    uri=part['image_url']['url']
                    with Image.open(io.BytesIO(base64.b64decode(uri.split(',',1)[1]))) as img:
                        w,h=img.size
                    grid=32 if 'qwen3.5' in body['model'].lower() else 16
                    visual+=math.ceil(w/grid)*math.ceil(h/grid)+16
            c='\n'.join(text)
        messages.append(dict(role=m['role'],content=c))
    out=_tokenize(dict(model=body['model'],messages=messages))
    return int(out['context']),int(out['textTokens'])+visual+16

def count_generated(model, text):
    try:
        return int(_tokenize(dict(model=model,generated=text))['textTokens'])
    except (OSError,ValueError,KeyError,IndexError,subprocess.SubprocessError):
        return None


def _tokenize(args):
    node=(shutil.which('node') or next((str(p) for p in (Path('/usr/local/bin/node'),Path.home()/'.lmstudio/.internal/utils/node') if p.is_file()),None))
    if not node:raise ValueError('Native token measurement is unavailable: Node runtime not found')
    args['root']=str(Path(__file__).parent)
    result=subprocess.run([node,'--input-type=module','-e',SDK_SCRIPT],input=json.dumps(args),text=True,capture_output=True)
    if result.returncode:raise ValueError('Native model token measurement failed; check the provider')
    out=json.loads(result.stdout.strip().splitlines()[-1])
    return out


class SharedContext:
    """Conservative actual token reservations and owner-selected admission.

    Do not assume that two prompts share native KV cells. An active, exact
    field request has priority over queued background thoughts; granted
    reservations remain intact. The quick thought's measured footprint is
    kept available when not superseded by that pending field. No deadline.
    """
    def __init__(self,publish,stop,caption_priority=None):
        self.publish=publish;self.stop=stop;self.cv=threading.Condition()
        self.caption_priority=caption_priority or (lambda:False)
        self.capacity=0;self.quick_need=0;self.active={};self.waiting={}

    def snapshot(self):
        with self.cv:
            return dict(capacity=self.capacity,captionPriority=bool(self.caption_priority()),reserved=sum(v['total'] for v in self.active.values()),
                        active={str(k):dict(v) for k,v in self.active.items()},
                        waiting={str(k):dict(v) for k,v in self.waiting.items()})

    def adjust(self,lane,capacity,prompt,wanted,*,lane_context=None,answer_reserve=None,strict=False):
        # A lane may request a smaller context/output allocation without
        # changing the measured shared native cache.
        answer=FINAL_RESERVE if answer_reserve is None else answer_reserve
        limit=min(capacity,lane_context) if lane_context is not None else capacity
        base=prompt+answer
        if base>limit or (strict and base+wanted>limit):
            raise ValueError('Measured input and requested reasoning/answer allocation do not fit the configured lane context')
        if type(wanted) is not int or wanted<0:raise ValueError('Invalid chosen reasoning budget')
        with self.cv:
            if lane not in self.active or capacity!=self.capacity:
                raise ValueError('The loaded model context changed during active inference')
            other={k:v for k,v in self.active.items() if k!=lane}
            if lane==1:self.quick_need=base
            remaining=capacity-sum(v['total'] for v in other.values())
            fast=0
            if lane!=1 and 1 not in other:
                fast=self.quick_need or base
                if base+fast>capacity and not other and 1 not in self.waiting:fast=0
            protected=self.active[lane].get('protectReasoning',False)
            if protected:
                # A refreshed thought may need the full cache. Let active
                # work drain rather than borrowing the requested reasoning.
                if other and remaining < min(capacity,base+wanted):return None
                fast=0
            space=remaining-fast
            if space<base:return None
            allocated=min(wanted,space-base,limit-base)
            if strict and allocated<wanted:return None
            if allocated<wanted and other and wanted<=capacity-fast-base:return None
            field=self.active[lane].get('fieldOperationId')
            self.active[lane]=dict(prompt=prompt,reasoning=allocated,requested=wanted,protectReasoning=protected,
                                   answerReserve=answer,laneContext=limit,total=base+allocated,state='generating')
            if field:self.active[lane]['fieldOperationId']=field
            self.publish(self.snapshot());self.cv.notify_all()
            return allocated

    @contextlib.contextmanager
    def reserve(self,lane,capacity,prompt,wanted,*,protect_reasoning=False,lane_context=None,answer_reserve=None,strict=False,field_operation=None):
        # Default answer space is a reservation, never a hidden output cap.
        answer=FINAL_RESERVE if answer_reserve is None else answer_reserve
        limit=min(capacity,lane_context) if lane_context is not None else capacity
        base=prompt+answer
        if base>limit or (strict and base+wanted>limit):
            raise ValueError('Measured input and requested reasoning/answer allocation do not fit the configured lane context')
        if type(wanted) is not int or wanted<0:raise ValueError('Invalid chosen reasoning budget')
        with self.cv:
            if self.active and self.capacity!=capacity:raise ValueError('The loaded model context changed during active inference')
            self.capacity=capacity
            if lane==1:self.quick_need=base
            self.waiting[lane]=dict(prompt=prompt,requested=wanted,protectReasoning=protect_reasoning,state='waiting for shared cache')
            if field_operation:self.waiting[lane]['fieldOperationId']=field_operation
            self.publish(self.snapshot());self.cv.notify_all()
            try:
                while True:
                    from resident_priority import check
                    check()
                    if self.stop.is_set():raise ValueError('Resident stopped')
                    priority=self.caption_priority()
                    # Owner-requested resource priority: do not cancel a
                    # granted thought. Hold only new admissions while the
                    # running thoughts drain; then captioning owns capacity.
                    blocked=priority and (lane!='training-caption' or any(k!='training-caption' for k in self.active))
                    # Only this exact bound field gets the owner-approved
                    # next-cache admission preference. Existing explicit
                    # caption priority and all active reservations stay intact.
                    first_field=next((k for k,v in self.waiting.items() if v.get('fieldOperationId')),None)
                    field_wait=(first_field is not None and first_field!=lane and lane!='training-caption')
                    state=('waiting for caption priority' if blocked else 'waiting for active field' if field_wait else 'waiting for shared cache')
                    if self.waiting[lane]['state']!=state:
                        self.waiting[lane]['state']=state;self.publish(self.snapshot())
                    if blocked or field_wait:self.cv.wait(.3);continue
                    remaining=self.capacity-sum(v['total'] for v in self.active.values())
                    # Reserve room for a measured rapid thought even if it
                    # is between calls. Don't create a deadlock if a large
                    # individual prompt physically cannot coexist with it.
                    fast=0
                    if lane!=1 and 1 not in self.active and not (priority and lane=='training-caption'):
                        fast=self.quick_need or base
                        if base+fast>capacity and not self.active and 1 not in self.waiting:fast=0
                    if protect_reasoning:
                        # FIFO for the resident lanes. A stream of small
                        # admissions must not starve an older, larger request.
                        first=(first_field if field_operation else next((k for k,v in self.waiting.items() if v.get('protectReasoning')),lane))
                        if first!=lane or remaining < min(capacity,base+wanted):
                            self.cv.wait(.3);continue
                        fast=0
                    space=remaining-fast
                    if space>=base:
                        allocated=min(wanted,space-base,limit-base)
                        if strict and allocated<wanted:
                            self.cv.wait(.3);continue
                        # A nonzero reasoning request should not silently
                        # turn into zero merely while other work occupies KV.
                        if allocated<wanted and self.active and wanted<=capacity-fast-base:
                            self.cv.wait(.3);continue
                        self.active[lane]=dict(prompt=prompt,reasoning=allocated,requested=wanted,protectReasoning=protect_reasoning,
                                               answerReserve=answer,laneContext=limit,total=base+allocated,state='generating')
                        if field_operation:self.active[lane]['fieldOperationId']=field_operation
                        self.waiting.pop(lane,None);self.publish(self.snapshot())
                        break
                    self.cv.wait(.3)
            except BaseException:
                self.waiting.pop(lane,None);self.publish(self.snapshot());self.cv.notify_all();raise
        try:yield allocated
        finally:
            with self.cv:
                self.active.pop(lane,None);self.publish(self.snapshot());self.cv.notify_all()
