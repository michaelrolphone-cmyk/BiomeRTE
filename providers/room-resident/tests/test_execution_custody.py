import base64,copy,gzip,hashlib,json,sqlite3,struct,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
import execution_custody as ec
import wardrobe_checkpoint as wc

def fixture(path):
    db=sqlite3.connect(path)
    pose=[0.,0.,0.,1.]*17+[0.,.83,0.]
    s=dict(clock=10.,roomRevision='r',physicalEpoch='e',outfit='actual',outfitPatternVersion='pattern',
        wardrobeFitScales={},x=0,z=0,yaw=0,posture='standing',quiltSurface={'seq':7},activity=None)
    return SimpleNamespace(db=db,s=s),pose

def compact(w,pose,raw,base=None):
    anchor=json.dumps(dict(format='wardrobe-interactive-anchor/1',signature='s',entries=[])).encode()
    ad,pd=wc._sha(anchor),wc._sha(raw)
    marker=dict(identity=wc._room_identity(w.s,'model'),physicalEpoch='e',frameClock=10.,
        frameElapsed=None,pose=pose,sha256=wc._sha((ad+':'+pd).encode()),bytes=len(raw),
        interactive=dict(anchorDigest=ad,patchDigest=pd,anchorBytes=len(anchor),patchEncoding='binary/1'))
    if base:marker['interactive']['baseDigest']=wc._sha(base)
    b64=lambda x:base64.b64encode(x).decode('ascii')
    return dict(format=ec.FORMAT,marker=marker,payload=b64(raw),anchor=b64(gzip.compress(anchor)),base=b64(base) if base else None)

class TestCustody(unittest.TestCase):
    def test_actual_binary_contract_and_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            a=Path(temp)/'a';b=Path(temp)/'b';a.mkdir();b.mkdir()
            w,pose=fixture(a/'room.sqlite');dest,_=fixture(b/'room.sqlite')
            meta=json.dumps(dict(format='wardrobe-native/1',pattern={'format':'wardrobe-interactive-pattern/1',
                'signature':'s'},native={'view':{'$room':'Float32Array','part':0,'length':2}})).encode()
            part=struct.pack('<ff',1.,2.)
            full=b'BRP1'+struct.pack('<III',len(meta),1,len(part))+meta+part
            original=compact(w,pose,full)
            ec.adopt_current(w,'model',original);w.db.commit()
            wc.pin_interactive_source(w.db,'a'*32,original['marker']);w.db.commit()
            base=original
            delta=b'BRD1'+struct.pack('<II',len(meta),1)+wc._sha(full).encode()+struct.pack('<III',len(part),0,0)+meta
            packet=compact(w,pose,delta,full);ec.adopt_current(w,'model',packet);w.db.commit()
            exported=ec.export_current(w,'model')
            self.assertEqual(exported,packet)
            ec.adopt_current(dest,'model',exported);dest.db.commit()
            self.assertEqual(ec.export_current(dest,'model'),packet)
            self.assertEqual(wc.read(w,'model'),wc.read(dest,'model'))
            self.assertEqual(w.db.execute('SELECT count(*) FROM owner_capture_source_wardrobe').fetchone()[0],1)
            bad=copy.deepcopy(packet);bad['marker']['frameClock']=11
            with self.assertRaises(ValueError):ec.adopt_current(dest,'model',bad)
            bad=copy.deepcopy(packet);bad['payload']=base64.b64encode(delta+b'z').decode()
            with self.assertRaises(ValueError):ec.adopt_current(dest,'model',bad)
            self.assertEqual(ec.export_current(dest,'model'),packet)
            w.db.close();dest.db.close()
    def test_production_origin_preserves_exact_full_boundary(self):
        import execution_sources as sources, execution_host as host, comfort
        with tempfile.TemporaryDirectory() as temp:
            a=Path(temp)/'a';b=Path(temp)/'b';a.mkdir();b.mkdir()
            w,pose=fixture(a/'room.sqlite')
            w.fit=comfort.Fit()
            w.s.update(time=100.,energy=.76,silk=True,portrait=True,lipRig=False,
                       phoneHeld=False,brain={'private':'do not transfer'},residentMind={'private':'do not transfer'})
            meta=json.dumps(dict(format='wardrobe-native/1',pattern={'format':'wardrobe-interactive-pattern/1',
                'signature':'s'},native={'view':{'$room':'Float32Array','part':0,'length':2}})).encode()
            part=struct.pack('<ff',1.,2.)
            raw=b'BRP1'+struct.pack('<III',len(meta),1,len(part))+meta+part
            original=compact(w,pose,raw);ec.adopt_current(w,'model',original);w.db.commit()
            identity={k:w.s[k] for k in ('clock','roomRevision','physicalEpoch','outfit','wardrobeFitScales','silk')}
            identity.update(portraitDigest='model',actionId='')
            sample=dict(w.s,**{'portraitDigest':'model','actionId':'','moving':False})
            physical=dict(format='room-physical/1',identity=identity,payload={
                'body':{'native':{'fixture':True},'pose':pose},'quilt':{},'textiles':{}})
            row=host.unpack(sources.production_origin(w,sample,physical,'model','source',b))
            self.assertTrue(row['productionOrigin']);self.assertEqual(row['physical'],physical)
            self.assertEqual(row['wardrobeCustody'],original)
            self.assertNotIn('brain',row['state'])
            self.assertNotEqual(row['state'].get('residentMind'),w.s['residentMind'])
            self.assertEqual(row['sample']['brain'],{})
            invalid=copy.deepcopy(physical);invalid['format']='room-physical-reference/1'
            with self.assertRaises(ValueError):sources.production_origin(w,sample,invalid,'model','source',b)
            bad=dict(sample,clock=11.)
            with self.assertRaises(ValueError):sources.production_origin(w,bad,physical,'model','source',b)
            self.assertEqual(ec.export_current(w,'model'),original);w.db.close()
    def test_accepted_host_projection_preserves_local_phone(self):
        import execution_projection as projection
        with tempfile.TemporaryDirectory() as temp:
            a=Path(temp)/'a';b=Path(temp)/'b';a.mkdir();b.mkdir()
            w,pose=fixture(a/'room.sqlite');dest,_=fixture(b/'room.sqlite')
            w.s.update(silk=True,portrait=True)
            meta=json.dumps(dict(format='wardrobe-native/1',pattern={'format':'wardrobe-interactive-pattern/1',
                'signature':'s'},native={'view':{'$room':'Float32Array','part':0,'length':2}})).encode()
            raw=b'BRP1'+struct.pack('<III',len(meta),1,8)+meta+struct.pack('<ff',1.,2.)
            old=compact(w,pose,raw);ec.adopt_current(w,'model',old);w.db.commit()
            identity=dict(clock=10.,roomRevision='r',physicalEpoch='e',actionId='')
            sample=dict(w.s,portraitDigest='model',actionId='',action='wait',moving=False)
            packet=dict(productionOrigin=True,portrait='model',state=w.s,sample=sample,
                        physical=dict(format='room-physical/1',identity=identity),wardrobeCustody=old,sequence=4)
            dest.s.update(activity={'id':'local-phone','action':'phone'},paused=True,
                          pauseTime=400.,time=401.,residentMind={'pending':'unchanged'})
            oldlocal=copy.deepcopy(dest.s['activity'])
            projected=projection.adopt(dest,packet,'model')
            self.assertEqual(projected['nativeActionId'],'');self.assertEqual(projected['sequence'],4)
            self.assertEqual(dest.s['activity'],oldlocal);self.assertEqual(dest.s['residentMind'],{'pending':'unchanged'})
            self.assertTrue(dest.s['paused']);self.assertEqual(dest.s['time'],401.)
            self.assertEqual(dest.s['_wardrobeCheckpoint']['sha256'],old['marker']['sha256'])
            bad=copy.deepcopy(packet);bad['sample']['actionId']='other'
            with self.assertRaises(ValueError):projection.adopt(dest,bad,'model')
            self.assertEqual(dest.s['activity'],oldlocal);w.db.close();dest.db.close()
    def test_historical_source_archive_transfer_keeps_current_marker(self):
        import execution_source_custody as transfer, capture_refinement as captures, threading
        with tempfile.TemporaryDirectory() as temp:
            a=Path(temp)/'a';b=Path(temp)/'b';a.mkdir();b.mkdir()
            w,pose=fixture(a/'room.sqlite');dest,_=fixture(b/'room.sqlite')
            w.lock=threading.RLock();dest.lock=threading.RLock()
            meta=json.dumps(dict(format='wardrobe-native/1',pattern={'format':'wardrobe-interactive-pattern/1',
                'signature':'s'},native={'view':{'$room':'Float32Array','part':0,'length':2}})).encode()
            full=lambda values:b'BRP1'+struct.pack('<III',len(meta),1,8)+meta+struct.pack('<ff',*values)
            first=compact(w,pose,full((1.,2.)));ec.adopt_current(w,'model',first);w.db.commit()
            current=compact(dest,pose,full((3.,4.)));ec.adopt_current(dest,'model',current);dest.db.commit()
            part=first['marker']['interactive'];ref=dict(sha256=first['marker']['sha256'],
                anchorDigest=part['anchorDigest'],patchDigest=part['patchDigest'],patternSignature='s')
            state=dict(clock=10.,roomRevision='r',physicalEpoch='e',portraitDigest='model',quiltSurface={'seq':7})
            camera=dict(matrix=[1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.],fov=70.,near=.01,far=10.,focus=1.)
            doc=dict(version=1,requestId='c'*32,frame=0,capturedAt=20.,camera=camera,state=state,
                cameraBases=dict(eyes=camera,phone=camera,follow=camera,room=camera,eyePosition=[0,1,0]),
                physical=dict(format='room-physical-reference/1',identity=dict(clock=10.,roomRevision='r'),
                              payload={'body':{'pose':pose},'quilt':{},'textiles':{}},wardrobeReference=ref))
            archive=gzip.compress(json.dumps(doc,separators=(',',':')).encode())
            rec=captures.save_retained(w,a,archive)
            package=transfer.export_source(w,a,rec['id'])
            authorized=lambda receipt:receipt==rec
            got=transfer.adopt_source(dest,b,package,authorized=authorized,viewer='viewer-1')
            self.assertEqual(got,rec);self.assertEqual(ec.export_current(dest,'model'),current)
            self.assertEqual(transfer.export_source(dest,b,rec['id']),package)
            self.assertEqual(dest.db.execute('SELECT source FROM owner_capture_source_deliveries WHERE viewer=?',('viewer-1',)).fetchone()[0],rec['id'])
            self.assertEqual(captures.read_snapshot(b,rec['digest']),captures.read_snapshot(a,rec['digest']))
            with self.assertRaises(ValueError):transfer.adopt_source(dest,b,package,authorized=lambda _:False,viewer='wrong')
            bad=copy.deepcopy(package);bad['patch']=base64.b64encode(full((9.,9.))).decode()
            with self.assertRaises(ValueError):transfer.adopt_source(dest,b,bad,authorized=authorized,viewer='wrong')
            self.assertEqual(transfer.export_source(dest,b,rec['id']),package)
            self.assertEqual(ec.export_current(dest,'model'),current)
            self.assertIsNone(dest.db.execute('SELECT source FROM owner_capture_source_deliveries WHERE viewer=?',('wrong',)).fetchone())
            w.db.close();dest.db.close()
    def test_epoch_source_pins_preserve_exact_pending_delivery(self):
        from execution_authority import ExecutionAuthority,Fenced
        with ExecutionAuthority(':memory:') as authority:
            authority.seed(b'origin',clock=10.);epoch=authority.acquire('host',ttl=60)
            first=dict(id='a'*32,digest='b'*64,clock=10.)
            second=dict(id='c'*32,digest='d'*64,clock=10.1)
            authority.pin_source('host',epoch,1,first,'viewer')
            authority.pin_source('host',epoch,2,second,'viewer')
            authority.acknowledge_source('viewer',second['id'],{first['id']})
            self.assertEqual(len(authority.source_deliveries('host',epoch)),2)
            authority.acknowledge_source('viewer',second['id'],set())
            self.assertEqual(len(authority.source_deliveries('host',epoch)),1)
            self.assertEqual(authority.source(first['id'])['receipt'],first)
            with self.assertRaises(Fenced):authority.pin_source('host',epoch,3,dict(first,digest='f'*64),'viewer')
            authority.release('host',epoch)
            with self.assertRaises(Fenced):authority.pin_source('host',epoch,3,second,'viewer')
    def test_mac_host_attachment_keeps_local_tick_and_native_action_distinct(self):
        from world import World
        class Owner:
            def __init__(self):self.calls=[]
            def mirror_pause(self,value):self.calls.append(('pause',value))
            def begin(self,*args,**kwargs):self.calls.append(('action',args[1]));return 'native-command'
            def submit_control(self,*args):self.calls.append(('style',args[0]));return {'status':'queued'}
        with tempfile.TemporaryDirectory() as temp:
            world=World(Path(temp)/'room.sqlite',now=100.,portrait=True,silk=True,motion_rig='fixture',native_contact=True)
            owner=Owner();world.execution_service=owner
            clock=world.s['clock'];position=(world.s['x'],world.s['z']);energy=world.s['energy']
            world.tick(101.)
            self.assertEqual(world.s['time'],101.)
            self.assertEqual(world.s['clock'],clock);self.assertEqual(world.s['energy'],energy)
            self.assertEqual((world.s['x'],world.s['z']),position)
            self.assertEqual(world.begin({'action':'walk','target':'bed'},101.,resident=True),'native-command')
            self.assertIsNone(world.s['activity'])
            self.assertEqual(world.style({'action':'fit_scale'},101.),{'status':'queued'})
            self.assertEqual(owner.calls,[('pause',False),('action',{'action':'walk','target':'bed'}),('style','style')])
            world.db.close()
if __name__=='__main__':unittest.main()
