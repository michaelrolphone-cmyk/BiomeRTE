import json,unittest
from test_owner_capture_queue import DurableOwnerQueue
import capture_refinement as scenes
import view_capture as views
import owner_capture_warm as warm

class WarmCaptureCustody(DurableOwnerQueue):
    def test_cached_source_matches_original_bound_bytes_for_distinct_angles(self):
        original=json.dumps(self.doc,sort_keys=True)
        for index in (1,2):
            req=self.req(index)
            with self.w.db:views.request(self.w.db,req,retained_required=True)
            retained=views.status(self.w.db,req['id'])
            stored=json.loads(self.w.db.execute('select request from owner_view_captures where id=?',(req['id'],)).fetchone()[0])
            verified=scenes._source_body(self.data,self.source)
            cold=scenes.bind_retained(self.w,self.data,stored,self.source)
            mounted=scenes.MountedSource(self.source,verified)
            hot=scenes.bind_retained(self.w,self.data,stored,self.source,verified_source=mounted)
            self.assertEqual(json.loads(scenes.read_snapshot(self.data,hot['digest']))['physical'],verified['physical'])
            with self.assertRaisesRegex(ValueError,'digest'):
                scenes.bind_retained(self.w,self.data,stored,dict(self.source,digest='b'*64),verified_source=mounted)
            self.assertEqual(cold,hot)
            self.assertEqual(json.dumps(self.doc,sort_keys=True),original)
            self.assertEqual(verified['requestId'],self.source['id'])
            self.assertEqual(verified['camera'],self.doc['camera'])
    def test_private_warm_page_uses_single_mount_and_task_specific_frame(self):
        self.assertIn(b'await scene.warm()',warm.PAGE)
        self.assertIn(b'await scene.ownerFrame(task.plan)',warm.PAGE)
        self.assertNotIn(b'await scene.frame(i)',warm.PAGE)

    def test_compact_canonical_and_materialized_digest_are_distinct(self):
        import contextlib,hashlib,threading,time
        from types import SimpleNamespace
        from unittest.mock import patch
        raw=json.dumps(self.doc,separators=(',',':')).encode()
        materialized=hashlib.sha256(raw).hexdigest()
        source=dict(self.source,digest='a'*64,wardrobeReference={'patchDigest':'b'*64})
        server=SimpleNamespace(ready=threading.Event(),failed=threading.Event(),server_port=1,key='fixture')
        server.ready.set()
        browser=SimpleNamespace(poll=lambda:None)
        plans=[]
        @contextlib.contextmanager
        def feed(folder,plan,*args,**kwargs):
            plans.append(plan)
            yield server
        stop=threading.Event()
        with patch.object(scenes,'materialized_source',return_value=(raw,materialized,self.doc)), \
             patch.object(warm.studio,'capture_models',return_value=self.data), \
             patch.object(warm.studio,'command',return_value='fixture'), \
             patch.object(warm.studio,'feed',side_effect=feed), \
             patch.object(warm.studio,'child',return_value=contextlib.nullcontext(browser)):
            with warm.WarmOwnerRenderer(self.data,stop) as renderer:
                self.assertTrue(renderer.mount(source,time.time()+3))
                ref=plans[0]['capturePhysical']['frames'][0]
                self.assertEqual(ref['digest'],materialized)
                self.assertEqual(ref['canonicalDigest'],source['digest'])
                self.assertEqual(server.warm_digest,materialized)
                self.assertEqual(renderer.document.digest,source['digest'])
