import unittest
import test_observer_face_browser
class WristContinuityBrowser(unittest.TestCase):
    run_browser_fixture=test_observer_face_browser.ObserverFaceBrowser.run_browser_fixture
    def test_wrist_continuity(self):
        result=self.run_browser_fixture('wrist-continuity-browser.mjs')
        print('WRIST RESULTS',result)
if __name__=='__main__':
    unittest.main()
