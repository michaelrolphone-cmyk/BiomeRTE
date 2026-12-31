"""Run with CHROME=/path/to/chrome python benchmarks/observer_control.py.

A/B varies whether a cold publisher waits for its first immutable pose to
reach the independent child. A temporary resident serves the real observer
endpoints. Neither a resident account nor a physical solver is required.
"""
from hashlib import sha256
import http.client
import io
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server

CHROME = os.getenv('CHROME') or shutil.which('chromium') or shutil.which('google-chrome') or str(server.CHROME)
clock = time.perf_counter


def measure(folder, mode, script, concurrent=None):
    resident = server.Resident(folder/'data')
    resident.presentation_session = secrets.token_hex(16)
    events = {}

    class Handler(server.Handler):
        def do_GET(self):
            if self.path == '/observer.mjs':
                return self.reply(200, script, 'text/javascript')
            if self.path == '/':
                return self.reply(200, b'<script type="module" src="/observer.mjs"></script>', 'text/html')
            return super().do_GET()

        def do_POST(self):
            if self.path == '/measurement':
                events[self.body(50).decode()] = clock()
                return self.reply()
            return super().do_POST()

    httpd = server.Server(resident, 0)
    httpd.RequestHandlerClass = Handler
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    controls = dict(viewer=secrets.token_hex(16), lens='room', aspect=16/9, zoom=1, yaw=0, pitch=0)

    def observe(**change):
        controls.update(change)
        c = http.client.HTTPConnection(*httpd.server_address, timeout=4)
        try:
            c.request('POST', '/api/observer', json.dumps(controls),
                      {'Authorization':'Bearer '+resident.keys['owner']})
            response = c.getresponse()
            assert response.status == 200, response.status
            return response.headers, response.read()
        finally:
            c.close()

    def wait_for(name):
        until = clock()+15
        while name not in events:
            if clock()>until or browser.poll() is not None or 'failed' in events:
                raise RuntimeError((mode, name, list(events), browser.poll()))
            time.sleep(.005)

    browser = None
    try:
        if concurrent: concurrent.prepare(resident, httpd.server_address)
        observe()
        address = f'http://127.0.0.1:{httpd.server_port}/#mode={mode}&render={resident.keys["renderer"]}&session={resident.presentation_session}'
        browser = subprocess.Popen([CHROME, '--headless=new', '--enable-unsafe-swiftshader',
            '--disable-popup-blocking', '--no-first-run','--disable-background-timer-throttling',
            '--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows',
            '--user-data-dir='+str(folder/'chrome'),address], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wait_for('entered')
        if concurrent:
            wait_for('firstChecked')
            concurrent.exercise()
            assert 'exited' not in events
        else:
            time.sleep(.1)
        frames, poses, samples = set(), set(), []
        for change in (dict(yaw=.4),dict(pitch=.3),dict(zoom=1.25)):
            start = clock()
            while True:
                headers, data = observe(**change, waitForFrame=True)
                if headers.get_content_type()=='image/jpeg' and json.loads(headers['X-Observer-Pose']) == server.camera_pose(controls):
                    break
                if clock()-start > 8:
                    raise RuntimeError((mode, change, list(events)))
                time.sleep(.01)
            receipt = json.loads(headers['X-Accepted-Presentation'])
            assert receipt['materialPending'] and receipt['bodyClock']==10
            poses.add(receipt['poseAt'])
            with Image.open(io.BytesIO(data)) as image:
                assert image.size == (1280,720)
                frames.add(sha256(image.tobytes()).hexdigest())
            end = clock()
            samples.append(dict(control=next(iter(change)), decodedMs=round(1000*(end-start),2),
                                duringBlock=end<events.get('exited',float('inf'))))
        for name in ('ack','exited','delivered'):
            wait_for(name)
        assert len(frames)==3 and len(poses)==1 and not resident.observer_at
        return dict(mode=mode, eventsMs={k:round(1000*(v-events['published']),2) for k,v in events.items()},
                    controls=samples, distinctDecodedFrames=len(frames), acceptedPoses=len(poses),
                    newPhysicalReceipts=0)
    finally:
        if browser:
            browser.terminate()
            try:browser.wait(5)
            except subprocess.TimeoutExpired:
                browser.kill()
                browser.wait()
        resident.stop.set()
        httpd.shutdown()
        httpd.server_close()
        resident.world.db.close()


if __name__ == '__main__':
    script = subprocess.check_output([str(ROOT/'node_modules/.bin/esbuild'), 'benchmarks/observer_control.mjs',
                                      '--bundle','--format=esm','--target=es2022'], cwd=ROOT)
    runs = []
    for mode in ('unawaited','awaited','awaited','unawaited','unawaited','awaited'):
        with tempfile.TemporaryDirectory() as tmp:
            runs.append(measure(Path(tmp),mode,script))
    summary = {}
    for mode in ('unawaited','awaited'):
        group = [r for r in runs if r['mode']==mode]
        summary[mode] = dict(firstControlMedianMs=statistics.median(r['controls'][0]['decodedMs'] for r in group),
                             controlsDuringBlock=sum(c['duringBlock'] for r in group for c in r['controls']),
                             controls=sum(len(r['controls']) for r in group))
    print(json.dumps(dict(platform=platform.system(),
          chrome=subprocess.check_output([CHROME,'--version'],text=True).strip(),
          experiment='Same publisher and loopback observer handlers. Only cold-start acknowledgment ordering differs.',
          workload='Synthetic 1800 ms JavaScript stall, 300 ms child initialization delay and 1280x720 WebGL box. First control at stall +100 ms. Time to matching decoded RGB on the HTTP client.',
          summary=summary,runs=runs),indent=2))
