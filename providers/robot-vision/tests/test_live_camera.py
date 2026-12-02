"""The capture lane must advance while real service processing is blocked."""
import copy
import asyncio
import io
import json
from pathlib import Path
import queue
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from live_camera import LiveCamera
from leased_publish import LiveFrames
from vision_service import VisionService
from vision_config import DEFAULT_CONFIG
from test_vision_service import FakeDetector, BackendFactory, calibration


class Camera:
    def __init__(self):
        self.condition = threading.Condition()
        self.latest = None

    def next_frame(self, after):
        with self.condition:
            self.condition.wait_for(lambda: self.latest is not None and self.latest.sequence > after,
                                    timeout=.03)
            return self.latest if self.latest is not None and self.latest.sequence > after else None

    def offer(self, frame):
        with self.condition:
            self.latest = frame
            self.condition.notify_all()

    def close(self):
        pass

    def start(self):
        return self

    def status(self):
        return {'state': 'fixture'}


def frame(sequence, value=60):
    image = np.full((24, 32, 3), value, np.uint8)
    ok, encoded = cv2.imencode('.jpg', image)
    assert ok
    return SimpleNamespace(sequence=sequence, image=image, jpeg_bytes=encoded.tobytes(),
                           decoded_monotonic=time.monotonic(), metadata={
                               'frame_id': 'capture:' + str(sequence), 'sequence': sequence,
                               'stream_epoch': 'capture', 'width': 32, 'height': 24,
                               'capture_time': None, 'receive_decode_time': '2026-11-11T00:00:00+00:00'})


def unpack(value):
    assert struct.unpack('!I', value[:4])[0] == len(value)-4
    length = struct.unpack('!I', value[4:8])[0]
    return json.loads(value[8:8+length]), value[8+length:]


class LiveCameraTests(unittest.TestCase):
    def test_daemon_capture_and_api_are_available_while_native_startup_is_blocked(self):
        with tempfile.TemporaryDirectory() as directory:
            config = copy.deepcopy(DEFAULT_CONFIG)
            config['camera']['url'] = 'fixture://no-network'
            config['calibration'] = calibration()
            entered, release = threading.Event(), threading.Event()
            class Factory(BackendFactory):
                def __call__(self, *args):
                    backend = super().__call__(*args)
                    original = backend.start
                    def start(*args, **kwargs):
                        entered.set()
                        if not release.wait(3):
                            raise RuntimeError('test did not release native startup')
                        return original(*args, **kwargs)
                    backend.start = start
                    return backend
            factory, camera = Factory(), Camera()
            service = VisionService(config, directory, camera=camera, detector=FakeDetector(),
                                    backend_factory=factory, defer_backend_start=True)
            self.assertEqual(factory.instances, [])
            self.assertIsNone(service.session_id)
            try:
                # Isolate optional workers; the real start, processing, API
                # query and capture paths remain under test.
                with patch.object(service.metric, 'start_worker'), \
                     patch.object(service.atlas, 'start'), \
                     patch.object(service.ahrs, 'start'), \
                     patch.object(service.ultrasonic, 'start'):
                    with service.live_frames.subscribe() as inbox:
                        service.start()
                        self.assertTrue(entered.wait(1))
                        captured = frame(1)
                        camera.offer(captured)
                        meta, jpeg = unpack(inbox.get(timeout=1))
                        if meta.get('type') == 'sensor_manifest':
                            meta, jpeg = unpack(inbox.get(timeout=1))
                        self.assertEqual(meta['frame_id'], 'capture:1')
                        self.assertEqual(jpeg, captured.jpeg_bytes)
                        self.assertFalse(meta['pose']['valid'])
                        status = service.query('robot.vision.status', {})
                        self.assertTrue(status['streaming']['camera_delivery']['independent_of_processing'])
                        self.assertIsNone(service.backend)
                        self.assertFalse(release.is_set())
            finally:
                release.set()
                service.close()

    def test_processing_never_publishes_an_old_image_and_queue_keeps_latest(self):
        camera, output = Camera(), LiveFrames()
        worker = LiveCamera(camera, output, lambda f, p: {
            'frame_id': f.metadata['frame_id'], 'analysis_frame_id': p.get('frame_id')})
        with output.subscribe() as inbox:
            worker.start()
            try:
                first, second = frame(1, 40), frame(2, 90)
                camera.offer(first)
                self.assertEqual(unpack(inbox.get(timeout=1))[1], first.jpeg_bytes)
                camera.offer(second)
                self.assertEqual(unpack(inbox.get(timeout=1))[1], second.jpeg_bytes)
                worker.record_processed(first, {'frame_id': 'capture:1'})
                with self.assertRaises(queue.Empty):
                    inbox.get(timeout=.05)
                # A slow consumer receives one newest frame, never a backlog.
                camera.offer(frame(3))
                end = time.monotonic()+1
                while worker.status()['captures_published'] < 3 and time.monotonic() < end:
                    time.sleep(.005)
                newest = frame(4)
                camera.offer(newest)
                end = time.monotonic()+1
                while worker.status()['captures_published'] < 4 and time.monotonic() < end:
                    time.sleep(.005)
                meta, jpeg = unpack(inbox.get(timeout=1))
                self.assertEqual(meta['frame_id'], 'capture:4')
                self.assertEqual(meta['analysis_frame_id'], 'capture:1')
                self.assertEqual(jpeg, newest.jpeg_bytes)
            finally:
                worker.close()

    def test_stale_processing_result_cannot_replace_newer_analysis(self):
        worker = LiveCamera(Camera(), LiveFrames(), lambda f, p: {})
        self.assertTrue(worker.record_processed(frame(5), {'frame_id': 'capture:5'}))
        self.assertFalse(worker.record_processed(frame(2), {'frame_id': 'capture:2'}))
        self.assertEqual(worker._processed_metadata['frame_id'], 'capture:5')

    def test_original_jpeg_is_forwarded_without_encoding_or_image_access(self):
        captured = SimpleNamespace(jpeg_bytes=b'exact-sdk-jpeg')
        self.assertIs(LiveCamera._encode(captured), captured.jpeg_bytes)

    def test_service_camera_advances_while_backend_and_pipeline_lock_are_blocked(self):
        with tempfile.TemporaryDirectory() as directory:
            config = copy.deepcopy(DEFAULT_CONFIG)
            config['camera']['url'] = 'fixture://no-network'
            config['calibration'] = calibration()
            camera = Camera()
            service = VisionService(config, directory, camera=camera, detector=FakeDetector(),
                                    backend_factory=BackendFactory())
            entered, release = threading.Event(), threading.Event()
            original = service.backend.track
            def blocked(*args):
                entered.set()
                if not release.wait(3):
                    raise RuntimeError('test did not release backend')
                return original(*args)
            service.backend.track = blocked
            service._live_camera = LiveCamera(camera, service.live_frames, service._raw_live_metadata).start()
            first = frame(1, 40)
            errors = []
            def process():
                try:
                    with service._pipeline_lock:
                        service.process_frame(first)
                except Exception as exc:
                    errors.append(exc)
            processing = threading.Thread(target=process)
            try:
                with service.live_frames.subscribe() as inbox:
                    processing.start()
                    self.assertTrue(entered.wait(1))
                    camera.offer(first)
                    self.assertEqual(unpack(inbox.get(timeout=1))[0]['frame_id'], 'capture:1')
                    second = frame(2, 95)
                    camera.offer(second)
                    meta, jpeg = unpack(inbox.get(timeout=1))
                    self.assertEqual(meta['frame_id'], 'capture:2')
                    self.assertEqual(jpeg, second.jpeg_bytes)
                    self.assertFalse(meta['pose']['valid'])
                    self.assertEqual(meta['detections'], [])
                    self.assertEqual(meta['processing_state'], 'pending')
                    self.assertEqual(meta['processed_monotonic'], second.decoded_monotonic)
                    self.assertEqual(meta['processed_monotonic_basis'], 'camera_receive_decode_time')
                    self.assertFalse(release.is_set())
                    release.set()
                    processing.join(1)
                    self.assertFalse(processing.is_alive())
                    self.assertEqual(errors, [])
                    with self.assertRaises(queue.Empty):
                        inbox.get(timeout=.05)
                    third = frame(3)
                    camera.offer(third)
                    meta, jpeg = unpack(inbox.get(timeout=1))
                    self.assertEqual(meta['frame_id'], 'capture:3')
                    self.assertEqual(meta['analysis']['frame_id'], 'capture:1')
                    self.assertEqual(meta['analysis']['pose']['frame_id'], 'capture:1')
                    self.assertEqual(jpeg, third.jpeg_bytes)
            finally:
                release.set()
                if processing.ident is not None:
                    processing.join(2)
                service.close()

    def test_sensor_tick_survives_actual_leased_sender_and_router(self):
        import asyncio
        from leased_publish import packet
        from biomerte.stream_router import Session, decode
        from leased_streams import VisionStreams
        import test_stream_sequence_recovery as recovery
        metadata=dict(type="telemetry",sensor_tick=True,image_available=False,frame_id="boot:1",
            source_timestamp=1,processing_timestamp=2,calibration_revision="fixture",map_revision=0,
            processed_monotonic=time.monotonic(),sensor_packet=dict(schema="biome.sensor_tick.v1",
                receiver_id="device",boot_id="boot",capture_monotonic_us=1))
        class Response(io.BytesIO):
            status=200
        response=Response(packet(metadata,b""))
        class Local:
            def request(self,*args):pass
            def getresponse(self):return response
            def abort(self):response.close()
        binding,stop,received=recovery.grant(),threading.Event(),[]
        router=Session(binding)
        failures = []
        class Wire:
            async def wait_closed(self):
                await asyncio.Future()
            async def send(self,message):
                try:
                    router.check("provider","vision",message)
                    received.append(decode(message,binding['limits']['max_message_bytes']))
                except Exception as error:
                    failures.append(error)
                finally:
                    stop.set()
            async def __aenter__(self):return self
            async def __aexit__(self,*args):return False
        class Remote:
            def call(self,*args):return dict(binding,url="ws://127.0.0.1:8751/session-a",attachment_credential="fixture")
        publisher=VisionStreams(Remote(),"fixture")
        async def run():
            with patch("leased_streams.LocalConnection",return_value=Local()),patch("websockets.asyncio.client.connect",return_value=Wire()):
                await asyncio.wait_for(publisher.run(binding,stop),2)
        asyncio.run(run())
        self.assertEqual(failures, [])
        self.assertEqual(received[0][0]["type"],"sensor_tick")
        self.assertEqual(received[0][1],b"")

    def test_camera_packet_survives_actual_leased_sender_freshness_and_router_checks(self):
        from leased_publish import packet
        from leased_streams import VisionStreams
        from biomerte.stream_router import Session, decode
        import test_stream_sequence_recovery as recovery
        with tempfile.TemporaryDirectory() as directory:
            config = copy.deepcopy(DEFAULT_CONFIG)
            config['camera']['url'] = 'fixture://no-network'
            config['calibration'] = calibration()
            service = VisionService(config, directory, camera=Camera(), detector=FakeDetector(),
                                    backend_factory=BackendFactory())
            try:
                captured = frame(1)
                interval = [captured.decoded_monotonic - .25, captured.decoded_monotonic - .125]
                captured.metadata["capture_host_monotonic_interval_s"] = interval
                metadata = service._raw_live_metadata(captured, {})
                class Response(io.BytesIO):
                    status = 200
                response = Response(packet(metadata, captured.jpeg_bytes))
                class Local:
                    def request(self, *args):
                        pass
                    def getresponse(self):
                        return response
                    def abort(self):
                        response.close()
                binding, stop, received = recovery.grant(), threading.Event(), []
                router = Session(binding)
                class Wire:
                    async def wait_closed(self):
                        await asyncio.Future()
                    async def send(self, message):
                        router.check('provider', 'vision', message)
                        received.append(decode(message, 4194304))
                        stop.set()
                    async def __aenter__(self):
                        return self
                    async def __aexit__(self, *args):
                        return False
                class Remote:
                    def call(self, *args):
                        return {**binding, 'url': 'ws://127.0.0.1:8751/session-a',
                                'attachment_credential': 'fixture'}
                publisher = VisionStreams(Remote(), 'fixture')
                async def run():
                    with patch('leased_streams.LocalConnection', return_value=Local()), \
                         patch('websockets.asyncio.client.connect', return_value=Wire()):
                        await asyncio.wait_for(publisher.run(binding, stop), 2)
                asyncio.run(run())
                self.assertEqual(len(received), 1)
                meta, jpeg = received[0]
                self.assertEqual(jpeg, captured.jpeg_bytes)
                self.assertEqual(meta['frame_id'], captured.metadata['frame_id'])
                self.assertEqual(meta['processed_monotonic'], captured.decoded_monotonic)
                self.assertEqual(meta['processing_state'], 'pending')
                self.assertEqual(meta['capture_host_monotonic_interval_s'], interval)
                self.assertEqual(meta['capture_age_upper_s'], .25)
                self.assertEqual(meta['capture_age_lower_s'], .125)
            finally:
                service.close()


if __name__ == '__main__':
    unittest.main()
