import json
from pathlib import Path
import tempfile
import unittest

from configure_shared_space import configure
from range_world import RangeWorld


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
            archive = RangeWorld(db, world)
            frame = dict(key=0,pose=[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]],ends=[[.4,0,0]],
                         origins=[[0,0,0]],observed_at=1)
            try:
                archive.put_frames(robot, "original", [frame], allow_first_origin=False)
            finally:
                archive.close()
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

    def test_enroll_additional_local_room_preserves_primary_for_all_owners(self):
        configure(self.states, self.survey, self.manifest, apply=True)
        local = self.root / "dining" / "room.json"
        reference = dict(robot_id="spider", world_id="carpet", map_id="original", revision=1)
        for _ in range(2):
            configure(self.states, None, local, apply=True, additional=True, space_id="dining", local_reference=reference)
        for state in self.states:
            mapping = json.loads((state / "config.json").read_bytes())["mapping"]
            self.assertEqual(mapping["shared_space"], str(self.manifest))
            self.assertEqual(mapping["additional_shared_spaces"], [str(local)])

    def test_select_explicit_local_origin_and_keep_first_room_available(self):
        configure(self.states, self.survey, self.manifest, apply=True)
        first = self.manifest.read_bytes()
        local = self.root / "new-room" / "roster.json"
        reference = dict(robot_id="spider", world_id="carpet", map_id="original", revision=1)
        for invalid in (dict(reference, revision=2), dict(reference,map_id="unknown")):
            with self.assertRaises(ValueError):
                configure(self.states,None,local,apply=True,space_id="new-room",local_reference=invalid)
        self.assertFalse(local.exists())
        result = configure(self.states,None,local,apply=True,space_id="new-room",local_reference=reference)
        self.assertEqual(result["world_id"],"new-room")
        data = json.loads(local.read_bytes())
        self.assertEqual(data["local_reference"],reference)
        self.assertNotIn("survey",data)
        self.assertTrue(all(s["registration"] == "local_reference" for s in data["sources"]))
        self.assertEqual(self.manifest.read_bytes(),first)
        configure(self.states,self.survey,self.manifest,apply=True)
        self.assertEqual(json.loads((self.states[0]/"config.json").read_bytes())["mapping"]["shared_space"],
                         str(self.manifest))
