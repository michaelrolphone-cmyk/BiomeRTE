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
import cycles_batch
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

    def control_output(self,uid):
        path=self.data/(uid+'-control.zip')
        path.write_bytes(b'validated control fixture')
        return path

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

    def test_batch_resume_uses_one_frame_format_per_job(self):
        for frames, resume, ext in [(1,0,'.jpg'),(3,0,'.png'),(3,1,'.png'),(3,1,'.jpg')]:
            with self.subTest(frames=frames,resume=resume,ext=ext), tempfile.TemporaryDirectory() as tmp:
                folder=Path(tmp)
                plan=dict(width=32,height=48,samples=4,device='CPU',frames=frames,resume=resume)
                (folder/'plan.json').write_text(json.dumps(plan))
                for i in range(frames):
                    (folder/f'{i}.bin').write_bytes(b'geometry')
                if resume:
                    (folder/('000000'+ext)).write_bytes(b'old')
                    (folder/('000002'+ext)).write_bytes(b'after gap')
                (folder/'frame.png').touch()  # A partial write cannot advance the queue.
                self.assertEqual(studio.progress_count(folder),resume)
                renderer=Mock()
                image=renderer.scene.render.image_settings
                image.file_format='JPEG'
                renderer.render.side_effect=lambda src,dest,i:dest.write_bytes(b'new')
                with patch.dict('sys.modules',{'cycles_scene':Mock(Studio=Mock(return_value=renderer))}):
                    cycles_batch.main(folder)
                self.assertEqual(renderer.apply_frame.call_count,resume)
                self.assertEqual(renderer.render.call_count,frames-resume)
                self.assertEqual(image.file_format,'PNG' if ext=='.png' else 'JPEG')
                self.assertEqual(studio.progress_count(folder),frames)
                for i in range(frames):
                    self.assertEqual((folder/f'{i:06d}{ext}').read_bytes(),b'old' if i<resume else b'new')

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
        files = (*self.outputs(self.a),self.control_output(self.a))
        self.assertFalse(studio.publish(self.world,self.data,prior,*files))
        self.assertTrue(all(f.exists() for f in files))
        with self.assertRaises(studio.CameraError):studio.publish(self.world,self.data,fresh,*files[:2])
        self.assertTrue(studio.publish(self.world,self.data,fresh,*files))
        self.assertEqual(roll.control_path(self.data,self.item(self.a)).read_bytes(),b'validated control fixture')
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
                patch.object(studio,'encode',return_value=self.outputs(self.a)), \
                patch('capture_control.bundle',return_value=self.control_output(self.a)):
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
        studio.publish(self.world,self.data,studio.claim(self.world),*self.outputs(self.a),self.control_output(self.a))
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
    def test_real_color_motion_and_shadow_detail_for_both_frame_formats(self):
        # Wide flat swatches keep the measurements away from chroma edges.
        # Reverse them on frame 2 so a repeated still cannot pass the test.
        palette=[(0,0,0),(8,8,8),(23,11,6),(206,145,109),
                 (205,40,84),(18,135,228),(35,205,89),(255,255,255)]
        width,height=32*len(palette),64
        def chart(colors):
            return b''.join(bytes(c)*32 for c in colors)*height
        ff=['ffmpeg','-nostdin','-v','error','-threads','1','-filter_threads','1']
        for ext in ('png','jpg'):
            with self.subTest(ext=ext):
                folder=self.data/ext
                folder.mkdir()
                subprocess.run([*ff,'-f','rawvideo','-pix_fmt','rgb24','-s',f'{width}x{height}',
                                '-framerate','24','-i','pipe:0','-threads','1','-q:v','2',
                                '-start_number','0',str(folder/f'%06d.{ext}')],
                               input=chart(palette)+chart(reversed(palette)),check=True,timeout=15)
                recipe=dict(frames=2,width=width,height=height,fps=24)
                master,poster=studio.encode(folder,recipe)
                stream=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams',
                    '-of','json',str(master)],timeout=15))['streams'][0]
                self.assertEqual([stream[k] for k in ('color_space','color_primaries','color_transfer',
                                 'color_range','pix_fmt')],['bt709','bt709','iec61966-2-1','tv','yuv420p'])
                for path,frames in ((master,2),(poster,1)):
                    rgb=subprocess.check_output([*ff,'-i',str(path),'-threads','1','-f','rawvideo',
                                                 '-pix_fmt','rgb24','pipe:1'],timeout=15)
                    self.assertEqual(len(rgb),frames*height*width*3)
                    for i in range(frames):
                        for j,color in enumerate(palette if not i else reversed(palette)):
                            offset=((i*height+height//2)*width+j*32+16)*3
                            for actual,expected in zip(rgb[offset:offset+3],color):
                                self.assertAlmostEqual(actual,expected,delta=5)
                if ext=='jpg':
                    # A still photo is already the master. Do not transcode it.
                    first=folder/'000000.jpg'
                    original=first.read_bytes()
                    (folder/'000001.jpg').unlink()
                    photo,_=studio.encode(folder,dict(recipe,frames=1))
                    self.assertEqual(photo.read_bytes(),original)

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
