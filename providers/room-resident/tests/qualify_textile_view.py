"""Exercise the live WebGL scene and the actual two-frame Cycles handoff, offline."""
import json, os, shutil, subprocess, sys, tempfile, threading
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import textiles

ROOT=Path(__file__).resolve().parents[1]
def run():
    state={}
    textiles.supply(state,{'kind':'kit','pattern':'check'})
    completed=threading.Event()
    with tempfile.TemporaryDirectory() as tmp:
        output=Path(tmp)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                if self.path=='/':
                    data=(ROOT/'tests/textiles-view.html').read_bytes()
                    mime='text/html'
                elif self.path=='/stock':
                    data=json.dumps(state['textiles']).encode()
                    mime='application/json'
                else:
                    key,_,rel=self.path.lstrip('/').partition('/')
                    base={'web':ROOT/'web','three':ROOT/'node_modules/three'}.get(key)
                    if not base:return self.send_error(404)
                    path=(base/rel).resolve()
                    if not path.is_relative_to(base.resolve()) or path.suffix not in ('.js','.json') or not path.is_file():return self.send_error(404)
                    data=path.read_bytes()
                    mime='text/javascript' if path.suffix=='.js' else 'application/json'
                self.send_response(200);self.send_header('Content-Type',mime);self.end_headers();self.wfile.write(data)
            def do_POST(self):
                if self.path not in ('/0','/1','/done'):return self.send_error(404)
                (output/self.path[1:]).write_bytes(self.rfile.read(int(self.headers['Content-Length'])))
                self.send_response(200);self.end_headers()
                if self.path=='/done':completed.set()
        with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            chrome=os.getenv('CHROME') or shutil.which('chromium') or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
            cmd=[chrome,'--headless=new','--no-first-run','--disable-background-networking','--use-angle=swiftshader','--enable-unsafe-swiftshader','--disable-dev-shm-usage','--user-data-dir='+str(output/'profile'),'http://127.0.0.1:%d/'%server.server_port]
            if os.getenv('CHROME_NO_SANDBOX')=='1' or hasattr(os,'geteuid') and os.geteuid()==0:cmd.insert(1,'--no-sandbox')
            with (output/'chromium.log').open('w') as log:
                proc=subprocess.Popen(cmd,stderr=log,stdout=log)
                try:
                    for _ in range(120):
                        if completed.wait(.5) or proc.poll() is not None:break
                    if not completed.is_set():raise RuntimeError((output/'chromium.log').read_text()[-900:])
                finally:
                    proc.terminate();proc.wait(timeout=15);server.shutdown()
            result=json.loads((output/'done').read_text());print(result,flush=True)
            assert result['ok'],result
        if '--web-only' in sys.argv:return
        code="""import sys,os
sys.path.insert(0,os.getcwd())
from cycles_scene import Studio
s=Studio(320,240,2,'CPU',video=True)
for i in range(2):
    s.render(os.path.join(sys.argv[-1],str(i)),os.path.join(sys.argv[-1],str(i)+'.jpg'),i)
    print('Cycles objects',i,len(s.objects))
"""
        subprocess.run([os.getenv('BLENDER','blender'),'-b','-t','3','--factory-startup','--python-exit-code','1','--python-expr',code,'--',tmp],check=True,cwd=ROOT)
        from PIL import Image,ImageChops
        a,b=(Image.open(output/(str(i)+'.jpg')).convert('RGB') for i in range(2))
        assert ImageChops.difference(a,b).getbbox()
        print('Cycles rendered two distinct RGB frames',a.size)
if __name__=='__main__':run()
