"""Only sanitized counters cross the Room camera-roll API boundary."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import camera_roll as roll


class Progress(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        roll.init(self.db)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data=Path(tmp.name)
        self.uid='a'*32
        self.folder=roll.gallery(self.data)/'.frames'/self.uid
        self.folder.mkdir(parents=True)
        self.log=self.folder/'render.log'

    def add(self,uid,at,kind='photo',status='queued'):
        plan=roll.exposure(dict(clock=30),dict(action=kind,target='front',seconds=2),None,[])
        roll.enqueue(self.db,uid,at,plan)
        self.db.execute('UPDATE renders SET status=? WHERE id=?',(status,uid))

    def status(self):
        return roll.progress(self.db,self.data,[roll.items(self.db,self.uid)])[0]

    def test_queue_matches_worker_including_unlisted_older_items(self):
        self.add(self.uid,1,'video')
        self.add('b'*32,1,status='rendering')
        self.add('c'*32,2,status='ready')
        for n in range(30):self.add('%032x'%n,4)
        self.assertEqual(self.status()['queuePosition'],31)
        page=roll.items(self.db)
        self.assertIs(roll.progress(self.db,self.data,page),page)
        self.assertEqual([i['queuePosition'] for i in page if i['status']=='queued'],list(range(30,0,-1))+[31])

    def test_only_queued_capture_cancelled_and_queue_rank_updates(self):
        a='a'*32;b='b'*32;c='c'*32;d='d'*32
        self.add(a,1,'video');self.add(b,2,'video')
        self.add(c,3,'video','rendering');self.add(d,4,'photo','ready')
        self.assertTrue(roll.cancel(self.db,a))
        self.assertTrue(roll.cancel(self.db,a))  # idempotent
        self.assertIsNone(roll.items(self.db,a))
        self.assertNotIn(a,[x['id'] for x in roll.items(self.db)])
        self.assertFalse(roll.cancel(self.db,c));self.assertFalse(roll.cancel(self.db,d))
        self.assertNotIn(a,[x['id'] for x in roll.resident_pending(self.db)])
        self.assertEqual(roll.progress(self.db,self.data,[roll.items(self.db,b)])[0]['queuePosition'],1)
        self.assertEqual(roll.items(self.db,c)['status'],'rendering')
        self.assertEqual(roll.items(self.db,d)['status'],'ready')

    def test_photo_log_only_exposes_latest_counters_and_activity_age(self):
        self.add(self.uid,1,status='rendering')
        self.log.write_bytes(b'Fra:1 | Rendered 1/4 Tiles, Sample 96/96\r'
                             b'Fra:1 Mem:232.68M | Time:19:25.91 | Remaining:00:28.15 | '
                             b'Resident studio, ViewLayer | Rendered 3/4 Tiles, Sample 1/96 '
                             b'(Using optimized kernels)\nprivate /secret/path\xff\n')
        os.utime(self.log,(500.,500.))
        with patch.object(roll.time,'time',return_value=620.):
            item=self.status()
        self.assertEqual(item,dict(roll.items(self.db,self.uid),logAge=120,tilesDone=3,
                                   tilesTotal=4,sample=1,samples=96))
        self.assertNotIn('secret',json.dumps(item))
        self.assertNotIn('Remaining',json.dumps(item))

    def test_sample_only_invalid_counters_missing_log_and_bounded_tail(self):
        self.add(self.uid,1,status='rendering')
        self.assertNotIn('logAge',self.status())
        self.log.write_text('Fra:1 | Sample 54/96')
        self.assertEqual(self.status()['sample'],54)
        self.log.write_text('Rendered 8/0 Tiles, Sample 99/32')
        self.assertNotIn('tilesTotal',self.status())
        self.assertNotIn('sample',self.status())
        self.log.write_text('Sample 15/96\n'+'x'*50000)
        self.assertNotIn('sample',self.status())

    def test_ignore_previous_attempt_and_do_not_follow_log_symlinks(self):
        self.add(self.uid,1,status='rendering')
        self.log.write_text('Sample 65/96')
        os.utime(self.log,(5.,5.))
        (self.folder/'plan.json').touch()
        self.assertNotIn('logAge',self.status())
        self.log.unlink()
        (self.data/'secret').write_text('Sample 31/96')
        self.log.symlink_to(self.data/'secret')
        self.assertNotIn('logAge',self.status())

    def test_video_and_completed_frame_do_not_report_previous_tile(self):
        for kind,complete in (('video',2),('photo',1)):
            self.db.execute('DELETE FROM renders')
            self.add(self.uid,1,kind,status='rendering')
            self.db.execute('UPDATE renders SET completed=?',(complete,))
            self.log.write_text('Rendered 1/1 Tile, Sample 96/96')
            item=self.status()
            self.assertIn('logAge',item)
            self.assertNotIn('tilesTotal',item)
            self.assertNotIn('sample',item)
