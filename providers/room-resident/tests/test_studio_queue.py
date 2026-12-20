"""Offline camera jobs and their ownership, independent of a GPU or phone."""
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import camera_roll as roll
import studio


class StudioQueue(unittest.TestCase):
    a, b = 'a'*32, 'b'*32

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.data = Path(root.name)
        roll.gallery(self.data).mkdir()
        self.db = db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB)')
        db.execute('CREATE TABLE messages(id INTEGER PRIMARY KEY,photo TEXT)')
        roll.init(db)
        self.world = SimpleNamespace(db=db,lock=threading.RLock(),s={},device=Mock())
        self.stop = threading.Event()

    def enqueue(self, uid, kind='photo', when=1):
        frame = dict(clock=25,roomRevision='abc',outfit='Pink',conversation='secret',handset='private')
        plan = roll.exposure(frame,dict(action=kind,target='front',seconds=2),'abc123',[])
        self.db.execute('INSERT INTO photos VALUES(?,?)',(uid,b'preview'))
        roll.enqueue(self.db,uid,when,plan)
        return plan

    def item(self, uid):
        return roll.items(self.db,uid)

    def outputs(self, uid):
        files = self.data/(uid+'-movie'),self.data/(uid+'-poster')
        for f in files:
            f.write_bytes(f.name.encode())
        return files

    def test_gallery_exposes_metadata_without_private_state(self):
        video = self.enqueue(self.a,'video')
        self.enqueue(self.b,'photo',2)
        self.assertAlmostEqual(video['state']['clock'],23+1/roll.FPS)
        self.assertEqual(video['frames'],2*roll.FPS)
        self.assertEqual(video['state']['roomRevision'],'abc')
        self.assertNotIn('private',json.dumps(video))
        self.assertNotIn('secret',json.dumps(video))
        self.assertEqual([i['id'] for i in roll.items(self.db)],[self.b,self.a])
        self.assertEqual(self.item(self.a)['lens'],'front')
        self.assertNotIn('state',self.item(self.a))
        self.assertNotIn('portraitDigest',self.item(self.a))
        self.assertEqual(roll.path(self.data,self.item(self.a)).suffix,'.mp4')
        self.assertEqual(roll.path(self.data,self.item(self.b)).suffix,'.jpg')
        with self.assertRaises(ValueError):
            roll.path(self.data,dict(self.item(self.a),id='../private'))

    def test_worker_requeues_orphan_and_prioritizes_still(self):
        self.enqueue(self.a,'video')
        abandoned = studio.claim(self.world)
        self.enqueue(self.b,'photo',2)
        observed = []
        def collect(world,data,row,stop):
            observed.append((row['id'],row['attempt']))
            if row['id']==self.a:
                stop.set()
        with patch.object(studio,'develop',side_effect=collect):
            studio.worker(self.world,self.data,self.stop)
        self.assertEqual(observed,[(self.b,0),(self.a,abandoned['attempt']+1)])

    def test_movie_yields_between_frames_and_resumes_the_same_work(self):
        self.enqueue(self.a,'video')
        movie = studio.claim(self.world)
        def rendering(data,plan,work,stop,progress):
            work.mkdir(parents=True)
            (work/'000000.jpg').touch()
            (work/'000002.jpg').touch()  # A gap never counts as progress.
            self.assertFalse(progress(1))
            self.enqueue(self.b,'photo',2)
            self.assertTrue(progress(1))
            return False
        with patch.object(studio,'render',side_effect=rendering),patch.object(studio,'encode') as encode:
            studio.develop(self.world,self.data,movie,self.stop)
            encode.assert_not_called()
        self.assertEqual(self.item(self.a)['status'],'queued')
        self.assertEqual(self.item(self.a)['completed'],1)
        self.assertEqual(studio.claim(self.world)['id'],self.b)
        resumed = studio.claim(self.world)
        self.assertEqual(resumed['attempt'],movie['attempt'])
        self.assertEqual(resumed['id'],self.a)
        with patch.object(studio,'render',side_effect=studio.Interrupted):
            studio.develop(self.world,self.data,resumed,self.stop)
        self.assertEqual(self.item(self.a)['status'],'queued')
        self.assertEqual(self.item(self.a)['completed'],1)

    def test_retry_fences_stale_output_and_hides_private_errors(self):
        self.enqueue(self.a)
        prior = studio.claim(self.world)
        with patch.object(studio,'render',side_effect=RuntimeError('/private/room/token')), \
                self.assertLogs(level='WARNING'):
            studio.develop(self.world,self.data,prior,self.stop)
        self.assertEqual(self.item(self.a)['status'],'failed')
        self.assertNotIn('token',self.item(self.a)['error'])
        roll.retry(self.db,self.a)
        with self.assertRaises(ValueError):
            roll.retry(self.db,self.a)
        fresh = studio.claim(self.world)
        files = self.outputs(self.a)
        self.assertFalse(studio.publish(self.world,self.data,prior,*files))
        self.assertTrue(all(f.exists() for f in files))
        self.assertTrue(studio.publish(self.world,self.data,fresh,*files))
        self.assertEqual(self.item(self.a)['status'],'ready')
        self.assertEqual(self.item(self.a)['completed'],1)
        self.assertFalse(studio.publish(self.world,self.data,fresh,*files))

    def test_late_movie_upgrades_only_its_linked_message(self):
        self.enqueue(self.a,'video')
        row = studio.claim(self.world)
        self.enqueue(self.b)
        self.world.s['photoId'] = self.b
        self.db.executemany('INSERT INTO messages VALUES(?,?)',[(1,self.a),(2,self.b)])
        messages = [dict(id=1,photo=True),dict(id=2,photo=True)]
        self.assertEqual(roll.thread(self.db,messages)[0]['quality'],'rendering')
        with patch.object(studio,'render',return_value=True), \
                patch.object(studio,'encode',return_value=self.outputs(self.a)):
            studio.develop(self.world,self.data,row,self.stop)
        self.assertEqual(self.world.s['photoId'],self.b)
        self.assertEqual([r['image'] for r in self.db.execute('SELECT image FROM photos')],[b'preview']*2)
        roll.thread(self.db,messages)
        self.assertEqual([(m['mediaId'],m['quality']) for m in messages],
                         [(self.a,'ready'),(self.b,'queued')])
        self.assertEqual(roll.path(self.data,self.item(self.a)).read_bytes(),(self.a+'-movie').encode())
        self.assertEqual(roll.path(self.data,self.item(self.a),True).read_bytes(),(self.a+'-poster').encode())
        other = studio.claim(self.world)
        self.db.execute('DELETE FROM photos WHERE id=?',(self.b,))
        self.assertFalse(studio.publish(self.world,self.data,other,*self.outputs(self.b)))

    def test_album_delivery_is_deferred_then_confirmed(self):
        self.enqueue(self.a)
        studio.publish(self.world,self.data,studio.claim(self.world),*self.outputs(self.a))
        self.world.device.current.return_value = dict(device='play')
        with patch('phone_album.publish',side_effect=[False,True]) as copy, \
                patch.object(studio.time,'time',return_value=1000) as clock:
            def tick():
                studio.sync_album(self.world,self.data,Mock(wait=Mock(side_effect=[False,True])))
            self.world.s['paused'] = True
            tick()
            copy.assert_not_called()
            self.world.s['paused'] = False
            tick()
            tick()
            self.assertFalse(self.item(self.a)['phone'])
            self.assertEqual(copy.call_count,1)
            clock.return_value += 301
            tick()
            tick()
            self.assertTrue(self.item(self.a)['phone'])
            self.assertEqual(copy.call_count,2)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'requires ffmpeg and ffprobe')
    def test_real_mp4_count_duration_dimensions_and_truncation(self):
        recipe = dict(frames=6,width=32,height=48,fps=24)
        subprocess.run(['ffmpeg','-nostdin','-v','error','-filter_threads','1','-f','lavfi','-i',
                        'testsrc=size=32x48:rate=24','-frames:v','6','-start_number','0','-threads','1',
                        str(self.data/'%06d.jpg')],check=True,timeout=15)
        master,poster = studio.encode(self.data,recipe)
        self.assertTrue(poster.read_bytes().startswith(b'\xff\xd8'))
        stream = json.loads(subprocess.check_output(['ffprobe','-v','error','-count_frames','-of','json',
                            '-show_streams',str(master)],timeout=15))['streams'][0]
        self.assertEqual((int(stream['nb_read_frames']),float(stream['duration'])),(6,.25))
        self.assertEqual((stream['width'],stream['height'],stream['codec_name']),(32,48,'h264'))
        with self.assertRaises(studio.CameraError):
            studio.encode(self.data,dict(recipe,width=34))
        (self.data/'000005.jpg').unlink()
        with self.assertRaises(studio.CameraError):
            studio.encode(self.data,recipe)
