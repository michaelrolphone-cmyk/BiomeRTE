import sqlite3,unittest
import camera_roll as roll

class GalleryHistory(unittest.TestCase):
    def test_all_capture_history_visible(self):
        db=sqlite3.connect(":memory:");db.row_factory=sqlite3.Row
        db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)")
        roll.init(db)
        for i in range(60):
            key=f"{i:032x}";db.execute("INSERT INTO photos VALUES(?,?,?)",(key,b"x","renderer"))
            roll.enqueue(db,key,i,dict(kind="photo",lens="front",frames=1,fps=24,width=32,height=48))
            db.execute("UPDATE renders SET status=? WHERE id=?",("cancelled" if i==1 else "ready" if i else "queued",key))
        found=roll.items(db);self.assertEqual(len(found),59);self.assertEqual(found[0]["id"],f"{59:032x}");self.assertEqual(found[-1]["id"],f"{0:032x}");self.assertEqual(found[-1]["status"],"queued")
        self.assertTrue(any(x["id"]==f"{2:032x}" for x in found))
