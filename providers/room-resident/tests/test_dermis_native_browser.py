import unittest
import test_observer_face_browser
class OwnerDermisBrowser(unittest.TestCase):
    run_browser_fixture=test_observer_face_browser.ObserverFaceBrowser.run_browser_fixture
    def test_native_dermis_load_and_inspection(self):
        print("DERMIS RESULTS",self.run_browser_fixture("dermis-native-browser.mjs"))

    def test_refined_face_tissue_and_recovery(self):
        print('FACE RESULTS',self.run_browser_fixture('face-dermis-native-browser.mjs'))
