"""Real browser PointerEvents via DevTools, actual enrolled clothed rig, shared owner Fabric Grab and replay. Local isolated fixture only."""
import os,json,tempfile,threading,subprocess,time,signal,shutil
from pathlib import Path
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from world import World
root=Path(__file__).resolve().parents[1]
def run():
 pack=Path(os.environ['PORTRAIT_PACK']);three=(root/'node_modules/three').resolve()
 with tempfile.TemporaryDirectory() as tmp:
  w=World(Path(tmp)/'world.db',100,silk=True);w.s.update(x=-.70,z=-.95,yaw=-1.5708,paused=True,pauseTime=100,outfit='Ivory')
  state=w.snapshot(100,room_only=True);w.db.close();prepared=json.dumps(state).encode()
  html=(root/'web/index.html').read_text().split('<script type="text/plain" id="room-bundle">')[0]
  html=html.replace('<!-- ROOM_STYLE -->','''<style>
   #world{position:fixed!important;inset:36px auto auto 10px!important;width:min(78vw,510px)!important;height:min(64vh,500px)!important;z-index:20000;background:#222}
   #world canvas{position:absolute!important;inset:0;width:100%!important;height:100%!important;object-fit:contain}
   #world nav,#world .caption,#world #view-capture-tools{display:none!important}
   #fabric-plane{z-index:100;touch-action:none;position:absolute;inset:0}
   #fabric-hint{display:none!important}
  </style><link rel="stylesheet" href="/web/room.css"><script type="importmap">{"imports":{"three":"/three/build/three.module.js","three/addons/":"/three/examples/jsm/"}}</script>''')
  html=(html+'<script type="module" src="/owner-quilt-browser.mjs"></script></body></html>').encode()
  class Handler(BaseHTTPRequestHandler):
   def log_message(self,*a):pass
   def do_GET(self):
    try:
     path=self.path.split('?')[0]
     if path=='/':data=html;typ='text/html'
     elif path=='/fixture-state':data=prepared;typ='application/json'
     elif path=='/fixture-rig.gz':data=pack.read_bytes();typ='application/octet-stream'
     else:
      if path=='/owner-quilt-browser.mjs':f=root/'tests/owner-quilt-browser.mjs'
      elif path.startswith('/web/'):f=root/path[1:];assert f.resolve().is_relative_to(root/'web')
      elif path.startswith('/three/'):f=three/path[7:];assert f.resolve().is_relative_to(three)
      else:self.send_error(404);return
      data=f.read_bytes();typ={'.js':'text/javascript','.mjs':'text/javascript','.json':'application/json','.css':'text/css'}[f.suffix]
     self.send_response(200);self.send_header('Content-Type',typ);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    except (OSError,AssertionError,KeyError):self.send_error(404)
  with ThreadingHTTPServer(('127.0.0.1',0),Handler) as srv:
   threading.Thread(target=srv.serve_forever,daemon=True).start()
   exe=os.getenv('CHROME') or shutil.which('chromium') or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
   url='http://127.0.0.1:%d/'%srv.server_port
   proc=subprocess.Popen([exe,'--headless=new','--disable-background-networking','--disable-component-update','--use-mock-keychain','--password-store=basic','--no-default-browser-check','--no-first-run','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader','--user-data-dir='+tmp,url],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
   try:
    p=Path(tmp)/'DevToolsActivePort';end=time.monotonic()+40
    while not p.exists() and time.monotonic()<end and proc.poll() is None:time.sleep(.25)
    assert p.is_file(),'isolated browser did not start'
    port=p.read_text().splitlines()[0]
    subprocess.run([os.getenv('NODE','node'),str(root/'tests/owner-quilt-cdp.mjs'),port,url],cwd=root,check=True,timeout=150)
   finally:
    try:os.killpg(proc.pid,signal.SIGTERM)
    except ProcessLookupError:pass
    try:proc.wait(timeout=8)
    except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
    srv.shutdown()
if __name__=='__main__':run()
