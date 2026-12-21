"""Ephemeral owner display. Never attach private pixels or gestures to World."""
import secrets
import threading
import time


class OwnerTouch:
    def __init__(self):
        self.clear()

    def clear(self):
        if getattr(self,'pending',None):
            self.pending[1].set()
        self.pending=None
        self.tab=self.view=self.ticket=self.frame=None
        self.deadline=0

    @staticmethod
    def eligible(w,view):
        ui=w.device.current(time.time())
        return (w.s['paused'] and ui and ui['sensitive'] and ui['device']=='play'
                and not ui['physical'] and ui.get('blocked') in ('authentication','private')
                and view and ui['view']==view)

    def request(self,w,data):
        # Caller holds world.lock. Only the currently controlling owner tab
        # receives images. A closed tab releases the claim after inactivity.
        tab=data.get('tab')
        view=data.get('view')
        if not isinstance(tab,str) or len(tab)!=48 or not self.eligible(w,view):
            raise ValueError
        now=time.monotonic()
        if now>=self.deadline:self.clear()
        if self.tab and self.tab!=tab:raise ValueError
        if self.view!=view:
            self.clear()
            self.view,self.tab,self.ticket=view,tab,secrets.token_hex(24)
        self.deadline=now+6
        target=data.get('target')
        if target=='display':
            result,self.frame=self.frame,None
            return result
        if target not in ('tap','hold','swipe') or self.pending or w.device.manual:
            raise ValueError
        coords=data.get('input')
        fields={'x','y','x2','y2'} if target=='swipe' else {'x','y'}
        if not isinstance(coords,dict) or fields!=set(coords) or any(
                type(n)!=int or not 0<=n<=1000 for n in coords.values()):
            raise ValueError
        self.pending=(dict(target=target,input=coords,view=view),threading.Event(),now+1.5)
        return self.pending

    def poll(self,w,answer):
        if time.monotonic()>=self.deadline or not self.eligible(w,self.view):
            self.clear()
            return
        answer['ownerPreview']=self.ticket
        if self.pending and not answer.get('command'):
            cmd,event,expires=self.pending
            self.pending=None
            if time.monotonic()<expires:
                answer['ownerTouch']=cmd
                event.accepted=True
            event.set()

    def publish(self,w,ticket,frame):
        if (ticket and ticket==self.ticket and time.monotonic()<self.deadline
                and self.eligible(w,self.view) and frame.startswith(b'\xff\xd8')
                and frame.endswith(b'\xff\xd9')):
            self.frame=frame
