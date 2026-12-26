"""Actual headless WebGL readback: native quilt mesh at rest, lifted, released. No user profile or live Room."""
import json,os,tempfile,threading,subprocess,time,shutil,signal,urllib.request,urllib.parse
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from pathlib import Path
root=Path(__file__).resolve().parents[1];three=(root/'node_modules/three').resolve();page=root/'tests/hair-palette-raster.html'
models=Path(os.environ['PORTRAIT_PACK']).parent
import sys;sys.path.insert(0,str(root))
import world
with tempfile.TemporaryDirectory() as state_root:
 w=world.World(Path(state_root)/"neutral.db",now=100,portrait=True,silk=True)
 w.s["hair"]="HairLoose";state=json.dumps(w.snapshot(100,room_only=True)).encode();w.db.close()
def run():
 result=[];done=threading.Event();requests=[]
 class Handler(BaseHTTPRequestHandler):
  def log_message(self,*a):pass
  def do_GET(self):
   requests.append(self.path.split('?')[0]);ns,s,rel=self.path.lstrip('/').partition('/');dirs={'web':(root/'web').resolve(),'three':three}
   if self.path=='/state.json':
    self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(state);return
   if self.path=='/':path=page
   elif self.path in ('/model/portrait.gz','/model/face.png'):path=models/self.path.split('/')[-1]
   elif ns in dirs and (path:=(dirs[ns]/rel).resolve()).is_relative_to(dirs[ns]) and path.suffix in ('.js','.json'):pass
   else:self.send_error(404);return
   if not path.is_file():self.send_error(404);return
   data=path.read_bytes();self.send_response(200);self.send_header('Content-Type',{'.js':'text/javascript','.json':'application/json','.html':'text/html','.gz':'application/octet-stream','.png':'image/png'}[path.suffix]);self.end_headers();self.wfile.write(data)
  def do_POST(self):
   if self.path!='/result':self.send_error(404);return
   result.append(json.loads(self.rfile.read(min(16000,int(self.headers.get('Content-Length',0))))));self.send_response(200);self.end_headers();done.set()
 with ThreadingHTTPServer(('127.0.0.1',0),Handler) as srv,tempfile.TemporaryDirectory() as tmp:
  threading.Thread(target=srv.serve_forever,daemon=True).start()
  exe=os.getenv('CHROME') or shutil.which('chromium') or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
  args=[exe,'--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--use-mock-keychain','--password-store=basic','--no-default-browser-check','--disable-default-apps','--headless=new','--use-angle=swiftshader','--enable-unsafe-swiftshader','--disable-background-networking','--disable-component-update','--no-first-run','--user-data-dir='+tmp,'http://127.0.0.1:%d/'%srv.server_port]
  log=open(Path(tmp)/'chrome-launch.log','w+');proc=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=log,start_new_session=True)
  try:
   end=time.monotonic()+120
   debug=Path(tmp)/'DevToolsActivePort';asked=False
   while not done.wait(.25) and time.monotonic()<end and proc.poll() is None:
    if not requests and not asked and debug.is_file():
     try:
      port=int(debug.read_text().splitlines()[0]);url='http://127.0.0.1:%d/json/new?'%port+urllib.parse.quote(args[-1],safe='')
      with urllib.request.urlopen(urllib.request.Request(url,method='PUT'),timeout=2) as response:response.read(8192)
      asked=True
     except (ValueError,OSError,IndexError):pass
   log.flush();log.seek(0)
   assert result,('no WebGL readback',proc.poll(),requests[-10:],log.read()[-450:])
  finally:
   try:os.killpg(proc.pid,signal.SIGTERM)
   except ProcessLookupError:pass
   try:proc.wait(timeout=8)
   except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
   log.close();srv.shutdown()
 print(json.dumps(result[0]));assert result[0]['ok']
if __name__=='__main__':run()
