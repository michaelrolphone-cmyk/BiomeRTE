"""Late resolution of authenticated observation assets at their consumer.

A pinned image holds a completed frame identity, never a copied Room mesh.
The model receives ordinary JPEG bytes. The router and subscription credential
stay outside its prompt, serialized assets, request receipts and shell command.
"""
from __future__ import annotations

import base64
from copy import deepcopy
import http.client
import json
from pathlib import Path
import shlex
import threading
import time

from execution_observations import read_eye, ObservationUnavailable


class Binding:
    def __init__(self, channel, max_age):
        self.channel = channel
        self.max_age = max_age
        self.enabled = True
        self.meta = None
        self.refreshing = threading.Lock()
        self.last_request = 0

    def current(self, host, epoch):
        c = self.channel
        return (self.enabled and (c.host_id, c.epoch) == (host, epoch)
                and not c.done.is_set() and c.current())

    def update(self, sensors):
        """Accept only identities from this channel, never an observer preview."""
        row = sensors.get('eye')
        if (row and row.get('producerHost') == self.channel.host_id
                and row.get('producerResource') == str(self.channel.epoch)
                and row.get('stream') == 'room.eye' and row.get('version') == '1'
                and type(row.get('sequence')) is int and row['sequence'] > 0
                and (not self.meta or row['sequence'] >= self.meta['sequence'])):
            self.meta = row

    def refresh(self):
        if not self.current(self.channel.host_id, self.channel.epoch):
            return
        reply = self.channel.call('measurements', timeout=3)
        if (reply['host'], reply['epoch']) == (self.channel.host_id, self.channel.epoch):
            self.update(reply['sensors'])

    def _request(self):
        try:
            self.refresh()
        except (RuntimeError, OSError, ValueError, KeyError, http.client.HTTPException):
            pass
        finally:
            self.refreshing.release()

    def capture(self, now, revision):
        row = self.meta
        if not self.enabled or self.channel.done.is_set():
            return None
        if (row and row.get('revision') == revision and row.get('pending') is False and (row.get('material') or {}).get('pending') is False
                and 0 <= now-row['capturedAt'] <= self.max_age):
            return PinnedImage(self, row)
        # Readiness is often checked inside the World lock. Request a fresh
        # observation asynchronously; never stall an action on the network.
        if time.monotonic()-self.last_request >= .5 and self.refreshing.acquire(blocking=False):
            self.last_request = time.monotonic()
            threading.Thread(target=self._request, daemon=True).start()
        return None


def bind(service, channel, *, max_age=5):
    previous = getattr(service, 'observation_binding', None)
    if previous:
        previous.enabled = False
    service.observation_binding = Binding(channel, max_age) if channel is not None else None
    return service.observation_binding


def eye(service, now):
    """Retain the original camera semantics outside a hosted session."""
    binding = getattr(service, 'observation_binding', None)
    if binding is None:
        return (getattr(service, 'eye', None), getattr(service, 'eye_revision', None),
                getattr(service, 'eye_at', None), getattr(service, 'eye_material', None))
    image = binding.capture(now, service.world.s.get('roomRevision'))
    if image is None:
        return None, None, None, None
    row = image.meta
    return image, row['revision'], row['capturedAt'], row['material']


class PinnedImage:
    def __init__(self, binding, meta):
        self.binding, self.meta = binding, meta

    def __deepcopy__(self, memo):
        # Snapshot copies must not clone a channel, credential or lock.
        return self

    def check(self):
        if not self.binding.current(self.meta['producerHost'], int(self.meta['producerResource'])):
            raise ObservationUnavailable('Retired observation owner')

    def pin(self):
        self.check()
        m = self.meta
        grant = self.binding.channel.observation_grant()
        if not 0 <= time.time()-m['capturedAt'] <= self.binding.max_age:
            raise ObservationUnavailable('Expired observation')
        request = dict(stream=m['stream'], version=m['version'], epoch=grant['epoch'],
                       bodyFrame=m['bodyFrame'], stateHash=m['stateHash'], minSequence=m['sequence'],
                       notBefore=m['capturedAt'], maxAge=self.binding.max_age)
        return grant, request

    def controller_read(self):
        grant, request = self.pin()
        consumer = {'host': 'local'}
        _, raw, counts = read_eye(grant, consumer, request,
            lambda stream, who, req: who is consumer and req is request, self.binding.current)
        return raw, counts

    def colocated(self, target):
        endpoint = self.binding.channel.endpoint
        if not target or endpoint is None:
            return False
        receipt, lease, connection = target
        host = endpoint.candidate.host
        # A hostname alone cannot identify a rental after sleep or migration.
        return (Path(receipt).resolve() == host.receipt.resolve()
                and (lease.get('id'), lease.get('label')) == (host.row['id'], host.row['label'])
                and all(connection.get(k) is not None and str(connection[k]) == str(host.instance.get(k))
                        for k in ('ssh_host', 'ssh_port')))


def appearance(image):
    """Join compact body/tactile feedback to the exact accepted eye frame."""
    if not isinstance(image, PinnedImage):
        return None
    m = image.meta
    for event in reversed(image.binding.channel.events):
        if event.get('kind') != 'body' or event.get('epoch') != image.binding.channel.epoch:
            continue
        row = event['sample']
        if (row.get('pending') is False and (row.get('actionId') or None) == (m.get('actionId') or None)
                and all(row.get(key) == m[key] for key in ('sequence','bodyClock','revision'))):
            return deepcopy(event['appearance'])
    return None


def pixels(value):
    """Materialize only for consumers that really need bytes on the Mac."""
    return value.controller_read()[0] if isinstance(value, PinnedImage) else value


class ImageAsset(dict):
    """An in-process capability. JSON alone cannot construct a subscription."""
    def __init__(self, image):
        super().__init__(type='image', format='jpeg', observation=image.meta['stateHash'])
        self.image = image


def prepare(payload, target=None):
    """Resolve off-host reads and defer colocated bytes to the actual consumer."""
    assets = payload.get('assets') or {}
    pins = {}
    images = []
    if not any(isinstance(v, ImageAsset) for v in assets.values()):
        return payload, pins, images
    out = dict(assets)
    for key, asset in assets.items():
        if not isinstance(asset, ImageAsset):
            continue
        image = asset.image
        images.append(image)
        if image.colocated(target):
            grant, request = image.pin()
            # The forwarded port exists only on the controller. The worker
            # gets only the sensory grant, never a control or viewer key.
            pins[key] = dict(grant=dict(host_id=grant['host_id'], epoch=grant['epoch'],
                sense_key=grant['sense_key'], local_url=grant['local_url'], network_url=grant['local_url']),
                request=request)
        else:
            raw = pixels(image)
            out[key] = dict(type='image', format='jpeg', data_base64=base64.b64encode(raw).decode())
    return dict(payload, assets=out), pins, images


def verify(images):
    for image in images:
        image.check()


def _receive():
    """Runs on the consumer via the already-authenticated private SSH session."""
    import base64, json, subprocess, sys
    from execution_observations import read_eye
    envelope = json.load(sys.stdin.buffer)
    payload = envelope['payload']
    local_bytes = 0
    for key, pin in envelope['pins'].items():
        grant, request = pin['grant'], pin['request']
        who = {'host': grant['host_id']}
        _, image, counts = read_eye(grant, who, request,
            lambda stream, consumer, q: consumer is who and q is request,
            lambda host, epoch: (host, epoch) == (grant['host_id'], grant['epoch']))
        if counts['route'] != 'local' or counts['externalBytes']:
            raise RuntimeError('Observation did not resolve beside its consumer')
        local_bytes += len(image)
        payload['assets'][key] = dict(type='image', format='jpeg', data_base64=base64.b64encode(image).decode())
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    result = json.loads(subprocess.check_output(sys.argv[1:], input=data))
    result.setdefault('transportMetrics', {})['observations'] = dict(
        route='local', count=len(envelope['pins']), localImageBytes=local_bytes, externalImageBytes=0)
    json.dump(result, sys.stdout, allow_nan=False)


def transport(command, payload, pins):
    """Wrap an existing trusted command. No private data is added to argv."""
    if pins:
        import inspect
        # Do not reinstall or restart an already loaded model. Ship only the
        # exact shared read implementation. The nested command runs once, and
        # only after every identity and frame digest has passed validation.
        code = 'import sys, types\n'
        for name in ('observation_transport', 'execution_observations'):
            source = Path(__file__).with_name(name+'.py').read_text()
            code += f'm=types.ModuleType({name!r}); sys.modules[m.__name__]=m; exec({source!r},m.__dict__)\n'
        code += inspect.getsource(_receive) + '\n_receive()\n'
        command = 'python3 -I -B -c ' + shlex.quote(code) + ' ' + command
        payload = dict(payload=payload, pins=pins)
    return command, json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
