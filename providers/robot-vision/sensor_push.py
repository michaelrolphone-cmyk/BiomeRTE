"""Authenticated native sensor ingress; device-clock samples are never camera frames."""
import asyncio
import hmac
import json
import logging
import threading
import time
from http import HTTPStatus
from sensor_board_status import SensorBoardStatus


class ClockAlignment:
    def __init__(self):
        self.boot = None
        self.bounds = None
        self.observed = None

    def observe(self, boot, sent, received, device_received, device_sent):
        if (not isinstance(boot, str) or not boot or
                type(device_received) is not int or type(device_sent) is not int or
                not 0 <= device_received <= device_sent or received < sent):
            raise ValueError('Invalid clock exchange')
        # The outbound host timestamp precedes device receipt. Device reply
        # precedes inbound host receipt. Device processing time is measurable.
        lower, upper = sent-device_received/1e6, received-device_sent/1e6
        if upper < lower:
            raise ValueError('Invalid clock interval')
        if self.boot == boot and self.bounds is not None:
            drift=max(0.,received-self.observed)*.0001
            shared=(max(lower,self.bounds[0]-drift),min(upper,self.bounds[1]+drift))
            if shared[0]<=shared[1]:lower,upper=shared
        self.boot, self.bounds, self.observed = boot, (lower, upper), received

    def offset_bounds(self, host_monotonic):
        drift = max(0., host_monotonic - self.observed) * .0001
        return self.bounds[0] - drift, self.bounds[1] + drift

    def capture_interval(self, packet, received):
        if self.boot != packet['boot_id'] or self.bounds is None:
            raise ValueError('Clock not aligned to sensor boot')
        # Crystal drift broadens the interval between actual clock exchanges.
        lower_offset, upper_offset = self.offset_bounds(received)
        tick = packet['capture_monotonic_us']/1e6
        lower, upper = tick+lower_offset, tick+upper_offset
        if lower > received:
            raise ValueError('Sensor timestamp is in the future')
        return [lower, min(upper, received)]


class SensorPushReceiver:
    def __init__(self, stream, *, camera_enabled=None):
        self.stream = stream
        if camera_enabled is None:
            profile = getattr(stream.service, "stream_profile", {})
            camera_enabled = bool(profile.get("camera_roles", ["front"]))
        self.camera_enabled = camera_enabled
        self.boards = SensorBoardStatus(stream.service.state_dir, camera_enabled=camera_enabled)
        path = stream.service.state_dir/'sensor-push.json'
        self.config = json.loads(path.read_text()) if path.exists() else None
        self.configured = self.config is not None
        self.thread = self.loop = self.server = None
        self.stop = threading.Event()
        self.sessions = getattr(stream.service, "robot_sessions", None)
        self.motion_outbox = None
        self.actuator_socket = None
        self.control = None
        self.metrics = dict(packets=0, errors=0, gaps=0, last_sequence=None)
        self._last_diagnostic=0.
        self._diagnostic_write = None
        self._written_observations = {}

    def diagnostic(self,**fields):
        self.metrics.update(fields)
        now=time.monotonic()
        if not fields.get('last_error') and now-self._last_diagnostic<1:return
        snapshot = dict(self.metrics, observed_at=time.time())
        observed = self.boards.observed.copy()
        if self.loop is not None and self.loop.is_running():
            # Filesystem stalls or parent telemetry IPC cannot own the device loop.
            if self._diagnostic_write is not None and not self._diagnostic_write.done():
                return
            self._diagnostic_write = asyncio.create_task(asyncio.to_thread(self._write_diagnostic, snapshot, observed))
        else:
            self._write_diagnostic(snapshot, observed)
        self._last_diagnostic=now

    def _write_diagnostic(self, snapshot, observed):
        try:
            snapshot = self.boards.write(observed, snapshot)
            self._written_observations = observed
            report=getattr(self.stream,'ingress_metrics',None)
            if report is not None:report(snapshot)
        except OSError:
            logging.getLogger(__name__).exception("Sensor ingress diagnostics unavailable")

    def start(self):
        if self.configured:
            from sensor_push_process import start_isolated_receiver
            start_isolated_receiver(self)

    def _run(self):
        try:
            asyncio.run(self.serve())
        except Exception as exc:
            self.stream.error = 'sensor_push:'+type(exc).__name__+':'+str(exc)[:120]
            self.diagnostic(state='failed',last_error=self.stream.error)
            logging.getLogger(__name__).exception('Sensor ingress failed')

    async def serve(self):
        from websockets.asyncio.server import serve
        self.loop = asyncio.get_running_loop()
        token = self.config['token']
        if not isinstance(token,str) or len(token)<32:
            raise ValueError('Sensor ingress token is missing')

        from spider_actuator import configured, receive as receive_actuator
        direct = configured(self.config)
        tokens = {"/sensors": token}
        if self.camera_enabled:
            tokens["/camera"] = token
        if direct:
            tokens["/actuator"] = self.config["actuator_token"]

        async def authorize(connection, request):
            if request.path not in tokens or not hmac.compare_digest(
                    request.headers.get('Authorization',''), 'Sensor '+tokens[request.path]):
                return connection.respond(HTTPStatus.UNAUTHORIZED, 'Unauthorized sensor source')
            if request.path in ('/camera', '/sensors'):
                # These devices send clock replies on the data socket. A delayed
                # protocol pong must not discard a partially received JPEG.
                connection.ping_interval = None

        from rear_transport_preview import messages_with_idle_recovery
        prior_clock = (None, None, None)
        camera_role = self.config.get("camera_role", "front")
        if self.camera_enabled and camera_role not in ("rear", "front"):
            raise ValueError("Invalid camera ingress role")
        async def receive(socket):
            nonlocal prior_clock
            if getattr(getattr(socket, "request", None), "path", None) == "/actuator":
                await receive_actuator(self, socket, ClockAlignment())
                return
            if getattr(getattr(socket,'request',None),'path',None) == '/camera':
                from camera_push import receive_camera
                clock = ClockAlignment()
                clock.boot, clock.bounds, clock.observed = prior_clock
                await receive_camera(socket,self.config['receiver_id'],camera_role,clock,self.stream.push_jpeg,
                    boot_hint=lambda: clock.boot, messages=messages_with_idle_recovery(socket, 15),
                    observed=self.boards.observe, include_radio=self.stream.service.config.get('radio', {}).get('enabled', False), offload=True)
                return
            self.diagnostic(state='connected')
            clock = ClockAlignment()
            clock.boot, clock.bounds, clock.observed = prior_clock
            pending = {}
            previous = None
            sent_motion = (None, 0)
            async def synchronize():
                while True:
                    # TCP is ordered. Keep the outstanding exchange until its
                    # reply arrives; a slow reply must not lose its clock ID.
                    if not pending:
                        identity = str(time.monotonic_ns())
                        pending[identity] = time.monotonic()
                    # Retry the same exchange when a peer misses the request.
                    # Retain its original send time so delayed replies cannot
                    # make the capture-age bounds artificially fresh.
                    identity = next(iter(pending))
                    await socket.send(json.dumps(dict(type='clock', id=identity)))
                    await asyncio.sleep(1)
            task = asyncio.create_task(synchronize())
            try:
                async for message in messages_with_idle_recovery(socket, 15):
                    received = time.monotonic()
                    value = json.loads(message)
                    if value.get('type') == 'clock':
                        sent = pending.pop(value.get('id'), None)
                        if sent is not None:
                            clock.observe(value['boot_id'],sent,received,
                                          value['received_monotonic_us'],value['served_monotonic_us'])
                            prior_clock = (clock.boot, tuple(clock.bounds), clock.observed)
                            self.diagnostic(state='clock_aligned',clock_round_trip_s=received-sent)
                        continue
                    from capture_packet import validate_packet
                    packet = await asyncio.to_thread(validate_packet, value, allow_sensor_tick=True)
                    if packet['schema'] != 'biome.sensor_tick.v1' or packet['receiver_id'] != self.config['receiver_id']:
                        raise ValueError('Wrong sensor source')
                    self.boards.observe(packet["receiver_id"])
                    peer=getattr(socket,"remote_address",None)
                    if peer and not getattr(socket,"_route_registered",False):
                        from device_routes import DeviceRoutes
                        def record_route():
                            DeviceRoutes(self.stream.service.state_dir/"device-routes.sqlite3").observe(
                                packet["receiver_id"], peer[0], {"kind": "camera" if self.camera_enabled else "sensor"})
                        await asyncio.to_thread(record_route)
                        socket._route_registered=True
                    if clock.boot != packet['boot_id']:
                        self.diagnostic(state='awaiting_clock')
                        continue
                    sequence = packet.get('stream_sequence')
                    if type(sequence) is not int or (previous is not None and sequence <= previous):
                        raise ValueError('Replayed sensor packet')
                    if previous is not None and sequence != previous+1:
                        self.metrics['gaps'] += sequence-previous-1
                    previous = sequence
                    interval = clock.capture_interval(packet, received)
                    if direct:
                        packet.pop("spider_motion", None)  # The actuator owns this field.
                    self.stream.publish(packet,received,received,capture_interval=interval)
                    self.metrics.update(packets=self.metrics['packets']+1,last_sequence=sequence,
                                        receiver_id=packet["receiver_id"], last_wire_boot=packet["boot_id"],
                                        capture_age_upper_s=received-interval[0],
                                        clock_uncertainty_s=(interval[1]-interval[0])/2)
                    self.diagnostic(state='streaming',last_error=None)
                    if self.motion_outbox is not None and not direct:
                        from robot_motion import deliver
                        sent_motion = await deliver(socket, self.motion_outbox, packet, interval,
                                                    self.config["motion_secret"], sent_motion, self.sessions)
                    if packet.get('delivery_mode') == 'continuous':
                        continue
                    samples = ((packet.get('ahrs') or {}).get('ahrs') or {}).get('imu_samples',[])
                    last = samples[-1]['monotonic_us'] if samples else packet['capture_monotonic_us']
                    await socket.send(json.dumps(dict(type='ack',boot_id=packet['boot_id'],
                        stream_sequence=sequence,monotonic_us=last)))
            except Exception as exc:
                self.metrics['errors'] += 1
                self.diagnostic(state='disconnected',last_error=type(exc).__name__+':'+str(exc)[:160])
                raise
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)

        from contextlib import AsyncExitStack
        async with AsyncExitStack() as stack:
            if direct:
                from actuator_control import endpoint
                await stack.enter_async_context(endpoint(self))
                from actuator_datagram import ActuatorDatagrams
                self.datagrams = ActuatorDatagrams(self)
                udp, _ = await self.loop.create_datagram_endpoint(
                    lambda: self.datagrams, local_addr=(self.config.get('listen','0.0.0.0'),int(self.config['port'])))
                stack.callback(udp.close)
            await stack.enter_async_context(serve(receive,self.config.get('listen','0.0.0.0'),int(self.config['port']),
                         process_request=authorize,max_size=16*1024*1024,max_queue=8,
                         ping_interval=15))
            self.diagnostic(state='listening')
            while not self.stop.is_set():
                await asyncio.sleep(.1)
                if self.boards.observed != self._written_observations:
                    self.diagnostic()

    def close(self):
        self.stop.set()
        process=getattr(self,'process',None)
        if process is not None:
            process.join()
            self.thread.join()
            self._delivery_queue.close()
            if self._images is not None:
                self._image_thread.join()
                self._images.close()
            if self._actuator is not None:
                self._actuator_thread.join()
                self._actuator.close()
            if self.motion_outbox is not None:
                self.motion_outbox.cancel_join_thread()
                self.motion_outbox.close()
        elif self.thread:
            self.thread.join(timeout=3)
