"""Frame producer/consumer overlap, backpressure and resumption."""
import contextlib
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import cycles_batch
import studio


class Pipeline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.plan = dict(frames=5, width=32, height=64, samples=4, device='CPU')
        self.stop = threading.Event()
        self.events = []

    def request(self, path, status=204):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        try:
            method = 'GET' if path == '/capacity' else 'POST'
            conn.request(method, path, b'packet' if method == 'POST' else None,
                         {'Authorization':'Bearer '+self.key})
            response = conn.getresponse()
            response.read()
            self.assertEqual(response.status, status)
        finally:
            conn.close()

    def test_complete_packet_wakes_consumer_and_fourth_packet_waits(self):
        with studio.feed(self.work, self.plan, self.work) as feed:
            self.port, self.key = feed.server_port, feed.key
            self.assertFalse(feed.ready.is_set())
            self.request('/frame/1', 404)
            self.assertFalse(feed.ready.is_set())
            self.request('/frame/0')
            self.assertTrue(feed.ready.is_set())
            self.assertEqual((self.work/'0.bin').read_bytes(), b'packet')
            self.request('/frame/1')
            self.request('/frame/2')
            self.request('/capacity', 202)
            self.request('/frame/3', 409)
            self.assertFalse((self.work/'3.bin').exists())
            (self.work/'0.bin').unlink()
            self.request('/capacity')
            self.request('/frame/3')

    @contextlib.contextmanager
    def process(self, argv, log):
        name = argv[0]
        self.events.append(name)
        proc = Mock(returncode=0)
        if name == 'chromium':
            url = urlsplit(argv[-1])
            self.port, self.key = url.port, url.fragment
            self.request('/frame/0')
            # No further packet until Blender starts. Any wait for two
            # or three packets must fail the test rather than deadlock.
            proc.poll.side_effect = [None, 1]
        else:
            self.assertEqual(name, 'blender')
            self.assertEqual((self.work/'0.bin').read_bytes(), b'packet')
            self.assertFalse((self.work/'1.bin').exists())
            ext = cycles_batch.frame_extension(self.work, self.plan['frames'])
            for i in range(self.plan['frames']):
                if i:
                    self.request('/frame/'+str(i))
                (self.work/f'{i}.bin').unlink()
                (self.work/f'{i:06d}{ext}').write_bytes(b'rendered')
            proc.poll.return_value = 0
        try:
            yield proc
        finally:
            self.events.append('close '+name)

    def render(self):
        with patch.object(studio, 'child', self.process), \
                patch.object(studio, 'command', side_effect=lambda name,*paths:name):
            return studio.render(self.work, self.plan, self.work, self.stop, Mock(return_value=False))

    def test_only_one_blender_can_start_while_video_producer_is_running(self):
        self.assertTrue(self.render())
        self.assertEqual(self.events, ['chromium','blender','close blender','close chromium'])
        self.assertEqual(studio.progress_count(self.work), 5)

    def test_valid_scene_packet_survives_elapsed_time(self):
        times=iter([0,121])
        with patch.object(studio.time,'monotonic',side_effect=lambda:next(times,121)):
            self.assertTrue(self.render())
        self.assertEqual(studio.progress_count(self.work),5)

    def test_delayed_frame_packet_has_no_expiry(self):
        self.plan['frames']=2
        (self.work/'plan.json').write_text(json.dumps(dict(self.plan,resume=0)))
        (self.work/'0.bin').write_bytes(b'geometry')
        module=Mock()
        module.Studio.return_value.render.side_effect=lambda src,dest,index:dest.write_bytes(b'rendered')
        def arrive(_):
            (self.work/'1.bin').write_bytes(b'geometry')
        with patch.dict('sys.modules',{'cycles_scene':module}), patch.object(cycles_batch.time,'monotonic',side_effect=[0,0,151,151]), patch.object(cycles_batch.time,'sleep',side_effect=arrive):
            cycles_batch.main(self.work)
        self.assertEqual(studio.progress_count(self.work),2)

    def test_later_reconstruction_wait_is_not_ray_render_timeout(self):
        self.plan['frames']=2
        @contextlib.contextmanager
        def delayed_process(argv,log):
            name=argv[0];self.events.append(name)
            proc=Mock(returncode=0)
            if name=='chromium':
                url=urlsplit(argv[-1]);self.port,self.key=url.port,url.fragment
                self.request('/frame/0');proc.poll.return_value=None
            else:
                checks=0
                def poll():
                    nonlocal checks
                    checks+=1
                    if checks==1:
                        (self.work/'0.bin').unlink()
                        (self.work/'000000.png').write_bytes(b'rendered')
                        return None
                    if checks==2:
                        # A later packet takes arbitrarily long to arrive.
                        self.request('/frame/1')
                        return None
                    (self.work/'1.bin').unlink()
                    (self.work/'000001.png').write_bytes(b'rendered')
                    return 0
                proc.poll.side_effect=poll
            yield proc
        clock=iter([0,4000,4000,8000,8000])
        with patch.object(studio,'child',delayed_process),patch.object(studio,'command',side_effect=lambda name,*paths:name),patch.object(studio.time,'monotonic',side_effect=lambda:next(clock,8000)):
            self.assertTrue(studio.render(self.work,self.plan,self.work,self.stop,Mock(return_value=False)))
        self.assertEqual(studio.progress_count(self.work),2)

    def test_photo_releases_export_memory_before_tracing(self):
        self.plan['frames'] = 1
        self.assertTrue(self.render())
        self.assertEqual(self.events, ['chromium','close chromium','blender','close blender'])

    def test_interruption_at_handoff_starts_no_renderer(self):
        self.stop.set()
        with self.assertRaises(studio.Interrupted):
            self.render()
        self.assertEqual(self.events, ['chromium','close chromium'])
        self.assertEqual(studio.progress_count(self.work), 0)

    def test_old_partial_movies_keep_shader_profile_and_replay_each_delta(self):
        for resume, version, legacy in [(0, None, True), (3, None, True), (3, 'v2', False)]:
            with self.subTest(resume=resume, version=version):
                plan = dict(self.plan, resume=resume)
                if version:
                    plan['renderProfile'] = version
                (self.work/'plan.json').write_text(json.dumps(plan))
                for i in range(plan['frames']):
                    (self.work/f'{i}.bin').write_bytes(b'geometry')
                module = Mock()
                scene = module.Studio.return_value
                scene.render.side_effect = lambda src, dest, i: dest.write_bytes(b'rendered')
                with patch.dict('sys.modules', {'cycles_scene':module}):
                    cycles_batch.main(self.work)
                self.assertIs(module.Studio.call_args.kwargs['legacy'], legacy)
                self.assertEqual([c.args[-1] for c in scene.apply_frame.call_args_list], list(range(resume)))
                self.assertEqual([c.args[-1] for c in scene.render.call_args_list], list(range(resume,5)))
