"""Cross-check reusable neighborhoods against the original ordered CPU path."""
from pathlib import Path
import hashlib
import json
import os
import platform
import statistics
import subprocess
import tempfile

root=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as directory:
    exe=Path(directory)/'probe'
    subprocess.run(['c++','-O3','-std=c++17','-pthread','-ffp-contract=off',
                    'benchmarks/native-skin-coherence.cpp','-o',exe],check=True,cwd=root)
    result={'scope':'Synthetic moving patch. Each window contains 18 skin sweeps. No accepted room steps.',
            'platform':platform.platform(), 'cases':[]}
    for side in (24,48,96):
        modes={}
        for label,cache,threads in [('original',0,1),('cached',1,1),('parallel',1,4)]:
            out=subprocess.run([exe,str(side)],check=True,capture_output=True,timeout=120,
                env=dict(os.environ,ROOM_PHYSICAL_SKIN_LOD='1',ROOM_SKIN_THREADS=str(threads),
                         ROOM_SKIN_COHERENCE=str(cache)))
            rows=[json.loads(s) for s in out.stderr.splitlines()]
            digest=hashlib.sha256(out.stdout).hexdigest()
            assert len(rows)==7 and len(out.stdout)==7*18*(28+169*28)
            assert all(r['contacts']>0 and r['sweeps']==18 for r in rows)
            if cache:
                assert digest==modes['original']['sha256'],(label,side)
            modes[label]=dict(sha256=digest,first=rows[0],
                warmMedian={k:statistics.median(r[k] for r in rows[1:]) for k in rows[0]})
        result['cases'].append(dict(bodyCells=side,**modes))
    assert any(r['cached']['warmMedian']['witnessHits'] for r in result['cases'])
    print(json.dumps(result,indent=2))
