import base64, copy, io, json, tempfile, threading, time, unittest
from PIL import Image
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import brain, resident_interface, thought_budget
import phone_control as android
from world import World

class RoomTransport(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.w=World(Path(self.tmp.name)/"room.sqlite",10,portrait=True,silk=True)
        self.addCleanup(self.w.db.close)
        self.w.autonomous_resident=True;self.w.s['phoneHeld']=True
        self.now=10.
        self.owner=self.w.inbox("Neutral owner question","owner-a-neutral",self.now)
    def obs(self):
        return self.w.observe(self.now)
    def capture(self,ident):
        self.w.db.execute("INSERT INTO photos VALUES(?,?,?)",(ident,b"neutral fixture","camera2"))
        self.w.s["photoId"]=ident
    def send(self,text,obs,op,attach=False):
        return self.w.resident_correspondence(dict(action="text",text=text,attach=attach),obs,self.now,operation=op)
    def test_no_capture_schema_and_text_independent(self):
        obs=self.obs()
        spec=json.dumps(resident_interface.schema({"room_message":["Room chat"]},obs))
        self.assertNotIn('"attach"',spec)
        outcome=self.send("A neutral reply",obs,"r1",True)
        self.assertTrue(outcome["ok"]);self.assertEqual(outcome["attachment"],"unavailable")
        self.assertEqual(self.w.db.execute("SELECT body,photo FROM messages WHERE nonce='r1'").fetchone()[:],("A neutral reply",None))
        self.assertEqual(self.w.s["lastRoomOutcome"]["attachment"],"unavailable")
        self.assertTrue(self.w.db.execute("SELECT 1 FROM receipts WHERE id='r1'").fetchone())
    def test_exact_capture_binding_and_idempotence(self):
        self.capture("A");obs=self.obs()
        spec=json.dumps(resident_interface.schema({"room_message":["Room chat"]},obs))
        self.assertIn('"attach"',spec)
        self.capture("B")
        result=self.send("Use A",obs,"r2",True)
        self.assertEqual(result["attachment"],"delivered")
        self.assertEqual(self.w.db.execute("SELECT photo FROM messages WHERE nonce='r2'").fetchone()[0],"A")
        self.assertEqual(self.send("Use A",obs,"r2",True)["messageId"],result["messageId"])
        self.assertEqual(self.w.db.execute("SELECT count(*) FROM messages WHERE nonce='r2'").fetchone()[0],1)
        with self.assertRaisesRegex(ValueError,"receipt conflict"):self.send("different",obs,"r2",True)
    def test_missing_selected_capture_never_substitutes_new(self):
        self.capture("A");obs=self.obs();self.capture("B")
        self.w.db.execute("DELETE FROM photos WHERE id='A'")
        result=self.send("A no longer available",obs,"r3",True)
        self.assertTrue(result["ok"]);self.assertEqual(result["attachment"],"unavailable")
        self.assertIsNone(self.w.db.execute("SELECT photo FROM messages WHERE nonce='r3'").fetchone()[0])
    def test_exact_synced_capture_identity_resolves_to_actual_file(self):
        import camera_roll
        w=self.w
        photo='a'*32;video='b'*32;queued='c'*32;unsynced='d'*32
        for uid,kind,status,phone in ((photo,'photo','ready',1),(video,'video','ready',1),
                                     (queued,'photo','queued',0),(unsynced,'video','ready',0)):
            self.capture(uid)
            w.db.execute('INSERT INTO renders(id,created,recipe,status,phone) VALUES(?,?,?,?,?)',
                         (uid,self.now,json.dumps(dict(kind=kind,lens='front',frames=1 if kind=='photo' else 24,fps=24,width=1080,height=1920)),status,phone))
        for uid,ext in ((photo,'.jpg'),(video,'.mp4')):
            self.assertEqual(camera_roll.synced_filename(w.db,uid),uid+ext)
            self.assertEqual(camera_roll.synced_filename(w.db,uid+ext),uid+ext)
        for bad in (photo+'.mp4',video+'.jpg',queued,unsynced,'e'*32,photo[:-1],'/tmp/'+photo+'.jpg','latest'):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                camera_roll.synced_filename(w.db,bad)
        ui=dict(view='a'*64,device='play',apps=['com.zhiliaoapp.musically',android.ROOM],package=android.ROOM,
                internet=True,canCompose=True,nodes=[dict(label='Camera',clickable=True,x=300,y=500,bounds=[200,400,400,600])])
        w.handset(ui,self.now)
        obs=w.observe(self.now)
        self.assertIn(photo+'.jpg',[x['file'] for x in obs['mediaCatalog']['syncedFiles']])
        self.assertIn('capture ID',json.dumps(resident_interface.schema({'phone':['open_media_editor']},obs)))
        decision=dict(action='phone',target='compose',view=ui['view'],input=dict(package='com.zhiliaoapp.musically',media=photo))
        resolved=w.resolve_media_decision(decision);self.assertEqual(decision['input']['media'],photo)
        self.assertEqual(resolved['input']['media'],photo+'.jpg')
        self.assertEqual(android.decision_view(w.device.current(self.now),w.device.current(self.now),resolved),ui['view'])
        op=w.begin(decision,self.now,resident=True)
        cmd=w.handset(ui,self.now+2)['command']
        self.assertEqual(cmd['id'],op);self.assertEqual(cmd['input']['media'],photo+'.jpg')
        self.assertEqual(cmd['target'],'compose')
        self.assertIsNone(w.handset(ui,self.now+3)['command'])

    def test_resident_coordinate_tap_checks_layout_and_accepts_only_matching_controls(self):
        w=self.w
        before=dict(view='a'*64,device='play',apps=['org.example.reader'],package='org.example.reader',internet=True,
                    nodes=[dict(label='Open',clickable=True,x=300,y=500,bounds=[200,400,400,600])])
        w.handset(before,self.now)
        decision=dict(action='phone',target='tap',input=dict(x=321,y=498),view=before['view'])
        after=dict(before,view='b'*64,nodes=[dict(label='Next',clickable=True,x=600,y=700,bounds=[500,600,700,800])])
        w.handset(after,self.now+.1)
        # A changed target invalidates the old coordinates. Exercise the actual
        # normalized device snapshots, including sensitivity and surface fields.
        w.handset(before,self.now+.2)
        original=w.device.current(self.now+.2)
        w.handset(after,self.now+.3)
        with self.assertRaises(ValueError):
            android.decision_view(original,w.device.current(self.now+.3),decision,resident=True)
        self.assertIsNone(w.s.get('activity'))
        newer=dict(before,view='c'*64)
        w.handset(newer,self.now+.4)
        decision['view']=android.decision_view(original,w.device.current(self.now+.4),decision,resident=True)
        self.assertEqual(decision['view'],newer['view'])
        uid=w.begin(decision,self.now+.4,resident=True)
        cmd=w.handset(newer,self.now+1)['command']
        self.assertEqual(cmd['id'],uid)
        self.assertEqual(cmd['input'],decision['input'])
        self.assertEqual(cmd['view'],newer['view'])
        w.ack(dict(id=uid,ok=True),self.now+1.1)
        self.assertTrue(w.s['lastOutcome']['ok'])

    def test_pending_capture_identity_visible_without_android(self):
        import camera_roll as roll
        w=self.w
        for i in range(29):
            uid='%032x'%i
            self.capture(uid)
            roll.enqueue(w.db,uid,self.now+i,roll.exposure(dict(clock=30),dict(action='video',target='front',seconds=2),None,[]))
        w.db.execute("UPDATE renders SET status='ready',phone=1 WHERE id=?",('%032x'%0,))
        obs=w.observe(self.now)
        self.assertEqual(len(obs['mediaCatalog']['pendingCaptures']),28)
        self.assertIn('%032x'%0+'.mp4',[x['file'] for x in obs['mediaCatalog']['syncedFiles']])
        self.assertNotIn('phone',obs['available'])

    def test_active_body_and_independent_recording_keep_correspondence_in_payload(self):
        w=self.w
        w.s['phoneHeld']=True
        uid=w.begin(dict(action='wait',seconds=10),self.now,resident=True)
        obs=self.obs()
        self.assertIn('video',obs['available'])
        self.assertIn('text',obs['available'])
        self.assertIn('memory',obs['available'])
        self.assertNotIn('walk',obs['available']) # body occupied, not correspondence
        obs.update(thinkingDepth='quick',thoughtLane=1,resourceBudget={'capacity':32768})
        body,_,context,_=brain.resident_payload(dict(model='local',vision=False,personality=''),obs,None,None,None,'local',None)
        self.assertIn('room_message',context['available'])
        self.assertIn('video',context['available'])
        variants=body['response_format']['json_schema']['schema']['properties']['operation']['oneOf']
        self.assertTrue(any('room_message' in v['properties']['action']['enum'] for v in variants))
        self.assertEqual(w.db.execute("SELECT count(*) FROM messages WHERE sender='resident'").fetchone()[0],0)
        self.assertTrue(self.send('Independent reply during body activity',obs,'busy-body')['ok'])
        self.assertEqual(w.s['activity']['id'],uid)

    def test_room_send_and_rejection_preserve_inflight_phone(self):
        w=self.w
        ui=dict(view="a"*64,device="play",apps=["org.example.chat",android.ROOM],package="org.example.chat",
                internet=True,nodes=[dict(label="Neutral control",clickable=True,x=300,y=500,bounds=[200,400,400,600])])
        w.handset(ui,self.now)
        obs=self.obs()
        uid=w.begin(dict(action="phone",target="tap",view=ui["view"],input=dict(x=300,y=500),intent="neutral"),self.now,resident=True)
        self.now+=2
        self.assertEqual(w.handset(ui,self.now)["command"]["id"],uid)
        activity=copy.deepcopy(w.s["activity"]);evidence=copy.deepcopy(w.device.action_evidence.context(activity))
        obs=self.obs()
        self.assertIn('text',obs['available'])
        self.assertIn('memory',obs['available'])
        self.assertNotIn('phone',obs['available'])
        obs.update(thinkingDepth='reflect',thoughtLane=2,resourceBudget={'capacity':32768})
        body,_,context,_=brain.resident_payload(dict(model='local',vision=False,personality=''),obs,None,None,None,'local',None)
        self.assertIn('room_message',context['available'])
        self.assertTrue(self.send("Independent reply",obs,"r4")["ok"])
        self.assertEqual(w.s["activity"],activity)
        self.assertEqual(w.device.action_evidence.context(activity),evidence)
        self.assertTrue(self.send("Independent reply",obs,"r4")["ok"])
        self.assertEqual(w.s["activity"],activity)
        new=w.inbox("New unseen owner message","owner-b-neutral",self.now)
        w.acknowledge_room_observation(w.pending_room_messages())
        self.assertEqual(w.s["readThrough"],new)
        self.assertTrue(self.send("Answer from old observation",obs,"r5")["ok"])
        self.assertEqual(w.s["activity"],activity)
        self.assertEqual(w.device.action_evidence.context(activity),evidence)
        w.ack(dict(id=uid,ok=True),self.now)
        self.assertIsNone(w.s["activity"])
        self.assertEqual(w.s["lastOutcome"]["id"],uid)
        self.assertEqual(w.device.action_evidence.current["operation"],uid)
        self.assertEqual(w.s["lastRoomOutcome"]["id"],"r5")

class Admission(unittest.TestCase):
    def test_rebuild_when_cache_opens_and_resize(self):
        stop=threading.Event()
        pool=thought_budget.SharedContext(lambda s:None,stop)
        w=SimpleNamespace(lock=threading.RLock())
        service=SimpleNamespace(thought_budget=pool,world=w,brain={},data=None)
        config=dict(model="neutral",slot=False,vision=True,personality="")
        observation={"available":{"wait":[],"phone":["tap"]},"android":{"package":"org.example.old","nodes":[{"label":"old control","x":100,"y":100}]},"thinkingDepth":"deep","thoughtLane":2,"requestedReasoningTokens":0,
                     "conversation":[],"incomingMessages":[],"residentMind":{},"roomTurns":{"latestOwnerMessageId":1},"localTime":"old"}
        # First payload fits alone, but cannot enter while rapid lane occupies capacity.
        def frame(color):
            data=io.BytesIO();Image.new("RGB",(16,16),color).save(data,"PNG");return data.getvalue()
        old_frame,new_frame=frame("red"),frame("blue")
        current={"observation":observation,"device":{"view":"old"},"eyes":None,"screen":old_frame}
        refreshed=threading.Event();finished=threading.Event();sent=[];dispatch=[];errors=[]
        def refresh():
            refreshed.set();return copy.deepcopy(current)
        def measure(body):
            from resident_context_data import observation_content
            payload=observation_content(body["messages"])
            ctx=json.loads(payload if isinstance(payload,str) else payload[0]["text"])
            return 16384,9000 if ctx["localTime"]=="fresh" else 7000
        def complete(body,headers,kind):
            sent.append(copy.deepcopy(body))
            self.assertEqual(pool.snapshot()["active"]["2"]["prompt"],9000)
            return {"operation":{"action":"wait"}}
        def worker():
            try:brain.resident_choose(config,{},service=service,refresh=refresh,on_dispatch=dispatch.append)
            except Exception as e:errors.append(e)
            finally:finished.set()
        with patch.object(thought_budget,"measure",side_effect=measure),patch.object(brain,"complete_deliberation",side_effect=complete):
            with pool.reserve(1,16384,8200,0):
                t=threading.Thread(target=worker);t.start()
                self.assertTrue(refreshed.wait(2))
                end=time.monotonic()+3
                while "2" not in pool.snapshot()["waiting"] and time.monotonic()<end:time.sleep(.01)
                self.assertIn("2",pool.snapshot()["waiting"]);self.assertFalse(finished.is_set())
                current={"observation":dict(observation,localTime="fresh",available={"wait":[],"text":[],"phone":["tap","type"]},android={"package":"org.example.new","nodes":[{"label":"new editor","editable":True,"focused":True,"x":200,"y":200}]},
                            roomTurns={"latestOwnerMessageId":2},incomingMessages=[{"id":2,"from":"owner","text":"new turn"}]),
                         "device":{"view":"new"},"eyes":None,"screen":new_frame}
            self.assertTrue(finished.wait(5));t.join(2)
        self.assertFalse(errors,errors);self.assertEqual(len(sent),1);self.assertEqual(len(dispatch),1)
        parts=sent[0]["messages"][-2]["content"];ctx=json.loads(parts[0]["text"])
        self.assertEqual(base64.b64decode(parts[-1]["image_url"]["url"].split(",",1)[1]),new_frame)
        self.assertEqual(ctx["android"]["package"],"org.example.new")
        self.assertEqual(ctx["android"]["nodes"][0]["label"],"new editor")
        self.assertIn('"type"',json.dumps(sent[0]["response_format"]))
        self.assertEqual(ctx["localTime"],"fresh")
        self.assertIn("room_message",ctx["available"])
        self.assertEqual(ctx["incomingMessages"][0]["id"],2)
        self.assertNotIn("text",ctx["incomingMessages"][0])
        self.assertEqual(sent[0]["messages"][1]["role"],"user")
        self.assertEqual(sent[0]["messages"][-1]["content"].split("\n",1)[1],"new turn")
        self.assertEqual(dispatch[0]["device"]["view"],"new")
        self.assertEqual(dispatch[0]["observation"]["roomTurns"]["latestOwnerMessageId"],2)
        self.assertEqual(pool.snapshot()["reserved"],0)
    def test_queued_ticket_interrupt_does_not_dispatch_or_leak_reservation(self):
        pool=thought_budget.SharedContext(lambda s:None,threading.Event())
        service=SimpleNamespace(thought_budget=pool,world=SimpleNamespace(lock=threading.RLock()),brain={},data=None)
        cfg=dict(model="neutral",slot=False,vision=False,personality="")
        obs={"available":{"wait":[]},"thinkingDepth":"deep","thoughtLane":2,"requestedReasoningTokens":0,
             "conversation":[],"incomingMessages":[],"residentMind":{}}
        calls=[];dispatch=[];errors=[]
        def refresh():
            calls.append(1)
            if len(calls)>1:raise ValueError("Resident thought interrupted before inference")
            return dict(observation=obs,device=None,eyes=None,screen=None)
        def worker():
            try:brain.resident_choose(cfg,{},service=service,refresh=refresh,on_dispatch=dispatch.append)
            except ValueError as exc:errors.append(str(exc))
        with patch.object(thought_budget,"measure",return_value=(16384,7000)),patch.object(brain,"complete_deliberation") as run:
            with pool.reserve(1,16384,8200,0):
                t=threading.Thread(target=worker);t.start()
                end=time.monotonic()+3
                while "2" not in pool.snapshot()["waiting"] and time.monotonic()<end:time.sleep(.01)
                self.assertIn("2",pool.snapshot()["waiting"])
            t.join(5)
            self.assertFalse(t.is_alive());run.assert_not_called()
        self.assertEqual(errors,["Resident thought interrupted before inference"])
        self.assertFalse(dispatch);self.assertEqual(pool.snapshot()["reserved"],0)

    def test_adjust_rejects_overcommit_and_releases_grant(self):
        pool=thought_budget.SharedContext(lambda s:None,threading.Event())
        with pool.reserve(1,16384,6300,0):
            with pool.reserve(2,16384,6300,0):
                self.assertIsNone(pool.adjust(2,16384,10000,0))
                self.assertLessEqual(pool.snapshot()["reserved"],16384)
            self.assertNotIn("2",pool.snapshot()["active"])
        self.assertEqual(pool.snapshot()["reserved"],0)

if __name__=="__main__":unittest.main()
