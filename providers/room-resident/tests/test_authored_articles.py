"""Exercise real authored bedding, native blade subdivision and World saves."""
import json
import subprocess
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import textiles
import world

ROOT=Path(__file__).resolve().parents[1]

class AuthoredArticles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        script="""
import {Sheet} from './web/room_fabric.js';
import {Workshop} from './web/textile_shop.js';
import {V} from './web/textile_mesh.js';
const s=new Sheet();
for(const v of s.prev)v.x-=.0003;
const {piece}=s.workshopCandidate('cloth-1',[]);
const old={epoch:'authored',seq:0,serial:1,pieces:[piece],tools:[],holds:{},seams:[],events:[]};
const w=new Workshop(structuredClone(old));
if(!w.slice(V(-3,.6,-.98),V(-.7,.6,-.98),.5))throw Error('no cut');
w.seq++;w.observation.op='';
const cut=w.snapshot();
const r=new Workshop(structuredClone(cut));
r.seq++;r.observation.op='';
console.log(JSON.stringify([old,cut,r.snapshot()]));
"""
        cls.initial,cls.cut,cls.reloaded=json.loads(subprocess.run(
            ['node','--input-type=module','-e',script],cwd=ROOT,text=True,capture_output=True,check=True).stdout)

    def test_native_partition_and_reload(self):
        self.assertEqual(len(self.cut['pieces']),2)
        self.assertTrue(textiles.validate(self.initial,self.cut))
        self.assertTrue(textiles.validate(self.cut,self.reloaded))
        with tempfile.TemporaryDirectory() as tmp:
            path=str(Path(tmp)/'articles.db')
            w=world.World(path,now=100,silk=True)
            try:
                w.s['textiles']=deepcopy(self.initial)
                self.assertTrue(textiles.receive(w,dict(revision=w.s['roomRevision'],state=deepcopy(self.cut))))
                with w.db:w.persist()
            finally:w.db.close()
            w=world.World(path,now=101,silk=True)
            try:
                self.assertEqual(w.s['textiles'],self.cut)
                self.assertTrue(textiles.receive(w,dict(revision=w.s['roomRevision'],state=deepcopy(self.reloaded))))
            finally:w.db.close()

    def test_malformed_or_substituted_rest(self):
        for kind in ('missing','hidden','wrong mass','translation','nan','vertex','disconnected'):
            q=deepcopy(self.cut)
            m=q['pieces'][0]
            if kind=='missing':del m['referenceP']
            if kind=='hidden':m['referenceP']=None
            if kind=='wrong mass':m['mass']+=.001
            if kind=='translation':
                for p in m['referenceP']:p[0]+=.003
            if kind=='nan':m['referenceP'][0][2]=float('nan')
            if kind=='vertex':m['referenceP'].pop()
            if kind=='disconnected':m['uv'][0][0]+=.02
            self.assertFalse(textiles.validate(self.initial,q),kind)
        # A renderer also cannot add shaped geometry to a flat panel.
        prior=deepcopy(self.initial)
        del prior['pieces'][0]['referenceP']
        self.assertFalse(textiles.validate(prior,self.cut))
