import base64
import copy
import json
import sqlite3
import struct
import unittest

from motor_catalog import Catalog, RevisionConflict


def fixture(i):
    blob=base64.b64encode(struct.pack('<4f',1,2,3,float(i))).decode()
    net={"width":1,"size":4,"weights":blob}
    return {"nets":{"body":net},"anchor":{"body":dict(net)},"version":i,
            "detail":{"keys":["jawOpen"],"trace":[None, {"weights":"opaque"}]},
            "observed":{"kind":"move","sources":["seed"],"labels":["lift"],"seconds":3,"views":1}}


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.cat=Catalog(self.db)

    def test_exact_non_destructive_legacy_round_trip_deduplicates_and_is_idempotent(self):
        book={f"prior-{i}":fixture(i) for i in range(55)}
        untouched=copy.deepcopy(book)
        with self.db:
            self.cat.import_legacy(book)
            self.cat.import_legacy(book)
        self.assertEqual(book,untouched)
        self.assertEqual(self.cat.export(),book)
        self.assertEqual(self.db.execute("select count(*) from motion_tensor").fetchone()[0],55)
        self.assertEqual(self.db.execute("select count(*) from motion_version").fetchone()[0],55)
        with self.assertRaises(RevisionConflict),self.db:
            self.cat.import_legacy({"prior-3":fixture(51)})
        self.assertEqual(self.cat.read("prior-3"),book["prior-3"])

    def test_transaction_rollback_and_conflict_leave_prior_intact(self):
        x,y=fixture(2),fixture(3)
        with self.db: self.cat.write("learned",x,expected=0)
        with self.assertRaises(RuntimeError),self.db:
            self.cat.write("learned",y,expected=1)
            raise RuntimeError("simulated cancellation")
        self.assertEqual(self.cat.read("learned"),x)
        with self.db:self.cat.write("learned",y,expected=1)
        with self.assertRaises(RevisionConflict),self.db:self.cat.write("learned",x,expected=1)
        self.assertEqual(self.cat.read("learned",revision=1),x)
        self.assertEqual(self.cat.read("learned"),y)
        self.assertEqual(self.cat.head("learned"),2)

    def test_metadata_queries_do_not_read_tensors_and_no_page_loss(self):
        with self.db:self.cat.import_legacy({str(i):fixture(i) for i in range(150)})
        statements=[]
        self.db.set_trace_callback(statements.append)
        a=list(self.cat.summaries(kind="move",limit=11))
        b=list(self.cat.summaries(kind="move",after=a[-1][0]))
        self.assertEqual(len({n for n,_,_ in a+b}),150)
        self.assertFalse(any("motion_tensor" in s or "motion_manifest" in s for s in statements))
        self.assertNotIn("weights",json.dumps(a))
        self.cat.read(a[0][0])
        self.assertEqual(sum("SELECT payload" in s for s in statements),1)

    def test_reused_weight_does_not_duplicate_on_new_observation(self):
        x=fixture(4)
        with self.db:
            self.cat.write("test",x,expected=0)
            x["observed"]["views"]+=1
            self.cat.write("test",x,expected=1)
            self.assertEqual(self.cat.write("test",dict(reversed(list(x.items()))),expected=2),2)
        self.assertEqual(self.db.execute("select count(*) from motion_tensor").fetchone()[0],1)
        self.assertEqual(self.cat.read("test",revision=1)["observed"]["views"],1)
