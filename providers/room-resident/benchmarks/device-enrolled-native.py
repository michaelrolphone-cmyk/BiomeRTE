import argparse,hashlib,os,pathlib,subprocess,sys,tempfile
import metal_shell_source
p=argparse.ArgumentParser();p.add_argument('--state',required=True);p.add_argument('--pack',required=True);p.add_argument('--device',choices=['portable','metal'],required=True);p.add_argument('--checkpoint',required=True);p.add_argument('--timeout',type=float,default=1800);p.add_argument('--loaded',action='store_true');p.add_argument('--probe-address');p.add_argument('--reuse-probe',action='store_true');a=p.parse_args()
root=pathlib.Path(__file__).resolve().parents[1]
os.chdir(root)
env=dict(os.environ,TEXTILE_GPU_DEVICE=a.device,TEXTILE_GPU_POLICY='benchmark',TEXTILE_GPU_PROTOCOL='variational-v2',STATE_PATH=a.state,PORTRAIT_PACK=a.pack,BENCH_ENROLLED_AUDIT='1',BENCH_CHECKPOINT_PATH=a.checkpoint,TEXTILE_GPU_BUFFER_BYTES=str(1<<30))
if a.loaded:
    if not a.probe_address:p.error('--loaded requires --probe-address')
    env.update(PROBE_ADDRESS=a.probe_address,DENSE_OUTPUT=a.checkpoint)
    if a.reuse_probe:env['PROBE_REUSE']='1'
with tempfile.TemporaryDirectory(prefix='room-enrolled-device-') as tmp:
    d=pathlib.Path(tmp);binary=d/'solver'
    if a.device=='metal':
        (d/'metal_shell_source_blob.hpp').write_text('static constexpr const char* biomeMetalSource=R"METAL('+metal_shell_source.source()+')METAL";\n')
        subprocess.run(['c++','-O2','-std=c++17','-ffp-contract=off','-fobjc-arc','-framework','Foundation','-framework','Metal','-I',str(d),'native/textile_gpu/solver_metal.mm','-o',str(binary)],check=True)
    else:
        subprocess.run(['c++','-O3','-std=c++17','-ffp-contract=off','native/textile_gpu/solver.cpp','-o',str(binary)],check=True)
    print('{"benchmarkDevice":"'+a.device+'","binarySha256":"'+hashlib.sha256(binary.read_bytes()).hexdigest()+'"}',flush=True)
    with subprocess.Popen(['/usr/bin/nice','-n','19',str(binary)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,env=env) as worker:
        fd=(worker.stdout.fileno(),worker.stdin.fileno())
        env.update(TEXTILE_GPU_READ_FD=str(fd[0]),TEXTILE_GPU_WRITE_FD=str(fd[1]))
        try:
            r=subprocess.run(['/usr/bin/nice','-n','19','node','benchmarks/device-enrolled-loaded.mjs' if a.loaded else 'benchmarks/device-enrolled.mjs','--compact'],env=env,pass_fds=fd,timeout=a.timeout)
        except subprocess.TimeoutExpired:
            worker.terminate();raise
        worker.stdin.close();worker.wait(timeout=5)
        if r.returncode:raise SystemExit(r.returncode)
