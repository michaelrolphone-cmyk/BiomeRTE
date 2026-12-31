"""Opt-in real handset test against a separate, short-lived room. No real owner conversation."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import server


def run(data, port, deadline):
    os.umask(0o077)
    data = data.resolve()
    if data == server.DEFAULT.resolve() or (data / 'room.sqlite').exists():
        raise RuntimeError('Use a fresh qualification data directory, outside the live data path')
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    app = server.Resident(data)
    world = app.world
    api = server.Server(app, port)

    def start(f, *args):
        thread = threading.Thread(target=f, args=args, daemon=True)
        thread.start()
        return thread

    start(api.serve_forever)
    start(app.clock)
    renderer = start(app.monitor, port)
    seen = set()
    screens = set()

    def sample():
        while not app.stop.wait(.02):
            if app.frame:
                seen.add(hashlib.sha256(app.frame).digest())
            if app.screen:
                screens.add(hashlib.sha256(app.screen).digest())

    start(sample)

    def owner(path, body=None, raw=False):
        c = http.client.HTTPConnection('127.0.0.1', port, timeout=6)
        try:
            c.request('GET' if body is None else 'POST', '/api/' + path,
                      None if body is None else json.dumps(body),
                      {'Authorization': 'Bearer ' + app.keys['owner']})
            r = c.getresponse()
            payload = r.read()
            if r.status != 200:
                raise RuntimeError(f'Owner request {path} failed {r.status}')
            return payload if raw else json.loads(payload)
        finally:
            c.close()

    def wait_for(check, seconds, description):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if check():
                return
            time.sleep(.1)
        raise TimeoutError(description)

    def step(action, **kwargs):
        uid = world.begin(dict(action=action, **kwargs), time.time())
        wait_for(lambda: world.s['activity'] is None, 55, action)
        if not world.s['last'].startswith(action) or 'failed' in world.s['last']:
            raise RuntimeError(world.s['last'])
        print('completed', world.s['last'], uid, flush=True)
        return uid

    try:
        print('Listening on isolated port', port, flush=True)
        until = time.monotonic() + deadline
        while time.monotonic() < until:
            s = owner('state')
            print(json.dumps({k: s[k] for k in ('rig', 'screen', 'online', 'rendering')}), flush=True)
            if (s['screen'] and s['online'] and s['rendering'] and
                    (not s['models'] or 'joint' in s['rig']) and (data / 'proceed').exists()):
                break
            time.sleep(3)
        else:
            raise TimeoutError('Waiting for Android, lens, rig and proceed signal')
        if owner('thread'):
            raise RuntimeError('Expected an empty qualification thread')
        step('walk', target='vanity')
        step('pick_up')
        incoming = owner('thread', {'id': 'qualification-request', 'text': 'A photo from the room?'})
        if world.thread(True):
            raise RuntimeError('Message visible to resident before reading')
        step('read')
        if world.thread(True)[-1]['id'] != incoming['id']:
            raise RuntimeError('Read watermark did not advance')
        step('walk', target='mirror')
        seen.clear()
        capture_id = step('photo')
        if len(owner('thread')) != 1:
            raise RuntimeError('Photo shared before sending')
        text = 'Here it is 🌱'
        step('text', text=text, attach=True)
        thread = owner('thread')
        if len(thread) != 2 or thread[-1]['text'] != text or not thread[-1]['photo']:
            raise RuntimeError('Message or attachment mismatch')
        jpeg = owner('image/' + str(thread[-1]['id']), raw=True)
        digest = hashlib.sha256(jpeg)
        source = world.s['photoSource']
        if source == 'renderer' and digest.digest() not in seen:
            raise RuntimeError('No matching camera frame observed')
        wait_for(lambda: len(screens) >= 2, 8, 'Android display never changed')
        screenshot = owner('screen.png', raw=True)
        with world.lock:
            count = world.db.execute('SELECT COUNT(*) FROM receipts').fetchone()[0]
        if count != 3 or world.s['photoId'] != capture_id:
            raise RuntimeError('Incorrect number of phone effects')
        print('PASS', json.dumps(dict(source=source, jpg_bytes=len(jpeg), jpeg_sha256=digest.hexdigest(),
            frame_match=digest.digest() in seen, screen_bytes=len(screenshot), screen_states=len(screens),
            rig=app.rig, messages=len(thread), receipts=count)), flush=True)
    finally:
        app.stop.set()
        api.shutdown()
        api.server_close()
        renderer.join(timeout=10)
        with world.lock:
            world.db.close()


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', type=Path, required=True)
    p.add_argument('--port', type=int, default=18767)
    p.add_argument('--wait', type=int, default=600)
    a = p.parse_args()
    run(a.data, a.port, a.wait)
