"""Cancellation migration preserves existing Room message attachments, not roll entries."""
import tempfile
from pathlib import Path
import unittest
import camera_roll as roll
from server import Resident
from world import World

class CancelledMedia(unittest.TestCase):
    def test_existing_cancelled_cleanup_at_resident_startup(self):
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp)
            w=World(data/'room.sqlite')
            cancelled,attached,ready,active,queued=('a'*32,'b'*32,'c'*32,'d'*32,'e'*32)
            root=roll.gallery(data)
            recipe=roll.exposure(dict(clock=30),dict(action='photo',target='front',seconds=1),None,[])
            with w.lock,w.db:
                for at,(uid,status) in enumerate(((cancelled,'cancelled'),(attached,'cancelled'),(ready,'ready'),(active,'rendering'),(queued,'queued'))):
                    w.db.execute('INSERT INTO photos VALUES(?,?,?)',(uid,b'preview','renderer'))
                    roll.enqueue(w.db,uid,at,recipe)
                    w.db.execute('UPDATE renders SET status=? WHERE id=?',(status,uid))
                    folder=root/'.frames'/uid;folder.mkdir(parents=True,exist_ok=True)
                    (folder/'render.log').write_text('partial')
                    for ext in ('.jpg','.poster.jpg','.mp4','.controls.zip'):(root/(uid+ext)).write_bytes(b'preserved')
                w.db.execute("INSERT INTO messages(sender,body,stamp,photo,nonce) VALUES('resident','attachment',1,?,'a')",(attached,))
                w.s.update(photoId=attached,photoSource='renderer',lastRecording=dict(id=cancelled,status='queued'))
                w.persist()
            w.db.close()
            srv=Resident(data);w=srv.world
            try:
                self.assertIsNone(w.s['photoId'])
                self.assertNotIn('lastRecording',w.s)
                self.assertEqual({x['id'] for x in roll.items(w.db)},{ready,active,queued})
                for uid in (cancelled,attached):
                    self.assertIsNone(roll.items(w.db,uid))
                    self.assertTrue(roll.cancel(w.db,uid))
                self.assertIsNone(w.db.execute('SELECT image FROM photos WHERE id=?',(cancelled,)).fetchone()[0])
                self.assertEqual(w.db.execute('SELECT recipe FROM renders WHERE id=?',(cancelled,)).fetchone()[0],'{}')
                self.assertEqual(w.db.execute('SELECT image FROM photos WHERE id=?',(attached,)).fetchone()[0],b'preview')
                msg=w.thread()[0];self.assertTrue(msg['photo']);self.assertNotIn('mediaId',msg)
                self.assertFalse((root/'.frames'/cancelled).exists())
                for ext in ('.jpg','.poster.jpg','.mp4','.controls.zip'):
                    self.assertFalse((root/(cancelled+ext)).exists())
                    for uid in (attached,ready,active,queued):self.assertEqual((root/(uid+ext)).read_bytes(),b'preserved')
                for uid in (attached,ready,active,queued):self.assertTrue((root/'.frames'/uid/'render.log').exists())
                self.assertEqual({x['id'] for x in roll.resident_pending(w.db)},{ready,active,queued})
                # Re-running cleanup neither removes attachments nor revives the roll.
                roll.cleanup_cancelled(w,data)
                self.assertEqual(w.db.execute('SELECT image FROM photos WHERE id=?',(attached,)).fetchone()[0],b'preview')
            finally:w.db.close()

    def test_cancelled_newer_entries_do_not_push_ready_media_off_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=World(Path(tmp)/'room.sqlite')
            recipe=roll.exposure(dict(clock=30),dict(action='photo',target='front',seconds=1),None,[])
            try:
                with w.db:
                    for n in range(30):
                        uid=f'{n:032x}';w.db.execute('INSERT INTO photos VALUES(?,?,?)',(uid,b'preview','renderer'))
                        roll.enqueue(w.db,uid,n,recipe)
                        w.db.execute('UPDATE renders SET status=? WHERE id=?',('ready' if n==0 else 'cancelled',uid))
                self.assertEqual([x['id'] for x in roll.items(w.db)],['0'*32])
            finally:w.db.close()
