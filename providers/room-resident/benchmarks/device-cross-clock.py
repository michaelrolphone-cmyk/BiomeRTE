"""Real neutral portable/M2 cross-clock native projection; no live data."""
import argparse,json,os,pathlib,subprocess,tempfile
from metal_shell_source import source
ROOT=pathlib.Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--metal',action='store_true');a=p.parse_args()
os.chdir(ROOT)
with tempfile.TemporaryDirectory() as tmp:
 d=pathlib.Path(tmp);binary=d/'worker'
 args=['c++','-O2','-std=c++17','-ffp-contract=off']
 if a.metal:
  (d/'metal_shell_source_blob.hpp').write_text('static constexpr const char* biomeMetalSource=R"METAL('+source()+')METAL";\n')
  args+=['-fobjc-arc','-framework','Foundation','-framework','Metal','-I',str(d),'native/textile_gpu/solver_metal.mm']
 else:args+=['native/textile_gpu/solver.cpp']
 subprocess.run(args+['-o',str(binary)],check=True)
 worker=subprocess.Popen([binary],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
 try:
  fds=(worker.stdout.fileno(),worker.stdin.fileno())
  env=dict(os.environ,TEXTILE_GPU_PROTOCOL='variational-v2',TEXTILE_GPU_POLICY='benchmark',TEXTILE_GPU_DEVICE='metal' if a.metal else 'portable',TEXTILE_GPU_READ_FD=str(fds[0]),TEXTILE_GPU_WRITE_FD=str(fds[1]))
  r=subprocess.run(['node','benchmarks/device-cross-clock.mjs'],env=env,pass_fds=fds,capture_output=True,text=True,check=True)
  print(json.dumps(json.loads(r.stdout),indent=2))
 finally:
  worker.stdin.close();worker.stdout.close()
  if worker.poll() is None:worker.kill()
  worker.wait()
