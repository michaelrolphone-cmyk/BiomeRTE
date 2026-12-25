"""Explicit owner-controlled model-resource handoff, without altering resident state."""
from contextlib import contextmanager
from contextvars import ContextVar
import http.client,io,socket,threading
from urllib.error import HTTPError
from urllib.parse import urlsplit

class Yielded(ValueError):
    """Owner requested this particular resident inference yield its resources."""
    def __init__(self):super().__init__('Resident inference yielded to owner-priority model work')

current=ContextVar('resident_priority_ticket',default=None)

def check():
    ticket=current.get()
    if ticket:ticket.check()

class Ticket:
    def __init__(self):
        self.cancelled=threading.Event()
        self.lock=threading.Lock()
        self.sock=None
        self.finished=False
    def check(self):
        if self.cancelled.is_set():raise Yielded()
    def bind(self,sock):
        with self.lock:
            self.check();self.sock=sock
    def unbind(self,sock):
        with self.lock:
            if self.sock is sock:self.sock=None
    def finish(self):
        with self.lock:self.check();self.finished=True
    def cancel(self):
        with self.lock:
            if self.finished or self.cancelled.is_set():return False
            self.cancelled.set()
            if self.sock is not None:
                try:self.sock.shutdown(socket.SHUT_RDWR)
                except OSError:pass
            return True

class Priority:
    def __init__(self):
        self.lock=threading.RLock();self.enabled=False;self.active=False;self.captions=False;self.yielded=0;self.tickets=set()
    def snapshot(self):
        with self.lock:return dict(enabled=self.enabled,active=self.active,yielded=self.yielded,
                                   phase='yielding' if self.active else 'armed' if self.enabled else 'normal')
    def set(self,enabled,images=False,captions=False):
        if type(enabled)!=bool:raise ValueError('Specify model work priority')
        with self.lock:
            if enabled and not self.enabled:self.yielded=0
            self.enabled=enabled
            if not enabled:self.active=self.captions=False
            return self.tick(images,captions)
    def tick(self,images,captions):
        with self.lock:
            if self.enabled and (images or captions):
                self.active=True;self.captions=bool(captions)
                self.yielded+=sum(t.cancel() for t in self.tickets)
            elif self.active:
                # All queued image/training/caption work finished or was stopped.
                self.enabled=self.active=self.captions=False
            return self.snapshot()
    @contextmanager
    def thought(self):
        ticket=Ticket()
        with self.lock:
            self.tickets.add(ticket)
            if self.active:self.yielded+=int(ticket.cancel())
        marker=current.set(ticket)
        try:
            ticket.check();yield ticket
        finally:
            current.reset(marker)
            with self.lock:self.tickets.discard(ticket)

def request(req,ticket):
    """Close only this resident's HTTP socket, including pre-header waits.
    The model-runtime lease remains held until its actual request unwinds.
    """
    u=urlsplit(req.full_url)
    if (u.scheme,u.hostname,u.port)!=('http','127.0.0.1',1234):raise ValueError('Expected local model endpoint')
    ticket.check()
    conn=http.client.HTTPConnection(u.hostname,u.port,timeout=None)
    sock=None
    try:
        conn.connect();sock=conn.sock;ticket.bind(sock)
        path=u.path+('?' + u.query if u.query else '')
        conn.request(req.get_method(),path,body=req.data,headers=dict(req.header_items()))
        with conn.getresponse() as response:
            raw=response.read();status=response.status
            ticket.check()
            if status>=300:raise HTTPError(req.full_url,status,response.reason,response.headers,io.BytesIO(raw))
            return status,raw
    except (OSError,http.client.HTTPException):
        ticket.check();raise
    finally:
        if sock:ticket.unbind(sock)
        conn.close()
