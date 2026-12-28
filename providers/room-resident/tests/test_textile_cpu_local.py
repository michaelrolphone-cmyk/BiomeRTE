import hashlib,json,pathlib,tempfile,unittest,threading,sys,time
from unittest.mock import patch,Mock
from textile_cpu_local import PortableCatalog,available_memory
from textile_local_service import LocalPhysicalSessions,PhysicalDomains
from textile_session import SessionUnavailable,Channel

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
    def test_distinct_domains_preserve_transport_and_cross_clock(self):
        def opener(asset,frame):
            c=Mock();c.body_frame=frame;c.state_hash=asset['id']
            cross=asset['id']=='cross'
            proof=dict(scope='worker-provisional-candidate',device='portable',portableIntervals=0 if cross else 1,
                       nativeCrossClockCandidates=1 if cross else 0,fallbacks=0,faults=0)
            c.propose_local.return_value={'receipt':dict(localNumerical=proof,acceptedSeconds=0 if cross else .01,
                report=dict(scope='cross-clock-contact-only' if cross else 'room')),'checkpoint':{}}
            return c
        service=PhysicalDomains(opener,memory_bytes=4<<30,enabled=lambda:True,devices=lambda:('portable',))
        def q(d):return dict(kind='local-physical-propose',domain=d,session=d,previousHash=None,
            previousBodyFrame='initial',asset={'localPhysical':True,'id':d},
            input=dict(localPhysical={'crossClock':1} if d=='cross' else {}))
        for d in service.DOMAINS:self.assertEqual(service.call(q(d),lambda q:True)['mode'],'local-physical-candidate')
        self.assertEqual([service.domains[d].key for d in service.DOMAINS],list(service.DOMAINS))
        bad=q('room');bad['input']['localPhysical']['crossClock']=1
        self.assertEqual(service.call(bad,lambda q:True)['mode'],'local')
        service.call(dict(kind='local-physical-close',domain='room',session='room'),lambda q:True)
        self.assertIsNone(service.domains['room'].session)
        self.assertEqual(service.domains['wardrobe'].key,'wardrobe')
        service.close()
        self.assertTrue(all(c.session is None for c in service.domains.values()))
    def test_aggregate_remaining_reservation(self):
        c=PortableCatalog.__new__(PortableCatalog);c.memory=4<<30
        x=Mock();x.current.return_value=True;x.sample_rss.return_value=2<<30;x.active.is_set.return_value=True;c.channels=[x]
        with patch('textile_cpu_local.available_memory',return_value=5<<30):
            with self.assertRaisesRegex(SessionUnavailable,'memory pressure'):c._admit()
        with patch('textile_cpu_local.available_memory',return_value=6<<30):c._admit()
        x.active.is_set.return_value=False
        with patch('textile_cpu_local.available_memory',return_value=4<<30):c._admit()
        x.current.return_value=False
        with patch('textile_cpu_local.available_memory',return_value=4<<30):c._admit()
        self.assertEqual(c.channels,[])
    def test_checked_renderer_projection_only_reuses_accepted_order(self):
        session=Mock();session.body_frame="b0";session.state_hash="h0"
        def proposal(data,**kw):
            i=data["i"];order={"version":1,"triangles":[0,1]}
            return dict(receipt=dict(localNumerical=dict(scope="worker-provisional-candidate",device="portable",portableIntervals=1,fallbacks=0,faults=0),
                previousHash=session.state_hash,stateHash=f"h{i}",acceptedSeconds=.01),
                checkpoint=dict(stateBytes="internal-full-state",stateHash=f"h{i}"),
                renderState=dict(meshes=[dict(id="article",contactOrder=order)],fine=[]))
        session.propose_local.side_effect=proposal
        def finish(**q):
            if q["accept"]:session.state_hash=q["state_hash"];session.body_frame=f"b{q['seq']}"
            return dict(accepted=q["accept"],numerical={})
        session.finish_local.side_effect=finish
        service=LocalPhysicalSessions(lambda a,f:session,memory_bytes=4<<30,devices=lambda:("portable",))
        def propose(i,initial=False):
            q=dict(kind="local-physical-propose",session="s",previousHash=None if initial else session.state_hash,previousBodyFrame=session.body_frame,
                input=dict(i=i),rendererCodec="checked-render-state-v1")
            if initial:q["asset"]={"localPhysical":True}
            return service.call(q,lambda q:True)
        def done(i,accept):
            return service.call(dict(kind="local-physical-finish",session="s",seq=i,stateHash=f"h{i}",inputHash="i",accept=accept),lambda q:True)
        a=propose(1,True);self.assertNotIn("stateBytes",a["checkpoint"]);self.assertIn("contactOrder",a["renderState"]["meshes"][0]);done(1,True)
        b=propose(2);self.assertEqual(b["renderState"]["meshes"][0],{"id":"article","orderParent":True});done(2,False)
        self.assertEqual(service.render_parent["hash"],"h1")
        c=propose(3);self.assertEqual(c["renderState"]["meshes"][0],{"id":"article","orderParent":True});done(3,True)
        self.assertEqual(service.render_parent["hash"],"h3");service.close()
    def test_actual_owner_race_cancels_only_owned_candidate(self):
        entered=threading.Event();retired=threading.Event();owner={'id':'a'}
        old=Mock();old.body_frame='initial';old.state_hash='durable-parent'
        def blocked(*args,**kw):
            entered.set()
            self.assertTrue(retired.wait(5))
            raise SessionUnavailable('owned native channel disconnected')
        old.propose_local.side_effect=blocked
        old.channel.interrupt.side_effect=retired.set
        new=Mock();new.body_frame='initial';new.state_hash='durable-parent'
        new.propose_local.return_value=dict(receipt=dict(localNumerical=dict(scope='worker-provisional-candidate',device='portable',portableIntervals=1,fallbacks=0,faults=0)),checkpoint={})
        service=LocalPhysicalSessions(Mock(side_effect=[old,new]),memory_bytes=4<<30,devices=lambda:('portable',))
        def valid(q):
            if q['owner']!=owner['id']:q['_ownerMismatch']=['actionId'];return False
            return True
        def request(name):return dict(kind='local-physical-propose',session=name,owner=name,asset={'localPhysical':True},previousBodyFrame='initial',previousHash=None,input={})
        result=[]
        t=threading.Thread(target=lambda:result.append(service.call(request('a'),valid)));t.start()
        self.assertTrue(entered.wait(5));owner['id']='b';t.join(5)
        self.assertFalse(t.is_alive());self.assertEqual(result[0]['mode'],'superseded');self.assertIn('actionId',result[0]['reason'])
        old.channel.interrupt.assert_called_once();old.finish_local.assert_not_called()
        self.assertEqual(old.state_hash,'durable-parent')
        self.assertEqual(service.call(request('b'),valid)['mode'],'local-physical-candidate')
        new.channel.interrupt.assert_not_called()
        service.close()

    def test_supersession_interrupts_real_owned_pipe_and_preserves_next_session(self):
        # Actual blocking transport; owner changes only once input is sent.
        # No time limit is passed to the owned physical worker.
        channel=Channel([sys.executable,"-c","import sys,time; sys.stdin.readline(); time.sleep(60)"],memory_bytes=1<<20,timeout=None)
        owner={'id':'old'}
        session=Mock();session.channel=channel;session.body_frame='origin';session.state_hash='accepted-parent'
        session.propose_local.side_effect=lambda *a,**k:channel.call({'kind':'propose'})
        session.close.side_effect=channel.close
        service=LocalPhysicalSessions(lambda a,f:session,memory_bytes=4<<30,devices=lambda:('portable',))
        q=dict(kind='local-physical-propose',session='old',owner='old',asset={'localPhysical':True},previousBodyFrame='origin',previousHash=None,input={})
        def valid(q):
            if q['owner']!=owner['id']:q['_ownerMismatch']=['actionId'];return False
            return True
        result=[];t=threading.Thread(target=lambda:result.append(service.call(q,valid)),daemon=True)
        try:
            t.start();deadline=time.monotonic()+5
            while not channel.sent and time.monotonic()<deadline:time.sleep(.005)
            self.assertGreater(channel.sent,0)
            owner['id']='new';t.join(5)
            self.assertFalse(t.is_alive());self.assertEqual(result[0]['mode'],'superseded')
            self.assertIsNotNone(channel.proc.poll())
            session.finish_local.assert_not_called();self.assertEqual(session.state_hash,'accepted-parent')
        finally:
            channel.interrupt();channel.close();t.join(5);service.close()

    def test_probe_failure_is_fallback(self):
        with patch('textile_cpu_local.subprocess.check_output',side_effect=OSError('probe')):
            with self.assertRaises(SessionUnavailable):available_memory()

if __name__=='__main__':unittest.main()
