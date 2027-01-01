import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile,json
import quinn_burst_watcher as w
class Watcher(unittest.TestCase):
 def test_real_queue_admission(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d); (p/'quinn-config').mkdir(); path=p/'run';path.mkdir()
   mode={'enabled':True,'lease':123,'burst':'a'*32,'model':'qwen3.5-9b','threshold':30}
   (p/'quinn-config/study-burst-mode.json').write_text(json.dumps(mode))
   def write(state): (path/'vast-lease.json').write_text(json.dumps({'id':123,'state':'active','computeState':state}))
   with patch.object(w.vast,'shared_stop_fact',return_value=None), patch.object(w,'queued_count',return_value=29),patch.object(w,'reconcile') as rec:
    write('stopped')
    self.assertEqual(w.pulse(p,path),'stopped');rec.assert_not_called()
   with patch.object(w.vast,'shared_stop_fact',return_value=None), patch.object(w,'queued_count',return_value=30),patch.object(w,'activity',return_value=False),patch.object(w,'reconcile',return_value='starting') as rec:
    self.assertEqual(w.pulse(p,path),'starting');rec.assert_called_once()
   write('running'); ready=p/'quinn-config/study-burst.json';ready.write_text('{}')
   def verify(*args):
    self.assertFalse(ready.exists());return 'stopping'
   with patch.object(w.vast,'shared_stop_fact',return_value=None),patch.object(w,'queued_count',return_value=0),patch.object(w,'activity',return_value=False),patch.object(w,'close_tunnel'),patch.object(w,'reconcile',side_effect=verify):
    self.assertEqual(w.pulse(p,path),'stopping')
 def test_disabled_is_dormant_until_terminal(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d); path=p/'run'; path.mkdir()
   with patch.object(w,'pulse',side_effect=['disabled','disabled','terminal']) as pulse,patch.object(w.time,'sleep'):
    w.run(p,path)
    self.assertEqual(pulse.call_count,3)
if __name__=='__main__':unittest.main()
