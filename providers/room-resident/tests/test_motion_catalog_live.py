"""Atomic migration, indexed procedural recall, and native compatibility."""
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from motor_catalog import Catalog, RevisionConflict, attach, recall, state_for_storage
from test_motor_catalog import fixture


class MotionCatalogLive(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"motion.db"
        self.open()
        self.db.execute("CREATE TABLE state(payload TEXT)")

    def open(self):
        self.db=sqlite3.connect(self.path)
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)

    def save(self,state):
        stored=state_for_storage(self.db,state)
        self.db.execute("DELETE FROM state")
        self.db.execute("INSERT INTO state VALUES(?)",(json.dumps(stored),))
        return stored

    def test_legacy_round_trip_lazy_detached_and_rollback(self):
        originals={f"dance old_{i}":fixture(i) for i in range(64)}
        state={"silk":True,"motorSkills":deepcopy(originals),"activity":None}
        with self.db:
            book=attach(self.db,state)
            self.assertEqual(self.save(state),{"silk":True,"_motorCatalog":1,"activity":None})
        self.db.close()
        self.open()
        trace=[]
        self.db.set_trace_callback(trace.append)
        state=json.loads(self.db.execute("SELECT payload FROM state").fetchone()[0])
        with self.db:
            book=attach(self.db,state)
            self.assertEqual(len(book),64)
            self.assertIn("dance old_33",book)
            self.assertEqual(len(book.recall("lift",family="observed")),12)
            self.save(state)
        self.assertFalse(any("FROM motion_tensor" in q or "FROM motion_manifest" in q for q in trace))
        self.assertEqual(book["dance old_33"],originals["dance old_33"])
        self.assertEqual(sum("FROM motion_tensor" in q for q in trace),1)
        self.db.set_trace_callback(None)
        with self.assertRaises(RuntimeError),self.db:
            book["dance old_33"]["observed"]["views"]+=1
            book["dance brand_new"]=fixture(550)
            self.save(state)
            raise RuntimeError("world write interrupted")
        self.assertNotIn("dance brand_new",book)
        self.assertEqual(deepcopy(book),originals)
        with self.db:
            book["dance old_33"]["observed"]["views"]+=1
            self.save(state)
        self.assertEqual(book.catalog.head("dance old_33"),2)
        self.assertEqual(book.catalog.read("dance old_33",revision=1),originals["dance old_33"])
        self.assertEqual(book["dance old_33"]["observed"]["views"],2)
        self.assertIsNone(state["activity"])

    def test_indexed_provenance_survives_refit_and_shared_names(self):
        state={"silk":True}
        with self.db:
            book=attach(self.db,state,defer_empty=False)
            book["dance one"]=fixture(1)
            book["dance two"]=fixture(2)
            for name in ("dance one","dance two"):
                note=book.label(name,"Rotation Étendue",author="resident",source="op-197",stamp=20)
                again=book.label(name,"Rotation Étendue",author="resident",source="op-197",stamp=23)
                self.assertEqual(note,again)
                self.assertEqual(note["revision"],1)
                self.assertEqual(book.catalog.head(name),1)
            self.assertEqual(len(book.recall("rotation éTENDUE")),2)
            self.assertEqual(len(book.recall("rotation éTENDUE",family="native")),0)
            book["dance two"]=fixture(20)
            stored=self.save(state)
        self.db.close()
        self.open()
        book=attach(self.db,stored)
        self.assertEqual(book.aliases("dance one")[0]["stamp"],20)
        results=book.recall("ÉTENDUE")
        self.assertEqual({v["skill"]:v["revision"] for v in results},{"dance one":1,"dance two":2})
        self.assertEqual(book.aliases("dance two"),[note])
        self.assertEqual(book["dance two"],fixture(20))
        self.assertEqual(book["dance one"],fixture(1))
        with self.assertRaises(KeyError),self.db:
            book.label("unknown","tag",author="resident",source="op",stamp=20)
        with self.assertRaises(RuntimeError),self.db:
            book.label("dance two","rollback",author="resident",source="attempt",stamp=22)
            raise RuntimeError("abort")
        self.assertEqual(book.recall("rollback"),[])

    def test_indexed_pages_preserve_aliases_fragments_and_native_metadata(self):
        native=dict(nativeMotion=dict(validation={"normalizedRMSE":.4},
                                      channels=[dict(name="Head")],features=[dict(path=["tactile","slip"])]),
                    durationSeconds=2.3,nets={"direct":fixture(9)["nets"]["body"]})
        legacy={f"dance item_{i}":fixture(i) for i in range(75)}
        legacy["articulation movement"]=native
        legacy["dance fragment"]={"observed":{"kind":"fragment","labels":["partial"]}}
        with self.db:
            book=attach(self.db,{"silk":True,"motorSkills":legacy})
        for query in ("","move","item 19","lift item"):
            after=None
            rows=[]
            while page:=book.recall(query,family="observed",limit=8,after=after):
                self.assertFalse({x["skill"] for x in page}&{x["skill"] for x in rows})
                rows+=page
                after=page[-1]["skill"]
            self.assertEqual(len(rows),75)
            self.assertEqual([r["skill"] for r in rows],
                             [r["skill"] for r in recall(legacy,query,family="observed",limit=100)])
            if query=="item 19":self.assertEqual(rows[0]["skill"],"dance item_19")
        result=book.recall("slip",family="native")[0]
        self.assertTrue(result["trainedDirectControls"])
        self.assertEqual(result["seconds"],2.3)
        self.assertEqual(result["validation"],native["nativeMotion"]["validation"])
        self.assertNotIn("weights",json.dumps(result))
        self.assertEqual(book.recall(family="fragment")[0]["status"],"partial observation")
        self.assertEqual(book.recall("partial",family="observed"),[])
        self.assertEqual(book.recall("unknown context"),[])

    def test_shortlist_includes_recent_and_matching_duration_and_label(self):
        with self.db:
            book=attach(self.db,{"silk":True},defer_empty=False)
            for i in range(80):
                record=fixture(i)
                record["observed"].update(seconds=3+i/10,labels=[f"tag{i}"])
                book[f"dance item_{i}"]=record
            book["dance fragment"]={"observed":{"kind":"fragment","labels":["partial"]}}
            book.flush()
        picks=book.observation_candidates(["move","fragment"],"tag1",7.5)
        self.assertTrue({"dance item_1","dance item_45","dance item_79","dance fragment"}<=picks.keys())
        self.assertLess(len(picks),20)
        picks["dance item_1"]["observed"]["views"]=99
        self.assertEqual(book["dance item_1"]["observed"]["views"],1)

    def test_concurrent_writes_and_conflicting_legacy_do_not_replace_history(self):
        with self.db:
            a=attach(self.db,{"silk":True,"motorSkills":{"dance x":fixture(1)}})
        b=attach(self.db,{"silk":True})
        a["dance x"]["runs"]=1
        with self.db:
            b["dance x"]=fixture(3)
            b.flush()
        with self.assertRaises(RevisionConflict),self.db:a.flush()
        self.assertEqual(a["dance x"],fixture(3))
        with self.assertRaises(RevisionConflict),self.db:
            attach(self.db,{"silk":True,"motorSkills":{"dance y":fixture(4),"dance x":fixture(1)}})
        self.assertNotIn("dance y",a)
        self.assertEqual(a.catalog.read("dance x",revision=1),fixture(1))

    def test_schema_upgrade_indexes_preexisting_heads_without_changing_ancestry(self):
        with self.db:
            c=Catalog(self.db)
            c.write("dance old",fixture(4),expected=0)
            c.write("dance old",fixture(5),expected=1)
            self.db.execute("DELETE FROM motion_catalog_schema")
            self.db.execute("DROP TABLE motion_term")
            self.db.execute("DROP TABLE motion_recent")
        with self.db:
            book=attach(self.db,{"silk":True})
            self.assertEqual(book.recall("lift")[0]["revision"],2)
            self.assertEqual(book.catalog.read("dance old",revision=1),fixture(4))
            self.assertEqual(book.catalog.read("dance old"),fixture(5))

    def test_hot_pages_are_detached_and_invalidated_on_rollback_or_refit(self):
        with self.db:
            book=attach(self.db,{"silk":True,"motorSkills":{"dance study":fixture(1)}})
        repeated=book.recall("study")
        repeated[0]["labels"].clear()
        statements=[]
        self.db.set_trace_callback(statements.append)
        self.assertEqual(book.recall("study")[0]["labels"],["lift"])
        self.assertEqual(len(statements),1)
        self.assertIn("motion_catalog_schema",statements[0])
        self.db.set_trace_callback(None)
        with self.assertRaises(RuntimeError),self.db:
            book["dance study"]=fixture(10)
            book.flush()
            self.assertEqual(book.recall("study")[0]["version"],10)
            raise RuntimeError("cancel")
        self.assertEqual(book.recall("study")[0]["version"],1)
        other=sqlite3.connect(self.path)
        self.addCleanup(other.close)
        with other:
            Catalog(other).write("dance study",fixture(12),expected=1)
        self.assertEqual(book.recall("study")[0]["version"],12)

    def test_rig_sensor_controls_and_unknown_contact_are_searchable(self):
        observed=fixture(3)
        observed["motionRig"]="rig-a"
        observed["observed"].update(bodyChannels=["ForearmL"],coverage={"contact":"unknown"},confidence=.81)
        observed["practice"]={"status":"measured","contact":"no task success inferred"}
        observed["practiceModel"]={"standing":{"effects":{"features":[["slipM/left",0.,.1]]}}}
        with self.db:
            book=attach(self.db,{"silk":True,"motorSkills":{"dance observed":observed}})
        result=book.recall("slip")[0]
        self.assertEqual(book.recall("forearm")[0],result)
        self.assertEqual(result["motionRig"],"rig-a")
        self.assertEqual(result["coverage"],{"contact":"unknown"})
        self.assertEqual(result["confidence"],.81)
        self.assertEqual(result["practice"]["contact"],"no task success inferred")
        self.assertEqual(result["status"],"visual prior")

    def test_first_world_write_promotes_empty_mapping_and_can_be_named(self):
        from world import World
        from procedural_memory import name
        w=World(self.path.with_name("room.sqlite"),now=1,silk=True)
        self.addCleanup(w.db.close)
        self.assertEqual(json.loads(json.dumps(w.s))["motorSkills"],{})
        with w.lock,w.db:
            w.s["motorSkills"]["dance first"]=fixture(1)
            w.persist()
        self.assertEqual(w.s["motorSkills"].catalog.head("dance first"),1)
        result=name(w,{"skill":"dance first","label":"first study"},"choice-1",2.)
        self.assertEqual(result["status"],"named")
        w.db.close()
        w=World(self.path.with_name("room.sqlite"),now=3,silk=True)
        self.addCleanup(w.db.close)
        book=w.s["motorSkills"]
        self.assertEqual(book.recall("study")[0]["skill"],"dance first")
        self.assertEqual(book.aliases("dance first")[0]["source"],"choice-1")
        self.assertEqual(book["dance first"],fixture(1))

    def test_partial_native_capture_is_recalled_but_never_offered_for_execution(self):
        record={"nativeMotion":{"status":"partial","provenance":[{"operationId":"op1"}]}}
        with self.db:
            book=attach(self.db,{"silk":True,"motorSkills":{"articulation tentative":record}})
        self.assertEqual(book.recall(family="native"),[])
        item=book.recall(family="fragment")[0]
        self.assertEqual(item["status"],"partial native evidence")
        self.assertEqual(item["operationCount"],1)


class SnapshotAudit(unittest.TestCase):
    def test_private_rehearsal_uses_memory_and_leaves_input_unchanged(self):
        import bench_motion_legacy
        import motor_net as net
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'room #1.db'
            example=fixture(1)
            example.pop('detail')
            body=[0.,0.,0.,1.]*net.BONES+[0.,0.,0.]
            example['nets']['body']=dict(size=len(body),width=12,
                weights=net.encode([body]*12+[[0.]*len(body)]*net.SENSORS))
            state=dict(silk=True,motorSkills={'dance private_label':example})
            db=sqlite3.connect(path)
            with db:
                db.execute('CREATE TABLE state(id INTEGER PRIMARY KEY, data TEXT)')
                db.execute('INSERT INTO state VALUES(1,?)',(json.dumps(state),))
            db.close()
            before=path.read_bytes()
            result=bench_motion_legacy.audit(path)
            self.assertEqual(result['retained'],1)
            self.assertEqual(result['availablePlans'],{'body':1})
            self.assertLess(result['neutralNormDeviationMax'],1e-7)
            self.assertNotIn('private_label',json.dumps(result))
            self.assertEqual(path.read_bytes(),before)
