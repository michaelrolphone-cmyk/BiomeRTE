import http.server,pathlib as P,os,subprocess,tempfile,threading,json
root=P.Path.cwd();pack=P.Path(os.environ['PORTRAIT_PACK']);event=threading.Event();results=[]
html=b'<!doctype html><script type="importmap">{"imports":{"three":"/node_modules/three/build/three.module.js","three/addons/":"/node_modules/three/examples/jsm/"}}</script><script type="module" src="/entry"></script>'
class H(http.server.BaseHTTPRequestHandler):
 def do_GET(self):
  files={'/pack':pack,'/checkpoint':P.Path(os.environ['CHECKPOINT_PATH']),'/state':P.Path(os.environ['STATE_PATH']),'/entry':P.Path(os.environ['BROWSER_BUNDLE'])}
  if self.path=='/':b=html;typ='text/html'
  else:
   p=files.get(self.path)
   if p is None and self.path.startswith('/node_modules/three/'):p=root/self.path.lstrip('/')
   if p is None or not p.is_file():self.send_error(404);return
   b=p.read_bytes();typ='application/javascript' if self.path=='/entry' or p.suffix in ('.js','.mjs') else 'application/json' if p.suffix=='.json' else 'application/octet-stream'
  self.send_response(200);self.send_header('Content-Type',typ);self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
 def do_POST(self):
  if self.path!='/done':self.send_error(404);return
  results.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))));self.send_response(204);self.end_headers();event.set()
 def log_message(self,*args):pass
with tempfile.TemporaryDirectory() as profile:
 server=http.server.ThreadingHTTPServer(('127.0.0.1',0),H);t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
 chrome='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
 p=subprocess.Popen([chrome,'--headless=new','--no-first-run','--disable-background-timer-throttling','--disable-renderer-backgrounding','--user-data-dir='+profile,f'http://127.0.0.1:{server.server_port}/'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 try:
  if not event.wait(240):raise RuntimeError('No browser completion')
  print(json.dumps(results[0]),flush=True);assert results[0].get('exact')
 finally:
  p.terminate();p.wait(timeout=20);server.shutdown();t.join()
