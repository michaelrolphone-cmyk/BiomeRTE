"""Optional check with the enrolled model and no image renderer, phone or model server."""
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import appearance
import brain
import server


@unittest.skipUnless(os.environ.get('PORTRAIT_PACK'), 'requires installed portrait pack')
class NoCamera(unittest.TestCase):
    def test_fresh_prompt_during_camera_outage(self):
        pack = Path(os.environ['PORTRAIT_PACK']).resolve()
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            models = data/'models'
            models.mkdir()
            for f in ('portrait.gz', 'portrait.sha256', 'silk.sha256'):
                (models/f).symlink_to(pack.with_name(f))
            service = server.Resident(data)
            self.assertTrue(service.silk)
            service.sensing = True
            w = service.world
            t = threading.Thread(target=appearance.standby, args=(service,), daemon=True)
            t.start()
            start = time.monotonic()
            try:
                while time.monotonic() - start < 85:
                    now = time.time()
                    w.tick(now)
                    with w.lock:
                        if getattr(w, 'fit_samples', 0) >= 5 and w.fit.fresh(w.s, now):
                            break
                    time.sleep(.05)
                else:
                    self.fail('No fresh geometry samples while camera stopped')
                with patch.object(brain, '_complete', return_value={'action':'wait'}):
                    brain._infer({}, {}, '', {}, 'decision', service)
                with w.lock:
                    d = appearance.diagnostics(w, time.time())
                self.assertEqual(d['source'], 'standby')
                self.assertIsNone(w.frame_seen)
                count = service.brain['appearance']
                self.assertEqual((count['measuredFit'], count['measuredHair']), (1, 1))
                print('Camera offline, live cloth and hair',d['fitSamples'],d['hairSamples'],
                      'elapsed',round(time.monotonic()-start,2), flush=True)
            finally:
                service.stop.set()
                t.join(6)
                self.assertFalse(t.is_alive())
                w.db.close()


if __name__ == '__main__':
    unittest.main()
