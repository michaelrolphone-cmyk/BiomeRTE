"""Manual pointer worker on a private native input process, not capture polling."""
import contextlib
import hashlib
import json
import pathlib
import select
import subprocess
import tempfile
import threading
import time

import bridge

HERE=pathlib.Path(__file__).resolve().parent
REMOTE='/data/local/tmp/BiomeRoomTouch.jar'

def build(sdk,directory):
    src=HERE/'RoomTouch.java'
    directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    jar=directory/('touch-'+hashlib.sha256(src.read_bytes()).hexdigest()[:20]+'.jar')
    if not jar.exists():
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            tmp=pathlib.Path(tmp)
            classes=tmp/'classes';classes.mkdir()
            subprocess.run(['javac','--release','11','-d',str(classes),str(src)],check=True,timeout=30)
            plain=tmp/'classes.jar'
            subprocess.run(['jar','cf',str(plain),'-C',str(classes),'.'],check=True,timeout=15)
            out=tmp/'touch.jar'
            d8=pathlib.Path(sdk)/'build-tools/35.0.0/d8'
            if not d8.is_file():d8=pathlib.Path(sdk)/'cmdline-tools/latest/bin/d8'
            subprocess.run([str(d8),'--min-api','33','--output',str(out),str(plain)],check=True,timeout=45)
            out.replace(jar)
    return jar

class NativeTouch:
    def __init__(self,phone,jar):
        self.phone=phone
        phone.adb('push',str(jar),REMOTE)
        phone.adb('shell','chmod','444',REMOTE)
        self.proc=subprocess.Popen(['adb','-s',phone.serial,'shell','-T',
            'CLASSPATH='+REMOTE+' exec app_process /system/bin RoomTouch'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=None,text=True,bufsize=1)
        try:
            if self.reply(10)!='ready':
                raise OSError('Native touch process failed to start')
        except OSError:
            self.close()
            raise

    def reply(self,timeout):
        # Exactly one short, flushed reply per command. Bound a wedged guest
        # input channel independently of the display reader and AVD process.
        if not select.select([self.proc.stdout],[],[],timeout)[0]:
            self.proc.kill()
            raise OSError('Native touch process stopped responding')
        return self.proc.stdout.readline().strip()

    def send(self,event,display=None):
        line=' '.join(str(event[k]) for k in ('phase','id','x','y','t','pressure'))
        if display and event['phase']=='down':
            line+=' '+' '.join(str(n) for n in display)
        self.proc.stdin.write(line+'\n')
        self.proc.stdin.flush()
        value=self.reply(5)
        if value!='ok':raise OSError('Android raw touch not accepted: '+value[:80])

    def cancel(self):
        with contextlib.suppress(OSError,ValueError):
            self.send(dict(phase='cancel',id=0,x=0,y=0,t=0,pressure=0))

    def close(self):
        if self.proc.stdin:
            with contextlib.suppress(OSError):self.proc.stdin.close()
        try:self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait()
        if self.proc.stdout:self.proc.stdout.close()

class Worker:
    def __init__(self,phone,lifecycle,jar):
        self.phone,self.lifecycle,self.jar=phone,lifecycle,jar
        self.stop=threading.Event()
        self.native=None
        self.thread=threading.Thread(target=self.run,daemon=True)
        self.thread.start()

    def report(self,ident,ok,error=None,batch_id=None):
        # Retry only the idempotent receipt, never the physical input.
        while not self.stop.is_set() and self.lifecycle.ident==ident:
            try:
                code,_,_=bridge.call(self.phone.token,'POST','/api/handset/raw-touch-result',
                    json.dumps(dict(sessionId=ident,ok=ok,error=error,batchId=batch_id)).encode(),'application/json')
                if code in (200,409):return
            except (OSError,ValueError,RuntimeError):pass
            if not batch_id:return
            self.stop.wait(.1)

    def run(self):
        previous=None
        try:
            while not self.stop.is_set():
                ident=self.lifecycle.ident
                if ident!=previous:
                    if self.native:self.native.cancel()
                    previous=ident
                    if ident and not self.native:
                        try:self.native=NativeTouch(self.phone,self.jar)
                        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
                            self.report(ident,False,'Native Android touch unavailable')
                            print('Manual native startup:',type(exc).__name__,flush=True)
                if not ident:
                    self.stop.wait(.1);continue
                try:
                    code,_,payload=bridge.call(self.phone.token,'POST','/api/handset/raw-touch',
                        json.dumps({'sessionId':ident}).encode(),'application/json')
                    if code!=200:raise OSError('Raw touch transport unavailable')
                    result=json.loads(payload)
                except (OSError,ValueError,RuntimeError) as exc:
                    if self.native:self.native.cancel()
                    self.stop.wait(.2);continue
                if not result.get('connected') or self.lifecycle.ident!=ident:
                    if self.native:self.native.cancel()
                    self.stop.wait(.1);continue
                for batch in result.get('batches',[]):
                    if self.stop.is_set() or self.lifecycle.ident!=ident:break
                    batch_id=batch.get('batchId')
                    try:
                        if batch.get('physical'):
                            # Real OS authorization at initial contact, independently of frame polling.
                            import owner_display
                            blocked,_=owner_display.protection(self.phone)
                            if blocked:raise OSError('Native Android screen is protected or unavailable')
                        if not self.native:
                            # Recreate the input process only on a new actual press.
                            if not batch['events'] or batch['events'][0]['phase']!='down':
                                self.report(ident,False,'Original touch unavailable',batch_id);continue
                            self.native=NativeTouch(self.phone,self.jar)
                        completed=False
                        for row in batch['events']:
                            if self.stop.is_set() or self.lifecycle.ident!=ident:break
                            if batch.get('display'):self.native.send(row,batch['display'])
                            else:self.native.send(row)
                            completed|=row['phase'] in ('up','cancel')
                        self.report(ident,True,batch_id=batch_id)
                    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
                        if self.native:
                            self.native.cancel();self.native.close();self.native=None
                        self.report(ident,False,'Android raw touch not accepted',batch_id)
                        print('Manual native input:',type(exc).__name__,flush=True)
        finally:
            if self.native:self.native.cancel();self.native.close()

    def close(self):
        self.stop.set()
        self.thread.join(7)
        if self.thread.is_alive() and self.native:
            self.native.proc.kill()
            self.thread.join(2)

    def __enter__(self):return self
    def __exit__(self,*args):self.close()
