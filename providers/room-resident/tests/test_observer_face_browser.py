"""Real enrolled-face visibility and pigment parity at Room/Follow camera orbits.

The private rig is supplied explicitly via PORTRAIT_PACK and served only to a
temporary local Chrome process. No model bytes or image output are retained.
"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
ROOT=Path(__file__).resolve().parents[1]
class ObserverFaceBrowser(unittest.TestCase):
    def run_browser_fixture(self,fixture):
        path=os.getenv('PORTRAIT_PACK')
        if not path:self.skipTest('explicit enrolled PORTRAIT_PACK unavailable')
        chrome=os.getenv('CHROME') or shutil.which('chromium') or shutil.which('google-chrome') or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
        if not Path(chrome).is_file():self.skipTest('Chrome unavailable')
        bundler=ROOT/'node_modules/.bin/esbuild'
        if not bundler.is_file():self.skipTest('Room bundler unavailable')
        result={};done=threading.Event()
        pack=Path(path).read_bytes()
        page=b'<meta charset=utf-8><script type="importmap">{"imports":{"three":"/fixture.js"}}</script><script type="module" src="/fixture.js"></script>'
        with tempfile.TemporaryDirectory() as directory:
            d=Path(directory);bundle=d/'fixture.js'
            subprocess.run([str(bundler),'tests/'+fixture,'--bundle','--format=esm','--target=es2020','--outfile='+str(bundle)],cwd=ROOT,check=True,capture_output=True,timeout=30)
            source=bundle.read_bytes()
            class Handler(BaseHTTPRequestHandler):
                def log_message(self,*args):pass
                def do_GET(self):
                    if self.path=='/':body,mime=page,'text/html'
                    elif self.path=='/fixture.js':body,mime=source,'text/javascript'
                    elif self.path=='/pack':body,mime=pack,'application/octet-stream'
                    else:return self.send_error(404)
                    self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
                def do_POST(self):
                    if self.path!='/result':return self.send_error(404)
                    result.update(json.loads(self.rfile.read(int(self.headers['Content-Length']))));self.send_response(204);self.end_headers();done.set()
            with ThreadingHTTPServer(('127.0.0.1',0),Handler) as srv:
                threading.Thread(target=srv.serve_forever,daemon=True).start()
                proc=subprocess.Popen([chrome,'--headless=new','--enable-gpu','--no-first-run','--disable-background-timer-throttling','--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows','--user-data-dir='+str(d/'profile'),'http://127.0.0.1:%s/'%srv.server_port],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                try:
                    self.assertTrue(done.wait(100),'no real Chrome receipt')
                    self.assertTrue(result.get('ok'),result.get('error'))
                    return result
                finally:
                    proc.terminate()
                    try:proc.wait(10)
                    except subprocess.TimeoutExpired:proc.kill();proc.wait()
                    srv.shutdown()

    def test_native_face_and_hair_survive_orbit(self):
        result=self.run_browser_fixture('face-orbit-browser.mjs')
        self.assertEqual(len(result['rows']),6)
        print('actual 720p facial pixels source / broken / repaired:',[(r['lens'],r['source']['face']['pixels'],r['broken']['face']['pixels'],r['corrected']['face']['pixels']) for r in result['rows']])
        print('actual 720p ribbon medians source / broken / repaired:',[(r['lens'],r['source']['hair']['median'],r['broken']['hair']['median'],r['corrected']['hair']['median']) for r in result['rows']])

    def test_native_eye_shader_state_survives_gaze_blink_and_orbit(self):
        result=self.run_browser_fixture('eye-orbit-browser.mjs')
        self.assertEqual(len(result['rows']),5)
        print('actual 720p native eye medians source / broken / repaired:',[(r['name'],*[x['median'] for x in r['source']],*[x['median'] for x in r['broken']],*[x['median'] for x in r['corrected']]) for r in result['rows']])
        print('numeric custom shader snapshot JSON bytes',result['uniformBytes'])
