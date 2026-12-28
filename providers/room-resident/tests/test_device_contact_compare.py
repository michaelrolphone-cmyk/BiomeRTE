"""Pairing checks with constructed receipt metadata only, no physical results."""
import unittest

from benchmarks import device_contact_compare as replay


def row(case, device, binary):
    fixture, index = replay.fixture(case)
    proof = dict(device=device, attempts=3, fallbacks=0, faults=0, rollbacks=0,
                 portableIntervals=int(device == "portable"), deviceIntervals=int(device == "cuda"))
    stats = dict(proof, precision="binary64", kernelMs=2, boundaryMs=3, setupMs=0.5, peakBufferBytes=512,
                 callBytes=48, replyBytes=32)
    profile = dict(stats=stats, kernels=[dict(phase="skinPairs", deviceMs=1, hostInclusiveMs=0.5)])
    report = dict(packetSha256="d"*64, stateSha256="e"*64, sensorySha256="f"*64,
                  wallMs=5, acceptedSeconds=1/240, profile=profile)
    if case == "quilt":
        report.update(seq=8, rejected=True, acceptedSeconds=0, shapes=10, device=proof,
                      results=[dict(free=False, errors={"p": 0})])
    else:
        report.update(frame=index, numerical=proof, handleCount=1, reference={"handles": [{}]},
                      nodes=[{"skin": 4}], **dict.fromkeys(replay.ERROR_LIMITS, 0),
                      computeMs=4, packetDecodeMs=2, assetSerializationMs=1, sessionInitMs=3,
                      independentVerificationMs=0.5, commitMs=0.4)
    return dict(fixture=fixture, case=index, binary=binary*64, driver="driver",
                native_source_sha256=binary*64, gpu_sha256="1"*64, fixture_sha256="2"*64,
                node_wall_s=.014, trial_wall_s=.04, report=report,
                peak=dict(samples=2, util=41, vram=1024, cuda_rss=2048, node_rss=2048))


def arms(case):
    return row(case, "portable", "a"), row(case, "cuda", "b"), row(case, "cuda", "c")


class Compare(unittest.TestCase):
    def test_full_update_and_nested_phases(self):
        c, b, a = arms("2")
        c["report"]["wallMs"] = 30
        b["report"]["wallMs"] = 10
        r = replay.compare("2", c, b, a)
        self.assertEqual((r["wallSpeedupVsCpu"], r["wallSpeedupVsCuda"]), (6, 2))
        self.assertAlmostEqual(r["candidate"]["updateMs"], 5.9)
        self.assertNotIn("reference", r["candidate"])
        self.assertNotIn("nodes", r["candidate"])
        self.assertEqual(r["candidate"]["nodeMemberships"], 4)
        self.assertEqual(r["candidate"]["phases"][0]["deviceMs"], 1)

    def test_rejected_quilt_timed_but_never_counts_as_advancement(self):
        r = replay.compare("quilt", *arms("quilt"))
        self.assertTrue(r["candidate"]["rejected"])
        self.assertNotIn("wallSpeedupVsCuda", r)

    def test_physical_drift_or_wrong_arm_cannot_pass(self):
        for key, value in (("packetSha256", "c"*64), ("sensorySha256", "d"*64),
                           ("stateSha256", "f"*64), ("workErrorJ", 1e-7), ("profile", None),
                           ("handleCount", 0), ("wallMs", float("nan")), ("acceptedSeconds", 0)):
            with self.subTest(key=key):
                c, b, a = arms("2")
                a["report"][key] = value
                with self.assertRaises(ValueError):
                    replay.compare("2", c, b, a)
        for key in ("driver", "gpu_sha256", "fixture_sha256"):
            c, b, a = arms("2")
            a[key] = "9"*64
            with self.assertRaises(ValueError):
                replay.compare("2", c, b, a)
        c, b, a = arms("2")
        a["report"]["numerical"]["fallbacks"] = 1
        with self.assertRaises(ValueError):
            replay.compare("2", c, b, a)
        with self.assertRaisesRegex(ValueError, "release"):
            replay.compare("4", *arms("4"))


if __name__ == "__main__":
    unittest.main()
