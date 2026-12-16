"""Authenticated Site adapter for biomerte.rover.Rover (Python 3.9+).

Native leases belong to Rover.start/close, never a browser subscription. This
adapter deliberately has no controller polling or per-message persistence.
"""
import asyncio
import contextlib
import hmac
import json
import math
import os
import re
import sqlite3
from pathlib import Path
import time
import uuid
from aiohttp import ClientError, ClientSession, ClientTimeout, UnixConnector, web
if __package__:
    from .camera_light import CameraLight
else:
    from camera_light import CameraLight


class ControlOutbox:
    """Bounded latest-value feedback; only this task writes a control socket.

    Browser input handling never waits for a slow downstream receipt or ACK.
    Rejections and state changes have their own slots, so an ACK burst cannot
    evict a release/repress instruction or a fresh binding.
    """
    priority = ('state', 'rejected', 'clock', 'led', 'accepted', 'ack')

    def __init__(self, socket, metrics):
        self.socket, self.metrics = socket, metrics
        self.pending = {}
        self.wake = asyncio.Event()

    def offer(self, kind, value):
        if kind not in self.priority:
            raise ValueError('Unknown control feedback kind')
        self.pending[kind] = value
        self.wake.set()

    async def run(self):
        while True:
            await self.wake.wait()
            while self.pending:
                kind = next(k for k in self.priority if k in self.pending)
                value = self.pending.pop(kind)
                started = time.monotonic()
                try:
                    if isinstance(value, bytes):
                        await self.socket.send_bytes(value)
                    elif isinstance(value, str):
                        await self.socket.send_str(value)
                    else:
                        await self.socket.send_json(value)
                finally:
                    self.metrics['max_reply_write_ms'] = max(
                        self.metrics['max_reply_write_ms'],
                        (time.monotonic() - started) * 1000)
            self.wake.clear()



async def paired_vision_query(operation, inputs, timeout=6, *, robot_id='rover'):
    from local_robot_stream import private_endpoint
    directory = Path(os.environ.get('ROVER_NAVIGATION_STATE', Path.home() / '.local/share/biome-robot-vision'))
    if robot_id == 'spider':
        directory = directory.with_name('biome-spider-vision')
    elif robot_id != 'rover':
        raise ValueError('Unknown paired robot')
    endpoint = private_endpoint(directory, 'vision.sock')
    binding = json.loads((directory / 'provider-manifest.json').read_text())
    if binding.get('robot_id') != robot_id:
        raise ValueError('Incorrect paired vision provider')
    async with ClientSession(connector=UnixConnector(path=str(endpoint)), timeout=ClientTimeout(total=timeout)) as client:
        request = {'operation': operation, 'inputs': inputs}
        async with client.post('http://localhost/v1/query', json=request) as response:
            response.raise_for_status()
            return await response.json()


async def native_gimbal(action, inputs):
    return await paired_vision_query('robot.gimbal.' + action, inputs, timeout=18 if action == 'scan' else 6)


async def native_local_map(inputs):
    page = {**inputs, 'limit': 1000}
    if 'robot_id' not in inputs:
        return await paired_vision_query('robot.map.obstacles', page)
    owner = inputs['robot_id']
    if owner not in ('rover', 'spider'):
        raise ValueError('Unknown map owner')
    try:
        return await paired_vision_query('robot.map.obstacles', page, robot_id=owner)
    except (OSError, ClientError, asyncio.TimeoutError):
        # Either enrolled service can read the same canonical source roster
        # even when the original owner's process is restarting.
        alternate = 'spider' if owner == 'rover' else 'rover'
        return await paired_vision_query('robot.map.obstacles', page, robot_id=alternate)


async def selected_world_page(query, body):
    world = body.get('world_id')
    if (set(body) - {'world', 'world_id', 'cursor'} or body.get('world') is not True or
            not isinstance(world, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', world)):
        raise web.HTTPBadRequest(text='Invalid world map request')
    inputs = {'world_id': world, 'limit': 500}
    if 'cursor' in body:
        cursor = body['cursor']
        if not isinstance(cursor, str) or not 0 < len(cursor) <= 30000:
            raise web.HTTPBadRequest(text='Invalid world map cursor')
        inputs['cursor'] = cursor
    try:
        data = await query('robot.world.read', inputs)
    except (asyncio.TimeoutError, OSError, ClientError, RuntimeError, ValueError):
        raise web.HTTPServiceUnavailable(text='Selected world map unavailable')
    if not isinstance(data, dict) or (data.get('map') or {}).get('map_id') != world:
        raise web.HTTPServiceUnavailable(text='Selected world was not returned')
    return web.json_response({'type': 'world_snapshot', 'data': data})


async def local_map_page(query, body):
    required = {'world_id', 'map_id'}
    if not isinstance(body, dict) or not required <= set(body) <= required | {'revision', 'cursor', 'robot_id'}:
        raise web.HTTPBadRequest(text='Expected a world and local map ID')
    if any(not isinstance(body[key], str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', body[key])
           for key in required):
        raise web.HTTPBadRequest(text='Invalid world or local map ID')
    if 'robot_id' in body and body['robot_id'] not in ('rover', 'spider'):
        raise web.HTTPBadRequest(text='Unknown map owner')
    maximum = (1 << 63) - 1
    pinned = body.get('revision')
    if 'revision' in body and (type(pinned) is not int or not 0 <= pinned <= maximum):
        raise web.HTTPBadRequest(text='Invalid map revision')
    if 'cursor' in body:
        cursor = body['cursor']
        if not isinstance(cursor, str) or not re.fullmatch(r'[0-9]{1,19}/[0-9]{1,19}', cursor):
            raise web.HTTPBadRequest(text='Invalid map cursor')
        revision, offset = map(int, cursor.split('/'))
        if max(revision, offset) > maximum or (pinned is not None and pinned != revision):
            raise web.HTTPBadRequest(text='Invalid map cursor revision or offset')
        pinned = revision
    try:
        result = await asyncio.wait_for(query(body), 8)
    except (asyncio.TimeoutError, OSError, ClientError, RuntimeError, ValueError):
        return web.json_response({'error': {'code': 'LOCAL_MAP_UNAVAILABLE',
            'message': 'Could not read the selected local map.'}}, status=503)
    if (not isinstance(result, dict) or result.get('world_id') != body['world_id']
            or result.get('map_id') != body['map_id'] or not isinstance(result.get('lidar_surface'), dict)
            or type(result.get('revision')) is not int
            or (pinned is not None and result['revision'] != pinned)):
        return web.json_response({'error': {'code': 'LOCAL_MAP_UNAVAILABLE',
            'message': 'No matching local map page was found.'}}, status=503)
    return web.json_response(result)


async def confirmed_scan(query, enabled):
    request_id = uuid.uuid4().hex
    unknown = {'availability': 'unavailable', 'outcome_known': False}
    try:
        result = await asyncio.wait_for(query('scan', {'enabled': enabled, 'request_id': request_id}), 22)
        if isinstance(result, dict):
            if result.get('availability') == 'available' and result.get('request_id') == request_id:
                return result
            if result.get('availability') == 'unavailable' and result.get('outcome_known') is True:
                return result
    except (asyncio.TimeoutError, OSError, ClientError, RuntimeError, ValueError):
        pass
    # Query only the receipt for this command. A timed-out scan must never be issued twice.
    try:
        receipt = await asyncio.wait_for(query('status', {'scan_request_id': request_id}), 9)
    except (asyncio.TimeoutError, OSError, ClientError, RuntimeError, ValueError):
        return unknown
    if (isinstance(receipt, dict) and receipt.get('availability') == 'available'
            and receipt.get('request_id') == request_id):
        return receipt
    return unknown


async def gimbal_control(query, body):
    action = body.get('action')
    fields = {'set': {'pan_deg', 'tilt_deg'}, 'scan': {'enabled'}, 'status': set()}
    if not isinstance(action, str) or action not in fields or set(body) != fields[action] | {'type', 'action'}:
        raise web.HTTPBadRequest(text='Invalid gimbal command')
    inputs = {key: body[key] for key in fields[action]}
    if action == 'set' and not all(type(inputs[k]) is int and -limit <= inputs[k] <= limit
                                   for k, limit in (('pan_deg', 60), ('tilt_deg', 30))):
        raise web.HTTPBadRequest(text='Pan must be within ±60° and tilt within ±30°')
    if action == 'scan' and type(inputs['enabled']) is not bool:
        raise web.HTTPBadRequest(text='Expected a Boolean scan state')
    try:
        if action == 'scan':
            result = await confirmed_scan(query, inputs['enabled'])
        else:
            result = await asyncio.wait_for(query(action, inputs), 8)
    except (asyncio.TimeoutError, OSError, ClientError, RuntimeError, ValueError):
        if action == 'status':
            return web.json_response({'error': {'code': 'GIMBAL_UNAVAILABLE',
                'message': 'Could not read the gimbal position.'}}, status=503)
        return web.json_response({'error': {'code': 'GIMBAL_UNCONFIRMED',
            'message': 'Gimbal command unconfirmed. Read its state before sending another command.'}}, status=503)
    if (action != 'status' and isinstance(result, dict) and result.get('availability') == 'unavailable'
            and result.get('outcome_known') is False):
        return web.json_response({'error': {'code': 'GIMBAL_UNCONFIRMED',
            'message': 'Gimbal command unconfirmed. Read its state before sending another command.'}}, status=503)
    gimbal = result.get('gimbal') if isinstance(result, dict) else None
    if (not isinstance(gimbal, dict) or type(gimbal.get('scanning')) is not bool or
            any(type(gimbal.get(key)) not in (int, float) for key in ('pan_deg', 'tilt_deg'))):
        return web.json_response({'error': {'code': 'GIMBAL_UNAVAILABLE',
            'message': 'Camera has not reported a gimbal position.'}}, status=503)
    reply = {'gimbal': gimbal}
    if action == 'scan' and result.get('availability') == 'available':
        map_id = result.get('map_id')
        if isinstance(map_id, str) and map_id.strip():
            reply['map_id'] = map_id
        if isinstance(result.get('stationary_scan'), dict):
            reply['stationary_scan'] = result['stationary_scan']
    return web.json_response(reply)


class SiteBridge:
    def __init__(self, rover, token, channels, snapshot=None, intent_ttl_ms=500, camera_light=None, survey_zero=None, *, spider=None, gimbal_query=native_gimbal, local_map_query=native_local_map):
        if not isinstance(token, str) or len(token) < 32:
            raise ValueError('A private bridge token of at least 32 characters is required')
        if (set(channels) != {'forward', 'reverse', 'left', 'right'} or
                any(type(n) is not int or not 1 <= n <= 6 for n in channels.values()) or
                len(set(channels.values())) != 4):
            raise ValueError('Four distinct physical direction channels are required')
        if type(intent_ttl_ms) is not int or not 20 <= intent_ttl_ms <= 1000:
            raise ValueError('Fresh intent lifetime must be 20..1000 milliseconds')
        self.intent_ttl_ms = intent_ttl_ms
        self.rover, self.token, self.channels = rover, token, dict(channels)
        self.spider = spider
        self.gimbal_query = gimbal_query
        self.local_map_query = local_map_query
        self.snapshot = snapshot
        self.camera_light = camera_light or CameraLight()
        self.survey_zero = survey_zero
        self.epoch = uuid.uuid4().hex
        self.stop_generation = 0
        self.clients = set()
        self.monitor = None
        self.signature = None
        self.last_battery = None
        self.last_vision_state = None
        self.control_metrics = dict(accepted_inputs=0, max_ingress_gap_ms=0.,
                                    max_dispatch_ms=0., max_reply_write_ms=0.)

    def battery(self):
        observer = getattr(self.rover, 'output_battery', None)
        read_battery = getattr(observer, 'battery_status', None)
        return read_battery() if read_battery else {
            'robot_id': 'rover', 'resource': None, 'percent': None, 'observed_at': None, 'valid_until': None}

    def state(self):
        return dict(type='state', resource=getattr(self.rover, 'resources', {}).get('device.outputs.stream:1'),
                    vision_state=getattr(self.rover, "vision_state", "connecting"), battery=self.battery(), epoch=self.epoch, stop_generation=self.stop_generation,
                    ready=bool(self.rover.control_ready), channels=self.channels,
                    server_time=time.time(), lease_owner='server', intent_ttl_ms=self.intent_ttl_ms,
                    control_transport=dict(self.control_metrics),
                    control_clock=self.rover.clock.status() if getattr(self.rover,'clock',None) else None,
                    native={k:self.rover.descriptors.get('device.outputs.stream:1', {}).get(k)
                            for k in ('authority', 'generation', 'epoch')})

    def synchronize(self):
        # A lost native control connection invalidates every browser's old input.
        descriptor = self.rover.descriptors.get('device.outputs.stream:1', {})
        signature = (bool(self.rover.control_ready), descriptor.get('epoch'))
        battery = self.battery()
        vision_state = getattr(self.rover, "vision_state", None)
        changed = battery != self.last_battery or vision_state != self.last_vision_state
        self.last_vision_state = vision_state
        self.last_battery = battery
        if signature != self.signature:
            self.signature = signature
            self.epoch = uuid.uuid4().hex
            self.stop_generation += 1
            self.rover.discard_intent()
            self.broadcast(self.state())
        elif changed:
            # A telemetry update does not rotate control ownership or release a hold.
            self.broadcast(self.state())

    def broadcast(self, value):
        for queue in self.clients:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(value)

    def stop(self):
        self.stop_generation += 1
        self.rover.discard_intent()
        receipt = self.rover.desired(0, self.intent_ttl_ms) if self.rover.control_ready else None
        value = dict(self.state(), accepted=receipt, applied=False)
        self.broadcast(value)
        return value

    def managed_drive(self, binding):
        resource = getattr(self.rover, 'resources', {}).get('device.outputs.stream:1', '')
        return bool(binding and len(binding) == 3 and isinstance(resource, str) and resource.startswith('stepper.c3.'))

    def manual_state(self, state, binding):
        if not self.managed_drive(binding):
            return state
        confirmed = self.rover.drive_owner.prepared == binding[2]
        return dict(state, ready=bool(state['ready'] and confirmed), neutral_confirmed=confirmed)

    async def prepare_manual(self, binding, outbox):
        """Confirm zero output before a fresh operator press, never queue motion."""
        owner = self.rover.drive_owner
        last = None
        while True:
            ready = self.rover.control_ready
            if (ready and owner.prepared != binding[2] and owner.pending is None
                    and not getattr(getattr(self, 'search', None), 'active', False)):
                try:
                    # prepare_owner verifies custody and the captured placement,
                    # and requires an applied reply matching a fresh challenge.
                    # A resumed C3 session retains its last accepted sequence.
                    self.rover.sequence = max(self.rover.sequence, time.time_ns() // 1_000_000)
                    await owner.prepare_owner(binding, time.monotonic() + .9)
                except (ValueError, RuntimeError, OSError, sqlite3.Error):
                    if owner.manual_binding() != binding:
                        # Reconnect to capture a new placement. Never upgrade this socket.
                        return
                    await asyncio.sleep(.5)
            current = (self.rover.control_ready, owner.prepared == binding[2])
            if current != last:
                outbox.offer('state', self.manual_state(self.state(), binding))
                last = current
            await asyncio.sleep(.1)

    async def accept(self, value, previous, manual_owner=None):
        self.synchronize()
        seq = value.get('sequence')
        if type(seq) is not int or seq <= previous:
            raise ValueError('Old or duplicate browser sequence')
        if value.get('type') == 'stop':
            return seq, self.stop()
        if value.get('type') != 'intent':
            raise ValueError('Unknown browser stream message')
        if value.get('epoch') != self.epoch or value.get('stop_generation') != self.stop_generation:
            raise ValueError('Superseded browser control epoch')
        issued = value.get('issued_at')
        if type(issued) not in (int, float) or not 0 <= time.time() - issued <= .5:
            raise ValueError('Expired browser intent')
        directions = value.get('directions')
        if (not isinstance(directions, dict) or set(directions) != set(self.channels) or
                any(type(v) is not bool for v in directions.values())):
            raise ValueError('Expected four Boolean directions')
        desired = dict(directions)
        for a, b in (('forward', 'reverse'), ('left', 'right')):
            if desired[a] and desired[b]:
                desired[a] = desired[b] = False
        mask = sum(1 << (self.channels[k] - 1) for k, active in desired.items() if active)
        owner = getattr(self.rover, 'drive_owner', None)
        if mask and owner is not None:
            if owner.manual_binding() != manual_owner:
                raise ValueError('Browser controller placement changed')
            deadline = time.monotonic()+min(self.intent_ttl_ms/1000, max(0., issued+.5-time.time()))
            if self.managed_drive(manual_owner):
                if owner.prepared != manual_owner[2]:
                    raise ValueError('Drive neutral confirmation pending')
                owner.check_owner(manual_owner)
            else:
                await owner.prepare_owner(manual_owner, deadline)
            # Other clients can stop or reconnect while the board confirms neutral.
            self.synchronize()
            if value.get('epoch') != self.epoch or value.get('stop_generation') != self.stop_generation:
                raise ValueError('Superseded browser control epoch')
            ttl = min(self.intent_ttl_ms, int((deadline-time.monotonic())*1000))
            if ttl < 20:
                raise ValueError('Expired browser intent')
            receipt = self.rover.desired(mask, ttl, custody=manual_owner)
        else:
            receipt = self.rover.desired(mask, self.intent_ttl_ms)
        return seq, dict(type='accepted', browser_sequence=seq, **receipt)

    async def watch(self):
        while True:
            self.synchronize()
            await asyncio.sleep(.1)

    def app(self):
        @web.middleware
        async def authenticate(request, handler):
            supplied = request.headers.get('Authorization', '')
            if not hmac.compare_digest(supplied, 'Bearer ' + self.token):
                raise web.HTTPUnauthorized()
            # Only the Site Worker has this token. It authenticates its users
            # and checks their browser origin before forwarding any request.
            return await handler(request)

        async def state(request):
            self.synchronize()
            return web.json_response(self.state())

        async def controls(request):
            body = await request.json()
            if isinstance(body, dict) and body.get('type') == 'gimbal':
                return await gimbal_control(self.gimbal_query, body)
            if isinstance(body, dict) and body.get('type') == 'survey_zero':
                if "robot_id" in body and body["robot_id"] != "rover":
                    if (self.spider is None or body["robot_id"] != self.spider.robot_id or
                            not all(isinstance(body.get(k), str) for k in ("world_id", "request_id"))):
                        return web.json_response({"error":{"message":"Unknown robot or survey request"}}, status=400)
                    return await self.spider.zero_survey(body)
                body.pop("robot_id", None)
                if self.survey_zero is not None:
                    return await self.survey_zero(body)
                from survey_zero import zero_survey
                return await zero_survey(body)
            if isinstance(body, dict) and set(body) == {'led'}:
                return await self.camera_light.handle(request)
            if body != {'stop': True}:
                raise web.HTTPBadRequest(text='Directions require the live socket')
            return web.json_response(self.stop())

        async def local_map(request):
            return await local_map_page(self.local_map_query, await request.json())

        async def snapshot(request):
            body = await request.json()
            if body.get('world') is True:
                if 'world_id' in body:
                    return await selected_world_page(paired_vision_query, body)
                from biomerte.stream_router import decode
                cached = self.rover.bootstrap.get('world_snapshot')
                if cached is None:
                    raise web.HTTPServiceUnavailable(text='Waiting for streamed world snapshot')
                value, _ = decode(cached)
                return web.json_response(value)
            if self.snapshot is None:
                return web.json_response({'error': {'code': 'MAP_SNAPSHOT_UNAVAILABLE',
                    'message': 'A revision-pinned map snapshot adapter is not configured.'}}, status=503)
            # Backend callback must return a complete map pinned to map_id and
            # revision, or reject. Never substitute unpinned retained geometry.
            value = await self.snapshot(body.get('map_id'), body.get('revision'))
            return web.json_response(value)

        async def bind_spider(source):
            if hasattr(source, 'bind_motion'):
                return await source.bind_motion()
            return getattr(source, 'motion_request', None)

        async def spider_reply(command, data):
            value = None
            try:
                value = json.loads(data)
                if not isinstance(value,dict):
                    raise ValueError('invalid_request')
                if command is None:
                    raise ValueError('motion_stream_unavailable')
                return await command(value)
            except (ValueError, RuntimeError) as error:
                return dict(type='spider.error', robot_id='spider',
                            id=value.get('id') if isinstance(value,dict) else None,
                            reason=str(error)[:120])

        async def write_spider(socket, value):
            await socket.send_json(value)
            if value.get('type') == 'spider.error' and value.get('reason') == 'superseded_controller_fence':
                # The client reconnects and binds the replacement grant for a fresh input.
                await socket.close(code=1012, message=b'Controller placement changed')

        async def spider_control(request):
            if self.spider is None:
                raise web.HTTPNotFound()
            command = await bind_spider(self.spider)
            socket = web.WebSocketResponse(heartbeat=20, max_msg_size=4096)
            await socket.prepare(request)
            async with self.spider.motion_updates() as observations:
                writing = asyncio.Lock()
                inflight = set()
                completed = asyncio.Queue()

                async def write(value):
                    async with writing:
                        await write_spider(socket, value)

                async def publish():
                    while True:
                        await write(await observations.get())

                async def receipts():
                    while True:
                        task = await completed.get()
                        try:
                            await write(task.result())
                        finally:
                            inflight.discard(task)

                async def receive():
                    async for message in socket:
                        if message.type != web.WSMsgType.TEXT:
                            continue
                        if len(inflight) >= 8:
                            try:
                                value = json.loads(message.data)
                            except ValueError:
                                value = None
                            stop = (isinstance(value, dict) and value.get('type') == 'spider.command'
                                    and value.get('mode') == 'stop')
                            # Keep one admission available for a release or emergency stop.
                            if not stop or len(inflight) >= 9:
                                await write(dict(type='spider.error', robot_id='spider',
                                    id=value.get('id') if isinstance(value, dict) else None,
                                    reason='motion_request_limit'))
                                continue
                        task = asyncio.create_task(spider_reply(command, message.data))
                        inflight.add(task)
                        task.add_done_callback(completed.put_nowait)

                tasks = [asyncio.create_task(publish()), asyncio.create_task(receipts()),
                         asyncio.create_task(receive())]
                try:
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                finally:
                    for task in [*tasks, *inflight]:
                        task.cancel()
                    await asyncio.gather(*tasks, *inflight, return_exceptions=True)
            return socket

        async def live(request):
            lane = request.match_info['lane']
            source = self.spider if lane == 'spider' else self.rover
            if source is None or lane not in ('vision', 'map', 'control', 'spider'):
                raise web.HTTPNotFound()
            command = await bind_spider(source) if lane == 'spider' else None
            socket = web.WebSocketResponse(heartbeat=20, max_msg_size=4096)
            await socket.prepare(request)
            status_queue = asyncio.Queue(1)
            drive_owner = getattr(self.rover, 'drive_owner', None)
            manual_owner = drive_owner.manual_binding() if lane == 'control' and drive_owner else None
            if lane == 'control':
                self.clients.add(status_queue)
                self.synchronize()
                if status_queue.empty():status_queue.put_nowait(self.state())
            led_task = None
            outbox = ControlOutbox(socket, self.control_metrics) if lane == 'control' else None
            async with source.subscribe() as queues:
                async def send(queue):
                    while True:
                        value = await queue.get()
                        if lane == 'spider' and not getattr(source, 'formats_robot_records', False) and isinstance(value,(bytes,str)):
                            from biomerte.stream_router import decode, frame
                            record, data = decode(value)
                            if record.get('robot_id','spider') != 'spider':
                                continue
                            if 'robot_id' not in record:
                                record['robot_id'] = 'spider'
                                value = json.dumps(record) if data is None else frame(record,data)
                        if isinstance(value, bytes):await socket.send_bytes(value)
                        elif isinstance(value, str):await socket.send_str(value)
                        else:await socket.send_json(value)
                async def collect(queue, kind):
                    while True:
                        item = await queue.get()
                        if kind == 'state':
                            item = self.manual_state(item, manual_owner)
                        outbox.offer(kind, item)
                async def camera_reply(value):
                    identity = value['id']
                    try:
                        body = {'led': value['led']} if 'led' in value else {}
                        state = await self.camera_light.request(body)
                        outbox.offer('led', dict(type='led', id=identity, applied='led' in value, **state))
                    except ValueError as error:
                        outbox.offer('led', dict(type='led', id=identity, error={'code':'INVALID_LED','message':str(error)}))
                    except Exception:
                        outbox.offer('led', dict(type='led', id=identity, error={'code':'LED_UNAVAILABLE','message':'Read LED state before retrying an uncertain update.'}))
                async def receive():
                    nonlocal led_task
                    previous = -1
                    last_input = None
                    previously_held = False
                    async for message in socket:
                        if lane == 'spider' and message.type == web.WSMsgType.TEXT:
                            await write_spider(socket, await spider_reply(command, message.data))
                            continue
                        if lane != 'control':continue
                        if message.type != web.WSMsgType.TEXT:continue
                        value = None
                        try:
                            value = json.loads(message.data)
                            if isinstance(value, dict) and value.get('type') == 'clock':
                                if type(value.get('id')) is not int or not 0 <= value['id'] <= 9007199254740991:
                                    raise ValueError('Invalid control clock request')
                                outbox.offer('clock', {'type':'clock', 'id':value['id'], 'server_time':time.time()})
                                continue
                            if isinstance(value, dict) and value.get('type') == 'led':
                                identity = value.get('id')
                                if not isinstance(identity, str) or not 1 <= len(identity) <= 96 or set(value) - {'type','id','led'}:
                                    raise ValueError('Invalid LED socket request')
                                if led_task is not None and not led_task.done():
                                    outbox.offer('led', dict(type='led', id=identity, error={'code':'LED_BUSY','message':'Wait for the current LED result; coalesce slider changes.'}))
                                else:
                                    led_task = asyncio.create_task(camera_reply(value))
                                continue
                            received = time.monotonic()
                            previous, receipt = await self.accept(value, previous, manual_owner)
                            if receipt.get('type') == 'accepted':
                                metrics = self.control_metrics
                                metrics['accepted_inputs'] += 1
                                if last_input is not None and previously_held:
                                    metrics['max_ingress_gap_ms'] = max(
                                        metrics['max_ingress_gap_ms'], (received-last_input)*1000)
                                metrics['max_dispatch_ms'] = max(
                                    metrics['max_dispatch_ms'], (time.monotonic()-received)*1000)
                                last_input = received
                                previously_held = any(value['directions'].values())
                            outbox.offer(receipt['type'], receipt)
                        except (ValueError, KeyError, TypeError, RuntimeError) as error:
                            if str(error) == 'Browser controller placement changed':
                                await socket.close(code=1008,message=b'Controller placement changed; reconnect')
                                return
                            reasons = {'Old or duplicate browser sequence', 'Unknown browser stream message',
                                       'Superseded browser control epoch', 'Expired browser intent',
                                       'Expected four Boolean directions', 'Control stream unavailable',
                                       'Drive neutral confirmation pending',
                                       'Invalid control clock request', 'Invalid LED socket request'}
                            reason = str(error) if str(error) in reasons else 'Invalid control input'
                            detail = ''
                            issued = value.get('issued_at') if isinstance(value, dict) else None
                            if reason == 'Expired browser intent' and type(issued) in (int, float) and math.isfinite(issued):
                                detail = ' (age ' + str(round((time.time()-issued)*1000)) + ' ms)'
                            outbox.offer('rejected', {'type': 'rejected', 'message': reason + detail + '; release and press again.'})
                tasks = [asyncio.create_task(receive())]
                if lane == 'control':
                    if self.managed_drive(manual_owner):
                        tasks.append(asyncio.create_task(self.prepare_manual(manual_owner, outbox)))
                    tasks.extend((asyncio.create_task(outbox.run()),
                                  asyncio.create_task(collect(queues[lane], 'ack')),
                                  asyncio.create_task(collect(status_queue, 'state'))))
                else:
                    tasks.append(asyncio.create_task(send(queues['vision' if lane == 'spider' else lane])))
                    if lane == 'spider':
                        tasks.append(asyncio.create_task(send(queues['map'])))
                try:
                    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:task.result()
                finally:
                    if led_task is not None:
                        await asyncio.gather(led_task, return_exceptions=True)
                    self.clients.discard(status_queue)
                    for task in tasks:task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
            return socket

        app = web.Application(middlewares=[authenticate], client_max_size=0)
        app.router.add_post('/api/led', self.camera_light.handle)
        async def video(request):
            try:
                body = await request.clone(client_max_size=524288).json()
                if not isinstance(body, dict):
                    raise ValueError('Expected video import request object')
                action = body.get('action')
                if action in ('list', 'status'):
                    contract = 'robot.video.import.read:1'
                elif action in ('create', 'chunk', 'finish', 'start', 'cancel'):
                    contract = 'robot.video.import.write:1'
                else:
                    raise ValueError('Unknown video import action')
                result = await self.rover.read_capability(contract, {'request': body})
                return web.json_response(result, status=400 if result.get('ok') is False else 200)
            except (ValueError, KeyError) as exc:
                return web.json_response({'ok': False, 'error': {'code': 'VIDEO_INPUT', 'message': str(exc)}}, status=400)
        app.router.add_post('/api/video', video)
        app.router.add_get('/api/state', state)
        app.router.add_post('/api/controls', controls)
        app.router.add_post('/api/map/snapshot', snapshot)
        app.router.add_post('/api/local-map', local_map)
        app.router.add_get('/api/live/spider-control', spider_control)
        app.router.add_get('/api/live/{lane}', live)
        async def start(app):
            await self.rover.start()
            if self.spider is not None:
                await self.spider.start()
            self.monitor = asyncio.create_task(self.watch())
        async def close(app):
            if self.monitor:
                self.monitor.cancel()
                with contextlib.suppress(asyncio.CancelledError):await self.monitor
            await self.camera_light.close()
            if self.spider is not None:
                await self.spider.close()
            await self.rover.close()
        app.on_startup.append(start)
        app.on_cleanup.append(close)
        return app
