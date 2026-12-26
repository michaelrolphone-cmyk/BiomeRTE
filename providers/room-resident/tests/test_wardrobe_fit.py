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
        for invalid in (0,-1,math.inf,math.nan,True,10**400):
            with self.assertRaises(ValueError):wardrobe_fit.change("Pink",{},"top",invalid)
        self.assertEqual(wardrobe_fit.change("Pink",{},"top",3.5)["top"]["Pink"],3.5)
        self.assertEqual(wardrobe_fit.change("Pink",{},"top",.12)["top"]["Pink"],.12)
        for extreme in (1e38,1e-100,1e300):self.assertEqual(wardrobe_fit.change("Pink",{},"top",extreme)["top"]["Pink"],extreme)
        with self.assertRaises(ValueError):wardrobe_fit.change("Swim",{},"top",1.2)
        data=wardrobe_fit.change("Pink",{},"outfit",1e300)
        with self.assertRaises(ValueError):wardrobe_fit.change("Custom~Pink~Short",data,"top",1e100)
        self.assertEqual(wardrobe_fit.change("Custom~Pink~Pink",{},"outfit",1.4)["whole"],{"Pink":1.4})
    def test_axis_default_persistence_and_restore(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"room.sqlite";w=World(p,0,silk=True)
            first=performance.custom_outfit("OatmealSweaterJeans","LagoonCropSkirt")
            second=performance.custom_outfit("OatmealSweaterJeans","CitrusTankShorts")
            w.style({"action":"assist_items","top":"OatmealSweaterJeans","bottom":"LagoonCropSkirt"},1)
            for axis,value in (("uniform",1.1),("width",.7),("length",1.35),("depth",.85)):
                w.style({"action":"fit_scale","scope":"top","axis":axis,"scale":value},1)
            w.style({"action":"fit_default","scope":"top","operation":"save"},1)
            f=w.snapshot(1)["wardrobeFit"]
            self.assertEqual(f["savedDefaults"]["top"],dict(uniform=1.1,width=.7,length=1.35,depth=.85))
            w.style({"action":"fit_scale","scope":"top","axis":"width","scale":1.},1)
            self.assertEqual(w.snapshot(1)["wardrobeFit"]["dimensions"]["top"]["width"],1.)
            w.style({"action":"fit_scale","scope":"outfit","axis":"depth","scale":.9},1)
            f=w.snapshot(1)["wardrobeFit"];self.assertAlmostEqual(f["effectiveDimensions"]["top"]["depth"],1.1*.85*.9)
            w.style({"action":"fit_default","scope":"top","operation":"restore"},1)
            self.assertEqual(w.snapshot(1)["wardrobeFit"]["dimensions"]["top"]["width"],.7)
            frozen=camera_roll.exposure(w.snapshot(1),{"action":"photo"},"fixture",[])
            w.style({"action":"assist_items","top":"OatmealSweaterJeans","bottom":"CitrusTankShorts"},1)
            f=w.snapshot(1)["wardrobeFit"];self.assertEqual(f["outfit"],second)
            self.assertEqual(f["dimensions"]["top"]["length"],1.35)
            self.assertEqual(f["dimensions"]["outfit"]["depth"],1.)
            w.db.close();w=World(p,2,silk=True);self.addCleanup(w.db.close)
            self.assertEqual(w.snapshot(2)["wardrobeFit"]["savedDefaults"]["top"]["width"],.7)
            w.style({"action":"fit_scale","scope":"top","axis":"length","scale":1.5},2)
            self.assertEqual(w.snapshot(2)["wardrobeFit"]["savedDefaults"]["top"]["length"],1.35)
            w.style({"action":"assist_items","top":"OatmealSweaterJeans","bottom":"LagoonCropSkirt"},2)
            self.assertEqual(w.snapshot(2)["wardrobeFit"]["dimensions"]["top"]["length"],1.5)
            w.style({"action":"assist_outfit","target":"Pink"},2)
            w.style({"action":"assist_items","top":"OatmealSweaterJeans","bottom":"LagoonCropSkirt"},2)
            self.assertEqual(w.snapshot(2)["wardrobeFit"]["dimensions"]["top"]["length"],1.35)
            self.assertEqual(frozen["state"]["wardrobeFitScales"]["wholeAxes"][first]["depth"],.9)
            self.assertEqual(frozen["state"]["wardrobeFitScales"]["defaults"]["top"]["OatmealSweaterJeans"]["length"],1.35)
            with self.assertRaises(ValueError):w.style({"action":"fit_default","scope":"outfit","operation":"save"},2)
            w.style({"action":"assist_outfit","target":"EclipseGymLeotard"},2)
            w.style({"action":"fit_scale","scope":"outfit","axis":"length","scale":1.2},2)
            w.style({"action":"fit_default","scope":"outfit","operation":"save"},2)
            self.assertEqual(w.snapshot(2)["wardrobeFit"]["savedDefaults"]["outfit"]["length"],1.2)

    def test_completed_native_change_restores_saved_default(self):
        from world import reduce_motion
        s={"outfit":"Pink","posture":"standing","wardrobeFitScales":{"defaults":{"top":{"Ivory":{"uniform":1.3,"width":.8,"length":1.2,"depth":1.}}},"top":{"Ivory":1.7}}}
        s["activity"]={"action":"change","target":"Ivory","phases":[{}],"endState":{"outfit":"Ivory"}}
        reduce_motion(s,1)
        self.assertEqual(wardrobe_fit.current(s["outfit"],s["wardrobeFitScales"])["top"],1.3)

    def test_body_anchor_persists_and_freezes_with_fit_values(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"room.sqlite";w=World(p,0,silk=True)
            w.style({"action":"assist_outfit","target":"Pink"},1)
            w.style({"action":"fit_scale","scope":"top","scale":.45},1)
            before=w.snapshot(1)["wardrobeFit"]
            self.assertTrue(before["bodyAnchoring"])
            w.style({"action":"fit_anchor","enabled":False},1)
            off=w.snapshot(1)["wardrobeFit"];self.assertFalse(off["bodyAnchoring"]);self.assertEqual(off["top"],.45)
            frozen=camera_roll.exposure(w.snapshot(1),{"action":"photo"},"fixture",[])
            self.assertFalse(frozen["state"]["wardrobeFitScales"]["bodyAnchoring"])
            w.db.close();w=World(p,2,silk=True);self.addCleanup(w.db.close)
            self.assertFalse(w.snapshot(2)["wardrobeFit"]["bodyAnchoring"])
            w.style({"action":"fit_anchor","enabled":True},2)
            self.assertTrue(w.snapshot(2)["wardrobeFit"]["bodyAnchoring"])
            self.assertEqual(w.snapshot(2)["wardrobeFit"]["top"],.45)
            self.assertFalse(frozen["state"]["wardrobeFitScales"]["bodyAnchoring"])
            with self.assertRaises(ValueError):w.style({"action":"fit_anchor","enabled":1},2)
