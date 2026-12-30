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
        import resident_eye
        meta = resident_eye.describe(service, now)
        if meta and meta.get('sourceCurrent') is False:
            return None, None, None, meta
        stamp = meta.get('acceptedAt') if meta and meta.get('sourceId') else getattr(service, 'eye_at', None)
        return getattr(service, 'eye', None), getattr(service, 'eye_revision', None), stamp, meta
    image = binding.capture(now, service.world.s.get('roomRevision'))
    if image is None:
        return None, None, None, None
    row = image.meta
    return image, row['revision'], row['capturedAt'], row['material']


def handset_visual_allowed(service, now):
    """A resident-held physical display, never an owner-private preview."""
    import resident_phone,resident_sleep
    w=service.world
    return bool(resident_phone.held(w.s) and not w.s.get("paused")
                and not resident_sleep.asleep(w,now) and w.device.live_observation()
                and getattr(w.device,"session",None) and not getattr(w.device,"manual",None))

def handset_visual(service, device, now):
    """Independent pixels are observation-only; native targets remain absent."""
    slot=getattr(service,"owner_android_display",None)
    if not slot or not device or (device.get("device"),device.get("physical"))!=("physical",True):
        return None,None
    if not handset_visual_allowed(service,now):return None,None
    from owner_android_display import explicitly_protected
    if explicitly_protected(device):return None,None
    slot.request_model(now,True)
    frame,evidence=slot.model_visual(service.world.device.session,now)
    return frame,evidence

def handset(service, device, now):
    """Select one current, identity-paired native handset frame under World.lock.

    App identity never decides image eligibility. The existing display helper
    enforces its device-specific freshness window and managed connection.
    Verify the same observation identity and (where provided) capture clock;
    no old owner preview, protected image or unbound screenshot is admitted.
    """
    def unavailable(reason):
        frame,evidence=handset_visual(service,device,now)
        if frame and evidence:
            return frame,dict(evidence,nativePairingReason=reason)
        return None, {'status': 'unavailable', 'reason': reason}
    if not device:
        return unavailable('No eligible resident handset observation.')
    if (device.get('sensitive') or device.get('blocked') or device.get('stale')
            or device.get('captureState') in ('locked','protected','retained','stale','unavailable','transition')):
        return unavailable('The handset observation is protected, stale or unavailable.')
    if not service.world.device.live_observation():
        return unavailable('No current connected native observation.')
    frame = service.display(now)
    if not frame:
        return unavailable('No fresh handset image paired to the current observation.')
    view = device.get('view')
    stamp = getattr(service, 'screen_at', None)
    if not view or getattr(service, 'screen_view', None) != view:
        return unavailable('Handset image identity does not match the observed device.')
    if not isinstance(stamp, (int, float)) or not 0 <= now - stamp:
        return unavailable('Handset image timestamp is unavailable or inconsistent.')
    captured = device.get('capturedAt')
    if captured is not None and stamp != captured:
        return unavailable('Handset image capture clock does not match the observed device.')
    # Legacy transports identify the screenshot by its view receipt; if no
    # actual capture clock was supplied, do not invent one from server receipt.
    evidence = {'status': 'current-paired-frame','paired':True,'targetAuthority':True,
                'ageSeconds': round(now-stamp, 3),
                'timeBasis': 'capture' if captured is not None else 'receipt'}
    if type(device.get('frameSequence')) is int:
        evidence['frameSequence'] = device['frameSequence']
    return frame, evidence


def unavailable_eye(service, now, revision, eye_frame, eye_revision, captured):
    """Describe ineligibility without refreshing an old frame or inventing geometry. """
    result = {'status': 'No eligible current Room eye frame'}
    if getattr(service, 'observation_binding', None) is not None and eye_frame is None:
        result['reason'] = 'No fresh identity-matched accepted eye from the execution host.'
        return result
    if getattr(service, 'observation_binding', None) is None:
        import resident_eye
        material = resident_eye.describe(service, now)
        if material and material.get('sourceId'):
            result['lastMeasured'] = {k:material[k] for k in (
                'sourceId','bodyClock','acceptedAt','capturedAt','ageSeconds',
                'materialPending','retained','freshness','latestSource','physicalWork')}
            if not material['sourceCurrent']:
                result['reason'] = 'Eye belongs to a superseded scene or display.'
                return result
            if not captured:
                result['reason'] = 'Restored pose has no verified measurement time.'
                return result
    if not eye_frame:
        result['reason'] = 'No eye image received.'
        return result
    if eye_revision != revision:
        result['reason'] = 'Eye image belongs to a different room revision.'
        return result
    if not isinstance(captured, (float, int)) or captured > now:
        result['reason'] = 'Eye image timestamp unavailable or inconsistent.'
        return result
    result.update(reason='The last matching eye image is too old for current inference.',
                  lastImageAgeSeconds=round(now-captured, 3),
                  timeBasis='accepted pose clock' if 'lastMeasured' in result else 'local eye receipt clock' if getattr(service, 'observation_binding', None) is None else 'capture clock')
    return result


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
    result = dict(payload, assets=out)
    if isinstance(payload.get('state'),dict):
        result['state']=dict(payload['state'])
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
            from sensenova_media import fit_bytes,attach_pinned_geometry
            raw = pixels(image)
            out[key],geometry = fit_bytes(raw,'jpeg')
            attach_pinned_geometry(result,key,geometry,image.meta)
    return result, pins, images


def verify(images):
    for image in images:
        image.check()


def _receive():
    """Runs on the consumer via the already-authenticated private SSH session."""
    import base64, json, subprocess, sys
    from execution_observations import read_eye
    from sensenova_media import fit_bytes,attach_pinned_geometry
    envelope = json.load(sys.stdin.buffer)
    payload = envelope['payload']
    local_bytes = 0
    for key, pin in envelope['pins'].items():
        grant, request = pin['grant'], pin['request']
        who = {'host': grant['host_id']}
        meta, image, counts = read_eye(grant, who, request,
            lambda stream, consumer, q: consumer is who and q is request,
            lambda host, epoch: (host, epoch) == (grant['host_id'], grant['epoch']))
        if counts['route'] != 'local' or counts['externalBytes']:
            raise RuntimeError('Observation did not resolve beside its consumer')
        local_bytes += len(image)
        payload['assets'][key],geometry = fit_bytes(image,'jpeg')
        attach_pinned_geometry(payload,key,geometry,meta)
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
        for name in ('observation_transport', 'execution_observations', 'sensenova_media'):
            source = Path(__file__).with_name(name+'.py').read_text()
            code += f'm=types.ModuleType({name!r}); sys.modules[m.__name__]=m; exec({source!r},m.__dict__)\n'
        code += inspect.getsource(_receive) + '\n_receive()\n'
        command = 'python3 -I -B -c ' + shlex.quote(code) + ' ' + command
        payload = dict(payload=payload, pins=pins)
    return command, json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
