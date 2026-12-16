"""Paired-server lease and stream ownership, independent of browser lifetimes."""
import asyncio
import contextlib
import json
import sqlite3
import time
from .output_battery import OutputBattery
from .stream_router import decode


class StalledVision(ConnectionError):
    """The vision transport is open but has produced no media."""


class GrantUnavailable(ConnectionError):
    """Replace the stream grant while retaining its bound subscription."""


class Rover:
    vision_idle_seconds = 15
    def __init__(self, remote, resources, task='rover-server', require_provider_ready=False, clock=None):
        self.remote, self.resources, self.task = remote, resources, task
        self.clock = clock
        self.require_provider_ready = require_provider_ready
        self.descriptors = {}
        relay_resource = resources.get('device.outputs.stream:1')
        self.output_battery = OutputBattery(self, 'rover', relay_resource) if relay_resource else None
        self.browsers = set()
        self.intent = asyncio.Queue(1)
        self.sequence = 0
        self.control_ready = False
        self.closed = False
        self.tasks = []
        self.map_head = None
        self.vision_retry_window = self.vision_idle_seconds
        self.last_vision_media = 0.0
        self.vision_state = "connecting"
        self.bootstrap = {}

    @property
    def control_ready(self):
        return self._control_ready and (self.clock is None or self.clock.ready)

    @control_ready.setter
    def control_ready(self, value):
        self._control_ready = value
        if not value and getattr(self, 'output_battery', None) is not None:
            self.output_battery.battery_connected = False
        if not value and getattr(self, 'drive_owner', None) is not None:
            self.drive_owner.detach()

    async def call(self, operation, **args):
        return await asyncio.to_thread(self.remote.call, operation, args)


    async def read_capability(self, contract, inputs):
        """Read through the same controller and capability used by agents."""
        import uuid
        operation = 'rover-view-' + uuid.uuid4().hex
        args = dict(contract=contract, resource=self.resources['robot.vision.stream:1'],
                    operation=operation, inputs=inputs)
        await asyncio.to_thread(self.remote.call, 'cap.submit', args)
        while True:
            receipt = await asyncio.to_thread(self.remote.call, 'cap.status', {'operation':operation})
            state = receipt.get('state')
            if state == 'succeeded':
                return receipt['result']['result']
            if state in ('failed', 'denied', 'cancelled', 'abandoned', 'uncertain'):
                raise RuntimeError('Capability read ' + state)
            await asyncio.sleep(.25)

    @contextlib.asynccontextmanager
    async def subscribe(self):
        # The HTTP adapter authenticates the browser before this call.
        queues = {lane: asyncio.Queue(1 if lane != 'map' else 8)
                  for lane in ('vision', 'map', 'control')}
        from .vision_mailbox import VisionMailbox
        queues['vision'] = VisionMailbox(allow_legacy=True)
        for kind in ('sensor_manifest', 'world_snapshot'):
            if kind in self.bootstrap:
                queues['vision'].put_nowait(self.bootstrap[kind])
        record = id(queues)
        member = (record, queues)
        self.browsers.add(record)
        if not hasattr(self, '_queues'):
            self._queues = {}
        self._queues[record] = queues
        for kind in ('world_snapshot', 'snapshot'):
            if kind in self.bootstrap:queues['map'].put_nowait(self.bootstrap[kind])
        if 'snapshot' not in self.bootstrap and self.map_head is not None:
            queues['map'].put_nowait(json.dumps(dict(type='snapshot_required',
                schema='rover.map.snapshot-required/1',schema_version={'major':1,'minor':0},**self.map_head)))
        try:
            yield queues
        finally:
            self.browsers.discard(record)
            self._queues.pop(record, None)

    def broadcast(self, lane, message):
        if lane == 'control':
            metadata, _ = decode(message)
            if metadata.get('type') == 'ack':
                descriptor = self.descriptors.get('device.outputs.stream:1', {})
                resource = descriptor.get('resource')
                if (not resource or resource != self.resources.get('device.outputs.stream:1') or
                        any(metadata.get(key) != descriptor.get(key) for key in ('authority', 'generation', 'epoch')) or
                        metadata.get('resource', resource) != resource):
                    return
                metadata['resource'] = resource
                message = json.dumps(metadata)
            observer = getattr(self, 'output_battery', None)
            owner = getattr(self, 'drive_owner', None)
            if observer is not None or owner is not None:
                if observer is not None:
                    observer.observe(metadata)
                if owner is not None and getattr(self, 'drive_guard', None) is not None:
                    owner.observe(metadata)
        if lane in ('vision', 'map'):
            metadata, unused = decode(message)
            if lane == 'vision' and metadata.get('type') in ('sensor_manifest', 'world_snapshot'):
                self.bootstrap[metadata['type']] = message
            if lane == 'map' and metadata.get('type') in ('world_snapshot','snapshot'):
                self.bootstrap[metadata['type']] = message
            if metadata.get('type') == 'world_snapshot':
                for queues in getattr(self, '_queues', {}).values():
                    if lane == 'map':
                        if queues[lane].full():queues[lane].get_nowait()
                        queues[lane].put_nowait(message)
                    else:
                        queues[lane].put_nowait(message)
                return
            if lane == 'vision' and (unused or metadata.get('type') in ('frame', 'telemetry', 'sensor_tick')):
                self.vision_retry_window = self.vision_idle_seconds
                self.last_vision_media = time.monotonic()
                self.vision_state = "live"
            revision = metadata.get('map_revision') if lane == 'vision' else metadata.get('revision')
            identity = metadata.get('map_id')
            if isinstance(identity, str) and type(revision) is int and revision >= 0:
                if (self.map_head is None or self.map_head['map_id'] != identity or
                        revision >= self.map_head['revision']):
                    self.map_head = {'map_id': identity, 'revision': revision}
        for queues in getattr(self, '_queues', {}).values():
            inbox = queues[lane]
            if inbox.full():
                if lane == 'map':
                    while not inbox.empty():inbox.get_nowait()
                    inbox.put_nowait(json.dumps(dict(type='snapshot_required', **(self.map_head or {}))))
                    continue
                inbox.get_nowait()
            inbox.put_nowait(message)

    def desired(self, mask, ttl_ms=250, *, custody=None, fence_challenge=None):
        if type(mask) is not int or not 0 <= mask <= 63 or type(ttl_ms) is not int or not 20 <= ttl_ms <= 1000:
            raise ValueError('Invalid desired output state')
        guard = getattr(self, "drive_guard", None)
        if guard is not None:
            guard(mask, custody)
        if not self.control_ready:
            raise RuntimeError('Control stream unavailable')
        self.sequence += 1
        now = self.clock.lower() if self.clock else time.time()
        value = dict(type='desired', sequence=self.sequence, outputs={'mask':mask},
                     issued_at=now, expires_at=now + ttl_ms/1000)
        if custody is not None:
            value["_robot_custody"] = list(custody)
            if len(custody) == 3:
                value["controller_fence"] = dict(custody[2])
                if fence_challenge is not None:
                    value["fence_challenge"] = fence_challenge
        if self.intent.full():self.intent.get_nowait()
        self.intent.put_nowait(value)
        return {'accepted_sequence':self.sequence,'received_or_applied':False}

    def stop(self):
        return self.desired(0)

    def discard_intent(self):
        while not self.intent.empty():self.intent.get_nowait()

    async def owner(self, contract, resource):
        # Only this server lifecycle acquires resources. Browser handlers never do.
        while not self.closed:
            lease = None
            descriptor = None
            lanes = []
            retain_subscription = False
            try:
                task = self.task + ':' + contract
                resume = getattr(self.remote, 'resume_vision', None)
                if contract == 'robot.vision.stream:1' and resume is not None:
                    resumed = await asyncio.to_thread(resume, contract, resource, task)
                    if resumed:
                        lease, descriptor = resumed
                        descriptor['resume_attachment'] = True
                if descriptor is None:
                    lease = await self.call('cap.acquire', contract=contract, resource=resource, task=task)
                    while lease['state'] != 'bound':
                        if lease['state'] not in ('queued', 'fencing', 'held'):
                            raise ConnectionError('Lease unavailable')
                        await asyncio.sleep(.5)
                        continuation = (lease.get('next_call') or {}).get('arguments', {})
                        poll = {'lease': lease['id']}
                        if continuation.get('refresh') is False:
                            poll['refresh'] = False
                        lease = await self.call('cap.lease', **poll)
                    # Reattach without closing another shared subscription.
                    descriptor = await self.call('stream.open', lease=lease['id'])
                descriptor['subscription_lease'] = lease['id']
                remember = getattr(self.remote, 'remember_vision_grant', None)
                if contract != 'robot.vision.stream:1':
                    remember = None
                if remember is not None:
                    await asyncio.to_thread(remember, descriptor, task)
                self.descriptors[contract] = descriptor
                lanes = [asyncio.create_task(self.maintain_lane(descriptor, lane))
                         for lane in descriptor['lanes']]
                if descriptor.get('expires_at'):
                    lanes.append(asyncio.create_task(self.renew_grant(descriptor, remember, task)))
                done, _ = await asyncio.wait(lanes, return_when=asyncio.FIRST_COMPLETED)
                for finished in done:
                    finished.result()
                # The renewer can finish when its grant expires. A bound
                # subscription can open a replacement grant on the next pass.
                retain_subscription = contract == 'robot.vision.stream:1' and not self.closed
            except GrantUnavailable:
                retain_subscription = contract == 'robot.vision.stream:1' and not self.closed
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            finally:
                for lane in lanes:
                    lane.cancel()
                await asyncio.gather(*lanes, return_exceptions=True)
                if self.descriptors.get(contract) is descriptor:
                    self.descriptors.pop(contract, None)
                    if descriptor is not None and 'map' in descriptor.get('lanes', []):
                        self.map_head = None
                        self.bootstrap.clear()
                        self.broadcast('map', json.dumps({'type':'snapshot_required'}))
                # This native identity keeps its vision reservation across
                # transient router errors and replacement stream epochs.
                keep_vision = retain_subscription or (contract == 'robot.vision.stream:1' and resume is not None and not self.closed)
                # A transport failure does not end this persistent control
                # owner's lifetime. Its stable acquisition task reconciles the
                # reservation on retry; only shutdown relinquishes control.
                keep_control = (not self.closed and contract in
                    ('device.outputs.stream:1', 'robot.motion.stream:1'))
                preserve_reservation = keep_vision or keep_control
                if lease is not None and not self.closed and not preserve_reservation:
                    try:
                        current = await self.call('cap.lease', lease=lease['id'])
                        # The old lane can fail after its reservation was held
                        # or re-fenced. Do not cancel the recovered control owner.
                        preserve_reservation = (current['state'] == 'held' or
                            current['state'] in ('bound', 'fencing') and
                            current.get('generation') != lease.get('generation'))
                    except Exception:
                        pass
                if descriptor is not None and not preserve_reservation:
                    try:
                        await self.call('stream.close', session=descriptor['id'], lease=lease['id'])
                    except Exception:
                        pass
                # Also release queued/fencing leases on shutdown or failed startup.
                # A retry must not queue behind capacity retained by this owner.
                if lease is not None and not preserve_reservation:
                    try:
                        await self.call('cap.release', lease=lease['id'])
                    except Exception:
                        pass
            if not self.closed:
                await asyncio.sleep(.5)

    async def renew_grant(self, descriptor, remember=None, task=None):
        # Grant renewal extends the current epoch. Each driving intent still
        # carries its own short deadline and each watcher still checks the fence.
        delay = None
        while not self.closed:
            remaining = descriptor['expires_at'] - time.time()
            if remaining <= 0:
                return
            if delay is None:
                delay = remaining - min(300, remaining / 2)
            await asyncio.sleep(min(delay, remaining))
            if self.closed or time.time() >= descriptor['expires_at']:
                return
            try:
                current = await self.call('stream.open', lease=descriptor['subscription_lease'], renew=True)
            except Exception as error:
                status = getattr(error, 'status', getattr(error, 'code', None))
                if status in (403, 404, 409, 410):
                    # The lane watcher enforces confirmed loss of authority.
                    return
                if not isinstance(error, OSError) and status not in (408, 429, 500, 502, 503, 504):
                    raise
                delay = 5
                continue
            if (current['id'], current.get('epoch')) != (descriptor['id'], descriptor.get('epoch')):
                return
            previous = descriptor['expires_at']
            descriptor['expires_at'] = current['expires_at']
            if remember is not None:
                current['subscription_lease'] = descriptor['subscription_lease']
                await asyncio.to_thread(remember, current, task)
            # Bound retries if an older authority returns an unchanged deadline.
            delay = None if current['expires_at'] > previous else 5

    async def maintain_lane(self, descriptor, lane):
        # A transport outage is not a release of a persistent resource. Mint a
        # fresh attachment credential and reconnect this lane under its existing
        # epoch. Other lanes keep running. Only authoritative rejection returns
        # to the owner lifecycle to close the superseded session.
        initial = descriptor if descriptor.get('resume_attachment') else None
        subscription = descriptor.get('subscription_lease', descriptor.get('lease', ''))
        while not self.closed:
            attached = False
            try:
                if initial is not None:
                    current, initial = initial, None
                else:
                    current = await self.call('stream.attach', session=descriptor['id'], role='server', lease=subscription)
                attached = True
                await self.lane(current, lane)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                status = getattr(error, 'status', getattr(error, 'code', None))
                if status is None:
                    status = getattr(getattr(error, 'response', None), 'status_code', None)
                close = getattr(error, 'rcvd', None)
                if isinstance(error, StalledVision):
                    # Missing media is independent of the map lane and lease.
                    self.vision_state = 'no_sensor_data'
                    self.vision_retry_window = min(120, 2 * self.vision_retry_window)
                elif close and close.code == 1008:
                    if lane == 'vision':
                        self.vision_state = 'stream_rejected'
                elif status in (403, 404, 409, 410):
                    if lane == 'vision':
                        self.vision_state = 'stream_rejected'
                    # This is the controller's stream.attach result or an explicit
                    # handshake denial. Retrying the same session cannot fix it.
                    if not attached and subscription and lane in ('vision', 'map') and status != 403:
                        raise GrantUnavailable('Stream grant no longer current') from error
                    raise
                elif lane == 'vision' and self.vision_state != 'no_sensor_data':
                    self.vision_state = 'reconnecting'

                if not attached or (close and close.code == 1008):
                    # The router can reject a stale attachment while the
                    # controller still owns the same subscription and grant.
                    try:
                        lease = await self.call('cap.lease', lease=subscription)
                        sessions = await self.call('stream.list', lease=descriptor['lease'])
                    except Exception:
                        pass
                    else:
                        if (lease['state'] != 'bound' or lease['generation'] != descriptor['generation']):
                            raise ConnectionError('Stream ownership no longer current') from error
                        if not any(s['id'] == descriptor['id'] for s in sessions):
                            raise GrantUnavailable('Stream grant no longer current') from error
                await asyncio.sleep(.5)

    async def lane(self, descriptor, lane):
        from websockets.asyncio.client import connect
        headers={'Authorization':'Stream '+descriptor['attachment_credential']}
        async with connect(descriptor['url']+'/'+lane,additional_headers=headers,max_size=None if lane in ('vision','map') else 1048576,max_queue=1,write_limit=65536) as socket:
            if lane=='control':
                self.discard_intent()
                self.control_ready=not self.require_provider_ready
                closing = False
                async def send():
                    # Python 3.9–3.11 wait_for can consume cancellation if the
                    # WebSocket send finishes on the same turn. Teardown must also
                    # prevent this sender from waiting on the next owner's queue.
                    while not closing:
                        intent=await self.intent.get()
                        if not self.control_ready:continue
                        owner = intent.pop("_robot_custody", None)
                        guard = getattr(self, "drive_guard", None)
                        if guard is not None:
                            try:
                                remaining = guard(intent["outputs"]["mask"], owner)
                                if remaining is not None:
                                    now_lower = self.clock.lower() if self.clock else time.time()
                                    intent["expires_at"] = min(intent["expires_at"], now_lower+remaining)
                            except (OSError, ValueError, RuntimeError, sqlite3.Error):
                                continue
                        # The motion endpoint checks the issuer's original deadline.
                        if descriptor.get('contract') != 'robot.motion.stream:1':
                            now = self.clock.upper() if self.clock else time.time()
                            if intent['expires_at'] <= now:continue
                        # Legacy relay firmware only understands outputs.mask. It may
                        # accept neutral, but cannot energize from a managed frame.
                        if owner is not None and len(owner) == 3 and intent['outputs']['mask']:
                            intent['outputs'] = {'fenced_mask': intent['outputs']['mask']}
                        intent.update(authority=descriptor['authority'],generation=descriptor['generation'],epoch=descriptor['epoch'])
                        await asyncio.wait_for(socket.send(json.dumps(intent)),.1)
                task=asyncio.create_task(send())
            else:
                task=None
            async def receive():
                revision=None
                messages = socket.__aiter__()
                opened_at = time.monotonic()
                while True:
                    try:
                        if lane == 'vision':
                            deadline = max(opened_at, self.last_vision_media) + self.vision_retry_window
                            message = await asyncio.wait_for(messages.__anext__(), max(0, deadline-time.monotonic()))
                        else:
                            message = await messages.__anext__()
                    except StopAsyncIteration:
                        break
                    except asyncio.TimeoutError as error:
                        if lane == 'vision':
                            raise StalledVision('Vision stream stopped delivering data') from error
                        raise
                    if lane=='control' and self.require_provider_ready:
                        metadata,_=decode(message,None if lane in ('vision','map') else descriptor['limits']['max_message_bytes'])
                        if metadata.get('type')=='stream_status':
                            if self.require_provider_ready:
                                if any(metadata.get(k)!=descriptor[k] for k in ('authority','generation','epoch')):
                                    raise ValueError('Mismatched router peer status')
                                if any(type(metadata.get(k)) is not bool for k in ('provider_connected','server_connected')):
                                    raise ValueError('Invalid router peer status')
                                available=metadata.get('authority_available',True)
                                if type(available) is not bool:raise ValueError('Invalid authority availability')
                                ready=available and metadata['provider_connected'] and metadata['server_connected']
                                if not ready or not self.control_ready:
                                    self.discard_intent()
                                self.control_ready=ready
                            continue
                    if lane=='map':
                        metadata,_=decode(message,None)
                        if metadata.get('type') in ('world_snapshot','snapshot'):
                            if metadata.get('type')=='snapshot':revision=metadata['revision']
                            self.broadcast(lane, message)
                            continue
                        if metadata.get('type')=='snapshot_required' or revision is not None and metadata.get('from_revision')!=revision:
                            self.broadcast('map',json.dumps({'type':'snapshot_required','map_id':metadata.get('map_id'),
                                                           'revision':metadata.get('revision')}))
                        revision=metadata.get('revision')
                    self.broadcast(lane,message)
            reader=asyncio.create_task(receive())
            tasks=[reader]+([task] if task else [])
            try:
                # Observe both directions: a dead sender cannot stay ready.
                done,pending=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                for completed in done:completed.result()
            finally:
                if task:
                    closing = True
                    self.control_ready=False
                    self.discard_intent()
                for pending in tasks:pending.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
        raise ConnectionError('Stream disconnected')

    async def start(self):
        self.tasks=[asyncio.create_task(self.owner(contract,resource)) for contract,resource in self.resources.items()]

    async def close(self):
        # Explicit server shutdown, never a browser disconnect.
        self.closed=True
        if self.control_ready:
            self.stop()
            await asyncio.sleep(.05)
        for task in self.tasks:task.cancel()
        await asyncio.gather(*self.tasks,return_exceptions=True)
        for descriptor in self.descriptors.values():
            try:await self.call('stream.close',session=descriptor['id'], lease=descriptor.get('subscription_lease', descriptor['lease']))
            except Exception:pass
            try:await self.call('cap.release',lease=descriptor.get('subscription_lease', descriptor['lease']))
            except Exception:pass


def web_app(rover, authenticate):
    """Mount on the paired server; authenticate uses the site's existing session."""
    from aiohttp import web
    async def allowed(request):
        if not await authenticate(request):
            raise web.HTTPUnauthorized()
    async def control(request):
        await allowed(request)
        body=await request.json()
        try:
            value=rover.stop() if body.get('stop') is True else rover.desired(body['mask'],body.get('fresh_ms',250))
            return web.json_response(value)
        except (ValueError,KeyError):
            raise web.HTTPBadRequest()
        except RuntimeError:
            raise web.HTTPServiceUnavailable()
    async def live(request):
        await allowed(request)
        lane=request.match_info['lane']
        if lane not in ('vision','map','control'):raise web.HTTPNotFound()
        socket=web.WebSocketResponse(heartbeat=20,max_msg_size=4096)
        await socket.prepare(request)
        async with rover.subscribe() as queues:
            async def send():
                while True:
                    message=await queues[lane].get()
                    if isinstance(message,bytes):await socket.send_bytes(message)
                    else:await socket.send_str(message if isinstance(message,str) else json.dumps(message))
            async def receive():
                async for ignored in socket:pass
            tasks=[asyncio.create_task(send()),asyncio.create_task(receive())]
            try:
                done,pending=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                for task in done:task.result()
            finally:
                for task in tasks:task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
        return socket
    app=web.Application(client_max_size=4096)
    app.router.add_post('/api/controls',control)
    app.router.add_get('/api/live/{lane}',live)
    app.on_startup.append(lambda app:rover.start())
    app.on_cleanup.append(lambda app:rover.close())
    return app
