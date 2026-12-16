"""Attach the existing live processing feed to native leased WebSockets."""
import asyncio
from concurrent.futures import Future
import http.client
import json
import logging
import math
import socket
import struct
import threading
import time


class LocalConnection(http.client.HTTPConnection):
    def __init__(self,path):
        super().__init__('localhost',timeout=None)
        self.stream_socket=None
        self.aborted = threading.Event()
        self.path=path
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.sock.settimeout(None)
        self.stream_socket=self.sock
        if self.aborted.is_set():
            self.sock.close()
            raise ConnectionAbortedError()
        self.sock.connect(self.path)

    def abort(self):
        # HTTP/1.0 getresponse() clears self.sock while its response body still
        # owns the descriptor. Retain that socket so lease loss can interrupt
        # an otherwise valid idle stream read.
        self.aborted.set()
        if self.stream_socket is not None:
            try:self.stream_socket.shutdown(socket.SHUT_RDWR)
            except OSError:pass
        self.close()


def exact(source,size):
    parts=[]
    while size:
        value=source.read(size)
        if not value:raise EOFError()
        parts.append(value);size-=len(value)
    return b''.join(parts)


class LiveFeed:
    """Reconnect the Unix feed independently from its authorized router socket."""

    def __init__(self, path, lane):
        self.path = path
        self.target = '/v1/live/map' if lane == 'map' else '/v1/live'
        self.connection = self.response = None
        self.closed = threading.Event()

    def abort(self):
        self.closed.set()
        connection = self.connection
        if connection:
            connection.abort()

    def read(self):
        while not self.closed.is_set():
            try:
                if self.response is None:
                    self.connection = LocalConnection(self.path)
                    if self.closed.is_set():
                        break
                    self.connection.request('GET', self.target)
                    self.response = self.connection.getresponse()
                    if self.response.status != 200:
                        raise RuntimeError('live_feed_unavailable')
                size, = struct.unpack('!I', exact(self.response, 4))
                if not 4 <= size <= 16 * 1024 * 1024:
                    raise ValueError('live_frame_size')
                return exact(self.response, size)
            except (OSError, EOFError, http.client.HTTPException):
                self.close_source()
                self.closed.wait(.25)
        self.close_source()
        raise EOFError('live feed closed')

    def close_source(self):
        if self.connection is not None:
            self.connection.abort()
        if self.response is not None:
            self.response.close()
        self.connection = self.response = None


PUBLISHER_BINDING = ('id', 'authority', 'epoch', 'generation', 'contract', 'resource', 'provider')
ADDITIONAL_BINDING = ('lease', 'server', 'realm', 'site')


def publication_grant(hint, descriptor):
    """Use the deadline from the current authorized attachment."""
    fields = PUBLISHER_BINDING + tuple(field for field in ADDITIONAL_BINDING if field in hint)
    if descriptor.get('role', 'provider') != 'provider' or any(
            descriptor.get(field) != hint.get(field) for field in fields):
        raise ValueError('Publisher attachment binding changed')
    deadline = descriptor.get('expires_at')
    if (type(deadline) not in (int, float) or not math.isfinite(deadline)
            or deadline <= time.time()):
        raise ValueError('Expired publisher attachment')
    return dict(hint, expires_at=deadline)


class PublisherGrant:
    """Share authoritative renewals with one already attached publisher lane."""

    def __init__(self, hint):
        self.hint = hint
        self.confirmed_expiry = 0
        self.active = None
        self.lock = threading.Lock()

    def observe(self, grant):
        # provider.poll returns only current, revalidated grants. A saved resume
        # hint never reaches this method and cannot extend a live attachment.
        if (self.hint.get('controller_fence') != grant.get('controller_fence') or
                any(self.hint.get(k) != grant.get(k) for k in PUBLISHER_BINDING + ADDITIONAL_BINDING)):
            return False
        expiry = grant.get('expires_at')
        now = time.time()
        if type(expiry) not in (int, float) or not math.isfinite(expiry) or expiry <= now:
            return False
        with self.lock:
            self.confirmed_expiry = max(self.confirmed_expiry, expiry)
            if self.active is not None and now < self.active['expires_at']:
                self.active['expires_at'] = max(self.active['expires_at'], expiry)
        return True

    def attach(self, descriptor):
        active = publication_grant(self.hint, descriptor)
        with self.lock:
            active['expires_at'] = max(active['expires_at'], self.confirmed_expiry)
            self.active = active
        return active

    def retire(self):
        with self.lock:
            self.confirmed_expiry = 0
            if self.active is not None:
                self.active['expires_at'] = 0


async def close_at_expiry(wire, grant, local=None):
    # An idle reader also needs a deadline. Renewals extend this same grant
    # without waking or reattaching the wire for each lifecycle observation.
    while True:
        remaining = grant['expires_at'] - time.time()
        if remaining <= 0:
            if local is not None:
                local.abort()
            await wire.close()
            return
        await asyncio.sleep(remaining)


async def abort_on_wire_close(wire, local):
    await wire.wait_closed()
    local.abort()


class VisionStreams:
    def __init__(self,remote,socket_path,local_router_url=None,sequence_path=None,rear_resource=None,motion_binding=None):
        from biomerte.stream_inspection import loopback_url
        self.local_router_url=loopback_url(local_router_url)
        from stream_sequences import StreamSequences
        self.sequences=StreamSequences(sequence_path)
        self.motion_binding=motion_binding
        self.rear_resource=rear_resource
        self.remote=remote
        self.socket_path=socket_path
        self.running={}
        self.lane_grants={}
        self.reported={}
        self.connections={}
        self.lane_tasks={}
        self.attachment_lock = threading.Lock()
        self.attachment_reads = {}

    def read_attachment(self, grant):
        # Vision and map run on separate event loops. The provider credential
        # covers both lanes, and each WebSocket still validates its own attach.
        binding = tuple(grant.get(field) for field in PUBLISHER_BINDING + ADDITIONAL_BINDING)
        with self.attachment_lock:
            read = self.attachment_reads.get(binding)
            owner = read is None or read.done()
            if owner:
                read = self.attachment_reads[binding] = Future()
        if not owner:
            return read.result()
        try:
            descriptor = self.remote.call('stream.attach', {'session': grant['id'], 'role': 'provider'})
        except BaseException as error:
            read.set_exception(error)
            raise
        else:
            read.set_result(descriptor)
            return descriptor
        finally:
            with self.attachment_lock:
                if self.attachment_reads.get(binding) is read:
                    del self.attachment_reads[binding]

    def stop_lane(self, key, stop):
        stop.set()
        lifecycle = self.lane_grants.get(key)
        if lifecycle is not None:
            lifecycle.retire()
        connection = self.connections.get(key)
        if connection:
            connection.abort()
        running = self.lane_tasks.get(key)
        if running:
            loop, task = running
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass  # The worker already closed its event loop.

    def update(self,grants, *, resume_hint=False):
        wanted={g['id']:g for g in grants if g['contract']=='robot.vision.stream:1'}
        wanted = {id+':'+lane:dict(grant, lane=lane) for id,grant in wanted.items() for lane in ('vision','map')}
        if self.motion_binding and not resume_hint:
            # Only a current provider.poll supplies the placement for actuator commands.
            from spider_control_stream import CONTRACT
            for grant in grants:
                if grant["contract"] == CONTRACT and grant.get("resource") == self.motion_binding[0]:
                    wanted[grant["id"]+":control"] = dict(grant, lane="control")
        for id,(stop,thread) in list(self.running.items()):
            if not resume_hint and (id not in wanted or not self.lane_grants[id].observe(wanted[id])):
                self.stop_lane(id, stop)
                if not thread.is_alive():
                    self.running.pop(id,None)
                    self.lane_grants.pop(id,None)
        for id,grant in wanted.items():
            if id in self.running and self.running[id][1].is_alive():continue
            lifecycle = PublisherGrant(grant)
            if not resume_hint and not lifecycle.observe(grant):
                continue
            stop=threading.Event()
            thread=threading.Thread(target=lambda g=grant,s=stop,c=lifecycle:asyncio.run(self.run(g,s,c)),daemon=True)
            self.lane_grants[id]=lifecycle
            self.running[id]=(stop,thread)
            thread.start()

    async def run(self,grant,stop,lifecycle=None):
        from websockets.asyncio.client import connect
        from biomerte.stream_router import decode,frame
        key=grant['id']+':'+grant['lane']
        if lifecycle is None:
            lifecycle = PublisherGrant(grant)
        while not stop.is_set():
            local=None
            active=None
            expiry=None
            disconnected=None
            stage='attachment'
            try:
                descriptor=await asyncio.to_thread(self.read_attachment,grant)
                active=lifecycle.attach(descriptor)
                headers={'Authorization':'Stream '+descriptor['attachment_credential']}
                stage='public_socket'
                url=(self.local_router_url+'/'+grant['id'] if self.local_router_url else descriptor['url'])
                async with connect(url+'/'+grant['lane'],additional_headers=headers,max_size=None,max_queue=1,write_limit=65536) as wire:
                    self.lane_tasks[key] = (asyncio.get_running_loop(), asyncio.current_task())
                    stage='local_feed'
                    if stop.is_set():return
                    if grant['lane'] == 'control':
                        from biomerte.control_clock import ControlClock
                        from biome_provider import VisionClient
                        from spider_control_stream import serve
                        from actuator_control import feedback
                        client = VisionClient(self.socket_path, 1)
                        clock = ControlClock()
                        clock_start = asyncio.create_task(clock.start())
                        try:
                            expiry=asyncio.create_task(close_at_expiry(wire, active))
                            await serve(wire, active, self.sequences, client.query,
                                        self.motion_binding[1], clock.upper,
                                        feedback=lambda: feedback(client.path.parent / 'motion.sock'),
                                        utc_lower=clock.lower)
                        finally:
                            clock_start.cancel()
                            await asyncio.gather(clock_start, return_exceptions=True)
                            await clock.close()
                        continue
                    local=LiveFeed(self.socket_path, grant['lane'])
                    self.connections[key]=local
                    if stop.is_set():return
                    expiry=asyncio.create_task(close_at_expiry(wire, active, local))
                    disconnected=asyncio.create_task(abort_on_wire_close(wire,local))
                    while not stop.is_set():
                        stage='local_read'
                        value=await asyncio.to_thread(local.read)
                        metadata,image=decode(value,16 * 1024 * 1024,lane=grant["lane"])
                        # A slow transport resumes at fresh input rather than
                        # draining old images buffered before reconnection.
                        control = metadata.get('type') == 'sensor_manifest'
                        live = grant['lane'] == 'vision' and not control
                        if live and time.monotonic()-metadata['processed_monotonic']>1:continue
                        stage='sequence'
                        if time.time()>=active['expires_at']:break
                        sequence=self.sequences.next(active)
                        # Reserving a new range may wait for durable storage.
                        if live and time.monotonic()-metadata['processed_monotonic']>1:continue
                        metadata.update(authority=grant['authority'],generation=grant['generation'],
                                        epoch=grant['epoch'],sequence=sequence)
                        if live:
                            metadata['type']=('sensor_tick' if metadata.get('sensor_tick') is True
                                              and metadata.get('image_available') is False else 'frame')
                        from rover_wire import envelope
                        resource = grant['resource']
                        if self.rear_resource and resource == self.rear_resource and resource.endswith('.rear'):
                            resource = resource[:-5]
                        metadata = envelope(metadata, resource)
                        stage='publish'
                        await wire.send(frame(metadata,image))
            except asyncio.CancelledError:
                if stop.is_set():
                    return
                raise
            except Exception as error:
                status = getattr(error, 'status', None)
                if stage == 'attachment' and status in (404, 410):
                    # A saved grant can outlive its controller session. A new
                    # provider poll can start a publisher for a current session.
                    return
                if active is not None and time.time()>=active['expires_at']:
                    continue
                report_key=grant['lane']
                now=time.monotonic()
                if now-self.reported.get(report_key,-100)>30:
                    self.reported[report_key]=now
                    error_response=getattr(error,'response',None)
                    status=getattr(error,'status',getattr(error_response,'status_code',None))
                    logging.warning('Vision live lane %s stage=%s failed: %s status=%s',grant['lane'],stage,type(error).__name__,status)
                await asyncio.sleep(.5)
            finally:
                self.lane_tasks.pop(key, None)
                if expiry is not None:
                    expiry.cancel()
                    await asyncio.gather(expiry,return_exceptions=True)
                if disconnected is not None:
                    disconnected.cancel()
                    await asyncio.gather(disconnected,return_exceptions=True)
                if local:local.abort()
                if self.connections.get(key) is local:self.connections.pop(key,None)

    def close(self):
        for key, (stop, thread) in list(self.running.items()):self.stop_lane(key, stop)
        for stop,thread in self.running.values():thread.join()
        self.running.clear()
        self.lane_grants.clear()
