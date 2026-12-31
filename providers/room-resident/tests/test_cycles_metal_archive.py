import unittest
from cycles_batch import configure_metal_binary_archives

class MetalArchiveCompatibility(unittest.TestCase):
    def test_exact_affected_build_only_and_explicit_override(self):
        name='CYCLES_METAL_DISABLE_BINARY_ARCHIVES'
        env={}
        self.assertTrue(configure_metal_binary_archives(b'8bf95cbd38d1','darwin',env))
        self.assertEqual(env,{name:'1'})
        for value in ('0','1',''):
            env={name:value}
            self.assertFalse(configure_metal_binary_archives(b'8bf95cbd38d1','darwin',env))
            self.assertEqual(env,{name:value})
        for build,platform in [(b'8bf95cbd38d1','linux'),(b'future-fixed-build','darwin')]:
            env={}
            self.assertFalse(configure_metal_binary_archives(build,platform,env))
            self.assertEqual(env,{})
