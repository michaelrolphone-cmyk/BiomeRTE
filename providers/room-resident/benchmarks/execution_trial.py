"""One isolated Room replay arm, through the same authenticated observer stream.

record() keeps counts/timings, never a bearer, viewport, mesh, or inference
request/response. Payload delivery is distinct from an actual display callback.
Use one identical checkpoint, flow and camera across the three placements.
"""
from collections import Counter, defaultdict
import hashlib
from http.client import HTTPConnection
import json
import math
import os
import resource
import secrets
import socket
import struct
import sys
import threading
import time
from urllib.parse import urlsplit


def stats(values):
    data = sorted(x for x in values if type(x) in (int, float) and math.isfinite(x))
    if not data:
        return dict(n=0, p50=None, p95=None, maximum=None)
    return dict(n=len(data), p50=data[math.ceil(.5*len(data))-1],
                p95=data[math.ceil(.95*len(data))-1], maximum=data[-1])


def packet(stream):
    """The first length includes the metadata length field but not itself."""
    header = stream.read(8)
    if len(header) != 8:
        raise EOFError('Incomplete Room stream header')
    length, n = struct.unpack('!II', header)
    if not 2 <= n <= min(4096, length - 4) or length + 4 > 1504104:
        raise ValueError('Invalid Room stream length')
    body = stream.read(length - 4)
    if len(body) != length - 4:
        raise EOFError('Incomplete Room stream packet')
    meta = json.loads(body[:n])
    if not isinstance(meta, dict):
        raise ValueError('Missing Room frame metadata')
    return meta, body[n:], length + 4


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _numeric(row):
    """Retain numeric counters only, omitting any nested body/asset payload."""
    if not isinstance(row, dict):
        return {}
    return {k:v for k,v in row.items() if _number(v) or isinstance(v, bool)}


class Client:
    """Direct loopback HTTP or an SSH forwarded port. No proxy or redirects."""
    def __init__(self, url, key, epoch):
        dest = urlsplit(url)
        if (dest.scheme != 'http' or dest.hostname not in ('127.0.0.1','::1','localhost')
                or dest.username or dest.password or dest.path not in ('','/') or dest.query or dest.fragment):
            raise ValueError('Use a loopback or forwarded Room endpoint')
        self.host, self.port = dest.hostname, dest.port
        self.headers = {'Authorization':'Bearer '+key, 'X-Room-Epoch':str(epoch),
                        'Content-Type':'application/json'}
        self.epoch = epoch
        self.rtt, self.offset, self.json_ms = [], [], []
        self.http_bytes = 0

    def request(self, path, data=None, timeout=6):
        start = time.perf_counter()
        body = None if data is None else json.dumps(data, allow_nan=False, separators=(',', ':')).encode()
        self.json_ms.append((time.perf_counter()-start)*1000)
        conn = HTTPConnection(self.host, self.port, timeout=timeout)
        t0, at = time.perf_counter(), time.time()
        try:
            conn.request('GET' if data is None else 'POST', path, body, self.headers)
            response = conn.getresponse()
            if response.status not in (200,204):
                raise RuntimeError(f'Room status {response.status}')
            raw = response.read()
            ms = 1000 * (time.perf_counter()-t0)
            self.http_bytes += len(raw) + len(body or b'')
            start = time.perf_counter()
            row = json.loads(raw) if raw else {}
            self.json_ms.append((time.perf_counter()-start)*1000)
            if path == '/host/status':
                if row.get('epoch') != self.epoch:
                    raise RuntimeError('Room ownership changed during trial')
                self.rtt.append(ms)
                if _number(row.get('serverTime')):
                    self.offset.append((ms, row['serverTime'] - (at + ms/2000)))
            return row
        finally:
            conn.close()


class Stream:
    def __init__(self, client, present, timeout):
        self.client, self.present, self.timeout = client, present, timeout
        self.controls = dict(viewer=secrets.token_hex(16), waitForFrame=True, inputSequence=1,
                             lens='room', yaw=0, pitch=0, aspect=16/9, zoom=1)
        self.first, self.stop = threading.Event(), threading.Event()
        self.error, self.socket, self.started = None, None, None
        self.events, self.bytes, self.skipped = [], [], Counter()

    def read(self):
        client = self.client
        conn = HTTPConnection(client.host, client.port, timeout=self.timeout)
        self.started = time.monotonic()
        last_frame, last_physical, last_input, last_steps = -1, -1, 1, -1
        try:
            conn.request('POST','/api/observer',json.dumps(dict(self.controls, stream=True)),client.headers)
            self.socket = conn.sock
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f'Observer status {response.status}')
            while not self.stop.is_set():
                m, jpeg, size = packet(response)
                received, now = time.monotonic(), time.time()
                self.bytes.append((received, size))
                if m.get('epoch') != client.epoch:
                    self.skipped['wrong_epoch'] += 1
                    continue
                if m.get('durableView'):
                    self.skipped['saved_material_view'] += 1
                    continue
                if not jpeg or m.get('waiting') or m.get('retained'):
                    self.skipped['progress_or_retained'] += 1
                    continue
                fields = [m.get(k) for k in ('frameSequence','physicalSequence','inputSequence','acceptedSteps')]
                if (not all(type(v) is int and v >= 0 for v in fields[:3])
                        or (fields[3] is not None and (type(fields[3]) is not int or fields[3] < 0))
                        or not jpeg.startswith(b'\xff\xd8') or not jpeg.endswith(b'\xff\xd9')):
                    self.skipped['invalid'] += 1
                    continue
                frame, physical, control, steps = fields
                if (frame <= last_frame or physical < last_physical or control < last_input
                        or steps is not None and steps < last_steps):
                    self.skipped['out_of_order'] += 1
                    continue
                last_frame, last_physical, last_input = fields[:3]
                if steps is not None:
                    last_steps = steps
                pixel = hashlib.sha256(jpeg).digest()
                displayed = None
                if self.present is not None and self.present(jpeg) is True:
                    displayed = time.monotonic()
                self.events.append(dict(time=received, at=now, displayed=displayed, digest=pixel, size=len(jpeg),
                                        step=steps, physical=physical, control=control, busy=m.get('busy') is True,
                                        display_process=m.get('display') is True, solved=m.get('solvedAt'),
                                        captured=m.get('capturedAt'), draw=m.get('drawMs'), encode=m.get('encodedMs')))
                self.first.set()
        except Exception as exc:
            if not self.stop.is_set():
                self.error = type(exc).__name__
        finally:
            self.first.set()
            conn.close()

    def close(self):
        self.stop.set()
        if self.socket is not None:
            try:
                self.socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _counter(snapshot, name):
    return (snapshot.get('materialClock') or {}).get(name)


def _sensors(rows, offset):
    latest, seen = {}, defaultdict(list)
    rejected = Counter()
    for index, (_, wall, row) in enumerate(rows):
        for kind, sensor in (row.get('sensors') or {}).items():
            if not isinstance(sensor, dict):
                continue
            seq = sensor.get('sequence')
            capture = sensor.get('capturedAt')
            if sensor.get('pending') or type(seq) is not int or not _number(capture) or capture <= 0:
                rejected[kind] += 1
                continue
            if kind in latest and (seq <= latest[kind][0] or capture <= latest[kind][1]):
                rejected[kind] += 1
                continue
            latest[kind] = (seq, capture)
            if index > 0 and offset is not None:
                seen[kind].append(1000 * (wall + offset - capture))
    return {kind:dict(arrival_age_ms=stats(seen[kind]), retained_or_pending=rejected[kind],
                      last_sequence=latest[kind][0] if kind in latest else None)
            for kind in sorted(set(latest) | set(rejected))}


def record(url, key, epoch, seconds, *, endpoint=None, flow=None, primary=None, present=None, first_timeout=None):
    """Record sustained time *after* first valid frame. Never rerun an input.

    flow() starts an identical authorized physical input, primary() optionally
    starts one concurrent authorized inference. present(jpeg) may return True
    after actual display. No automatic inference is made. Missing observations
    remain None and cannot be promoted into qualification by the selector.
    """
    if not _number(seconds) or seconds <= 0:
        raise ValueError('Provide a positive sustained interval')
    timeout = seconds if first_timeout is None else first_timeout
    if not _number(timeout) or timeout <= 0:
        raise ValueError('Provide a positive first-frame deadline')
    client = Client(url, key, epoch)
    stream = Stream(client, present, max(1, seconds, timeout))
    reader = threading.Thread(target=stream.read, daemon=True)
    rows, results, workers = [], {}, []
    renew = 0
    def sample():
        nonlocal renew
        if endpoint is not None and not endpoint.current():
            raise RuntimeError('Execution host retired')
        if time.monotonic()>=renew:
            client.request('/host/measurements')
            renew = time.monotonic()+4
        snap = client.request('/host/status')
        if endpoint is not None:
            snap['guard'] = endpoint.telemetry()
        rows.append((time.monotonic(), time.time(), snap))

    def call(name, fn):
        before = time.monotonic()
        try:
            fn()
        except Exception as exc:
            results[name] = dict(error=type(exc).__name__)
        else:
            results[name] = dict(wall_ms=1000*(time.monotonic()-before))

    reader.start()
    try:
        if not stream.first.wait(timeout) or not stream.events:
            return dict(ready=False, first_frame_ms=None, error=stream.error or 'FirstFrameTimeout',
                        skipped=dict(stream.skipped), wire_bytes=sum(size for _, size in stream.bytes))
        sample()
        begin, _, initial = rows[0]
        until = begin + seconds
        cpu_start = time.process_time()
        for name, callback in [('flow', flow), ('primary', primary)]:
            if callback is not None:
                thread = threading.Thread(target=call, args=(name, callback), daemon=True)
                workers.append(thread)
                thread.start()
        sent = time.monotonic()
        client.request('/api/observer', dict(stream.controls, yaw=.12, inputSequence=2, control=True))
        ack = time.monotonic()
        while True:
            time.sleep(max(0, min(.5, until-time.monotonic())))
            sample()
            if rows[-1][0] >= until or stream.error:
                break
        cpu_used = time.process_time() - cpu_start
    finally:
        stream.close()
        reader.join(timeout=2)
    for thread in workers:
        thread.join(timeout=0)
    end, _, final = rows[-1]
    elapsed = end - begin
    first = stream.events[0]
    events = [e for e in stream.events if begin <= e['time'] <= end]
    changed = [e for e in events if e['control'] == 2 and e['time'] >= sent and e['digest'] != first['digest']]
    shown = [e for e in events if e['displayed'] is not None and e['displayed'] <= end]
    visible = [e for e in changed if e['displayed'] is not None and e['displayed'] <= end]
    def delta(name):
        a, b = _counter(initial, name), _counter(final, name)
        if type(a) is int and type(b) is int and b >= a:
            return b - a
        return None
    accepted, attempted = delta('acceptedSteps'), delta('attemptedSteps')
    baseline = _counter(initial, 'acceptedSteps')
    accepted_frames = {e['step'] for e in events if accepted is not None and e['step'] is not None and baseline < e['step'] <= baseline+accepted}
    clocks = (initial.get('clock'), final.get('clock'))
    clock_delta = clocks[1] - clocks[0] if all(map(_number,clocks)) else None
    # Room.tick advances a separate clock even when a material trial rejects.
    # Use the actual fixed-H receipt conversion, never the animation clock.
    simulated = None
    if accepted is not None and attempted is not None and accepted <= attempted:
        from room_fabric import material_observation
        simulated = material_observation(dict(acceptedSteps=accepted, attemptedSteps=attempted,
                                             acceptedAt=None), False, False, time.time())['acceptedSeconds']
    wire = sum(size for at, size in stream.bytes if begin <= at <= end)
    bound, offset = min(client.offset) if client.offset else (None, None)
    sensors = _sensors(rows, offset)
    fresh = [s['arrival_age_ms']['p95'] for s in sensors.values() if s['arrival_age_ms']['n']]
    def sampled(field):
        groups = defaultdict(list)
        for _, _, row in rows:
            for k,v in _numeric(row.get(field)).items():
                groups[k].append(v)
        return {k:stats(v) for k,v in groups.items()}
    results = dict(results)
    primary_elapsed = results.get('primary', {}).get('wall_ms')
    return dict(
        ready=bool(final.get('ready')) and not (stream.error or reader.is_alive() or any(t.is_alive() for t in workers)
                   or any('error' in r for r in results.values()) or final.get('error')),
        error=stream.error, epoch=epoch, wall_s=elapsed, samples=len(rows), accepted_sim_s=simulated,
        clock_delta_s=clock_delta, accepted_steps=accepted, attempted_steps=attempted,
        accepted_sim_s_per_wall_min=60*simulated/elapsed if simulated is not None else None,
        accepted_sim_s_per_wall_s=simulated/elapsed if simulated is not None else None,
        first_presentation_process=first['display_process'],
        first_draw_ms=first['draw'] if _number(first['draw']) else None,
        first_encode_ms=first['encode'] if _number(first['encode']) else None,
        first_jpeg_bytes=first['size'],
        first_pose_age_ms=1000*(first['at']+offset-first['solved'])
                          if offset is not None and _number(first['solved']) else None,
        presentation_process_frames=sum(e['display_process'] for e in events),
        pose_age_ms=stats(1000*(e['at']+offset-e['solved']) for e in events
                          if offset is not None and _number(e['solved'])),
        first_frame_ms=1000*(first['time']-stream.started), distinct_frames=len(accepted_frames),
        accepted_updates_per_second=accepted/elapsed if accepted is not None else None,
        accepted_fps=len(accepted_frames)/elapsed, delivered_frames=len(events),
        distinct_payloads=len({e['digest'] for e in events}), busy_frames=sum(e['busy'] for e in events),
        displayed_frames=len(shown) if present else None,
        distinct_displayed_fps=len({e['digest'] for e in shown})/elapsed if present else None,
        input_ms=1000*(changed[0]['time']-sent) if changed else None,
        input_to_display_ms=1000*(visible[0]['displayed']-sent) if visible else None,
        control_ack_ms=1000*(ack-sent), wire_bytes=wire, stream_mbps=8*wire/elapsed/1e6,
        jpeg_bytes=sum(e['size'] for e in events), status_control_payload_bytes=client.http_bytes,
        frame_draw_ms=stats(e['draw'] for e in events), frame_encode_ms=stats(e['encode'] for e in events),
        capture_to_client_ms=stats(1000*(e['at']+offset-e['captured']) for e in events
                                   if offset is not None and _number(e['captured'])),
        status_rtt_ms=stats(client.rtt), offset_uncertainty_ms=bound/2 if bound is not None else None,
        sensory_ms=max(fresh, default=None), sensors=sensors, skipped=dict(stream.skipped),
        primary_p95_ms=primary_elapsed, primary_samples=int(primary_elapsed is not None), callbacks=dict(results),
        source_metrics=sampled('metrics'), source_resources=sampled('resources'), guard_resources=sampled('guard'),
        client_cpu_s=cpu_used, client_peak_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss *
        (1 if sys.platform == 'darwin' else 1024), client_json_ms=stats(client.json_ms),
        client_load_average=os.getloadavg(), device=final.get('device'), contact=_numeric(final.get('contact')),
        initial_sequence=initial.get('sequence'), final_sequence=final.get('sequence'))
