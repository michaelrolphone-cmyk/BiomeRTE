# Isolated neutral fixture, not a live renderer or provider mutation.
import json,pathlib,sys,tempfile,time
from textile_session_placement import Placement
from textile_session_service import TextileSessions
from textile_session import Coordinator
import rental_cpu as cpu
import vast_compute as vast
root=pathlib.Path(__file__).resolve().parents[1]
catalog=pathlib.Path(sys.argv[1]);data=pathlib.Path(sys.argv[2])
release=json.loads((catalog/'release.json').read_text())
p=Placement(vast.Settings(data),root,catalog,memory_bytes=release['memory_bytes'],pids=release['pids'],timeout=release['transport_timeout_s'])
assert p.exact
for h in cpu.inventory(p.settings):p._stage(h)
class Fixture(TextileSessions):
    def _placement(self):return p
with tempfile.TemporaryDirectory() as d:
    s=Fixture(d,root);s.placement=p
    try:
        for line in sys.stdin:
            packet=json.loads(line);q=packet['q']
            try:
                if q['kind']=='bench-cold':
                    begin=time.perf_counter()
                    c=Coordinator(q['asset'],p.kernel,p.local,p.remote,body_frame='neutral-cold',checkpoint_frames=45,remote_only=True)
                    try:r=dict(wallMs=(time.perf_counter()-begin)*1000,initialization=c.stats[-1])
                    finally:c.close()
                elif q['kind']=='bench-drop':
                    had=bool(s.session and s.session.channel);seq=s.session.seq if had else None
                    if had:s.session.channel.close()
                    r=dict(mode='dropped-own-fixture-only',hadRemote=had,seq=seq)
                else:r=s.call(q,lambda _:True)
                print(json.dumps(dict(id=packet['id'],result=r)),flush=True)
            except Exception as e:print(json.dumps(dict(id=packet['id'],error=str(e))),flush=True)
    finally:s.close()
