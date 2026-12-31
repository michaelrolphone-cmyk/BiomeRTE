import unittest
from unittest.mock import patch
import mflux_cuda_runtime as runtime

class CUDAConvCapacity(unittest.TestCase):
    def test_actual_25_shape_budget_and_repeated_samples(self):
        shapes=[(16*i,768) for i in range(1,26)]
        report=runtime.descriptor_budget(shapes*20)
        self.assertEqual(report['trainingShapes'],25)
        self.assertEqual(report['descriptorOccurrenceBound'],675)
        self.assertEqual(report['recommendedCapacity'],1024)
        env={}
        self.assertEqual(runtime.set_capacity(report,env)['capacity'],1024)
        self.assertEqual(env[runtime.ENV_NAME],'1024')
    def test_preview_budget_and_higher_explicit_value(self):
        report=runtime.descriptor_budget([(576,1024)]*10,[(768,768),(576,1024)])
        self.assertEqual(report['descriptorOccurrenceBound'],97)
        self.assertEqual(report['recommendedCapacity'],128)
        env={runtime.ENV_NAME:'2048'}
        self.assertEqual(runtime.set_capacity(report,env)['capacity'],2048)
        self.assertNotIn('MLX_ENABLE_CACHE_THRASHING_CHECK',env)
        with self.assertRaises(ValueError):runtime.set_capacity(report,{runtime.ENV_NAME:'invalid'})
    def test_metal_path_is_noop_without_importing_mflux(self):
        with patch.object(runtime,'cuda_backend',return_value=False):
            self.assertIsNone(runtime.configure(None,None,None))

    def test_runner_configures_before_native_entrypoint(self):
        import os,sys,tempfile
        from types import SimpleNamespace
        import mflux_checkpoint_runner as runner
        seen=[]
        class TrainingState:
            def save(self,*args):pass
        fake_modules={
            'mflux.models.common.training.state.training_state':SimpleNamespace(TrainingState=TrainingState),
            'mflux_warm_start':SimpleNamespace(run_training=lambda **kwargs:seen.append(os.environ[runtime.ENV_NAME]))
        }
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules,fake_modules), patch.dict(os.environ,{},clear=False):
            def configure(*args):os.environ[runtime.ENV_NAME]='1024';seen.append('configured')
            with patch.object(runtime,'configure',side_effect=configure), patch.object(sys,'argv',['runner','--root',tmp,'--config','fixture.json']):
                runner.main()
        self.assertEqual(seen,['configured','1024'])


    def test_resolver_is_separate_and_fresh_process_inherits_capacity(self):
        import json,os,sys,tempfile
        from pathlib import Path
        from types import SimpleNamespace
        report=runtime.descriptor_budget([(16*i,768) for i in range(1,26)])
        with tempfile.TemporaryDirectory() as tmp,patch.object(runtime,'cuda_backend',return_value=True),patch.dict(os.environ,{},clear=True):
            with patch.object(runtime.subprocess,'run',return_value=SimpleNamespace(stdout=json.dumps(report))) as resolve,patch.object(runtime.os,'execve') as launch:
                runtime.configure(None,'fixture.zip',tmp)
                resolve.assert_called_once()
                self.assertIn('--resolve',resolve.call_args.args[0])
                self.assertIn('--resume',resolve.call_args.args[0])
                executable,argv,env=launch.call_args.args
                self.assertEqual(executable,sys.executable)
                self.assertEqual(env[runtime.ENV_NAME],'1024')
                self.assertNotIn(runtime.ENV_NAME,os.environ)
                receipt=json.loads((Path(tmp)/'cuda-conv-cache.json').read_text())
                self.assertEqual(receipt['launchEnvironment'],'inherited before process startup')
                with patch.dict(os.environ,env,clear=True):
                    self.assertEqual(runtime.configure(None,'fixture.zip',tmp)['capacity'],1024)
                    self.assertEqual(resolve.call_count,1);self.assertEqual(launch.call_count,1)
                    os.environ[runtime.ENV_NAME]='128'
                    with self.assertRaises(RuntimeError):runtime.configure(None,'fixture.zip',tmp)
    def test_higher_explicit_capacity_preserved_in_exec_environment(self):
        import json,os,tempfile
        from types import SimpleNamespace
        report=runtime.descriptor_budget([(768,768)])
        with tempfile.TemporaryDirectory() as tmp,patch.object(runtime,'cuda_backend',return_value=True),patch.dict(os.environ,{runtime.ENV_NAME:'2048'},clear=True):
            with patch.object(runtime.subprocess,'run',return_value=SimpleNamespace(stdout=json.dumps(report))),patch.object(runtime.os,'execve') as launch:
                runtime.configure('fixture.json',None,tmp)
                self.assertEqual(launch.call_args.args[2][runtime.ENV_NAME],'2048')


    def test_real_exec_restarts_with_capacity_already_in_environment(self):
        import os,subprocess,sys,tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);fixture=root/'fixture.py'
            fixture.write_text("""import os,sys,json
startup=os.environ.get('MLX_CUDA_CONV_CACHE_SIZE')
sys.path.insert(0,sys.argv[1])
import mflux_cuda_runtime as runtime
from types import SimpleNamespace
runtime.cuda_backend=lambda:True
runtime.subprocess.run=lambda *a,**k:SimpleNamespace(stdout=json.dumps(runtime.descriptor_budget([(16*i,768) for i in range(1,26)])))
result=runtime.configure(None,'fixture.zip',sys.argv[2])
assert startup=='1024',startup
assert result['capacity']==1024
print('capacity inherited at interpreter entry')
""")
            env=os.environ.copy()
            env.pop(runtime.ENV_NAME,None);env.pop(runtime.PREPARED_ENV,None)
            child=subprocess.run([sys.executable,'-B',str(fixture),str(Path(runtime.__file__).parent),tmp],env=env,capture_output=True,text=True,timeout=20)
            self.assertEqual(child.returncode,0,child.stderr+child.stdout)
            self.assertIn('capacity inherited at interpreter entry',child.stdout)

class CUDAGraphRuntime(unittest.TestCase):
    def test_graph_policy_is_inherited_before_actual_interpreter_entry(self):
        import os,subprocess,sys,tempfile,json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);fixture=root/'fixture.py';policy=root/'runtime-policy.json'
            policy.write_text(json.dumps(dict(cuda_graph_cache_size=1024)))
            fixture.write_text("""import os,sys,json
startup=os.environ.get('MLX_CUDA_GRAPH_CACHE_SIZE')
sys.path.insert(0,sys.argv[1])
import mflux_cuda_runtime as runtime
from types import SimpleNamespace
runtime.cuda_backend=lambda:True
runtime.subprocess.run=lambda *a,**k:SimpleNamespace(stdout=json.dumps(runtime.descriptor_budget([(16*i,768) for i in range(1,26)])))
result=runtime.configure(None,'fixture.zip',sys.argv[2],sys.argv[3])
assert startup=='1024',startup
assert result['graphCacheCapacity']==1024
assert result['graphCaptureEnvironment'] is None
assert 'MLX_ENABLE_CACHE_THRASHING_CHECK' not in os.environ
print('graph cache inherited at interpreter entry')
""")
            env=os.environ.copy()
            for name in (runtime.ENV_NAME,runtime.PREPARED_ENV,runtime.GRAPH_ENV,runtime.GRAPH_ENABLE_ENV,'MLX_ENABLE_CACHE_THRASHING_CHECK'):env.pop(name,None)
            child=subprocess.run([sys.executable,'-B',str(fixture),str(Path(runtime.__file__).parent),tmp,str(policy)],env=env,capture_output=True,text=True,timeout=20)
            self.assertEqual(child.returncode,0,child.stderr+child.stdout)
            self.assertIn('graph cache inherited at interpreter entry',child.stdout)

    def test_graph_policy_explicit_and_no_default_guard_change(self):
        from pathlib import Path
        import tempfile,json
        from mflux_training_runtime import validate_policy
        self.assertEqual(runtime.graph_launch(None,{})['graphCacheCapacity'],400)
        self.assertEqual(runtime.graph_launch(None,{runtime.GRAPH_ENV:'2000'})['graphCacheCapacity'],2000)
        with tempfile.TemporaryDirectory() as tmp:
            policy=Path(tmp)/'policy.json';policy.write_text(json.dumps(dict(cuda_graph_cache_size=1024,cuda_graphs=False)))
            env={};facts=runtime.graph_launch(policy,env)
            self.assertEqual(facts['graphCacheCapacity'],1024);self.assertEqual(env[runtime.GRAPH_ENABLE_ENV],'0')
            self.assertNotIn('MLX_ENABLE_CACHE_THRASHING_CHECK',env)
        with self.assertRaises(ValueError):validate_policy(dict(cuda_graph_cache_size=0))
        with self.assertRaises(ValueError):validate_policy(dict(cuda_graphs="false"))
