import tempfile,unittest,math
from pathlib import Path
import wardrobe_fit,performance,camera_roll
from world import World

class FitScale(unittest.TestCase):
    def test_persistent_per_article_and_whole_size_frozen_in_capture(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"room.sqlite";w=World(p,0,silk=True)
            w.style({"action":"assist_outfit","target":"HarborTankJeans"},1)
            w.style({"action":"fit_scale","scope":"top","scale":1.2},1)
            self.assertEqual(w.snapshot(1)["wardrobeFit"]["top"],1.2)
            self.assertEqual(w.snapshot(1)["wardrobeFit"]["bottom"],1.)
            w.style({"action":"assist_items","top":"HarborTankJeans","bottom":"LagoonCropSkirt"},1)
            self.assertEqual(w.snapshot(1)["wardrobeFit"]["top"],1.2)
            w.style({"action":"fit_scale","scope":"bottom","scale":.9},1)
            self.assertEqual(w.snapshot(1)["wardrobeFit"]["bottom"],.9)
            frozen=camera_roll.exposure(w.snapshot(1),{"action":"photo"},"fixture",[])
            w.style({"action":"fit_scale","scope":"outfit","scale":1.4},1)
            self.assertEqual(frozen["state"]["wardrobeFitScales"]["top"]["HarborTankJeans"],1.2)
            self.assertEqual(frozen["state"]["wardrobeFitScales"]["bottom"]["LagoonCropSkirt"],.9)
            self.assertEqual(w.snapshot(1)["wardrobeFit"]["whole"],1.4)
            w.db.close();w=World(p,2,silk=True);self.addCleanup(w.db.close)
            f=w.snapshot(2)["wardrobeFit"]
            self.assertEqual((f["top"],f["bottom"],f["whole"]),(1.2,.9,1.4))
            self.assertAlmostEqual(f["effectiveTop"],1.68)
            self.assertAlmostEqual(f["effectiveBottom"],1.26)
            scaled_capture=camera_roll.exposure(w.snapshot(2),{"action":"photo"},"fixture",[])
            mixed=performance.custom_outfit("HarborTankJeans","LagoonCropSkirt")
            self.assertEqual(scaled_capture["state"]["wardrobeFitScales"]["whole"][mixed],1.4)
            w.style({"action":"assist_items","top":"HarborTankJeans","bottom":"CitrusTankShorts"},2)
            other=w.snapshot(2)["wardrobeFit"]
            self.assertEqual((other["top"],other["whole"],other["effectiveTop"]),(1.2,1.,1.2))
            w.style({"action":"fit_scale","scope":"outfit","scale":1.1},2)
            w.style({"action":"assist_items","top":"HarborTankJeans","bottom":"LagoonCropSkirt"},2)
            self.assertEqual(w.snapshot(2)["wardrobeFit"]["whole"],1.4)
            w.style({"action":"fit_scale","scope":"outfit","scale":1.},2)
            reset=w.snapshot(2)["wardrobeFit"]
            self.assertEqual((reset["top"],reset["bottom"],reset["whole"]),(1.2,.9,1.))
            self.assertEqual(scaled_capture["state"]["wardrobeFitScales"]["whole"][mixed],1.4)
            w.style({"action":"assist_items","top":"HarborTankJeans","bottom":"CitrusTankShorts"},2)
            self.assertEqual(w.snapshot(2)["wardrobeFit"]["whole"],1.1)
            w.style({"action":"assist_outfit","target":"EclipseGymLeotard"},2)
            w.style({"action":"fit_scale","scope":"outfit","scale":.85},2)
            self.assertEqual(w.snapshot(2)["wardrobeFit"]["whole"],.85)
            self.assertIsNone(w.snapshot(2)["wardrobeFit"]["top"])
    def test_explicit_displayed_garment_survives_current_change(self):
        with tempfile.TemporaryDirectory() as d:
            w=World(Path(d)/'room.sqlite',0,silk=True);self.addCleanup(w.db.close)
            w.style({'action':'assist_outfit','target':'Pink'},1)
            w.style({'action':'fit_scale','scope':'top','scale':1.25,'outfit':'HarborTankJeans'},1)
            self.assertEqual(w.snapshot(1)['wardrobeFit']['top'],1.)
            w.style({'action':'assist_outfit','target':'HarborTankJeans'},1)
            self.assertEqual(w.snapshot(1)['wardrobeFit']['top'],1.25)
    def test_only_invalid_numeric_or_absent_layer_rejected(self):
        for invalid in (0,-1,math.inf,math.nan,True,10**400,1e38,1e-100):
            with self.assertRaises(ValueError):wardrobe_fit.change("Pink",{},"top",invalid)
        self.assertEqual(wardrobe_fit.change("Pink",{},"top",3.5)["top"]["Pink"],3.5)
        self.assertEqual(wardrobe_fit.change("Pink",{},"top",.12)["top"]["Pink"],.12)
        with self.assertRaises(ValueError):wardrobe_fit.change("Swim",{},"top",1.2)
        data=wardrobe_fit.change("Pink",{},"outfit",1e25)
        with self.assertRaises(ValueError):wardrobe_fit.change("Custom~Pink~Short",data,"top",1e10)
        self.assertEqual(wardrobe_fit.change("Custom~Pink~Pink",{},"outfit",1.4)["whole"],{"Pink":1.4})
