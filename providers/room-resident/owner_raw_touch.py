"""Owner-only live pointer events, independent of resident or screen polling."""
from collections import deque
import math
import threading
import uuid

class OwnerRawTouch:
    def __init__(self):
        self.condition=threading.Condition()
        self.session=self.tab=self.gesture=None
        self.active=set()
        self.queue=deque()
        self.inflight=None
        self.return_requested=False
        self.last_result=None

    def attach(self,session):
        with self.condition:
            self.session=session
            self.tab=self.gesture=None
            self.active.clear()
            self.queue.clear()
            self.inflight=None;self.return_requested=False;self.last_result=None
            self.condition.notify_all()

    def disconnect(self,session):
        with self.condition:
            if self.session!=session:return
            self.session=self.tab=self.gesture=None
            self.active.clear()
            requested=self.return_requested
            self.queue.clear()
            self.inflight=None;self.return_requested=False;self.last_result=None
            self.condition.notify_all()
            return requested

    def cancel(self):
        with self.condition:
            if self.session and self.active:
                # Drain queued accepted samples before releasing an open contact.
                self.queue.append({'batchId':uuid.uuid4().hex,'gesture':self.gesture,'tab':self.tab,'events':[{'phase':'cancel','id':0,'x':0,'y':0,'t':0,'pressure':0}]})
            self.active.clear()
            self.tab=self.gesture=None
            self.condition.notify_all()

    def request_return(self):
        with self.condition:
            self.return_requested=True
            self.cancel()
            return not self.queue and self.inflight is None

    def take_control(self):
        with self.condition:self.return_requested=False

    def return_ready(self):
        with self.condition:return self.return_requested and not self.queue and self.inflight is None

    def finish_return(self):
        with self.condition:self.return_requested=False

    def receipt(self,session,batch_id,ok):
        with self.condition:
            if session!=self.session:return False
            if batch_id==self.last_result:return True
            if not self.inflight or self.inflight.get('batchId')!=batch_id:return False
            failed=self.inflight;self.inflight=None;self.last_result=batch_id
            if not ok:
                # Do not replay the possibly executed contact. A later independent
                # gesture still owns its own DOWN and should not be discarded.
                identity=(failed.get('tab'),failed.get('gesture'))
                self.queue=deque(row for row in self.queue if (row.get('tab'),row.get('gesture'))!=identity)
                if (self.tab,self.gesture)==identity:
                    self.active.clear();self.tab=self.gesture=None
            self.condition.notify_all();return True

    @staticmethod
    def event(row):
        if not isinstance(row,dict) or set(row)!={'phase','id','x','y','t','pressure'}:raise ValueError('Invalid pointer event')
        phase=row['phase']
        if phase not in ('down','move','up','cancel') or type(row['id']) is not int:raise ValueError('Invalid pointer event')
        if not all(type(row[k]) in (int,float) and math.isfinite(row[k]) for k in ('x','y','t','pressure')):raise ValueError('Invalid pointer sample')
        if not (0<=row['x']<=1000 and 0<=row['y']<=1000 and 0<=row['pressure']<=1):raise ValueError('Invalid pointer position')
        return dict(row)

    def submit(self,w,data,private_preview,owner_protected=False):
        # The caller holds w.lock. Ownership and actual transport are checked
        # once for initial contact; view changes during motion are not expiry.
        if not w.s['paused'] or not w.device.live_observation() or w.device.session!=self.session or not self.session or not w.device.ui.get('rawTouch'):
            raise ValueError('Owner Android control unavailable')
        tab,gesture=data.get('tab'),data.get('gesture')
        if not isinstance(tab,str) or not tab or not isinstance(gesture,str) or not gesture:raise ValueError('Missing gesture identity')
        rows=data.get('events')
        if not isinstance(rows,list) or not rows:raise ValueError('Missing pointer samples')
        events=[self.event(row) for row in rows]
        with self.condition:
            if self.session!=w.device.session:raise ValueError('Handset reconnected')
            if self.return_requested:raise ValueError('Owner is returning control')
            new=gesture!=self.gesture or tab!=self.tab
            if new:
                if events[0]['phase']!='down':raise ValueError('Gesture has no initial contact')
                ui=w.device.ui
                # Public manual touches are physical events. The live stream may
                # display the preceding frame during an animation; no view hash
                # or age invalidates the owner's actual contact. Private preview
                # still requires the owner-authorized display.
                physical=ui.get('device')=='physical' and ui.get('physical') is True
                protected=ui.get('captureState')=='locked' or (ui.get('sensitive') and ui.get('blocked')!='unavailable')
                if (owner_protected or protected) and not private_preview:raise ValueError('Use the private owner display')
                basis=data.get('display')
                if physical:
                    # Actual displayed geometry is checked by the native sink at DOWN.
                    # Accessibility may be unavailable or may describe an older frame.
                    if (not isinstance(basis,dict) or any(type(basis.get(k)) is not int or basis[k]<=0 for k in ('width','height')) or
                        ('rotation' in basis and (type(basis['rotation']) is not int or basis['rotation'] not in (0,1,2,3)))):
                        raise ValueError('Android display geometry unavailable')
                elif basis is not None and not private_preview:
                    if (not isinstance(basis,dict) or any(
                            basis.get(k)!=ui.get(k) for k in ('width','height','rotation')
                            if ui.get(k) is not None)):
                        raise ValueError('Android display geometry changed')
                if self.active:self.cancel()
                self.gesture,self.tab=gesture,tab
            active=set(self.active)
            for row in events:
                phase,pid=row['phase'],row['id']
                if phase=='down':
                    if pid in active:raise ValueError('Repeated pointer down')
                    active.add(pid)
                elif phase=='cancel':active.clear()
                elif pid not in active:raise ValueError('Pointer is not down')
                elif phase=='up':active.remove(pid)
            self.active=active
            batch={'events':events,'batchId':uuid.uuid4().hex,'gesture':gesture,'tab':tab}
            if new and not private_preview and physical:
                batch['display']=[basis['width'],basis['height'],basis.get('rotation',-1)]
                batch['physical']=True
            elif new and not private_preview and ui.get('width') and ui.get('height'):
                batch['display']=[ui['width'],ui['height'],ui.get('rotation',-1)]
            self.queue.append(batch)
            if not active:self.gesture=self.tab=None
            self.condition.notify_all()

    def take(self,session):
        with self.condition:
            self.condition.wait_for(lambda:not session or self.session!=session or (self.queue and self.inflight is None),timeout=1)
            if not session or self.session!=session:return {'connected':False,'batches':[]}
            batches=[]
            if self.queue and self.inflight is None:
                self.inflight=self.queue.popleft();batches=[self.inflight]
            return {'connected':True,'batches':batches}
