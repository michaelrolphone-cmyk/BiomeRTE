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
   with patch.object(w.vast,'shared_stop_fact',return_value=None), patch.object(w,'queued_count',return_value=30),patch.object(w,'activity',side_effect=ValueError('no active pipeline')),patch.object(w,'reconcile',return_value='starting') as rec:
    self.assertEqual(w.pulse(p,path),'starting');rec.assert_called_once()
   write('running'); ready=p/'quinn-config/study-burst.json';ready.write_text('{}')
   def verify(*args,**kwargs):
    self.assertFalse(ready.exists());self.assertEqual(json.loads((path/'compute-control.json').read_text())['desired'],'stopped');return 'stopping'
   with patch.object(w.vast,'shared_stop_fact',return_value=None),patch.object(w,'queued_count',return_value=0),patch.object(w,'activity',return_value=False),patch.object(w,'close_tunnel'),patch.object(w,'reconcile',side_effect=verify):
    self.assertEqual(w.pulse(p,path),'stopping')
 def test_final_tail_proof_rechecks_scope(self):
  import sqlite3
  from tiktok_study_prepared import PreparedStore
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/'quinn-config').mkdir();s=PreparedStore(p)
   with sqlite3.connect(p/'room.sqlite') as db:
    db.executescript("CREATE TABLE tiktok_study_items(handle,section,item);CREATE TABLE tiktok_study_requests(handle,added);CREATE TABLE tiktok_study_scans(handle,section,status,finished);")
    db.execute("INSERT INTO tiktok_study_requests VALUES('sample',1)")
   s.put('sample','posts',{'key':'one'},None)
   sections={x:'complete' for x in ('posts','likes','reposts','following')}
   for section in sections:s.set_coverage('sample',section,'complete',['one'] if section=='posts' else [])
   mode={'enabled':True,'threshold':30,'finalBatch':'resume','burst':'a'*32}
   receipt={'schema':1,'handle':'sample','night':'night','nominationAdded':1,'sections':sections,'completedAt':2,'burst':mode['burst']}
   path=p/'quinn-config/study-producer-complete.json'
   path.write_text(json.dumps(receipt));self.assertTrue(w.final_tail_proof(p,mode,1))
   self.assertFalse(w.final_tail_proof(p,{**mode,'burst':'b'*32},1))
   self.assertFalse(w.final_tail_proof(p,mode,2))
   s.set_coverage('sample','posts','complete',['missing'])
   self.assertFalse(w.final_tail_proof(p,mode,1))
 def test_unavailable_is_exact_terminal_coverage_not_private(self):
  import sqlite3
  from tiktok_study_prepared import PreparedStore
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/'quinn-config').mkdir();s=PreparedStore(p)
   with sqlite3.connect(p/'room.sqlite') as db:
    db.executescript("CREATE TABLE tiktok_study_items(handle,section,item);CREATE TABLE tiktok_study_requests(handle,added);CREATE TABLE tiktok_study_scans(handle,section,status,finished);")
    db.execute("INSERT INTO tiktok_study_requests VALUES('sample',1)")
   s.put('sample','reposts',{'key':'one'},None)
   sections=dict(posts='complete',following='complete',likes='unavailable',reposts='complete')
   for section in ('posts','following','reposts'):s.set_coverage('sample',section,'complete',['one'] if section=='reposts' else [])
   mode={'enabled':True,'threshold':30,'finalBatch':'resume','burst':'a'*32}
   receipt={'schema':1,'handle':'sample','night':'night','nominationAdded':1,'sections':sections,'completedAt':2,'burst':mode['burst']}
   (p/'quinn-config/study-producer-complete.json').write_text(json.dumps(receipt))
   self.assertFalse(w.final_tail_proof(p,mode,1))
   s.set_coverage('sample','likes','private',[])
   self.assertFalse(w.final_tail_proof(p,mode,1))
   s.set_coverage('sample','likes','unavailable',[],evidence={'kind':'visible-tab-unavailable','subject':'sample','section':'likes'})
   self.assertTrue(w.final_tail_proof(p,mode,1))
   s.clear_coverage('sample','likes')
   self.assertFalse(w.final_tail_proof(p,mode,1))
   with sqlite3.connect(p/'room.sqlite') as db:db.execute("INSERT INTO tiktok_study_scans VALUES('sample','likes','unavailable',3)")
   self.assertTrue(w.final_tail_proof(p,mode,1))
 def test_running_missing_ready_requalifies_independent_of_activity(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d); (p/'quinn-config').mkdir(); path=p/'run';path.mkdir()
   mode={'enabled':True,'lease':123,'burst':'a'*32,'model':'qwen3.5-9b','threshold':30}
   (p/'quinn-config/study-burst-mode.json').write_text(json.dumps(mode))
   (path/'vast-lease.json').write_text(json.dumps({'id':123,'state':'active','computeState':'running'}))
   with patch.object(w.vast,'shared_stop_fact',return_value=None),patch.object(w,'queued_count',return_value=17),patch.object(w,'ensure_ready',return_value='ready') as ready,patch.object(w,'activity',side_effect=ValueError('no pipeline')):
    self.assertEqual(w.pulse(p,path),'ready')
    ready.assert_called_once()
 def test_transient_qualification_does_not_opt_out(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);mode={'burst':'a','lease':12}
   with patch.object(w,'ensure_ready',side_effect=ConnectionError('private')),patch.object(w.burst,'opt_out') as opt,patch.object(w,'close_tunnel'):
    self.assertEqual(w.qualify(p,p,mode),'connection-delayed')
    opt.assert_not_called()
    self.assertNotIn('private',(p/'quinn-requalification-failure.json').read_text())
 def test_known_failed_qualification_returns_local(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);mode={'burst':'a','lease':12}
   with patch.object(w,'ensure_ready',side_effect=RuntimeError('Retained Quinn service failed without new qualified progress')),patch.object(w.burst,'opt_out') as opt,patch.object(w,'close_tunnel'):
    self.assertEqual(w.qualify(p,p,mode),'service-failed')
    opt.assert_called_once()
 def test_zero_stop_survives_provider_delay_and_new_preparation(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/'quinn-config').mkdir();path=p/'run';path.mkdir()
   mode={'enabled':True,'lease':123,'burst':'a'*32,'model':'qwen3.5-9b','threshold':30}
   (p/'quinn-config/study-burst-mode.json').write_text(json.dumps(mode))
   (path/'vast-lease.json').write_text(json.dumps({'id':123,'state':'active','computeState':'running'}))
   with patch.object(w.vast,'shared_stop_fact',return_value=None),patch.object(w,'queued_count',return_value=0),patch.object(w,'activity',return_value=False),patch.object(w,'close_tunnel'),patch.object(w,'reconcile',side_effect=w.vast.TransientCloudUnavailable('delay')):
    with self.assertRaises(w.vast.TransientCloudUnavailable):w.pulse(p,path)
   self.assertEqual(json.loads((path/'compute-control.json').read_text())['desired'],'stopped')
   with patch.object(w.vast,'shared_stop_fact',return_value=None),patch.object(w,'queued_count',return_value=1),patch.object(w,'activity',return_value=False),patch.object(w,'reconcile',return_value='stopping') as rec,patch.object(w,'ensure_ready') as qualify:
    self.assertEqual(w.pulse(p,path),'stopping')
    rec.assert_called_once();qualify.assert_not_called()
 def test_following_hold_uses_exact_terminal_coverage(self):
  import sqlite3
  from tiktok_study_prepared import PreparedStore
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/'quinn-config').mkdir();s=PreparedStore(p)
   with sqlite3.connect(p/'room.sqlite') as db:
    db.executescript("CREATE TABLE tiktok_study_items(handle,section,item);CREATE TABLE tiktok_study_requests(handle,added);CREATE TABLE tiktok_study_scans(handle,section,status,finished);")
    db.execute("INSERT INTO tiktok_study_requests VALUES('sample',1)")
   m={'enabled':True,'threshold':30,'burst':'a'*32,'sectionBatch':{'handle':'sample','section':'following','burst':'a'*32,'nominationAdded':1,'selectedAt':2}}
   row=s.put('sample','following',{'key':'one'},None)
   self.assertIs(w.section_batch_proof(p,m,1),False)
   s.set_coverage('sample','following','complete',['one','missing'])
   self.assertIs(w.section_batch_proof(p,m,1),False)
   s.set_coverage('sample','following','complete',['one'])
   self.assertIs(w.section_batch_proof(p,m,1),True)
   self.assertFalse(w.retire_section_batch(p,m))
   with sqlite3.connect(p/'room.sqlite') as db:
    db.execute("INSERT INTO tiktok_study_items VALUES('sample','following','one')")
    db.execute("INSERT INTO tiktok_study_scans VALUES('sample','following','complete',3)")
   s.remove(row);s.clear_coverage('sample','following')
   s.put('sample','likes',{'key':'new'},None)
   self.assertIsNone(w.section_batch_proof(p,m,1))
   self.assertTrue(w.retire_section_batch(p,m))
 def test_compaction_without_pipeline_stops_only_after_exact_terminal_custody(self):
  import io,sqlite3
  from tiktok_study_prepared import PreparedStore
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);cfg=p/'quinn-config';cfg.mkdir();store=PreparedStore(p)
   (p/'owner.token').write_text('test')
   mode={'enabled':True,'lease':123,'threshold':30,'burst':'a'*32,'model':'qwen3.5-9b','finalBatch':'resume'}
   (cfg/'study-burst-mode.json').write_text(json.dumps(mode))
   with sqlite3.connect(p/'room.sqlite') as db:
    db.executescript("CREATE TABLE tiktok_study_items(handle,section,item);CREATE TABLE tiktok_study_requests(handle,added);CREATE TABLE tiktok_study_scans(handle,section,status,finished);")
    db.execute("INSERT INTO tiktok_study_requests VALUES('sample',1)")
    db.execute("INSERT INTO tiktok_study_items VALUES('sample','posts','one')")
   sections={x:'complete' for x in ('posts','likes','reposts','following')}
   for section in sections:store.set_coverage('sample',section,'complete',['one'] if section=='posts' else [])
   receipt={'schema':1,'handle':'sample','night':'night','nominationAdded':1,'sections':sections,'completedAt':2,'burst':mode['burst'],'compaction':'active'}
   cp=cfg/'study-producer-complete.json';cp.write_text(json.dumps(receipt))
   def state(*a,**k):return io.BytesIO(json.dumps({'sleep':{'tiktokStudy':{'phase':'compacting'}}}).encode())
   with patch.object(w.urllib.request,'urlopen',side_effect=state),patch.object(w.burst,'_ready',return_value=True),patch.object(w,'_api',return_value=[{'is_processing':False}]):
    self.assertFalse(w.activity(p))
    self.assertFalse(w.final_tail_proof(p,mode,0))
    with patch.object(w,'_api',return_value=[{'is_processing':True}]):
     with self.assertRaises(ValueError):w.activity(p)
    cp.write_text(json.dumps({**receipt,'burst':'b'*32}))
    with self.assertRaises(ValueError):w.activity(p)
    cp.write_text(json.dumps(receipt));store.put('sample','posts',{'key':'new'},None)
    with self.assertRaises(ValueError):w.activity(p)
 def test_disabled_is_dormant_until_terminal(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d); path=p/'run'; path.mkdir()
   with patch.object(w,'pulse',side_effect=['disabled','disabled','terminal']) as pulse,patch.object(w.time,'sleep'):
    w.run(p,path)
    self.assertEqual(pulse.call_count,3)
if __name__=='__main__':unittest.main()
