"""Persistent leased-stream router. Run behind the public gateway with TLS.

Attachments validate a current grant. Push-capable authorities report lease
changes separately from command and telemetry delivery.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
from collections import deque
import ssl
import struct
import time
import uuid

from .store import Fault, encode
from .stream_lifecycle import Lifecycle, PROTOCOL, publisher_request, release_consumers


def credential(value, secrets, now=None):
    try:
        raw, signature = value.split('.')
        data = base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4))
        grant = json.loads(data.decode())
        secret = secrets[grant['authority']]
        if not hmac.compare_digest(hmac.new(secret.encode(), data, hashlib.sha256).hexdigest(), signature):
            raise ValueError()
        if min(grant['credential_expires_at'], grant['expires_at']) <= (time.time() if now is None else now):
            raise ValueError()
        if grant['role'] not in ('server', 'provider'):
            raise ValueError()
        return grant
    except (ValueError, KeyError, TypeError):
        raise Fault('Invalid stream attachment credential', 403)


def decode(message, maximum=None):
    if maximum is not None and len(message) > maximum:
        raise Fault('Stream message too large', 413)
    if isinstance(message, str):
        metadata = json.loads(message)
        payload = None
    else:
        if len(message) < 4:
            raise Fault('Missing frame metadata')
        size = struct.unpack('!I', message[:4])[0]
        if size + 4 > len(message):
            raise Fault('Invalid frame metadata')
        metadata = json.loads(message[4:4 + size].decode())
        payload = message[4 + size:]
    if not isinstance(metadata, dict):
        raise Fault('Expected stream metadata')
    return metadata, payload


def frame(metadata, data):
    raw = encode(metadata).encode()
    return struct.pack('!I', len(raw)) + raw + data


class Session:
    def __init__(self, grant, peer_status=False, control_clock=None):
        self.peer_status = peer_status
        self.control_clock = control_clock
        self.quarantined = False
        self.validated_until = grant.get("expires_at", 0)
        self.lifecycle_push = False
        self.lifecycle_changed = asyncio.Event()
        self.lifecycle_revision = 0
        self.allowed_consumers = None
        self.renewal = None
        self.grant = grant
        self.endpoint_timed_motion = (
            grant.get("contract") == "robot.motion.stream:1"
            and grant.get("direction") == "server_to_provider"
            and grant.get("lanes") == ["control"]
            and grant.get("policies", {}).get("control", grant.get("delivery")) == "supersedable"
        )
        self.peers = {}
        self.sequences = {}
        self.closed = False
        self.revisions = {}
        self.sensor_manifest = None
        self.world_snapshot = None
        self.world_version = None

    def cache_world_snapshot(self, metadata, forwarded):
        world = metadata["data"]["map"]
        survey = world["metadata"].get("survey_baseline") or {}
        scan = (metadata["data"].get("localization") or {}).get("stationary_scan") or {}
        visual = scan.get("visual") or {}
        version = (world["map_id"], world["revision"], survey.get("survey_revision"),
                   world["metadata"].get("attitude_world_reference"),scan.get("session_id"),
                   scan.get("active"),scan.get("status"),visual.get("status"),visual.get("revision"))
        changed = version != self.world_version
        self.world_version = version
        self.world_snapshot = forwarded
        return changed

    def peers_on(self, role, lane):
        return [p for (r, l, identity), p in list(self.peers.items())
                if r == role and l == lane]

    def notify_control_status(self):
        if not self.peer_status:
            return
        g = self.grant
        message = json.dumps({'type': 'stream_status', 'lane': 'control',
            'authority': g['authority'], 'generation': g['generation'], 'epoch': g['epoch'],
            'provider_connected': bool(self.peers_on('provider', 'control')),
            'server_connected': True, 'authority_available': not self.quarantined})
        for target in self.peers_on('server', 'control'):
            target.put(message)

    def forward(self, role, lane, message, sender):
        meta, payload = decode(message, None if self.grant.get('contract') == 'robot.vision.stream:1' else self.grant['limits']['max_message_bytes'])
        key = ('forward', role, lane)
        sequence = max(meta['sequence'], self.sequences.get(key, -1) + 1)
        self.sequences[key] = sequence
        if sequence == meta['sequence'] and len(self.peers_on(role, lane)) == 1:
            return message
        meta.update(source_sequence=meta['sequence'], source_attachment=sender, sequence=sequence)
        return json.dumps(meta) if payload is None else frame(meta, payload)

    def quarantine(self, value):
        if self.quarantined == value:
            return
        self.quarantined = value
        # Drop pending payloads on loss of current authority. Send the
        # bootstrap to attached readers once their membership is verified again.
        if value:
            for peer in self.peers.values():
                if hasattr(peer.queue, 'discard_pending'):
                    peer.queue.discard_pending()
                else:
                    while not peer.queue.empty():
                        peer.queue.get_nowait()
        elif self.grant.get('contract') == 'robot.vision.stream:1':
            for peer in self.peers_on('server', 'vision'):
                self.send_vision_bootstrap(peer)
            if self.world_snapshot is not None:
                for peer in self.peers_on('server', 'map'):
                    peer.put(self.world_snapshot)
        self.notify_control_status()

    def send_vision_bootstrap(self, peer):
        for message in (self.sensor_manifest, self.world_snapshot):
            if message is not None:
                peer.put(message)

    def check(self, role, lane, message, now=None, sender=None):
        g = self.grant
        if self.closed or ("expires_at" in g and (time.time() if now is None else now) >= self.validated_until):
            raise Fault("Stream lease expired", 409)
        meta, payload = decode(message, None if g.get('contract') == 'robot.vision.stream:1' else g['limits']['max_message_bytes'])
        if lane not in g.get('lanes', ['data']):
            raise Fault('Lane outside stream grant', 403)
        if (meta.get('authority'), meta.get('generation'), meta.get('epoch')) != (
                g['authority'], g['generation'], g['epoch']):
            raise Fault('Superseded stream epoch', 409)
        seq = meta.get('sequence')
        if type(seq) is not int or seq <= self.sequences.get((role, lane, sender), -1):
            raise Fault('Old or duplicate sequence', 409)
        ack = meta.get('type') == 'ack'
        feedback = meta.get('type') == 'actuator_state'
        direction = g['direction']
        if feedback and (role != 'provider' or lane != 'control' or
                direction != 'server_to_provider' or g.get('contract') != 'robot.motion.stream:1' or
                not isinstance(message, str) or not isinstance(meta.get('robot_id'), str) or
                not isinstance(meta.get('state'), dict) or meta['state'].get('robot_id') != meta['robot_id']):
            raise Fault('Invalid actuator feedback', 403)
        if not ack and not feedback and ((direction == 'provider_to_server' and role != 'provider') or
                        (direction == 'server_to_provider' and role != 'server')):
            raise Fault('Wrong stream direction', 403)
        if lane == 'control' and not ack and not feedback:
            if role != 'server' or meta.get('type') != 'desired' or not isinstance(meta.get('outputs'), dict):
                raise Fault('Expected desired output state')
            if self.endpoint_timed_motion:
                # The motion endpoint checks the original timestamps and sends a
                # correlated rejection for stale commands without losing the socket.
                if not isinstance(message, str):
                    raise Fault('Expected a JSON Spider command')
            else:
                if now is None:
                    now = self.control_clock.upper() if self.control_clock else time.time()
                issued, expires = meta.get('issued_at'), meta.get('expires_at')
                if (isinstance(issued, bool) or not isinstance(issued, (int, float)) or
                        isinstance(expires, bool) or not isinstance(expires, (int, float)) or
                        not issued <= now < expires <= issued + 1):
                    raise Fault('Expired or invalid driving intent', 409)
        sensor_tick=meta.get("type")=="sensor_tick"
        if lane == "vision" and not ack and sensor_tick:
            packet=meta.get("sensor_packet")
            if (meta.get("image_available") is not False or not isinstance(packet,dict)
                    or not isinstance(packet.get("schema"),str) or not packet.get("schema")
                    or not isinstance(packet.get("receiver_id"),str) or not packet.get("receiver_id")
                    or not isinstance(packet.get("boot_id"),str) or not packet.get("boot_id")
                    or type(packet.get("capture_monotonic_us")) is not int
                    or not isinstance(meta.get("frame_id"),str) or not meta.get("frame_id")
                    or payload not in (None,b"")):
                raise Fault("Malformed sensor tick")
        manifest = lane == 'vision' and meta.get('type') == 'sensor_manifest'
        if manifest and (meta.get('schema') != 'rover.sensor.manifest/1' or
                         not isinstance(meta.get('revision'), str) or not isinstance(meta.get('sensors'), list) or payload):
            raise Fault('Malformed sensor manifest')
        if lane == 'vision' and not ack and not sensor_tick and not manifest:
            for field in ('frame_id', 'source_timestamp', 'processing_timestamp',
                          'calibration_revision', 'map_revision'):
                if field not in meta:
                    raise Fault('Missing vision metadata: ' + field)
            if payload is None:
                raise Fault('Vision requires frame bytes')
        self.sequences[(role, lane, sender)] = seq
        return meta, payload

    def detach_all(self):
        if self.closed:
            return []
        self.closed = True
        self.lifecycle_changed.set()
        peers = list(self.peers.values())
        self.peers.clear()
        return peers

    async def close(self, reason='Stream revoked'):
        await asyncio.gather(*(p.close(1008, reason) for p in self.detach_all()), return_exceptions=True)


class MotionMailbox:
    """Keep command receipts in order while replacing undelivered actuator samples."""
    def __init__(self):
        self.receipts = deque()
        self.sample = None
        self.ready = asyncio.Event()

    def full(self):
        # put_nowait applies distinct bounds for receipts and current telemetry.
        return False

    def empty(self):
        return not self.receipts and self.sample is None

    def put_nowait(self, message):
        if isinstance(message, str) and json.loads(message).get('type') == 'actuator_state':
            self.sample = message
        else:
            if len(self.receipts) >= 64:
                raise Fault('Ordered stream consumer too slow', 429)
            # This receipt has a higher wire sequence than the pending sample.
            self.sample = None
            self.receipts.append(message)
        self.ready.set()

    def get_nowait(self):
        if self.receipts:
            value = self.receipts.popleft()
        elif self.sample is not None:
            value, self.sample = self.sample, None
        else:
            raise asyncio.QueueEmpty()
        if self.empty():
            self.ready.clear()
        return value

    async def get(self):
        while self.empty():
            await self.ready.wait()
        return self.get_nowait()


class Peer:
    def __init__(self, socket, depth, delivery):
        self.socket = socket
        self.queue = asyncio.Queue(depth)
        self.delivery = delivery
        self.closed = False

    def put(self, message):
        if self.closed:
            return
        if self.queue.full():
            if self.delivery == 'supersedable':
                self.queue.get_nowait()
            else:
                raise Fault('Ordered stream consumer too slow', 429)
        self.queue.put_nowait(message)

    async def pump(self):
        while not self.closed:
            message = await self.queue.get()
            # A blocked socket never accumulates an unbounded series of sends.
            await asyncio.wait_for(self.socket.send(message), timeout=1)

    async def close(self, code, reason):
        self.closed = True
        await self.socket.close(code, reason)


class Router:
    def __init__(self, secrets, validators, peer_status=False, control_clock=None):
        self.peer_status = peer_status
        self.control_clock = control_clock
        self.secrets = secrets
        self.validators = validators
        self.sessions = {}
        self.tasks = {}
        self.validating = {}
        self.lifecycle = Lifecycle(self)
        self.diagnostics = deque(maxlen=32)
        self.reported = {}

    def report(self, stage, grant, error):
        # Never retain exception text, wire data or attachment credentials.
        status = getattr(error, 'status', getattr(error, 'code', None))
        if type(status) is not int:
            status = None
        event = {'stage': stage, 'authority': (grant or {}).get('authority'),
                 'session': (grant or {}).get('id'), 'error': type(error).__name__,
                 'status': status,
                 'vision_metadata_field': str(error).split(': ',1)[1] if str(error).startswith('Missing vision metadata: ') else None,
                 'reason': {'Expired or invalid driving intent': 'invalid_intent_freshness',
                            'Old or duplicate sequence': 'old_sequence',
                            'Superseded stream epoch': 'superseded_epoch',
                            'Superseded stream grant': 'superseded_grant',
                            'Attachment binding mismatch': 'attachment_binding',
                            'Ordered stream consumer too slow': 'slow_ordered_consumer'}.get(str(error))}
        key = (stage, event['authority'], event['error'], status)
        now = time.monotonic()
        if now - self.reported.get(key, -100) < 30:
            return
        if len(self.reported) >= 128:
            self.reported.pop(next(iter(self.reported)))
        self.reported[key] = now
        event['observed_at'] = time.time()
        self.diagnostics.append(event)
        logging.getLogger(__name__).warning('Stream diagnostic %s', json.dumps(event))

    def health(self):
        peers = {node: {'provider': {}, 'server': {}} for node in self.secrets}
        for session in self.sessions.values():
            roles = peers.setdefault(session.grant['authority'], {'provider': {}, 'server': {}})
            for role, lane, identity in session.peers:
                roles[role][lane] = roles[role].get(lane, 0) + 1
        return {'sessions': len(self.sessions), 'stream_peers': peers,
                'recent_errors': list(self.diagnostics),
                'lifecycle_publishers': sorted(self.lifecycle.links),
                'lifecycle_sessions': sum(s.lifecycle_push and not s.closed for s in self.sessions.values()),
                'quarantined_sessions': [{'id': s.grant['id'], 'authority': s.grant['authority']}
                                         for s in self.sessions.values() if s.quarantined]}

    async def validate(self, grant):
        fn = self.validators.get(grant['authority'])
        if fn is None:
            raise Fault('Unknown lease authority', 403)
        key = (grant['authority'], grant['id'])
        check = self.validating.get(key)
        if check is None or check.done():
            check = asyncio.create_task(asyncio.to_thread(fn, grant['id']))
            self.validating[key] = check

            def forget(done):
                if self.validating.get(key) is done:
                    self.validating.pop(key)
                if not done.cancelled():
                    done.exception()  # A disconnected caller may have stopped awaiting.

            check.add_done_callback(forget)
        value = await asyncio.shield(check)
        keys = ('id', 'epoch', 'authority', 'generation', 'contract', 'resource', 'lease', 'provider', 'server', 'realm', 'site')
        if any(value.get(k) != grant.get(k) for k in keys) or value.get('state') != 'open':
            raise Fault('Superseded stream grant', 409)
        return value

    def can_quarantine(self, session, error):
        g = session.grant
        status = getattr(error, 'status', getattr(error, 'code', None))
        unavailable = status in (408, 429, 500, 502, 503, 504) or (
            status is None and isinstance(error, (OSError, ConnectionError, TimeoutError)))
        if (g.get('contract') == 'robot.vision.stream:1'
                and g.get('direction') == 'provider_to_server'
                and set(g.get('lanes', ())) == {'vision', 'map'}):
            return unavailable and time.time() < session.validated_until
        control_contract = (g.get('contract') == 'device.outputs.stream:1' or
                            (g.get('contract') == 'robot.motion.stream:1' and
                             g.get('direction') == 'server_to_provider'))
        return (self.peer_status and control_contract
                and set(g.get('lanes', [])) == {'control'}
                and g.get('policies', {}).get('control', g.get('delivery')) == 'supersedable'
                and unavailable)

    async def watch(self, session):
        try:
            while not session.closed:
                if session.lifecycle_push:
                    await self.lifecycle.watch(session)
                    break
                try:
                    current = await self.validate(session.grant)
                except Exception as error:
                    self.report('authority_validation', session.grant, error)
                    if not self.can_quarantine(session, error):
                        await session.close()
                        break
                    # Unknown authority reachability is not confirmed lease loss.
                    # Retain the sockets, but forward no payload until the exact
                    # authority/fence/epoch grant has been revalidated.
                    session.quarantine(True)
                else:
                    session.validated_until = current.get('expires_at', session.validated_until)
                    await release_consumers(session, current.get("consumers"))
                    session.quarantine(False)
                    self.enable_lifecycle(session, current)
                    if session.lifecycle_push:
                        continue
                await asyncio.sleep(1)
        finally:
            if self.sessions.get(session.grant["id"]) is session:
                self.sessions.pop(session.grant["id"], None)
                self.tasks.pop(session.grant["id"], None)
                self.lifecycle.subscriptions_changed(session.grant["authority"])

    def enable_lifecycle(self, session, current):
        authority = session.grant["authority"]
        if (not session.lifecycle_push and authority in self.lifecycle.links
                and current.get("lifecycle_push") == PROTOCOL):
            session.lifecycle_push = True
            self.lifecycle.subscriptions_changed(authority)

    async def attach(self, socket, path, authorization):
        if publisher_request(path, authorization):
            return await self.lifecycle.serve(socket, path, authorization)
        grant = credential(authorization.removeprefix('Stream '), self.secrets)
        session_id, lane = path.strip('/').split('/')
        if session_id != grant['id'] or lane not in grant.get('lanes', ['data']):
            raise Fault('Attachment binding mismatch', 403)
        prior = self.sessions.get(session_id)
        revision = prior.lifecycle_revision if prior else None
        current = await self.validate(grant)
        role = grant['role']
        if (role == 'server' and (grant.get('consumer') or 'consumers' in current)
                and (grant.get('consumer') or grant['lease']) not in current.get('consumers', [])):
            raise Fault('Stream subscription released', 403)
        session = self.sessions.get(session_id)
        if prior is not None and (prior.closed or session is not prior):
            raise Fault("Superseded stream epoch", 409)
        if not session:
            session = self.sessions[session_id] = Session(grant, self.peer_status, self.control_clock)
            session.validated_until = current.get("expires_at", grant["expires_at"])
            self.enable_lifecycle(session, current)
            self.tasks[session_id] = asyncio.create_task(self.watch(session))
        if session.closed or session.grant['epoch'] != grant['epoch']:
            raise Fault('Superseded stream epoch', 409)
        if (role == "server" and session is prior and revision != session.lifecycle_revision
                and session.allowed_consumers is not None
                and (grant.get("consumer") or grant["lease"]) not in session.allowed_consumers):
            raise Fault("Stream subscription released", 403)
        identity = grant.get('attachment_id') or uuid.uuid4().hex
        key = (role, lane, identity)
        # Credentials may be reused by independent connections; each is separate.
        if key in session.peers:
            identity += '-' + uuid.uuid4().hex
            key = (role, lane, identity)
        delivery=grant.get('policies', {}).get(lane, grant['delivery'])
        peer = Peer(socket, 1 if delivery=='supersedable' else grant['limits']['buffer_depth'], delivery)
        if role == 'server' and lane == 'control' and grant.get('contract') == 'robot.motion.stream:1':
            peer.queue = MotionMailbox()
        if role == 'server' and lane == 'vision' and grant.get('contract') == 'robot.vision.stream:1':
            from .vision_mailbox import VisionMailbox
            peer.queue = VisionMailbox()
            if not session.quarantined:
                session.send_vision_bootstrap(peer)
        peer.consumer = grant.get('consumer') or (grant['lease'] if role == 'server' else '')
        session.peers[key] = peer
        if lane == 'map' and role == 'server' and not session.quarantined and session.world_snapshot is not None:
            peer.put(session.world_snapshot)
        if lane == 'control':session.notify_control_status()
        pump = asyncio.create_task(peer.pump())
        window, count = time.monotonic(), 0
        async def receive():
                nonlocal window, count
                # Attachment subscribes; it never emits a saved desired state.
                async for message in socket:
                    if session.closed or session.peers.get(key) is not peer:
                        return
                    if pump.done():
                        pump.result()
                    meta, _ = session.check(role, lane, message, sender=identity)
                    # The Spider's latest-value command mailbox and bounded
                    # receipt/feedback mailbox handle bursts on this lane.
                    if not (session.endpoint_timed_motion and
                            (role == 'provider' or meta.get('type') == 'desired')):
                        now = time.monotonic()
                        if now - window >= 1:
                            window, count = now, 0
                        count += 1
                        if count > grant['limits']['messages_per_second']:
                            raise Fault('Stream rate exceeded', 429)
                    if session.quarantined:continue
                    forwarded = session.forward(role, lane, message, identity)
                    if lane == 'vision' and role == 'provider' and meta.get('type') == 'sensor_manifest':
                        session.sensor_manifest = forwarded
                    if lane == 'map' and role == 'provider' and grant.get('contract') == 'robot.vision.stream:1':
                        if meta.get('type') == 'world_snapshot':
                            if not session.cache_world_snapshot(meta, forwarded):
                                continue
                            for target in session.peers_on('server', 'vision'):
                                target.put(forwarded)
                    for other in session.peers_on('provider' if role == 'server' else 'server', lane):
                        try:
                            other.put(forwarded)
                        except Fault:
                            # A lagging subscriber cannot break the source or other subscribers.
                            asyncio.create_task(other.close(1008, 'Consumer too slow'))
        reader=asyncio.create_task(receive())
        close_code, close_reason = 1000, 'Detached'
        try:
            done,pending=await asyncio.wait((reader,pump),return_when=asyncio.FIRST_COMPLETED)
            for task in done:task.result()
        except Exception as error:
            self.report('payload', grant, error)
            if isinstance(error, Fault):
                status = getattr(error, 'status', 400)
                close_code = 1009 if status == 413 else 1008
                close_reason = str(error)
            elif isinstance(error, (ValueError, UnicodeError)):
                status, close_code, close_reason = 400, 1007, 'Invalid stream JSON metadata'
            else:
                status, close_code, close_reason = 500, 1011, 'Stream transport failed'
            # Report to this attachment only. Invalid intent is never forwarded
            # and cannot evict another subscription or release its reservation.
            try:
                await asyncio.wait_for(socket.send(json.dumps({
                    'type': 'error', 'code': 'STREAM_REJECTED',
                    'status': status, 'reason': close_reason,
                    'lane': lane, 'applied': False if close_code != 1011 else None})), timeout=1)
            except Exception:
                pass
        finally:
            if session.peers.get(key) is peer:
                session.peers.pop(key, None)
                if lane == 'control':session.notify_control_status()
            session.sequences.pop((role, lane, identity), None)
            if session.lifecycle_push and not session.peers:
                await session.close("All stream peers detached")
            reader.cancel()
            pump.cancel()
            await asyncio.gather(reader, pump, return_exceptions=True)
            # Disconnect discards queued payloads. Providers enforce intent expiry.
            await peer.close(close_code, close_reason[:100])


def listener_tls(config):
    """Only an explicitly private loopback listener may omit its own TLS."""
    if config.get('transport') == 'private_http':
        if config.get('listen', '127.0.0.1') not in ('127.0.0.1', '::1'):
            raise ValueError('Private stream listener must bind loopback')
        return None
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(config['certificate'], config['key'])
    return context


async def refresh_device_routes(config):
    if not config.get("device_routes"):return
    from .device_routes import DeviceRoutes,refresh_neighbors,provision_routes
    import subprocess,re
    registry=DeviceRoutes(config["device_routes"])
    while True:
        try:
            def observe():
                output=subprocess.check_output(["/usr/sbin/arp","-an"],text=True)
                neighbors=re.findall(r"\(([0-9.]+)\) at ([0-9a-f:]+) on",output)
                changes=refresh_neighbors(registry,neighbors)
                provision_routes(registry,config.get("device_route_provisioning",{}))
                return changes
            await asyncio.to_thread(observe)
        except Exception:
            logging.getLogger(__name__).exception("Device route discovery failed")
        await asyncio.sleep(5)


async def serve(config):
    import sys
    from websockets.asyncio.server import serve as websocket_server
    from .app import Application
    validators, secrets = {}, {}
    for directory in config['controllers']:
        app = Application(directory)
        secrets[app.node] = app.config['stream_router_secret']
        validators[app.node] = lambda id, app=app: app.call('stream.inspect', {'session': id}, realm='site')
    from .stream_inspection import add_remote
    add_remote(config, secrets, validators)
    from .service_inspection import add_services
    secrets, validators = add_services(config, secrets, validators)
    clock = None
    clock_start_task = None
    if config.get('control_ntp'):
        from .control_clock import ControlClock
        clock = ControlClock()
        clock_start_task = asyncio.create_task(clock.start())
    router = Router(secrets, validators, peer_status=config.get('peer_status', False), control_clock=clock)
    if config.get('diagnostic_log'):
        from logging.handlers import RotatingFileHandler
        logger = logging.getLogger(__name__)
        logger.addHandler(RotatingFileHandler(config['diagnostic_log'], maxBytes=1048576, backupCount=1))
        logger.propagate = False
    context = listener_tls(config)
    async def health(connection, request):
        if request.path == '/device-routes':
            import hmac
            supplied=request.headers.get("Authorization","")
            if not any(hmac.compare_digest(supplied,"Bearer "+str(secret)) for secret in secrets.values()):
                return connection.respond(403,json.dumps({"error":"unauthorized"}))
            from .device_routes import DeviceRoutes
            path=config.get("device_routes")
            if not path:return connection.respond(503,json.dumps({"error":"registry_unconfigured"}))
            records=await asyncio.to_thread(lambda:DeviceRoutes(path).list())
            return connection.respond(200,json.dumps({"schema":"biome.device-routes/1","devices":records}))
        if request.path == '/health':
            response = connection.respond(200, json.dumps({'state': 'ready', 'authorities': sorted(secrets),
                **router.health(), 'transport': config.get('transport', 'tls'),
                'control_clock': clock.status() if clock else None}))
            del response.headers['Content-Type']
            response.headers['Content-Type'] = 'application/json'
            return response
    async def handle(socket):
        try:
            await router.attach(socket, socket.request.path,
                                socket.request.headers.get('Authorization', ''))
        except Exception as error:
            router.report('attachment', None, error)
            await socket.close(1008, 'Stream rejected')
    try:
        async with websocket_server(handle, config.get('listen', '127.0.0.1'), config.get('port', 8751),
                                    ssl=context, process_request=health, max_size=None, max_queue=1, write_limit=65536):
            route_task=asyncio.create_task(refresh_device_routes(config))
            try:
                await asyncio.Future()
            finally:
                route_task.cancel()
                await asyncio.gather(route_task,return_exceptions=True)
    finally:
        if clock_start_task is not None:
            clock_start_task.cancel()
            await asyncio.gather(clock_start_task,return_exceptions=True)
        if clock:
            await clock.close()


if __name__ == '__main__':
    import sys
    with open(sys.argv[1]) as source:
        asyncio.run(serve(json.load(source)))
