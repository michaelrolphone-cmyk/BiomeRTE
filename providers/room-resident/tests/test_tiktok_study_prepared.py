import tempfile,unittest
from pathlib import Path
from tiktok_study_prepared import PreparedStore

class PreparedTest(unittest.TestCase):
    def test_private_atomic_order_and_restart_cleanup(self):
        with tempfile.TemporaryDirectory() as t:
            a=PreparedStore(t)
            one=a.put("@test","posts",dict(key="one",frames=["data:image/jpeg;base64,AAAA"],ocrSamples=[],audio={"status":"unavailable"}),(b"cover",.01))
            two=a.put("@test","posts",dict(key="two",frames=["data:image/jpeg;base64,BBBB"]),None)
            a.set_coverage("@test","posts","complete",{"one","two"})
            b=PreparedStore(t)
            self.assertEqual(["one","two"],[m["key"] for m in b.records("@test","posts")])
            item,identity=b.load(one);self.assertEqual("one",item["key"]);self.assertEqual((b"cover",.01),identity)
            self.assertEqual(0o700,(Path(t)/"tiktok-study-prepared").stat().st_mode & 0o777)
            for f in (Path(t)/"tiktok-study-prepared").iterdir():self.assertEqual(0o600,f.stat().st_mode & 0o777)
            self.assertRaises(ValueError,b.put,"@test","posts",dict(key="bad",_audioCapture=b"raw"),None)
            b.remove(one);self.assertEqual(["two"],[m["key"] for m in b.records()])
            b.remove_handle("@test");self.assertFalse(b.records());self.assertIsNone(b.coverage("@test","posts"))

    def test_prepare_ocr_is_reused_and_keeps_only_selected_source(self):
        from unittest.mock import patch
        from tiktok_study_notes import prepare_visual_ocr
        item={"key":"one","frames":["data:image/jpeg;base64,AAAA","data:image/jpeg;base64,BBBB"],
              "commentFrames":[{"frame":"data:image/jpeg;base64,CCCC"}]}
        with patch("tiktok_study_android._keyframe_text_observations",return_value=[{"first"},{"second"}]) as vision, \
             patch("tiktok_study_notes._comment_ocr",return_value=[{"label":"visible","x":20,"y":30}]) as comments:
            prepare_visual_ocr(item,lambda:None)
            prepare_visual_ocr(item,lambda:None)
        self.assertEqual(vision.call_count,1);self.assertEqual(comments.call_count,1)
        self.assertEqual(item["ocrSamples"],[{"frame":0,"text":["first"]},{"frame":1,"text":["second"]}])
        with tempfile.TemporaryDirectory() as t:
            c=PreparedStore(t);m=c.put("@test","posts",item,None)
            loaded,_=PreparedStore(t).load(m)
            self.assertEqual(loaded["ocrSamples"],item["ocrSamples"])
            self.assertEqual(loaded["commentFrames"][0]["ocrNodes"],item["commentFrames"][0]["ocrNodes"])
