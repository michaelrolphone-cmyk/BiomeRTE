import hashlib,json,pathlib,tempfile,unittest
from unittest.mock import patch,Mock
from textile_cpu_local import PortableCatalog,available_memory
from textile_local_service import LocalPhysicalSessions
from textile_session import SessionUnavailable

def sha(b):return hashlib.sha256(b).hexdigest()

class PortableCatalogTests(unittest.TestCase):
    def test_source_and_binary_identity_resource_admission(self):
        with tempfile.TemporaryDirectory() as td:
            root=pathlib.Path(td);source=root/'source';catalog=root/'catalog'
            source.mkdir();(catalog/'cpu').mkdir(parents=True)
            files={}
            for name in ('native/textile_gpu/solver.cpp','textile_session_worker.mjs','textile_gpu.mjs','web/textile_physics.js','web/textile_device_solver.js'):
                p=source/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(name.encode());files[name]=sha(p.read_bytes())
            binary=b'exact CPU binary';b=catalog/'cpu'/sha(binary);b.write_bytes(binary);b.chmod(0o755)
            node=root/'node';node.write_bytes(b'node');node.chmod(0o755)
            kernel=sha(json.dumps(files,sort_keys=True,separators=(',',':')).encode())
            spec=dict(sha256=sha(binary),node_sha256=sha(node.read_bytes()),node_path=str(node),source_sha256=files['native/textile_gpu/solver.cpp'],protocol='variational-v2',precision='binary64',platform='Darwin',architecture='arm64',buffer_bytes=1<<30)
            raw=json.dumps(dict(files=files,kernel=kernel,cpu=spec)).encode();(catalog/'manifest.json').write_bytes(raw)
            (catalog/'release.json').write_text(json.dumps(dict(bundle=sha(raw),kernel=kernel,memory_bytes=4<<30,checkpoint_frames=45)))
            with patch('textile_cpu_local.platform.system',return_value='Darwin'),patch('textile_cpu_local.platform.machine',return_value='arm64'),patch('textile_cpu_local.host_memory',return_value=24<<30),patch('textile_cpu_local.shutil.which',return_value=str(node)):
                c=PortableCatalog(source,catalog);self.assertEqual(c.memory,4<<30)
                with patch('textile_cpu_local.available_memory',return_value=1<<30):
                    with self.assertRaisesRegex(SessionUnavailable,'memory pressure'):c.open_asset({},'initial')
                (source/'textile_gpu.mjs').write_bytes(b'changed')
                with self.assertRaisesRegex(SessionUnavailable,'source differs'):c.matches()
                (source/'textile_gpu.mjs').write_bytes(b'textile_gpu.mjs');b.write_bytes(b'wrong binary')
                with self.assertRaisesRegex(SessionUnavailable,'artifact differs'):PortableCatalog(source,catalog)
    def test_portable_proof_only_for_trusted_opener(self):
        for allowed in (('portable',),('cuda','metal')):
            c=Mock();c.body_frame='initial';c.state_hash='parent';c.propose_local.return_value={'receipt':{'localNumerical':dict(scope='worker-provisional-candidate',device='portable',portableIntervals=1,fallbacks=0,faults=0)},'checkpoint':{}}
            service=LocalPhysicalSessions(lambda a,f:c,memory_bytes=4<<30,devices=lambda:allowed)
            q=dict(kind='local-physical-propose',session='s',previousHash=None,previousBodyFrame='initial',asset={'localPhysical':True},input={})
            r=service.call(q,lambda q:True)
            self.assertEqual(r['mode'],'local-physical-candidate' if 'portable' in allowed else 'local')
            service.close()
    def test_probe_failure_is_fallback(self):
        with patch('textile_cpu_local.subprocess.check_output',side_effect=OSError('probe')):
            with self.assertRaises(SessionUnavailable):available_memory()

if __name__=='__main__':unittest.main()
