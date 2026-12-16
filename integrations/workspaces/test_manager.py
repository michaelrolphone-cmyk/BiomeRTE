import importlib.util,json,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import manager as m
class WorkspaceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.patch=patch.object(m,'ROOT',Path(self.tmp.name));self.patch.start()
 def tearDown(self):self.patch.stop();self.tmp.cleanup()
 def test_template_revision_immutable(self):
  t={'name':'test','version':'1','base':'debian:bookworm-slim','platform':'linux/arm64','dockerfile':'FROM ${BASE}','probe':'true'}
  a=m.template_publish({'template':t});self.assertEqual(a,m.template_publish({'template':t}))
  with self.assertRaises(ValueError):m.template_publish({'template':dict(t,probe='false')})
 def test_stale_writer_rejected(self):
  w={'state':'active','holder':'new-agent','generation':4}
  for a in ({'holder':'old-agent','generation':3},{'holder':'new-agent','generation':3}):
   with self.assertRaises(ValueError):m.fence(w,a)
  m.fence(w,{'holder':'new-agent','generation':4})
 def test_file_access_follows_only_source_tree_links_for_source_files(self):
  source=m.ROOT/'source'
  root_alias=m.ROOT/'workspace-link'
  root_alias.symlink_to(m.ROOT, target_is_directory=True)
  (source/'.git').mkdir(parents=True)
  (source/'data').mkdir()
  (source/'allowed').symlink_to('data')
  (source/'hidden').symlink_to('.git')
  (source/'outside').symlink_to('..')
  def write(path):
   return subprocess.run([sys.executable,'-c',m.FILE_ACCESS_PROGRAM,str(root_alias),path,'file.write'],
                         input=b'dGVzdA==',capture_output=True)
  self.assertEqual(write('source/allowed/new').returncode,0)
  self.assertEqual((source/'data/new').read_bytes(),b'test')
  for path in ['source/hidden/config','source/outside/elsewhere']:
   with self.subTest(path=path):self.assertNotEqual(write(path).returncode,0)
  self.assertFalse((source/'.git/config').exists())
  self.assertFalse((m.ROOT/'elsewhere').exists())
 def test_unresolved_effect_blocks_writer(self):
  with self.assertRaises(RuntimeError):m.fence({'state':'active','holder':'a','generation':1,'active_operation':'uncertain'},{'holder':'a','generation':1})
 def test_ready_template_reuses_without_build(self):
  t={'name':'test','version':'1','base':'debian:bookworm-slim','platform':'linux/arm64','dockerfile':'FROM ${BASE}','probe':'true'}
  t=m.template_publish({'template':t});m.save(m.ROOT/'images'/t['revision']/'state.json',{'state':'ready','image':'sha256:test'})
  with patch.object(m,'exists',return_value=True),patch.object(m,'docker') as d:
   self.assertTrue(m.ensure_image({'template':'test@1'})['reused']);d.assert_not_called()
 def test_corrupt_snapshot_never_restored(self):
  p=m.ROOT/'bad';p.write_bytes(b'corrupt')
  with patch.object(m,'docker') as d:
   with self.assertRaises(RuntimeError):m.restore({'checkpoint':{'volume_archive':{'file':str(p),'sha256':'bad'}}})
   d.assert_not_called()
 def test_completed_run_cleanup_and_active_run_preserved(self):
  w={'id':'ws-test','run_id':'run1','state':'suspended','auto_suspend':True};m.persist(w)
  with patch.object(m,'run_state',return_value={'state':'completed','children':[]}),patch.object(m,'dispose') as dispose:
   m.monitor_once();dispose.assert_called_once()
  with patch.object(m,'run_state',return_value={'state':'running','tokens':[]}),patch.object(m,'dispose') as dispose:
   m.monitor_once();dispose.assert_not_called()
 def test_waiting_run_suspends_only_quiescent(self):
  w={'id':'ws-test','run_id':'run1','state':'active','auto_suspend':True};m.persist(w)
  with patch.object(m,'run_state',return_value={'id':'run1','state':'running','tokens':[{'wait':'human'}]}),patch.object(m,'gateway') as gateway,patch.object(m,'checkpoint') as cp:
   gateway.return_value.invoke.return_value=[{'id':'human','kind':'human'}]
   m.monitor_once();cp.assert_called_once();cp.reset_mock();w['active_operation']='build';m.persist(w);m.monitor_once();cp.assert_not_called()
 def test_delegated_agent_workspace_is_not_suspended(self):
  w={'id':'ws-test','run_id':'run1','state':'active','auto_suspend':True};m.persist(w)
  with patch.object(m,'run_state',return_value={'id':'run1','state':'running','tokens':[{'wait':'agent'}]}),patch.object(m,'gateway') as gateway,patch.object(m,'checkpoint') as cp:
   gateway.return_value.invoke.return_value=[{'id':'agent','kind':'delegate'}]
   m.monitor_once();cp.assert_not_called()
 def test_active_child_prevents_parent_cleanup(self):
  w={'id':'ws-test','run_id':'parent','state':'active','active_operation':'build','auto_suspend':True};m.persist(w)
  with patch.object(m,'run_state',side_effect=[{'state':'completed','children':['child']},{'state':'running'}]),patch.object(m,'docker') as docker,patch.object(m,'dispose') as dispose:
   m.monitor_once();docker.assert_not_called();dispose.assert_not_called()
 def test_identifiers_cannot_escape_storage(self):
  for x in ('../../x','/tmp/x','a/b',''):
   with self.assertRaises(ValueError):m.identifier(x)
if __name__=='__main__':unittest.main()
