"""Read back the live room JPEG, including both GPU reflection passes."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import unittest

from browser_page import owner_page


# Use the normal renderer entry point, with an isolated pose and no private rig.
# Tag each completed reflection texture before Three projects it onto the glass.
# Checking the encoded image catches both a skipped camera and a flat material.
PROBE = b"""
const send = window.fetch.bind(window);
let installed=false;
window.fetch=async (path,options)=>{
  if(path==='/api/state'){
    if(!installed){
      const {Scene}=await import('three');
      Scene.prototype.onAfterRender=function(renderer,scene,camera){
        const target=renderer.getRenderTarget();
        if(!target || renderer.domElement.dataset.lite!=='1')return;
        for(const mirror of scene.getObjectsByProperty('isReflector',true)){
          if(mirror.camera!==camera || mirror.getRenderTarget()!==target)continue;
          const gl=renderer.getContext(), old=gl.getParameter(gl.COLOR_CLEAR_VALUE);
          const red=mirror.name==='Vanity mirror'?1:0;
          gl.clearColor(red,1-red,red,1);
          gl.clear(gl.COLOR_BUFFER_BIT);
          gl.clearColor(...old);
        }
      };
      installed=true;
    }
    return Response.json({roomRevision:'test',models:[],outfit:'rose',clock:1,hour:12,
      observer:{id:'test',lens:'room',aspect:1.6,yaw:-.35,pitch:0,zoom:1}});
  }
  if(path==='/api/observer'){
    const jpeg=await createImageBitmap(options.body);
    const {width,height}=jpeg, ctx=new OffscreenCanvas(width,height).getContext('2d');
    ctx.drawImage(jpeg,0,0);
    const pixels=ctx.getImageData(0,0,width,height).data;
    let full=0,vanity=0;
    for(let i=0;i<pixels.length;i+=4){
      const r=pixels[i],g=pixels[i+1],b=pixels[i+2];
      if(g>180 && r<85 && b<85)full++;
      if(r>180 && b>180 && g<85)vanity++;
    }
    await send('/result',{method:'POST',body:JSON.stringify({full,vanity})});
  }
  return Response.json({});
};
"""


class LiveMirrors(unittest.TestCase):
    def test_both_reflections_reach_live_jpeg(self):
        chrome = (os.getenv('CHROME') or shutil.which('chromium') or shutil.which('google-chrome')
                  or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
        if not Path(chrome).is_file():
            self.skipTest('Chrome is unavailable')
        page = owner_page().replace(b'<head>', b'<head><script>'+PROBE+b'</script>')
        reports = queue.Queue()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path != '/':
                    return self.send_error(404)
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(page)

            def do_POST(self):
                if self.path != '/result':
                    return self.send_error(404)
                reports.put(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(204)
                self.end_headers()

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, tempfile.TemporaryDirectory() as profile:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            with subprocess.Popen([chrome, '--headless=new', '--enable-unsafe-swiftshader',
                    '--disable-extensions', '--no-first-run', '--disable-sync', '--user-data-dir='+profile,
                    f'http://127.0.0.1:{server.server_port}/#render=test'],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as browser:
                try:
                    counts = reports.get(timeout=35)
                    self.assertGreater(counts['full'], 30, counts)
                    self.assertGreater(counts['vanity'], 30, counts)
                finally:
                    browser.terminate()
                    server.shutdown()
