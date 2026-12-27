import unittest
import test_observer_face_browser
class OwnerShadowBrowser(unittest.TestCase):
    run_browser_fixture=test_observer_face_browser.ObserverFaceBrowser.run_browser_fixture
    def test_owner_room_shadows(self):
        result=self.run_browser_fixture('observer-shadow-browser.mjs')
        print('SHADOW RESULTS',result['results'])
if __name__=='__main__':
    unittest.main()
