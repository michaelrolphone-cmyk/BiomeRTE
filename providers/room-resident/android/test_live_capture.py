import json
import io
import struct
import unittest
from unittest.mock import Mock, patch

import bridge
import live_capture as live


class CaptureTests(unittest.TestCase):
    @staticmethod
    def clocked(seq,shot,frame=b"\xff\xd8test\xff\xd9"):
        meta=(f'com.example/.Main\n720 1280\n<hierarchy capture-seq="{seq}" guest-ms="12345000" '
              f'shot-ns="{shot}" captured-ns="{shot+10000000}" ready-ns="{shot+20000000}">'
              '<node text="OK" bounds="[0,0][80,80]"/></hierarchy>').encode()
        return struct.pack(">II",len(meta),len(frame))+meta+frame

    def test_fragmented_packets_clock_and_queue_delay(self):
        class Fragment(io.BytesIO):
            def read(self,n):return super().read(min(3,n))
        stream=Fragment(self.clocked(1,1_000_000_000)+self.clocked(2,1_100_000_000))
        clock=live.StreamClock()
        first=live.packet(stream)
        clock.observe(first,now=101.02,wall=4001.02)
        second=live.packet(stream)
        clock.observe(second,now=101.62,wall=4001.62)
        self.assertAlmostEqual(second.timing['capturedAt'],4001.10)
        self.assertEqual(second.timing['receivedAt'],4001.62)
        self.assertEqual(second.timing['transportMs'],500)
        self.assertEqual(second.timing['screenshotMs'],10)
        self.assertEqual(second.timing['captureMs'],20)
        self.assertEqual(second.timing['guestAt'],12345)
        with self.assertRaises(ValueError):clock.observe(first,now=102,wall=4002)
        obs=[bridge.handset.observation(Mock(),c[0],None,capture=c) for c in (first,second)]
        self.assertEqual(obs[0]['view'],obs[1]['view'])
        self.assertEqual(obs[1]['captureTiming'],second.timing)

    def test_no_pixels_on_transition_or_lock(self):
        for reason in ('transition focus','transition display','locked keyguard','unavailable screenshot'):
            raw=('@state '+reason).encode()
            result=live.packet(io.BytesIO(struct.pack(">II",len(raw),0)+raw))
            self.assertEqual(result,("",0,0,b"",b""))
            state=bridge.handset.observation(Mock(),result[0],None,capture=result)
            self.assertEqual([state['captureState'],state['captureReason']],reason.split())
            self.assertTrue(state['sensitive'])
            self.assertEqual(state['nodes'],[])

    def test_native_barrier_excludes_delayed_pre_action_frames(self):
        import os,time
        reader,writer=os.pipe()
        proc=Mock()
        proc.stdout=os.fdopen(reader,'rb',buffering=0)
        proc.kill.side_effect=lambda:os.close(writer)
        with patch.object(live.subprocess,'Popen',return_value=proc):
            stream=live.Capture(Mock(physical=False,mode='play',serial='emulator-test',adb=Mock(return_value=b'')),'jar')
        self.addCleanup(stream.close)
        def request(line):
            self.assertRegex(line,rb'^sync [a-f0-9]{32}\n$')
            marker=b'@'+line.strip()
            # The stream is in order but the first two frames spent time
            # queued behind a slow writer and arrive AFTER the action.
            os.write(writer,self.clocked(1,100000000)+self.clocked(2,200000000)+
                     struct.pack('>II',len(marker),0)+marker+self.clocked(3,300000000))
        proc.stdin.write.side_effect=request
        after=time.monotonic()
        self.assertEqual(stream.take(after).timing['sequence'],3)
        os.write(writer,self.clocked(4,400000000))
        self.assertEqual(stream.take(after).timing['sequence'],4)
        proc.stdin.write.assert_called_once()

    def test_packet(self):
        meta=b"example/.Home\n720 1280\n<hierarchy/>"
        frame=b"\xff\xd8test\xff\xd9"
        raw=struct.pack(">II",len(meta),len(frame))+meta+frame
        self.assertEqual(live.packet(io.BytesIO(raw)),("example/.Home",720,1280,b"<hierarchy/>",frame))
        for bad in (raw[:-1],raw[:-1]+b"x",struct.pack(">II",10,4500001)):
            with self.assertRaises(ValueError):
                live.packet(io.BytesIO(bad))

    def test_exact_editor_receipt_and_malformed_frame(self):
        ident="a"*32
        for status in ("ok","rejected"):
            meta=f"@edit {ident} {status}".encode()
            self.assertEqual(live.packet(io.BytesIO(struct.pack(">II",len(meta),0)+meta)),
                             ("@edit",0,0,meta,b""))
        meta=b"arbitrary payload"
        with self.assertRaises(ValueError):
            live.packet(io.BytesIO(struct.pack(">II",len(meta),0)+meta))

    def test_literal_editor_readback_requires_full_exact_value(self):
        from xml.sax.saxutils import escape
        component="com.example.chat/.Thread"
        def sample(value, y=32, private=False):
            raw=escape(value).replace('"','&quot;').replace('\t','&#9;').replace('\n','&#10;').replace('\r','&#13;')
            xml=('<hierarchy><node package="com.example.chat" class="android.widget.EditText" '
                 f'editable="true" focused="true" showing-hint="false" text="{raw}" '
                 f'bounds="[0,{y}][720,{y+96}]" password="{str(private).lower()}"/></hierarchy>').encode()
            return (component,720,1280,xml,b"frame")
        first=sample("Old")
        field,_=live.Capture.editor(first,component)
        stream=live.Capture.__new__(live.Capture)
        stream.lock=live.threading.Condition()
        stream.receipts={};stream.dead=False;stream.proc=Mock()
        def write(data):
            import base64
            parts=data.decode().rstrip("\n").split(" ")
            self.assertEqual(base64.b64decode(parts[6]).decode(),"Old")
            expected=base64.b64decode(parts[7]).decode()
            self.assertEqual(expected,("A deliberate café question? ✨ 🧑‍🎨 100%s\n\t" + "長✨"*700))
            pass # Simulate a delayed/lost transport receipt; fresh exact editor proves the effect.
        stream.proc.stdin.write.side_effect=write
        stream.editor_frame=Mock(side_effect=[(1,first),(300,first),(600,sample(("A deliberate café question? ✨ 🧑‍🎨 100%s\n\t" + "長✨"*700),64))])
        stream.edit_text(component,field,("A deliberate café question? ✨ 🧑‍🎨 100%s\n\t" + "長✨"*700),True)
        self.assertEqual(stream.editor_frame.call_count,3)
        stream.proc.stdin.write.assert_called_once()
        initial = "A deliberate café question? ✨ 🧑‍🎨 100%s\n\t" + "長✨"*700
        extra = "\r\nNext line 🌈"
        current = sample(initial)
        focused,_=live.Capture.editor(current,component)
        stream.proc.stdin.write.reset_mock()
        def append_receipt(data):
            import base64
            parts=data.decode().rstrip("\n").split(" ")
            self.assertEqual(base64.b64decode(parts[6]).decode(),initial)
            self.assertEqual(base64.b64decode(parts[7]).decode(),initial+extra)
            pass # Simulate a delayed/lost transport receipt; fresh exact editor proves the effect.
        stream.proc.stdin.write.side_effect=append_receipt
        stream.editor_frame=Mock(side_effect=[(1000,current),(1300,current),(1600,sample(initial+extra))])
        stream.edit_text(component,focused,extra,False)
        stream.proc.stdin.write.assert_called_once()
        with self.assertRaises(bridge.handset.Declined):
            live.Capture.editor(sample("private",private=True),component)
        with self.assertRaises(bridge.handset.Declined):
            live.Capture.editor(first,"com.example.other/.Other")

    def test_completed_no_effect_releases_bridge_and_wrong_field_is_uncertain(self):
        from concurrent.futures import Future
        component="com.example.chat/.Thread"
        def sample(text, ident="first"):
            xml=(f'<hierarchy><node package="com.example.chat" class="android.widget.EditText" '
                 f'resource-id="{ident}" editable="true" focused="true" showing-hint="false" '
                 f'text="{text}" bounds="[0,32][720,128]" password="false"/></hierarchy>').encode()
            return (component,720,1280,xml,b"frame")
        original=sample("Old")
        field,_=live.Capture.editor(original,component)
        def scenario(frames, receipt):
            stream=live.Capture.__new__(live.Capture)
            stream.lock=live.threading.Condition()
            stream.receipts={};stream.dead=False;stream.proc=Mock()
            def issued(data):
                key=data.decode().split(" ")[1]
                if receipt:stream.receipts[key]=receipt
            stream.proc.stdin.write.side_effect=issued
            stream.editor_frame=Mock(side_effect=[(1,original)]+frames)
            return stream
        write=scenario([(100,original),(600,original)],("ok",500))
        job=Future()
        try:write.edit_text(component,field,"New",True)
        except bridge.handset.Declined as error:job.set_exception(error)
        self.assertTrue(job.done())
        self.assertIn("observed original text unchanged",str(job.exception()))
        self.assertEqual(write.editor_frame.call_count,3)
        write.proc.stdin.write.assert_called_once()
        phone=bridge.Handset("test","play","emulator-5580")
        self.addCleanup(phone.worker.shutdown)
        phone.editing=("edit",job)
        phone.refresh_at=float("inf")
        phone.acknowledge=Mock()
        phone.poll_snapshot=Mock()
        phone.poll()
        self.assertIsNone(phone.editing)
        self.assertFalse(phone.receipt["ok"])
        self.assertNotIn("uncertain",phone.receipt)
        with patch.object(bridge.handset,"validate"), patch.object(bridge.handset,"focus",return_value=component), patch.object(bridge.handset,"perform",return_value=None) as action:
            phone.dispatch(dict(id="next",target="tap"),dict(package="com.example.chat"),component)
            action.assert_called_once()
            self.assertTrue(phone.receipt["ok"])
        wrong=scenario([(600,sample("New","second"))],("ok",500))
        with self.assertRaises(bridge.handset.Uncertain):wrong.edit_text(component,field,"New",True)
        lost=scenario([(100,original),EOFError()],None)
        with self.assertRaises(bridge.handset.Uncertain):lost.edit_text(component,field,"New",True)
        late=scenario([(100,original),(600,sample("New"))],("ok",500))
        late.edit_text(component,field,"New",True)
        late.proc.stdin.write.assert_called_once()

    @patch("bridge.call",return_value=(200,None,b"{}"))
    def test_private_drops_pixels_and_uses_no_adb(self,call):
        phone=bridge.Handset("test","play","emulator-5580")
        phone.refresh_at=float("inf")
        phone.adb=Mock(side_effect=AssertionError)
        phone.capture_stream=Mock()
        for name in (bridge.handset.APP+"/.Activity","", "example/.Main"):
            phone.capture_stream.take.return_value=(name,720,1280,b"invalid",b"\xff\xd8pixels\xff\xd9")
            phone.poll()
            payload=call.call_args.args[3]
            self.assertEqual(payload[4+int.from_bytes(payload[:4],"big"):],b"")
        phone.capture_stream.take.return_value=(bridge.handset.APP+"/.Activity",720,1280,b"<hierarchy></hierarchy>",b"\xff\xd8pixels\xff\xd9")
        phone.poll()
        payload=call.call_args.args[3]
        self.assertEqual(payload[4+int.from_bytes(payload[:4],"big"):],b"\xff\xd8pixels\xff\xd9")

    def test_window_focus_matches_stream_component(self):
        for activity in (".Home", "com.example.Home", "com.other.Home"):
            adb=Mock(return_value=f"mCurrentFocus=Window{{abc u0 com.example/{activity}}}".encode())
            expected=activity if activity.startswith("com.other.") else ".Home"
            self.assertEqual(bridge.handset.focus(adb),"com.example/"+expected)

    @patch("bridge.call",return_value=(200,None,b'{"ownerPreview":"ticket"}'))
    def test_auth_frames_never_use_shared_display(self,call):
        phone=bridge.Handset("test","play","emulator-5580")
        phone.refresh_at=float("inf")
        phone.capture_stream=Mock()
        phone.adb=Mock(side_effect=AssertionError)
        for name in ["com.google.android.gms/.SignInActivity","app.example/.Login"]:
            phone.capture_stream.take.return_value=(name,720,1280,
                b'<hierarchy><node password="true"/></hierarchy>',b"private-jpeg")
            phone.poll()
            self.assertNotIn(b"private-jpeg",call.call_args_list[-2].args[3])
            self.assertEqual(call.call_args.args[2:4],("/api/owner-preview",b"private-jpeg"))

    def test_gesture_requires_matching_foreground_and_unlocked_play(self):
        phone=bridge.Handset("test","play","emulator-5580")
        phone.locked=Mock(return_value=False)
        phone.adb=Mock(return_value=b"mCurrentFocus=Window{x u0 com.example/.Main}")
        gesture=dict(view='a',target='tap',input=dict(x=500,y=500))
        args=(gesture,dict(view='a',sensitive=True),'com.example/.Main',('',720,1280))
        phone.owner_gesture(*args)
        phone.adb.assert_called_with('shell','input','tap','360','640')
        for change in [dict(target='type'),dict(view='b')]:
            with self.assertRaises(bridge.handset.Declined):
                phone.owner_gesture(dict(gesture,**change),*args[1:])
        phone.locked.return_value=True
        with self.assertRaises(bridge.handset.Declined):phone.owner_gesture(*args)

    def test_retry_after_failed_launch_and_lost_stream(self):
        phone=Mock()
        first,second=Mock(),Mock()
        with patch.object(live,"build",return_value="jar"), \
             patch.object(live,"Capture",side_effect=[OSError(),first,second]) as start, \
             patch.object(live.time,"monotonic",return_value=0) as clock:
            with live.session(phone,Mock(root=live.Path("."))) as ensure:
                self.assertIsNone(phone.capture_stream)
                clock.return_value=14
                ensure()
                self.assertEqual(start.call_count,1)
                clock.return_value=15
                ensure()
                self.assertIs(phone.capture_stream,first)
                first.close()
                phone.capture_stream=None
                ensure()
                self.assertIsNone(phone.capture_stream)
                clock.return_value=30
                ensure()
                self.assertIs(phone.capture_stream,second)
                clock.return_value=90
                ensure()
                self.assertEqual(start.call_count,3)
            second.close.assert_called_once()
            self.assertIsNone(phone.capture_stream)

    def test_warm_capture_loss_runs_snapshot_before_next_stream_start(self):
        # Old behavior restarted immediately: its deadline was fixed at
        # stream creation, and poll returned before taking any snapshot.
        phone=bridge.Handset("test","play","emulator-5580")
        phone.refresh_at=float("inf")
        first,second=Mock(),Mock()
        first.take.side_effect=EOFError()
        with patch.object(live,"build",return_value="jar"), \
             patch.object(live,"Capture",side_effect=[first,second]) as start, \
             patch.object(live.time,"monotonic",return_value=0) as clock, \
             patch.object(phone,"poll_snapshot") as snapshot:
            with live.session(phone,Mock(root=live.Path("."))) as ensure:
                self.assertIs(phone.capture_stream,first)
                clock.return_value=120  # warmed stream; initial retry elapsed
                phone.poll()
                first.close.assert_called_once()
                snapshot.assert_called_once()
                self.assertTrue(phone.capture_fallback_pending)
                self.assertEqual(phone.capture_retry_at,135)
                ensure();self.assertIsNone(phone.capture_stream)
                self.assertEqual(start.call_count,1)
                clock.return_value=134.9
                ensure();phone.poll()
                self.assertEqual(snapshot.call_count,2)
                self.assertEqual(start.call_count,1)
                clock.return_value=135
                ensure()
                self.assertIs(phone.capture_stream,second)
                self.assertEqual(start.call_count,2)

    def test_recovered_snapshot_publishes_current_frame_and_control_state(self):
        phone=bridge.Handset("test","play","emulator-5580")
        phone.capture_fallback_pending=True
        component="com.example.chat/.Thread"
        state=dict(package="com.example.chat",sensitive=False,view="a"*64,nodes=[])
        with patch.object(bridge.handset,"focus",return_value=component), \
             patch.object(bridge.handset,"observation",return_value=state), \
             patch.object(phone,"capture",return_value=b"fresh"), \
             patch.object(bridge,"snapshot_jpeg",return_value=b"\xff\xd8fresh-image\xff\xd9"), \
             patch.object(phone,"screen") as screen, \
             patch.object(phone,"post") as post, \
             patch.object(bridge,"call",return_value=(200,None,b'{"command":{"id":"gesture"}}')) as call, \
             patch.object(phone,"dispatch") as dispatch:
            phone.last_observed_receipt="previous"
            phone.poll_snapshot()
            screen.assert_not_called();post.assert_not_called();call.assert_called_once()
            self.assertEqual(call.call_args.args[1:3],("POST","/api/handset"))
            self.assertEqual(call.call_args.args[4],"application/x-room-android")
            body=call.call_args.args[3];size=int.from_bytes(body[:4],"big")
            meta=json.loads(body[4:4+size])
            self.assertEqual(meta["view"],"a"*64);self.assertEqual(meta["afterReceipt"],"previous")
            self.assertEqual(meta["bridgeInstance"],phone.bridge_instance)
            self.assertEqual(body[4+size:],b"\xff\xd8fresh-image\xff\xd9")
            dispatch.assert_called_once_with({"id":"gesture"},state,component)
            self.assertFalse(phone.capture_fallback_pending)

    def test_real_focus_transition_can_span_anr_without_extending_frame_age(self):
        stream=live.Capture.__new__(live.Capture)
        stream.lock=live.threading.Condition()
        stream.started=0
        stream.dead=False
        stream.last_frame=2
        with patch.object(live.time,"monotonic",return_value=12) as clock:
            stream.latest=(12,live.empty("transition","focus"))
            held=stream.take()
            self.assertEqual(held.state,"transition")
            self.assertFalse(held[4])
            self.assertEqual(stream.last_frame,2)
            clock.return_value=17
            stream.latest=(17,live.empty("transition","focus"))
            with self.assertRaises(EOFError):stream.take()

    def test_empty_packets_cannot_keep_a_failed_session_alive(self):
        stream=live.Capture.__new__(live.Capture)
        stream.lock=live.threading.Condition()
        stream.started=0
        stream.dead=False
        stream.last_frame=2
        empty=("",0,0,b"",b"")
        with patch.object(live.time,"monotonic",return_value=4) as clock:
            stream.latest=(4,empty)
            self.assertEqual(stream.take(),empty)
            clock.return_value=11
            stream.latest=(11,empty)
            with self.assertRaises(EOFError):
                stream.take()

    def test_slow_start_never_replays_or_discloses_old_pixels(self):
        stream=live.Capture.__new__(live.Capture)
        stream.lock=Mock()
        stream.lock.__enter__=Mock()
        stream.lock.__exit__=Mock(return_value=False)
        stream.lock.wait_for.return_value=False
        stream.started=0
        stream.last_frame=None
        stream.dead=False
        stream.latest=None
        with patch.object(live.time,"monotonic",return_value=7) as clock:
            self.assertEqual(stream.take(),("",0,0,b"",b""))
            clock.return_value=15
            with self.assertRaises(EOFError):
                stream.take()

    @patch("live_capture.threading.Thread")
    @patch("live_capture.subprocess.Popen")
    @patch("live_capture.time.sleep")
    def test_retry_waits_for_snapshot_process(self,sleep,popen,thread):
        phone=Mock(physical=False,mode="play",serial="emulator-5580")
        phone.adb.side_effect=[b"",b"",b"",b"NAME\nuiautomator\n",b"NAME\n"]
        live.Capture(phone,"capture.jar")
        sleep.assert_called_once_with(.25)
        self.assertEqual(popen.call_args.args[0][3:5],["shell","-T"])
