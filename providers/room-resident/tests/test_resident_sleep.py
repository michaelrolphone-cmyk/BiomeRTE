"""Exercise real World transitions, bridge polls and loopback-only owner routes."""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request

import resident_nova
import resident_sleep as sleep
import sensenova_android
import sensenova_manual
import server
import test_sensenova_android as bridge
from world import World


def at(value):
    return datetime.fromisoformat(value).replace(tzinfo=sleep.ZONE).timestamp()


BED = at('2026-12-26T00:00')
WAKE = at('2026-12-26T08:00')


class Schedule(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.start(BED-60)

    def start(self, now):
        self.world = World(self.data/'room.sqlite', now)
        self.addCleanup(self.world.db.close)
        self.world.autonomous_resident = True
        self.app = SimpleNamespace(world=self.world, epoch=0, stop=threading.Event(), data=self.data)
        sleep.configure(self.app, now)

    def test_civil_day_boundaries_and_dst(self):
        for date, seconds in [('2026-12-26', 28800), ('2026-03-08', 25200), ('2026-11-01', 32400)]:
            start = at(date+'T00:00')
            end = at(date+'T08:00')
            self.assertEqual(end-start, seconds)
            self.assertFalse(sleep.asleep(self.world, start-.01))
            self.assertTrue(sleep.asleep(self.world, start))
            self.assertTrue(sleep.asleep(self.world, end-.01))
            self.assertFalse(sleep.asleep(self.world, end))
            self.assertEqual(sleep.window(self.world, end)['id'], date)
            self.assertEqual(sleep.status(self.app, start-1)['nextTransition'], start)
            self.assertEqual(sleep.status(self.app, start)['nextTransition'], end)

    def test_midnight_stops_motion_without_claiming_success_or_waking_for_messages(self):
        w = self.world
        uid = w.begin(dict(action='wait', seconds=60), BED-1, resident=True)
        w.s['energy'] = .1
        w.tick(BED)
        self.assertFalse(w.s['paused'])
        self.assertIsNone(w.s['activity'])
        self.assertEqual(w.s['lastOutcome']['id'], uid)
        self.assertFalse(w.s['lastOutcome']['ok'])
        epoch = self.app.epoch
        self.assertEqual(epoch, 1)
        w.inbox('Is that you?', 'message-at-night', BED+10)
        self.assertEqual(w.s['readThrough'], 0)
        for manual in (None, 'fake'):
            with self.assertRaisesRegex(ValueError, 'asleep'):
                w.begin(dict(action='walk'), BED+25, manual_room_command=manual)
        with self.assertRaisesRegex(ValueError, 'asleep'):
            w.resident_correspondence(dict(action='room_message'), {}, BED+35, operation='text')
        self.assertFalse(w.comfort_turn(BED+40))
        self.assertEqual(w.recording_choices(BED+42), [])
        self.assertIsNone(w.phone(WAKE-1)['command'])
        self.assertEqual(self.app.epoch, epoch)
        self.assertGreater(w.s['energy'], .9)
        w.tick(WAKE)
        self.assertEqual(self.app.epoch, epoch+1)
        self.assertEqual(w.s['readThrough'], 0)
        self.assertIsNone(w.s['activity'])
        self.assertTrue(w.begin(dict(action='wait'), WAKE, resident=True))

    def test_no_resume_of_owner_pause_or_model_inference(self):
        w = self.world
        w.pause(True, BED-10)
        w.tick(BED)
        with patch('resident_sleep.time.time', return_value=BED+5):
            for submit in (sensenova_android.submit, sensenova_manual.submit):
                with self.assertRaisesRegex(ValueError, 'asleep'):
                    submit(self.app, dict(command='Explore', sessionId='b'*32))
            self.assertEqual(resident_nova.step(self.app, Mock()), 'asleep')
            self.assertIsNone(w.recovered_android(BED+5))
        w.tick(WAKE)
        self.assertTrue(w.s['paused'])
        with self.assertRaises(ValueError):
            w.begin(dict(action='wait'), WAKE, resident=True)

    def test_nova_inference_crossing_sleep_and_wake_is_discarded(self):
        def predict(payload):
            self.world.tick(BED)
            self.world.tick(WAKE)
            return {'action':'walk'}
        guarded = sleep.ManualProvider(self.app, SimpleNamespace(predict=predict))
        with patch('resident_sleep.time.time', side_effect=[BED-1, WAKE]):
            with self.assertRaisesRegex(ValueError, 'interrupted'):
                guarded.predict({})
        self.assertIsNone(self.world.s['activity'])

    def test_edit_across_midnight_persists_and_retains_pause(self):
        self.world.pause(True, BED-45)
        result = sleep.set_start(self.app, {'start':'22:30'}, BED-30)
        self.assertTrue(result['asleep'])
        self.assertEqual(result['end'], '06:30')
        self.assertEqual(result['nextTransition'], at('2026-12-26T06:30'))
        self.world.db.close()
        self.start(BED+5)
        self.assertEqual(sleep.window(self.world, BED+5)['id'], '2026-12-25')
        self.assertEqual(self.world.sleep_start, '22:30')
        for invalid in ('1:2', '23:60', None, '24:00', '18:00Z'):
            with self.assertRaises(ValueError):
                sleep.set_start(self.app, {'start':invalid}, BED+5)
        self.assertFalse(sleep.set_start(self.app, {'start':'02:00'}, BED+6)['asleep'])
        self.assertTrue(self.world.s['paused'])

    def test_one_night_delay_preserves_normal_wake_and_expires(self):
        spec = {"night":"2026-12-26","start":"2026-12-26T02:00"}
        result = sleep.set_start(self.app, {"override":spec}, BED-30)
        start = at("2026-12-26T02:00")
        self.assertEqual((result["start"],result["end"]),("00:00","08:00"))
        self.assertEqual(result["nextTransition"],start)
        self.assertEqual(result["effective"]["endAt"],WAKE)
        self.assertFalse(result["override"]["customWake"])
        epoch = self.app.epoch
        self.world.tick(BED)
        self.assertFalse(sleep.asleep(self.world,BED))
        self.assertEqual(self.app.epoch,epoch)
        self.world.tick(start)
        self.assertTrue(sleep.asleep(self.world,start))
        self.world.tick(WAKE)
        self.assertFalse(sleep.asleep(self.world,WAKE))
        self.assertIsNone(sleep.status(self.app,WAKE)["override"])
        tomorrow=at("2026-12-27T00:00")
        self.assertEqual(sleep.status(self.app,WAKE)["nextTransition"],tomorrow)
        self.assertEqual(sleep.window(self.world,tomorrow)["previousEnd"],WAKE)
        self.assertTrue(sleep.asleep(self.world,tomorrow))
        self.world.db.close()
        self.start(WAKE+2)
        self.assertFalse(sleep.asleep(self.world,WAKE+2))
        self.assertEqual(sleep.status(self.app,WAKE+2)["nextTransition"],tomorrow)

    def test_explicit_custom_wake_and_atomic_recurring_restore(self):
        shifted = sleep.set_start(self.app, {"start":"02:00"}, BED-45)
        self.assertEqual(shifted["end"],"10:00")
        spec={"night":"2026-12-26","start":"2026-12-26T02:00","end":"2026-12-26T10:00"}
        result=sleep.set_start(self.app, {"start":"00:00","override":spec}, BED-30)
        wake=at("2026-12-26T10:00")
        self.assertFalse(result["asleep"])
        self.assertEqual((result["start"],result["end"]),("00:00","08:00"))
        self.assertEqual(result["effective"]["endAt"],wake)
        self.assertTrue(result["override"]["customWake"])
        self.assertFalse(sleep.asleep(self.world,BED))
        self.assertTrue(sleep.asleep(self.world,WAKE))
        self.world.tick(wake)
        self.assertFalse(sleep.asleep(self.world,wake))
        self.assertIsNone(sleep.status(self.app,wake)["override"])
        tomorrow=at("2026-12-27T00:00")
        self.assertEqual(sleep.window(self.world,tomorrow)["previousEnd"],wake)
        self.assertEqual(sleep.status(self.app,wake)["nextTransition"],tomorrow)
        # A clear after expiry must not resurrect the ordinary interval.
        sleep.set_start(self.app,{"override":None},wake+1)
        self.assertEqual(sleep.window(self.world,tomorrow)["previousEnd"],wake)

    def test_short_night_never_resleeps_and_can_clear_pending(self):
        short = {"night":"2026-12-26","start":"2026-12-26T00:00","end":"2026-12-26T06:00"}
        sleep.set_start(self.app,{"override":short},BED-30)
        early=at("2026-12-26T06:00")
        self.world.tick(BED)
        self.world.tick(early)
        self.assertFalse(sleep.asleep(self.world,early+60))
        self.assertIsNone(sleep.status(self.app,early+60)["override"])
        self.assertEqual(sleep.window(self.world,at("2026-12-27T00:00"))["previousEnd"],early)
        future={"night":"2026-12-27","start":"2026-12-27T03:00"}
        sleep.set_start(self.app,{"override":future},early+60)
        result=sleep.set_start(self.app,{"override":None},early+61)
        self.assertIsNone(result["override"])
        self.assertEqual(result["nextTransition"],at("2026-12-27T00:00"))
        self.assertEqual(sleep.window(self.world,at("2026-12-27T00:00"))["previousEnd"],early)

    def test_bedtime_crossing_midnight_and_nonexistent_dst_time(self):
        # A night can move across midnight but retains the recurring night's ID.
        now=BED-30
        spec={"night":"2026-12-25","start":"2026-12-26T02:00"}
        result=sleep.set_start(self.app,{"start":"22:30","override":spec},now)
        self.assertEqual(result["effective"]["endLocal"],"2026-12-26T06:30")
        self.assertFalse(sleep.asleep(self.world,at("2026-12-25T22:30")))
        self.assertFalse(sleep.asleep(self.world,BED))
        self.assertTrue(sleep.asleep(self.world,at("2026-12-26T02:00")))
        self.assertEqual(sleep.window(self.world,at("2026-12-26T02:01"))["id"],"2026-12-25")
        self.assertFalse(sleep.asleep(self.world,at("2026-12-26T06:30")))
        with self.assertRaisesRegex(ValueError,"does not exist"):
            sleep._local_stamp("2026-03-08T02:30")
        self.assertEqual(sleep._local_stamp("2026-11-01T01:30",1)-sleep._local_stamp("2026-11-01T01:30",0),3600)
        # Invalid overlapping intervals are not published.
        before=dict(self.world.s["sleepOverrides"])
        with self.assertRaisesRegex(ValueError,"overlapping"):
            sleep.set_start(self.app,{"override":{"night":"2026-12-25","start":"2026-12-25T04:00","end":"2026-12-26T10:00"}},now+2)
        self.assertEqual(before,self.world.s["sleepOverrides"])

    def test_restart_after_missed_night_never_completes_stale_actions(self):
        w = self.world
        w.begin(dict(action='wait', seconds=80), BED-1, resident=True)
        w.db.close()
        self.start(WAKE+30)
        self.assertFalse(sleep.asleep(self.world, WAKE+30))
        self.assertIsNone(self.world.s['activity'])
        self.assertFalse(self.world.s['lastOutcome']['ok'])
        self.assertEqual(self.world.s['time'], WAKE+30)

    def test_bedside_approach_is_voluntary_and_interruptible(self):
        w = World(self.data/'rig.sqlite', BED-15, portrait=True, silk=True)
        self.addCleanup(w.db.close)
        service = SimpleNamespace(world=w, epoch=1)
        sleep.configure(service, BED-15)
        w.begin(dict(action='sit', target=''), BED-1, resident=True)
        w.tick(BED)
        self.assertEqual(w.s['posture'], 'standing')
        w.tick(WAKE)
        self.assertIsNone(w.s['activity'])
        self.assertFalse(w.s['lastOutcome']['ok'])
        w.begin(dict(action='sit', target=''), WAKE+1, resident=True)
        w.tick(WAKE+30)
        self.assertEqual(w.s['posture'], 'sitting')
        self.assertTrue(w.s['lastOutcome']['ok'])

    def test_late_receipt_is_accepted_without_allowing_a_transport_retry(self):
        for ok in (True, False):
            fixture = bridge.AndroidManual()
            fixture.setUp()
            self.addCleanup(fixture.doCleanups)
            fixture.select()
            uid = fixture.pair(fixture.ui, 12)['id']
            svc = fixture.svc
            svc.epoch = 0
            w = svc.world
            w.s['time'] = BED-2
            sleep.configure(svc, BED-2)
            w.tick(BED)
            self.assertIsNone(fixture.pair(fixture.ui, BED+1))
            receipt = dict(id=uid, ok=ok, inputStarted=ok, retryableBeforeInput=not ok)
            w.ack(receipt, BED+2)
            w.ack(receipt, BED+3)
            self.assertIsNone(w.s.get('residentPendingAndroid'))
            self.assertIsNone(fixture.pair(fixture.ui, WAKE))
            self.assertEqual(sensenova_android.status(svc, 'a'*32)['outcome']['ok'], ok)

    def test_unissued_and_issued_bridge_operations_cannot_replay_at_wake(self):
        for issued in (False, True):
            fixture = bridge.AndroidManual()
            fixture.setUp()
            self.addCleanup(fixture.doCleanups)
            fixture.select()
            if issued:
                self.assertEqual(fixture.pair(fixture.ui, 12)['target'], 'tap')
            svc = fixture.svc
            svc.epoch = 0
            w = svc.world
            w.s['time'] = BED-2
            sleep.configure(svc, BED-2)
            self.assertIsNone(fixture.pair(fixture.ui, BED))
            self.assertIsNone(fixture.pair(fixture.ui, WAKE))
            self.assertIsNone(w.s.get('residentPendingAndroid'))
            row = sensenova_android.status(svc, 'a'*32)
            self.assertEqual(row['outcome']['uncertain'], issued)
            self.assertEqual(row['outcome']['notExecuted'], not issued)
            self.assertFalse(row['executed'])

    def test_compute_reconciliation_outside_world_lock(self):
        self.world.tick(BED)
        def reconcile(data, sleeping, day, now, *, window_start):
            self.app.stop.set()
            self.assertTrue(sleeping)
            self.assertEqual((day, window_start), ('2026-12-26', BED))
            self.assertFalse(self.world.lock._is_owned())
            return dict(summary='compute off')
        with patch('resident_sleep_compute.reconcile', side_effect=reconcile), \
             patch('resident_sleep.time.time', return_value=BED+3), \
             patch.object(self.app.sleep_changed, 'wait', return_value=True):
            sleep.run(self.app)
        self.assertEqual(sleep.status(self.app, BED+4)['compute']['summary'], 'compute off')

    def test_schedule_is_visible_and_editable_only_by_owner(self):
        app = server.Resident(self.data/'http')
        self.addCleanup(app.world.db.close)
        http = server.Server(app, 0)
        self.addCleanup(http.server_close)
        t = threading.Thread(target=http.serve_forever, daemon=True)
        t.start()
        self.addCleanup(t.join, 3)
        self.addCleanup(http.shutdown)
        def call(role, start=None):
            path = '/api/state' if start is None else '/api/sleep'
            body = None if start is None else json.dumps(start if isinstance(start,dict) else {'start':start}).encode()
            req = urllib.request.Request('http://127.0.0.1:%d%s' % (http.server_address[1], path),
                data=body, headers={'Authorization':'Bearer '+app.keys[role], 'Content-Type':'application/json'})
            with urllib.request.urlopen(req, timeout=3) as r:
                return json.load(r)
        self.assertEqual(call('owner')['sleep']['timezone'], 'America/Boise')
        self.assertNotIn('sleep', call('renderer'))
        for role in ('phone', 'coach', 'renderer'):
            with self.assertRaises(urllib.error.HTTPError):
                call(role, '19:00')
        self.assertEqual(call('owner', '20:15')['end'], '04:15')
        self.assertEqual(call('owner')['sleep']['start'], '20:15')
        state=call('owner')['sleep']
        planned=state['effective']
        # Schedule exactly the currently reported effective night rather than
        # inventing the loopback test clock.
        override={"night":planned['night'],"start":planned['startLocal'],"end":planned['endLocal']}
        for role in ('phone','coach','renderer'):
            with self.assertRaises(urllib.error.HTTPError):
                call(role,{'override':override})
        value=call('owner',{'override':override})
        self.assertEqual(value['start'],'20:15')
        self.assertEqual(value['override']['night'],override['night'])
        self.assertIsNone(call('owner',{'override':None})['override'])

class StudyHold(unittest.TestCase):
    setUp=Schedule.setUp
    start=Schedule.start
    def test_continuous_exact_nomination_preserves_generation_across_midnight(self):
        import tiktok_study as study
        w=self.world
        study.initialize(w.db)
        with w.db:w.db.execute("INSERT INTO tiktok_study_requests VALUES(?,?)",('@solo',BED-50))
        original={'night':'2026-12-26','start':'2026-12-26T00:00','end':'2026-12-27T00:00'}
        sleep.set_start(self.app,{'override':original},BED-20)
        w.tick(BED+1)
        previous=sleep.window(w,BED+1)
        gen=w.sleep_generation;epoch=self.app.epoch
        self.app.model_priority=SimpleNamespace(active=False);self.app.brain={}
        clock=Mock(return_value=BED+1)
        admitted=study.Study(self.app,previous,clock=clock)
        result=sleep.set_start(self.app,{'studyHold':{'handle':'@solo','added':BED-50}},BED+2)
        self.assertTrue(result['studyHold'])
        self.assertIsNone(result['nextTransition'])
        self.assertEqual(w.sleep_generation,gen)
        self.assertEqual(self.app.epoch,epoch)
        for now in (at('2026-12-27T00:00'),at('2026-12-27T08:01')):
            w.tick(now)
            self.assertTrue(sleep.asleep(w,now))
            self.assertTrue(sleep.same_sleep_interval(w,previous,now))
            clock.return_value=now
            admitted.check_analysis()
            self.assertEqual(w.sleep_generation,gen)
        now=at('2026-12-27T08:02')
        with w.db:
            for section in study.SECTIONS:
                w.db.execute("INSERT INTO tiktok_study_scans VALUES(?,?,?,?,?)",('@solo',section,'complete',now,now))
            self.assertTrue(sleep.same_sleep_interval(w,previous,now))  # final result may commit
        w.tick(now)
        self.assertFalse(sleep.asleep(w,now))
        self.assertNotIn('studySleepHold',w.s)
        self.assertEqual(w.sleep_start,'00:00')
        self.assertEqual(sleep.status(self.app,now)['nextTransition'],at('2026-12-28T00:00'))
