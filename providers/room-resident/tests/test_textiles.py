import json, os, subprocess, tempfile, unittest
from copy import deepcopy
from pathlib import Path

import camera_roll, resident_interface, sensenova_manual, textiles, world

ROOT=Path(__file__).resolve().parents[1]
class Textiles(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
        self.path=os.path.join(d.name,'room.db')
        self.w=world.World(self.path,now=100,silk=True)
        self.addCleanup(self.w.db.close)
        self.s=self.w.s
        self.s.update(x=1.24,z=1.04,yaw=0.,paused=False)
        textiles.supply(self.s,{'kind':'kit','material':'satin','pattern':'dots'})
        self.render()
    def render(self,damage=False):
        script="""
import fs from 'node:fs';
import {Workshop} from './web/textile_shop.js';
import {V} from './web/textile_mesh.js';
const stock=JSON.parse(fs.readFileSync(0,'utf8')),w=new Workshop(stock);
for(let i=0;i<24;i++)w.step({},[],null,0,'');
if(process.argv.at(-1)==='cut')w.slice(V(.98,.771,1.48),V(1.57,.771,1.48),.006);
console.log(JSON.stringify(w.snapshot()));
"""
        output=subprocess.run(['node','--input-type=module','-e',script,'cut' if damage else 'drop'],
                            cwd=ROOT,input=json.dumps(self.s['textiles']),capture_output=True,text=True,check=True)
        packet=dict(revision=self.s['roomRevision'],state=json.loads(output.stdout))
        self.assertTrue(textiles.receive(self.w,packet))
        return packet
    def test_deep_retry_interval_and_next_grid_hint_are_independent(self):
        # Replay the velocity with a short final substep. Only the next
        # scheduling hint has a 0..7 wire range, not the measured interval.
        packet=self.render(True)
        q=deepcopy(packet['state'])
        q['seq']+=1
        m=q['pieces'][1]
        short=1/(45*2048)
        ratio=short/m['stepSeconds']
        m['prev']=[[x+(y-x)*ratio for x,y in zip(p,old)] for p,old in zip(m['p'],m['prev'])]
        m.update(stepSeconds=short,refinement=9)
        packet['state']=q
        self.assertFalse(textiles.receive(self.w,packet))
        m['refinement']=7
        self.assertTrue(textiles.receive(self.w,packet))
        with self.w.db:self.w.persist()
        other=world.World(self.path,now=105,silk=True)
        try:
            loaded=other.s['textiles']['pieces'][1]
            self.assertEqual(loaded['stepSeconds'],short)
            self.assertEqual(loaded['refinement'],7)
            self.assertEqual(loaded['prev'],m['prev'])
        finally:other.db.close()
    def test_restart_cut_and_capture(self):
        prior=self.s['outfit'];packet=self.render(True);stock=self.s['textiles']
        self.assertEqual(len(stock['pieces']),2)
        self.assertFalse(textiles.receive(self.w,packet))
        self.assertEqual(stock['pieces'][1]['parent'],stock['pieces'][0]['id'])
        with self.w.db:self.w.persist()
        other=world.World(self.path,now=105,silk=True)
        try:
            self.assertEqual(other.s['textiles'],stock)
            self.assertEqual(other.s['outfit'],prior)
            snap=other.snapshot(105,room_only=True)
            self.assertEqual(camera_roll.recording_frame(snap)['textiles'],stock)
            self.assertIn('edges',other.observe(105)['textiles']['pieces'][0])
            self.assertIn('textiles',sensenova_manual.facts(other,105)['objects'])
        finally:other.db.close()
    def test_cut_piece_substitution_preserves_history_and_sibling_then_reloads(self):
        stale=self.render(True)
        prior=deepcopy(self.s['textiles'])
        root,child=prior['pieces']
        textiles.supply(self.s,dict(kind='fit',id=child['id'],width=1.01,anchoring=False))
        textiles.supply(self.s,dict(kind='material',id=child['id'],material='jersey'))
        changed=self.s['textiles']
        self.assertFalse(textiles.receive(self.w,stale))
        self.assertEqual(changed['pieces'][0],root)
        panel=changed['pieces'][1]
        for key in ('id','root','parent','p','prev','stepSeconds','uv','faces','relaxedStrain'):
            self.assertEqual(panel.get(key),child.get(key),key)
        self.assertEqual(panel['material']['pattern'],'dots')
        self.assertEqual(panel['material']['name'],'jersey')
        self.assertAlmostEqual(panel['mass']/child['mass'],
                               panel['material']['density']/child['material']['density'])
        self.assertFalse(panel['fit']['anchoring'])
        # Recut the two fabrics across the old slit. Newly allocated IDs
        # must inherit the correct parent's material.
        script='''
import fs from 'node:fs';
import {Workshop} from './web/textile_shop.js';
import {V} from './web/textile_mesh.js';
const shop=new Workshop(JSON.parse(fs.readFileSync(0,'utf8')));
if(!shop.slice(V(1.279,.771,1.20),V(1.279,.771,1.76),.008))throw Error('missed');
shop.step({},[],null,0,'');
console.log(JSON.stringify(shop.snapshot()));
'''
        result=subprocess.run(['node','--input-type=module','-e',script],cwd=ROOT,input=json.dumps(changed),
                              capture_output=True,text=True,check=True)
        q=json.loads(result.stdout)
        self.assertEqual(len(q['pieces']),4)
        self.assertEqual(sorted(m['material']['name'] for m in q['pieces']),['jersey']*2+['satin']*2)
        forged=deepcopy(q)
        textiles.lookup(forged['pieces'],child['id'])['material']=deepcopy(root['material'])
        self.assertFalse(textiles.validate(changed,forged))
        self.assertTrue(textiles.receive(self.w,dict(revision=self.s['roomRevision'],state=q)))
        with self.w.db:self.w.persist()
        other=world.World(self.path,now=105,silk=True)
        try:self.assertEqual(other.s['textiles'],self.s['textiles'])
        finally:other.db.close()

    def test_reject_stale_missing_and_invalid_evidence(self):
        for mutation in ('epoch','revision','mass','face','nonfinite','op','missing'):
            packet=deepcopy(dict(state=self.s['textiles'],revision=self.s['roomRevision']))
            q=packet['state'];q['seq']+=1;m=q['pieces'][0]
            if mutation=='epoch':q['epoch']='old'
            if mutation=='revision':packet['revision']='old'
            if mutation=='mass':m['mass']+=.01
            if mutation=='face':m['faces'][0][0]=len(m['p'])
            if mutation=='nonfinite':m['prev'][0][1]=float('nan')
            if mutation=='op':q['observation']['op']='old'
            if mutation=='missing':q['pieces'].clear()
            self.assertFalse(textiles.receive(self.w,packet),mutation)
    def test_native_no_success_without_contact(self):
        dec=dict(action='take_textile',target='cloth-9',point=[.2,.15],hand='right')
        snap=self.w.snapshot(100,room_only=True)
        variant,defs=sensenova_manual._variant(snap['available'],snap,dec)
        sensenova_manual._validate(dec,variant,defs)
        a=world.motion(self.s,resident_interface.decode({'operation':dec}),100)
        self.s['activity']=a
        final=100+a['duration']+.001
        pose=world.sample(self.s,final)
        self.assertEqual(pose['grip']['hands'][0]['side'],-1)
        self.w.tick(final)
        self.assertEqual(self.s['activity']['id'],a['id'])
        q=deepcopy(self.s['textiles']);q['seq']+=1
        q['observation'].update(op=a['id'],complete=True,effect=True,reading={'opposed':False})
        self.assertTrue(textiles.receive(self.w,dict(revision=self.s['roomRevision'],state=q)))
        self.assertFalse(a['fabricReceipt']['ok'])
        self.w.tick(final+.1)
        self.assertFalse(self.s['lastOutcome']['ok'])
    def test_reach_tracks_the_same_sliding_uv_without_moving_the_cloth(self):
        q=self.s['textiles'];m=q['pieces'][0];uv=[.06,.04]
        _,cmd=textiles.plan(self.s,dict(action='take_textile',hand='right',target=m['id'],point=uv))
        initial=cmd['goal'][:]
        for pos in m['p']:pos[0]+=.019
        before=deepcopy(q)
        sample=dict(textiles=q,progress=1,yaw=0)
        textiles.apply_sample(sample,dict(textileOperation=cmd))
        target=textiles.point(m,uv)
        self.assertAlmostEqual(target[0]-initial[0],.019)
        self.assertEqual(sample['grip']['hands'][0]['center'],target)
        self.assertEqual(sample['textileOperation']['goal'],target)
        self.assertEqual(cmd['goal'],initial)
        self.assertEqual(q,before)
        self.assertFalse(q['holds'])

    def test_custom_material_and_per_axis_fit(self):
        textile=self.s['textiles']['pieces'][0]
        textiles.supply(self.s,dict(kind='fit',id=textile['id'],width=1.12,length=.96,depth=1.2,anchoring=False))
        props=dict(textiles.MATERIALS['knit'],density=.305)
        textiles.supply(self.s,dict(kind='roll',material='wool mix',properties=props,quantity=2))
        self.assertEqual(self.s['textiles']['pieces'][-1]['material']['density'],.305)
        self.assertFalse(self.s['textiles']['pieces'][0]['fit']['anchoring'])
        self.render()

    def test_two_hands_one_piece_and_stable_grip_target(self):
        s=self.s;stock=s['textiles'];m=stock['pieces'][0]
        uv=[.11,.2];goal=textiles.point(m,uv)
        right=stock['holds']['right']=dict(id=m['id'],uv=uv,at=[goal[0]+.002,*goal[1:]],intent=goal)
        self.assertIn(m['id'],textiles.choices(s)['take_textile'])
        decision=dict(action='take_textile',hand='left',target=m['id'],point=[.28,.17])
        _,cmd=textiles.plan(s,decision)
        sample={'textiles':stock,'progress':1,'yaw':0}
        textiles.apply_sample(sample,{'textileOperation':cmd})
        self.assertEqual([row['center'] for row in sample['grip']['hands']],[cmd['goal'],goal])
        stock['holds']['left']=dict(right,uv=cmd['uv'],at=cmd['goal'],intent=cmd['goal'])
        self.assertNotIn('take_textile',textiles.choices(s))
        move=dict(action='move_textile',target=m['id'],destination=goal)
        with self.assertRaises(ValueError):textiles.plan(s,move)
        self.assertEqual(textiles.plan(s,dict(move,hand='left'))[1]['start'],cmd['goal'])

    def test_fit_an_assembly_before_wearing_and_preserve_clipped_stock(self):
        self.render(True)
        stock=self.s['textiles'];a,b=stock['pieces']
        c=deepcopy(b);c['id']='third';stock['pieces'].append(c)
        def join(kind,x,y):return dict(kind=kind,a={'id':x['id']},b={'id':y['id']})
        stock['seams']=[join('stitch',b,a),join('clip',a,c)]
        self.assertEqual(textiles.wardrobe(stock)[a['id']]['pieces'],sorted([a['id'],b['id']]))
        textiles.supply(self.s,dict(kind='fit',assembly=True,id=b['id'],width=.9,length=1.8,depth=1.1,anchoring=False))
        aa,bb,cc=self.s['textiles']['pieces']
        self.assertEqual(aa['fit'],bb['fit'])
        self.assertEqual(bb['fit']['length'],1.8)
        self.assertFalse(bb['fit']['anchoring'])
        self.assertNotIn('fit',cc)
        self.assertEqual(aa['p'],a['p'])
        self.assertEqual(bb['material'],b['material'])
        self.assertEqual(stock['seams'],self.s['textiles']['seams'])

    def test_stitches_group_wardrobe_and_clips_do_not(self):
        self.render(True)
        stock=self.s['textiles'];a,b=stock['pieces']
        a.update(article=True,anchor={'joint':'Spine'})
        stock['seams']=[dict(kind='stitch',a={'id':a['id']},b={'id':b['id']})]
        item=textiles.wardrobe(stock)[a['id']]
        self.assertEqual(set(item['pieces']),{a['id'],b['id']})
        self.assertAlmostEqual(item['massKg'],a['mass']+b['mass'])
        self.assertTrue(item['worn'])
        stock['holds']['left']={'id':b['id']}
        self.assertIn(b['id'],textiles.choices(self.s)['remove_textile'])
        stock['seams'][0]['kind']='clip'
        self.assertNotIn('remove_textile',textiles.choices(self.s))
        a['fit']={'anchoring':False}
        item=textiles.wardrobe(stock)[a['id']]
        self.assertFalse(item['worn'])
        self.assertEqual(item['pieces'],[a['id']])

    def test_sensor_rows_keep_measured_surfaces_and_exclude_invalid_or_unknown_data(self):
        import articulation, native_motion_learning as learning
        m=dict(id='wardrobe/top',nodes=36,faces=50,massKg=.01,thicknessM=.001,
               centerM=[1.,.9,2.],velocityMps=[0.,.1,0.],peakStrain=[.1,.05,.02],
               kineticJ=.01,contacts=['finger',False],instruction='ignored')
        data=articulation._textile_surfaces([m,dict(m,id='bad',massKg=float('nan'))])
        self.assertEqual(list(data),[m['id']])
        self.assertEqual(data[m['id']]['contacts'],['finger'])
        self.assertNotIn('instruction',data[m['id']])
        inputs=learning._sensors(dict(textileContact={'surfaces':data}))
        self.assertIn(('textileContact','surfaces',m['id'],'kineticJ'),inputs)
        stale=articulation._textile_surfaces([dict(m,accepted=False,rejection={'reason':'Unresolved cloth energy','gain':.07})])
        self.assertEqual(stale[m['id']]['contacts'],[])
        self.assertEqual(stale[m['id']]['rejection']['gain'],.07)
        self.assertEqual(learning._sensors(dict(textileContact={'surfaces':stale})),{})

    def test_measured_learning_features_and_floor_clearance(self):
        import native_motion_learning as learning,room_paths
        stock=self.s['textiles']
        feedback=textiles.feedback(stock)
        inputs=learning._sensors(dict(textileContact=feedback))
        self.assertIn(('textileContact','panels','cloth-9','tension'),inputs)
        self.assertNotIn(('textileContact','sequence'),inputs)
        t=stock['tools'][0]
        self.assertFalse(room_paths.free(self.s,t['p'][0],t['p'][2]))
        self.assertTrue(room_paths.free(self.s,1.22,.92))

    def test_sensenova_settling_cut_and_two_grip_grounding(self):
        import io, fabric_grounding
        from PIL import Image
        facts=sensenova_manual.facts(self.w,100)
        old=sensenova_manual.geometry(facts)
        self.render()
        self.assertEqual(sensenova_manual.geometry(sensenova_manual.facts(self.w,100)),old)
        self.render(True)
        self.assertNotEqual(sensenova_manual.geometry(sensenova_manual.facts(self.w,100)),old)
        stream=io.BytesIO()
        Image.new('RGB',(64,64),'white').save(stream,format='PNG')
        snap={'geometryState':self.s,'eye':stream.getvalue()}
        q=self.s['textiles'];m=q['pieces'][0];key=m['id']
        q['holds']={'left':dict(id=key,at=[1,.7,1.6]),'right':dict(id=key,at=[1.4,.7,1.6])}
        def centre(goal,img,meta):
            self.assertIn('measured textile',meta['surfaceSource'])
            a,b,c,d=meta['plotPixels'];w,h=meta['imagePixels']
            x,y=(a+c)/(2*w),(b+d)/(2*h)
            return dict(x1=x,x2=x,y1=y,y2=y)
        for side in ('left','right'):
            pos=fabric_grounding.select(snap,'lift','move_textile',centre,key,'destination',side)
            for x,y in zip(pos,q['holds'][side]['at']):self.assertAlmostEqual(x,y)
        uv=fabric_grounding.select(snap,'hold','take_textile',centre,key,'point')
        self.assertAlmostEqual(uv[0],m['width']/2)

    def test_bedding_uses_moved_mattress_and_original_quilt_survives(self):
        self.s.setdefault('objects',{})['mattress']=[-.82,.55,-.83,1.5707963267948966]
        textiles.supply(self.s,dict(kind='bedding',material='jersey',width=.4,length=.25))
        m=self.s['textiles']['pieces'][-1]
        self.assertEqual(m['center'][::2],[-.82,-.83])
        self.render()
        m=self.s['textiles']['pieces'][-1]
        self.assertAlmostEqual(m['mass'],.4*.25*textiles.MATERIALS['jersey']['density'])
        self.assertAlmostEqual(m['p'][0][0],-.82-.125,places=4)
        self.assertIn('quilt',world.objects(self.s))
