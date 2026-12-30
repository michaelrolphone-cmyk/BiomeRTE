"""A stable, view-only Mac endpoint for Director.monitor.

Bind behind the existing private owner gateway. A browser never receives the
execution grant, a remote port, a model descriptor, or a geometry packet.
"""
import contextlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import struct
import threading
from urllib.parse import urlsplit

from execution_authority import Fenced


class ViewGateway:
    def __init__(self, authority):
        self.authority = authority
        self.key = secrets.token_urlsafe(32)
        self.channel = None
        self.lock = threading.Lock()
        self.owner_inputs={}
        self.on_ack=None

    def bind(self, channel):
        with self.lock:
            if (channel.authority is not self.authority or not channel.current()
                    or self.channel and self.channel.epoch >= channel.epoch):
                raise Fenced('stale owner binding')
            self.channel = channel

    def active(self):
        with self.lock:
            ch = self.channel
        if ch and not ch.done.is_set() and ch.current():
            return ch

    def forward_owner(self,handler,data,authorized):
        """Adapt the current signed owner's controls to the existing epoch
        channel. Repeated camera reads keep their actual control sequence.
        """
        ch=self.active()
        if not ch or not authorized():return handler.reply(409)
        viewer=data.get('viewer')
        if not isinstance(viewer,str) or not viewer:return handler.reply(400)
        controls={k:v for k,v in data.items() if k in ('lens','yaw','pitch','zoom','aspect','panX','panY')}
        signature=json.dumps(controls,sort_keys=True,separators=(',',':'))
        with self.lock:
            old=self.owner_inputs.get(viewer)
            seq=old[2] if old and old[:2]==(ch.epoch,signature) else (old[2]+1 if old and old[0]==ch.epoch else 1)
            self.owner_inputs[viewer]=(ch.epoch,signature,seq)
        return self.forward(handler,dict(data,executionEpoch=ch.epoch,inputSequence=seq),authorized)

    def _published(self,ch,meta,pixels,viewer):
        if not meta.get('waiting') and meta.get('captureSource'):
            rec=meta.get('sourceReceipt');shown=meta['captureSource']
            if (not isinstance(rec,dict) or shown.get('id')!=rec.get('id')
                    or shown.get('clock')!=rec.get('clock') or shown.get('sourceDigest')!=rec.get('digest')):
                raise Fenced('Unattested displayed capture source')
            self.authority.pin_source(ch.host_id,ch.epoch,meta['physicalSequence'],rec,viewer)
            meta.pop('sourceReceipt',None)
            shown['cameraBases']=rec['cameraBases']
        head=json.dumps(meta,separators=(',',':')).encode()
        return struct.pack('!II',4+len(head)+len(pixels),len(head))+head+pixels

    def forward(self,handler,data,authorized):
        """Forward camera-only messages after the enclosing service authenticates.

        Signed relays preserve the request body, but may discard custom
        headers. Require the current epoch and agreement of both if present.
        Never propagate the incoming owner credential to the execution host.
        """
        ch = self.active()
        requested = data.pop('executionEpoch',None)
        epochs = handler.headers.get_all('X-Room-Epoch',[])
        if (not ch or not authorized() or not epochs and requested is None
                or epochs and epochs!=[str(ch.epoch)]
                or requested is not None and (type(requested) is not int or requested!=ch.epoch)):
            return handler.reply(409)
        snapshot=not data.get('stream',False) and not data.get('control',False)
        if (type(data.get('inputSequence')) is not int or data['inputSequence']<1
                or (data.get('stream',False),data.get('control',False)) not in ((True,False),(False,True),(False,False))
                or snapshot and data.get('frameEnvelope') is not True):
            return handler.reply(400)
        viewer=data.get('viewer')
        if isinstance(data.get('captureAck'),str) and isinstance(viewer,str):
            pending=data.get('capturePending',[])
            pending={x for x in pending if isinstance(x,str)} if isinstance(pending,list) else set()
            self.authority.acknowledge_source(viewer,data['captureAck'],pending)
            if self.on_ack:self.on_ack(viewer,data['captureAck'],pending)
        body = json.dumps(data,allow_nan=False,separators=(',',':')).encode()
        if len(body)>16384:
            return handler.reply(400)
        dest = urlsplit(ch.url)
        conn = http.client.HTTPConnection(dest.hostname,dest.port,timeout=6)
        started = False
        try:
            conn.request('POST','/api/observer',body,{'X-Room-Epoch':str(ch.epoch),
                         'Authorization':'Bearer '+ch.config['view_key']})
            response = conn.getresponse()
            if response.status!=200 or self.active() is not ch or not authorized():
                return handler.reply(response.status if response.status!=200 else 409)
            if data.get('control'):
                return handler.reply(200)
            if snapshot:
                raw=response.read()
                if len(raw)<8: return handler.reply(502)
                length,n=struct.unpack('!II',raw[:8])
                if length+4!=len(raw) or not 2<=n<=length-4:return handler.reply(502)
                meta=json.loads(raw[8:8+n])
                if (meta.get('epoch')!=ch.epoch or self.active() is not ch or not authorized()
                        or meta.get('inputSequence',-1)<data.get('inputSequence',0)):return handler.reply(409)
                return handler.reply(200,self._published(ch,meta,raw[8+n:],viewer),'application/octet-stream')
            if response.getheader('Content-Type')!='application/x-room-stream':
                return handler.reply(502)
            handler.stream_headers(6)
            started = True
            while True:
                prefix = response.read(8)
                if len(prefix)!=8:
                    return
                length,n = struct.unpack('!II',prefix)
                if not 2<=n<=min(4096,length-4) or length>1504100:
                    return
                packet = response.read(length-4)
                if len(packet)!=length-4:
                    return
                meta = json.loads(packet[:n])
                if (not isinstance(meta,dict) or meta.get('epoch')!=ch.epoch or self.active() is not ch or not authorized()
                        or meta.get('inputSequence',-1)<data.get('inputSequence',0)):
                    return
                handler.wfile.write(self._published(ch,meta,packet[n:],viewer))
        except (OSError,TypeError,ValueError,Fenced,http.client.HTTPException):
            if not started:
                handler.reply(502)
        finally:
            conn.close()

    @contextlib.contextmanager
    def listen(self,port=0):
        with ThreadingHTTPServer(('127.0.0.1',port),ViewHandler) as srv:
            srv.gateway = self
            worker = threading.Thread(target=srv.serve_forever,daemon=True)
            worker.start()
            try:
                yield 'http://127.0.0.1:%d/view#key=%s&follow=1' % (srv.server_port,self.key)
            finally:
                srv.shutdown()
                worker.join()


class ViewHandler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,status,data=b'',mime='application/json'):
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Cache-Control','private, no-store, no-transform')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        if data is not None:
            self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def authorized(self):
        value = self.headers.get('Authorization','').encode()
        return hmac.compare_digest(value,('Bearer '+self.server.gateway.key).encode())

    def do_GET(self):
        if self.path=='/view':
            return self.reply(200,Path(__file__).with_name('web').joinpath('host_view.html').read_bytes(),
                              'text/html; charset=utf-8')
        if self.path!='/view/epoch' or not self.authorized():
            return self.reply(403)
        ch = self.server.gateway.active()
        if not ch:
            return self.reply(503)
        return self.reply(200,json.dumps(dict(epoch=ch.epoch)).encode())

    def do_POST(self):
        self.connection.settimeout(6)
        if self.path!='/api/observer' or not self.authorized():
            return self.reply(403)
        gateway = self.server.gateway
        try:
            n = int(self.headers['Content-Length'])
            if not 0<n<=16384:
                raise ValueError()
            body = self.rfile.read(n)
            data = json.loads(body)
            if not isinstance(data,dict):
                raise ValueError()
        except (ValueError,TypeError):
            return self.reply(400)
        return gateway.forward(self,data,self.authorized)

    def stream_headers(self,timeout):
        self.connection.settimeout(timeout)
        self.reply(200,None,'application/x-room-stream')
