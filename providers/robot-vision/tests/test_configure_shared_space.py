import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from configure_shared_space import configure


class SharedSpaceConfigurationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.survey = self.root / "survey.json"
        self.manifest = self.root / "canonical" / "room.json"
        self.survey.write_text(json.dumps(dict(schema="rover.survey.world/1", world_id="room", units="m", survey_revision="survey3",
                                                axes=["east","north","up"], reference={"heading_deg":0})))
        self.states = []
        for robot, world in (("spider","carpet"),("rover","room")):
            state = self.root / robot
            state.mkdir()
            db = state / "source.sqlite3"
            with sqlite3.connect(db) as connection:
                connection.execute("CREATE TABLE range_meta(world,revision)")
                connection.execute("INSERT INTO range_meta VALUES(?,?)",(world,7))
            config = dict(shared_room_survey=str(self.survey), unrelated={"keep":True},
                          mapping=dict(world_id=world, world_db=str(db)))
            if robot == "spider":
                config.update(robot=dict(id=robot, model="lafvin-spider"))
                config["mapping"]["surveyed_start"] = dict(range_world_id=world, room_world_id="room",
                                                            origin="floor_at_surveyed_start")
            else:
                config["hardware_revision"] = "rover-c3-gimbal-v1"
            (state/"config.json").write_text(json.dumps(config))
            self.states.append(state)

    def test_preview_then_idempotent_enrollment_and_resume_without_copy(self):
        db = self.states[0]/"source.sqlite3"
        original = db.read_bytes()
        self.assertEqual(configure(self.states,self.survey,self.manifest)["state"], "prepared")
        self.assertFalse(self.manifest.parent.exists())
        configure(self.states[:1],self.survey,self.manifest,apply=True)
        configure(self.states,self.survey,self.manifest,apply=True)
        before = self.manifest.stat().st_ino
        configure(reversed(self.states),self.survey,self.manifest,apply=True)
        self.assertEqual(self.manifest.stat().st_ino,before)
        self.assertEqual(db.read_bytes(),original)
        self.assertEqual({s["robot_id"]:s["registration"] for s in json.loads(self.manifest.read_bytes())["sources"]},
                         {"spider":"surveyed_start","rover":"gimbal_surveyed_start_enu"})
        self.assertEqual(json.loads(self.manifest.read_bytes())["sources"][1]["source_survey_revision"], "survey3")
        for state in self.states:
            c=json.loads((state/"config.json").read_bytes())
            self.assertEqual(c["mapping"]["shared_space"],str(self.manifest))
            self.assertEqual(c["unrelated"],{"keep":True})

    def test_reject_mismatched_room_before_publishing_or_selecting(self):
        path=self.states[0]/"config.json"
        config=json.loads(path.read_bytes())
        config["mapping"]["surveyed_start"]["room_world_id"]="another_room"
        path.write_text(json.dumps(config))
        with self.assertRaisesRegex(ValueError,"surveyed-start"):
            configure(self.states,self.survey,self.manifest,apply=True)
        self.assertFalse(self.manifest.exists())
        self.assertNotIn("shared_space",json.loads((self.states[1]/"config.json").read_bytes())["mapping"])
