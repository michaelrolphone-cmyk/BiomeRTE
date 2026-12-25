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
            'mflux.models.common.cli.train':SimpleNamespace(main=lambda:seen.append(os.environ[runtime.ENV_NAME]))
        }
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules,fake_modules), patch.dict(os.environ,{},clear=False):
            def configure(*args):os.environ[runtime.ENV_NAME]='1024';seen.append('configured')
            with patch.object(runtime,'configure',side_effect=configure), patch.object(sys,'argv',['runner','--root',tmp,'--config','fixture.json']):
                runner.main()
        self.assertEqual(seen,['configured','1024'])
