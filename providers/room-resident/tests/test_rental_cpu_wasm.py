import base64,hashlib,json,os,pathlib,resource,subprocess,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import rental_cpu_sandbox as sandbox
try:import wasmtime
except ImportError:wasmtime=None

@unittest.skipIf(wasmtime is None,"Isolated pinned Wasmtime dependency not installed")
class PortableWASM(unittest.TestCase):
    def invoke(self,wat,memory=256*1024*1024):
        program=base64.b64encode(wasmtime.wat2wasm(wat)).decode()
        body=dict(program=program,program_sha256=hashlib.sha256(program.encode()).hexdigest(),
                  input={"neutral":1},memory_bytes=memory,output_bytes=4096)
        def limits():resource.setrlimit(resource.RLIMIT_AS,(memory,memory))
        return subprocess.run([sys.executable,"-B","-c",sandbox.WASM_CHILD],input=json.dumps(body),text=True,capture_output=True,preexec_fn=limits,timeout=10)
    def test_exact_portable_result_under_address_space_limit(self):
        wat='''(module (memory (export "memory") 1) (data (i32.const 0) "{\\22answer\\22:42}")
        (func (export "allocate") (param i32) (result i32) i32.const 1024)
        (func (export "run") (param i32 i32) (result i64) i64.const 13))'''
        result=self.invoke(wat)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout),{"answer":42})
    def test_no_host_imports_or_excess_memory(self):
        imported='''(module (import "host" "gpu" (func)) (memory (export "memory") 1))'''
        result=self.invoke(imported)
        self.assertNotEqual(result.returncode,0)
        self.assertIn("no host imports",result.stderr)
        huge='''(module (memory (export "memory") 5000))'''
        result=self.invoke(huge)
        self.assertNotEqual(result.returncode,0)
