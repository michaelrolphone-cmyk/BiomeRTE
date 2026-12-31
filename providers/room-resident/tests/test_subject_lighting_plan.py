"""Capture recipe and remote replay preserve immutable lighting decisions."""
import copy,unittest
import camera_roll as roll
import remote_cycles

class SubjectLightingPlan(unittest.TestCase):
    def test_live_palette_matches_immutable_native_v2_exactly(self):
        import ast,json
        from pathlib import Path
        root=Path(__file__).resolve().parents[1]
        profile=json.loads((root/"web/hair_pigment.json").read_text())
        source=ast.parse((root/"cycles_scene.py").read_text())
        assignment=next(n for n in source.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="HAIR_PIGMENT_CALIBRATION" for t in n.targets))
        native=ast.literal_eval(assignment.value)
        preview={key:(entry["system"],tuple(profile["density"]),tuple(tuple(r) for r in entry["accessories"])) for key,entry in profile["materials"].items()}
        self.assertEqual(native,preview)
        self.assertEqual(profile["profile"],"strand-response-v2")
        self.assertEqual(roll.HAIR_OPTICS_PROFILE,profile["profile"])
    def test_new_capture_and_recorded_video_use_twofold_subject_lighting(self):
        photo=roll.exposure({"clock":100},{"action":"photo"},None,[])
        self.assertEqual(photo["subjectLightScale"],2.)
        self.assertEqual(photo["hairOpticsProfile"],roll.HAIR_OPTICS_PROFILE)
        video=roll.exposure({"clock":100},{"action":"video","seconds":2},None,[])
        self.assertEqual(video["subjectLightScale"],2.)
        record=dict(lens="rear",timeline=[dict(set={},remove=[])],state={"clock":100},start=100)
        self.assertEqual(roll.recording_recipe(record)["subjectLightScale"],2.)
    def test_remote_profile_preserves_exact_recorded_brightness(self):
        record=roll.exposure({"clock":100},{"action":"video","seconds":2},None,[])
        before=copy.deepcopy(record)
        replay,plan=remote_cycles.clip_plan(record,{"frames":2,"raySamples":8})
        self.assertEqual(replay["subjectLightScale"],2.)
        self.assertEqual(plan["subjectLightScale"],2.)
        self.assertEqual(plan["hairOpticsProfile"],roll.HAIR_OPTICS_PROFILE)
        self.assertEqual(record,before)
        # Old v1 hair materials remain pinned rather than silently acquiring pale pigment.
        record["hairOpticsProfile"]="strand-response-v1"
        replay,plan=remote_cycles.clip_plan(record,{"frames":2,"raySamples":8})
        self.assertEqual(plan["hairOpticsProfile"],"strand-response-v1")
        self.assertEqual(replay["hairOpticsProfile"],"strand-response-v1")
        # Prior frozen receipts and in-flight captures do not acquire a new
        # exposure profile on continuation.
        record.pop("subjectLightScale");record.pop("hairOpticsProfile")
        replay,plan=remote_cycles.clip_plan(record,{"frames":2,"raySamples":8})
        self.assertNotIn("subjectLightScale",plan);self.assertNotIn("hairOpticsProfile",plan)
        self.assertNotIn("subjectLightScale",replay)
if __name__=="__main__":unittest.main()
