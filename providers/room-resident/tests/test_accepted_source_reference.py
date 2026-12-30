import gzip,hashlib,json,sqlite3,tempfile,unittest
from pathlib import Path
import wardrobe_checkpoint as wc
import capture_refinement as cr
def raw(x):return json.dumps(x,separators=(',',':')).encode()
def packed(x):
    a=raw(x);return hashlib.sha256(a).hexdigest(),len(a),gzip.compress(a)
class AcceptedReference(unittest.TestCase):
    def test_pinned_original_patch_and_anchor_survive_new_current(self):
        with tempfile.TemporaryDirectory() as t,sqlite3.connect(Path(t)/'room.sqlite') as db:
            cr.init_retained(db)
            db.execute('create table wardrobe_interactive_anchor(digest text primary key,bytes integer,payload blob)')
            db.execute('create table wardrobe_physical_checkpoint(id integer primary key,marker text,payload blob)')
            anc={'format':'wardrobe-interactive-anchor/1','signature':'s'}
            pa={'format':'wardrobe-native/1','pattern':{'format':'wardrobe-interactive-pattern/1','signature':'s','history':[1,2,3]}}
            ad,an,ab=packed(anc);pd,pn,pb=packed(pa);root=hashlib.sha256((ad+':'+pd).encode()).hexdigest()
            part=dict(anchorDigest=ad,patchDigest=pd,anchorBytes=an);marker=dict(sha256=root,bytes=pn,interactive=part)
            db.execute('insert into wardrobe_interactive_anchor values(?,?,?)',(ad,an,ab))
            db.execute('insert into wardrobe_physical_checkpoint values(1,?,?)',(json.dumps(marker),pb))
            source='1'*32;wc.pin_interactive_source(db,source,marker)
            db.execute('update wardrobe_physical_checkpoint set marker=?,payload=?',(json.dumps({'sha256':'current'}),b''))
            wc.prune_interactive(db)
            self.assertEqual(wc.read_interactive_source(db,source,dict(sha256=root,**part)),(anc,pa))
            with self.assertRaises(ValueError):wc.read_interactive_source(db,source,dict(sha256='changed',**part))
            with self.assertRaises(ValueError):wc.read_interactive_source(db,'2'*32,dict(sha256=root,**part))
            db.execute('delete from owner_capture_source_wardrobe where source=?',(source,));wc.prune_interactive(db)
            self.assertEqual(db.execute('select count(*) from wardrobe_interactive_patch').fetchone()[0],0)
            self.assertEqual(db.execute('select count(*) from wardrobe_interactive_anchor').fetchone()[0],0)
