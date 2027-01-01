"""Offline replay against the real Room validator and paired study command path."""
import io
import sqlite3
from contextlib import nullcontext
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
import phone_control as android
import tiktok_study_android as study
import tiktok_study as ledger
import tiktok_study_owner as owner


def jpeg(shade):
    out = io.BytesIO()
    Image.new('RGB', (160,320), (shade,)*3).save(out, 'JPEG')
    return out.getvalue()


def n(label, x, y, **kw):
    return dict(label=label,x=x,y=y,clickable=True,**kw)


def profile(name, own=False):
    return [n(name,500,140), n('Following',245,216), n('Followers',505,218),
            n('Likes',738,216), n('Edit profile' if own else 'Friends',500,279)]


class Bridge:
    """Only wait() simulates Android. Browser calls, checks and planning are real."""
    def __init__(self):
        self.page, self.seq, self.trace = 'launcher', 0, []
        self.query, self.hint, self.editor = '', 'Search TikTok', 'b'*32
        self.result, self.opened, self.private = '@solo', '@solo', False
        self.wait_results = 0
        self.device_mode='play';self.relationship='Follow';self.follow_effect='Following';self.follow_ack=True
        self.after = None
        self.world = SimpleNamespace(s={'paused':False},lock=threading.RLock(),sleep_generation=7)
        self.world.device = SimpleNamespace(current=lambda now:self.ui, dispatch=android.Handset.dispatch.__get__(self),
                                            manual=None,await_next=False,session='session',lineage={})
        self.phone_ready = self
        self.paint()

    def paint(self):
        page = self.page
        self.seq += 1
        if page == 'launcher':
            nodes = [n('TikTok',370,490)]
        elif page == 'feed':
            nodes = [n('For You',510,90),n('Friends',210,950),n('Home',90,950),n('Profile, tab',903,950),
                     n('Search',924,80)]
        elif page == 'mine':
            nodes = profile('@sophia',True) + [n('Home',90,950)]
        elif page in ('entry','search','top','users'):
            nodes = [n(self.query or self.hint,412,87,editable=True,focused=page=='search',
                       showingHint=not self.query,editorState='text' if self.query else 'empty',
                       textUnits=len(self.query),editorId=self.editor,hint=self.hint,
                       multiline=False,inputType=1),n('Search',920,86)]
            if page in ('top','users'):
                nodes += [n('Top',135,173,selected=page=='top'),n('Users',340,175,selected=page=='users'),
                          n('@solos',311,261),n('Follow',840,259)]
            if page == 'users' and self.wait_results:
                self.wait_results -= 1
            elif page == 'users':
                nodes += [n(self.result,314,382),n('Follow',834,380)]
        elif page == 'requested':
            nodes = profile(self.opened)
            nodes[-1]['label'] = self.relationship
            nodes += [n('Posts, tab',150,450,selected=True),n('No posts yet',440,601)]
            if self.private:
                nodes.append(n('This account is private',480,510))
        elif page in ('list1','list2'):
            nodes = [n('Following 3, tab, selected',240,87),n('Followers',541,87)]
            if page == 'list1':
                nodes += [n('@solo',321,222),n('Following',835,225),
                          n('@ari',261,345),n('Friends',840,336)]
            else:
                nodes += [n('@ari',261,217),n('Friends',840,216),
                          n('@bea',261,340),n('Follows you',320,362),
                          n('Following',832,339),n('No more results',500,670)]
        elif page in ('posts','likes','reposts'):
            nodes = profile('@ari') + [n('Posts, tab',150,450,selected=page=='posts'),
                                       n('Reposts, tab',490,450,selected=page=='reposts'),
                                       n('Liked videos, tab',813,450,selected=page=='likes')]
            if page == 'likes':
                nodes.append(n("This user's liked videos are private",555,590))
            elif page == 'reposts':
                nodes.append(n("No reposts yet",555,590))
            else:
                nodes += [n('Video ID: 91010, 293 plays',166,615,bounds=[0,501,332,729]),
                          n('Video ID: 91011, 23 plays',500,615,bounds=[333,501,667,729]),
                          n('No more posts',450,790)]
        elif page == 'follows':
            nodes = [n('Following, selected',220,99),n('@potter',260,221),
                     n('Follow',890,213),n('No more accounts',451,607)]
        elif page == 'potter':
            nodes = profile('@potter')+[n('Wheel throwing tutorials',430,353)]
        elif page == 'movie':
            nodes = [n('Ari profile',902,314),n('Like video. 29 likes',920,460),
                     n('Read or add comments. 2 comments',925,573),n('Building a pitcher',265,760),
                     n('Sound: original',935,840),n(f'00:0{self.position} / 00:03',315,890)]
        else:
            raise AssertionError(page)
        package = 'com.android.launcher3' if page == 'launcher' else study.PACKAGES[0]
        self.screen_at = 1000 + self.seq
        self.screen_view = study._hash(page, str(nodes))
        self.ui = android.observation(dict(package=package,device=self.device_mode,physical=self.device_mode=='physical',
            focusWindow=dict(kind='resumed-activity',package=package,resumedPackage=package,windowId=1),
            nodes=nodes,view=self.screen_view,surface='a'*64,canReplace=True,
            capturedAt=self.screen_at,apps=[study.PACKAGES[0]],
            frameSequence=self.seq,bridgeInstance='bridge',captureState='current'))
        self.world.device.lineage['afterReceipt'] = self.after

    def display(self, now):
        return jpeg(self.seq%225)

    def wait(self, seconds):
        command = None
        if getattr(self.world,'study_input',None):
            with getattr(self.world,'db',nullcontext()):
                command = study.dispatch(self.world,time.time(),self.display(0))
        if command:
            target, uid, data = command['target'],command['id'],command['input']
            self.trace.append((self.page,target,data))
            if target == 'back':
                self.page = {'list2':'mine','list1':'mine','posts':'list1','movie':'posts',
                             'requested':'users','users':'feed','search':'feed',
                             'likes':'posts','reposts':'list1','potter':'follows','follows':'posts'}[self.page]
            elif target == 'open':
                assert self.page == 'launcher' and data['package'] == study.PACKAGES[0]
                self.page = 'feed'
            elif target == 'swipe':
                assert self.page == 'list1' and data['y'] > data['y2']
                self.page = 'list2'
            elif target=='tap' and self.page=='requested' and data['x']==500:
                self.relationship=self.follow_effect
            elif target == 'tap':
                self.page = {('feed',903):'mine',('mine',245):'list1',('list1',261):'posts',
                             ('mine',90):'feed',('feed',924):'entry',('entry',412):'search',
                             ('search',920):'top',('top',340):'users',('users',314):'requested',
                             ('posts',245):'follows',('posts',813):'likes',('posts',490):'reposts',
                             ('posts',166):'movie',('posts',500):'movie',('follows',260):'potter'}[
                                 self.page,data['x']]
                self.position = 0
            elif target in ('type','replace'):
                assert self.page == 'search'
                assert data['editorBinding']['operationId'] == uid
                android.validate_bound_edit(self.ui, target, data)
                self.query = data['text']
            else:
                raise AssertionError(target)
            with getattr(self.world,'db',nullcontext()):
                assert study.acknowledge(self.world,uid,self.follow_ack if self.page=='requested' and target=='tap' and data.get('x')==500 else True)
            self.after = uid
        elif self.page == 'movie':
            self.position += 1
        self.paint()


class StudyAndroid(unittest.TestCase):
    def setUp(self):
        asleep = patch('resident_sleep.asleep',return_value=True)
        self.asleep = asleep.start()
        self.addCleanup(asleep.stop)
        self.bridge = Bridge()
        self.browser = study.Browser(self.bridge,Mock())

    def test_mutual_roster_video_playback_private_list_and_followed_profile(self):
        b = self.browser
        self.assertEqual(list(b.friends()),['@ari','@bea'])
        watched = list(b.items('@ari','posts',{study._hash('video','91010')}))
        self.assertEqual(len(watched),1)
        self.assertEqual(watched[0]['key'],study._hash('video','91011'))
        self.assertEqual(watched[0]['watchedSeconds'],3)
        self.assertEqual(watched[0]['playback'],'playback clock end')
        self.assertIn('Building a pitcher',watched[0]['text'])
        self.assertEqual(len(set(watched[0]['frames'])),4)
        self.assertEqual(watched[0]['audio']['status'],'unavailable')
        self.assertEqual([r['offsetSeconds'] for r in watched[0]['frameSources']],[0,1,2,3])
        self.assertEqual([r['frame'] for r in watched[0]['visibleTextSamples']],[0,1,2,3])
        self.assertFalse(any(data.get('x') == 166 for _,_,data in self.bridge.trace))
        with self.assertRaises(study.Hidden):
            list(b.items('@ari','likes',set()))
        self.assertEqual(list(b.items('@ari','reposts',set())),[])
        accounts = list(b.items('@ari','following',set()))
        self.assertEqual(accounts[0]['followed'],'@potter')
        self.assertIn('Wheel throwing tutorials',accounts[0]['text'])
        self.assertTrue(accounts[0]['frames'][0].startswith('data:image/jpeg;base64,'))
        self.assertFalse(any(data.get('x') in (835,840,890) for _,_,data in self.bridge.trace))

    def test_non_mutual_and_unselected_tabs_are_not_authority(self):
        with self.assertRaises(study.StudyUnavailable):
            list(self.browser.items('@solo','posts',set()))
        self.assertFalse(any(data.get('x') == 321 for _,_,data in self.bridge.trace))
        nodes = [n('Following',225,78,selected=True),n('Home',70,905),n('Friends',270,916),n('@solo',211,803)]
        with self.assertRaises(study.StudyUnavailable):
            study._contacts(dict(nodes=nodes),True)

    def test_selected_friends_tab_is_not_mutual_evidence(self):
        # Suggestions, one-way followers/following and contradictory badges
        # must never join the automatic roster. Only exact reciprocal evidence.
        rows=[n("Friends, tab, selected",300,80,selected=True),
              n("@suggested",260,160),n("Follow",840,160),
              n("@outbound",260,250),n("Following",840,250),
              n("@inbound",260,340),n("Follows you",320,354),
              n("@friend",260,430),n("Friends",840,430),
              n("@reciprocal",260,520),n("Following",840,520),n("Follows you",320,534),
              n("@contradiction",260,610),n("Friends",840,610),n("Follow",830,621),
              n("@unknown",260,700)]
        ui=dict(nodes=rows)
        self.assertEqual([h for _,_,h in study._contacts(ui,True)],["@friend","@reciprocal"])
        self.assertEqual({h for _,_,h in study._contacts(ui,False)},
                         {"@suggested","@outbound","@inbound","@friend","@reciprocal","@contradiction","@unknown"})
        # A nearby friend's badge must not be borrowed by either ambiguous row.
        crowded=dict(nodes=[n("Friends, tab, selected",300,80,selected=True),
                            n("@a",260,230),n("@b",260,269),n("Friends",840,250)])
        self.assertEqual(study._contacts(crowded,True),[])

    def test_fresh_opened_profile_contradiction_stops_automatic_scan(self):
        bridge=self.bridge
        paint=bridge.paint
        def changed():
            paint()
            if bridge.page=="posts":
                bridge.ui["nodes"][4]["label"]="Follow"
        with patch.object(bridge,"paint",side_effect=changed), \
             self.assertRaisesRegex(study.StudyUnavailable,"Mutual follow no longer verified"):
            list(self.browser.items("@ari","posts",set()))
        self.assertFalse(any(page=="posts" and verb=="tap" for page,verb,_ in bridge.trace))

    def test_explicit_username_uses_bound_search_and_never_follows(self):
        for initial, verb in (('', 'type'), ('other', 'replace')):
            self.bridge.query = initial
            self.bridge.wait_results = 2
            self.bridge.trace.clear()
            self.assertEqual(list(self.browser.items('@solo','posts',set(),requested=True)),[])
            self.assertEqual([data['text'] for _,act,data in self.bridge.trace if act == verb],['@solo'])
            self.assertFalse(any(d.get('x') in (840,834,311) or a == 'enter'
                                 for _,a,d in self.bridge.trace))
            self.assertEqual(self.bridge.page,'requested')
        # Normal discovery still starts at the own profile and excludes @solo.
        self.assertEqual(list(self.browser.friends()),['@ari','@bea'])

    def nomination(self, bridge, handle="@solo"):
        db=bridge.world.db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        with db:ledger.initialize(db)
        owner._change(bridge,handle,True)
        added=db.execute("SELECT added FROM tiktok_study_requests WHERE handle=?",(handle,)).fetchone()[0]
        return added

    def test_explicit_new_owner_follow_once_on_physical_and_readback(self):
        bridge=self.bridge;bridge.device_mode='physical';bridge.paint()
        added=self.nomination(bridge)
        self.assertEqual(self.browser.ensure_follow('@solo',added),'following')
        row=bridge.world.db.execute("SELECT operation,status,used,frame FROM tiktok_study_follow_requests").fetchone()
        self.assertTrue(row[0].startswith('study-'))
        self.assertEqual(row[1:3],('following',1))
        self.assertGreater(row[3],0)
        self.assertEqual(sum(page=='requested' and a=='tap' and d['x']==500 for page,a,d in bridge.trace),1)
        # Reopening shows a verified following relationship; no second tap.
        self.assertEqual(self.browser.ensure_follow('@solo',added),'following')
        self.assertEqual(sum(page=='requested' and a=='tap' and d['x']==500 for page,a,d in bridge.trace),1)

    def test_existing_relationship_or_private_request_is_not_a_mutual_claim(self):
        for label,expected in (('Following','following'),('Requested','requested'),('Friends','mutual')):
            bridge=Bridge();bridge.relationship=label
            added=self.nomination(bridge);browser=study.Browser(bridge,Mock())
            self.assertEqual(browser.ensure_follow('@solo',added),expected)
            self.assertEqual(bridge.world.db.execute("SELECT operation,status,used FROM tiktok_study_follow_requests").fetchone(),(None,expected,1))
            # A later apparent Follow is not a renewed owner authorization.
            bridge.relationship='Follow'
            self.assertEqual(browser.ensure_follow('@solo',added),'not-following')
            self.assertFalse(any(p=='requested' and a=='tap' and d['x']==500 for p,a,d in bridge.trace))
        bridge=Bridge();bridge.private=True;bridge.follow_effect='Requested'
        added=self.nomination(bridge)
        self.assertEqual(study.Browser(bridge,Mock()).ensure_follow('@solo',added),'requested')

    def test_uncertain_follow_is_reobserved_without_repeating(self):
        bridge=self.bridge;bridge.follow_ack=False;bridge.follow_effect='Follow'
        added=self.nomination(bridge)
        with self.assertRaisesRegex(study.StudyUnavailable,'declined'):
            self.browser.ensure_follow('@solo',added)
        op,status,used=bridge.world.db.execute("SELECT operation,status,used FROM tiktok_study_follow_requests").fetchone()
        self.assertTrue(op);self.assertEqual((status,used),('uncertain',1))
        self.assertEqual(self.browser.ensure_follow('@solo',added),'not-following')
        self.assertEqual(sum(p=='requested' and a=='tap' and d['x']==500 for p,a,d in bridge.trace),1)
        bridge.relationship='Following'
        self.assertEqual(self.browser.ensure_follow('@solo',added),'following')
        self.assertEqual(bridge.world.db.execute("SELECT operation FROM tiktok_study_follow_requests").fetchone()[0],op)

    def test_no_exact_nomination_or_profile_no_follow(self):
        bridge=self.bridge;added=self.nomination(bridge)
        with self.assertRaisesRegex(study.StudyUnavailable,'nomination'):
            self.browser.ensure_follow('@other',added)
        bridge.opened='@solos'
        with self.assertRaisesRegex(study.StudyUnavailable,'does not match'):
            self.browser.ensure_follow('@solo',added)
        self.assertFalse(any(p=='requested' and a=='tap' and d['x']==500 for p,a,d in bridge.trace))
        self.assertIsNone(bridge.world.db.execute("SELECT operation FROM tiktok_study_follow_requests").fetchone()[0])

    def test_nearby_search_result_and_wrong_profile_never_count(self):
        self.bridge.result = '@other'
        with patch.object(study.time,'monotonic',side_effect=lambda:self.bridge.screen_at), \
                self.assertRaisesRegex(study.StudyUnavailable,'unique exact'):
            list(self.browser.items('@solo','posts',set(),requested=True))
        self.assertEqual(self.bridge.page,'users')
        self.bridge.result = 'solo'
        self.bridge.opened = '@solos'
        with self.assertRaisesRegex(study.StudyUnavailable,'does not match'):
            list(self.browser.items('@solo','posts',set(),requested=True))

    def test_existing_search_and_empty_editor_recover_without_submitting_or_discarding(self):
        for hint,query in (('Search TikTok','@prior'),('Your comment','')):
            bridge=Bridge();bridge.hint=hint;bridge.query=query;bridge.page='search';bridge.paint()
            browser=study.Browser(bridge,Mock())
            self.assertEqual(study._header(browser._self(),True),'@sophia')
            self.assertEqual(bridge.trace[0][1],'back')
            self.assertFalse(any(a in ('type','replace','enter') for _,a,_ in bridge.trace))
        bridge=Bridge();bridge.hint='Your comment';bridge.query='retained draft';bridge.page='search';bridge.paint()
        with self.assertRaisesRegex(study.FocusedEditor,'retained or unknown text'):
            study.Browser(bridge,Mock())._self()
        self.assertEqual(bridge.trace,[])

    def test_actual_blocked_label_is_distinct_from_focused_editor(self):
        with self.assertRaisesRegex(study.StudyUnavailable,'network error'):
            study._guard({'nodes':[n('Network error',500,450)]})
        bridge=Bridge();bridge.page='search';bridge.hint='';bridge.query='@prior';bridge.paint()
        self.assertTrue(study._search_field(bridge.ui,writing=True))
        bridge.ui['nodes'][0]['editorId']=None
        self.assertIsNone(study._search_field(bridge.ui,writing=True))

    def test_no_text_into_unbound_or_unrelated_field(self):
        for editor, hint in (('missing','Search TikTok'),('a'*32,'Your comment')):
            bridge = Bridge()
            bridge.hint, bridge.editor = hint, editor
            browser = study.Browser(bridge,Mock())
            with patch.object(study.time,'monotonic',side_effect=lambda:bridge.screen_at), \
                    self.assertRaises(study.StudyUnavailable):
                list(browser.items('@solo','posts',set(),requested=True))
            self.assertFalse(any(a in ('type','replace','enter') for _,a,_ in bridge.trace))

    def test_stale_editor_rejected_even_when_view_matches(self):
        self.bridge.page = 'search'
        self.bridge.paint()
        ui, _ = self.browser._read()
        wait = self.bridge.wait
        def change_editor(seconds):
            self.bridge.ui['nodes'][0]['editorId'] = 'd'*32
            wait(seconds)
        with patch.object(self.bridge,'wait',side_effect=change_editor), \
                self.assertRaisesRegex(study.StudyUnavailable,'Verified TikTok search editor changed'):
            self.browser._send(ui,'query',text='@solo',search=True)
        self.assertFalse(self.bridge.trace)
        self.assertFalse(hasattr(self.bridge.world,'study_input'))

    def test_bad_editor_readback_never_submits_search(self):
        wait = self.bridge.wait
        def wrong_readback(seconds):
            wait(seconds)
            if self.bridge.query:
                self.bridge.query = '@solos'
                self.bridge.paint()
        with patch.object(self.bridge,'wait',side_effect=wrong_readback), \
                patch.object(study.time,'monotonic',side_effect=lambda:self.bridge.screen_at), \
                self.assertRaises(study.StudyUnavailable):
            list(self.browser.items('@solo','posts',set(),requested=True))
        self.assertEqual(self.bridge.page,'search')
        self.assertEqual(self.bridge.trace[-1][1],'type')

    def test_private_requested_account_and_bad_handles(self):
        for handle in ['@foo/bar','@x@foo','@foo.','@x\ny']:
            with self.assertRaises(ValueError):
                list(self.browser.items(handle,'posts',set(),requested=True))
        self.assertFalse(self.bridge.trace)
        self.bridge.private = True
        with self.assertRaises(study.Hidden):
            list(self.browser.items('@solo','posts',set(),requested=True))
        self.assertEqual(list(self.browser.friends()),['@ari','@bea'])

    def test_cover_fallback_ignores_view_totals_and_marks_blank_as_incomplete(self):
        out = io.BytesIO()
        Image.linear_gradient('L').resize((300,600)).save(out,'JPEG')
        def page(views):
            return dict(package=study.PACKAGES[0],nodes=profile('@ari') + [
                n('Posts',145,411,selected=True),
                n(f'{views} views',166,615,bounds=[0,501,332,729]),
                n('No more posts',450,790)])
        self.assertEqual(study._tiles(page('723'),out.getvalue(),'posts')[0][0],
                         study._tiles(page('1.3k'),out.getvalue(),'posts')[0][0])
        with self.assertRaises(study.StudyUnavailable):
            list(self.browser._pages((page('0'),jpeg(32)),'posts',subject='@ari'))
        with self.assertRaises(study.StudyUnavailable):
            list(self.browser._pages((page('0'),out.getvalue()),'posts',subject='@other'))

    def test_bound_one_shot_ticket_and_late_acks(self):
        dev, world = self.bridge.world.device, self.bridge.world
        uid = 'study-' + 'a'*32
        def queue():
            world.study_input = dict(id=uid, target='open', action='phone', view=self.bridge.ui['view'],
                                     input={'package':study.PACKAGES[0]}, generation=7,
                                     bridge='bridge', session='session', expires=time.time()+5, pausedAt=None)
            return world.study_input
        for wrong in (dict(generation=6),dict(bridge='new'),dict(view='stale'),dict(session='other'),
                      dict(expires=0),dict(pausedAt=5)):
            queue().update(wrong)
            self.assertIsNone(study.dispatch(world,time.time(),b'jpeg'))
        world.s['paused'] = True
        queue()
        self.assertIsNone(study.dispatch(world,time.time(),b'jpeg'))
        world.s['paused'] = False
        self.asleep.return_value = False
        queue()
        self.assertIsNone(study.dispatch(world,time.time(),b'jpeg'))
        self.asleep.return_value = True
        world.s['residentPendingAndroid'] = dict(sleepInterrupted=True,issued=True)
        dev.lineage['activeOperation'] = 'daytime'
        queue()
        self.assertIsNone(study.dispatch(world,time.time(),b'jpeg'))
        dev.lineage['activeOperation'] = None
        ticket = queue()
        self.assertEqual(study.dispatch(world,time.time(),b'jpeg')['id'],uid)
        self.assertIsNone(study.dispatch(world,time.time(),b'jpeg'))
        self.assertTrue(study.acknowledge(world,'study-'+'b'*32,True))
        self.assertNotIn('ok',ticket)
        self.assertFalse(study.acknowledge(world,'other',True))
        self.assertTrue(study.acknowledge(world,uid,False))
        self.assertTrue(study.acknowledge(world,uid,True))
        self.assertFalse(ticket['ok'])

    def test_camera_movement_alone_cannot_finish_a_video(self):
        player = study._Playback(0)
        for stamp,value in enumerate((25,66,92,181,200,237,122,88,55)):
            self.assertIsNone(player.feed(stamp,jpeg(value),None))
        with self.assertRaises(study.StudyUnavailable):
            player.feed(43,jpeg(55),None)
        loop = study._Playback(0)
        for stamp,value in enumerate((25,66,92,181,200,237,25,66,92)):
            evidence = loop.feed(stamp,jpeg(value),None)
        self.assertEqual(evidence,'visual loop (estimated)')
        self.assertLessEqual(len(loop.frames),8)
        moving = study._Playback(0)
        moving.feed(0,jpeg(12),None)
        with self.assertRaisesRegex(study.StudyUnavailable,'boundary'):
            moving.feed(3601,jpeg(210),None)

    def test_interrupt_clears_even_an_unissued_ticket(self):
        def interrupt():
            if getattr(self.bridge.world,'study_input',None):
                raise InterruptedError()
        self.browser.check = interrupt
        with self.assertRaises(InterruptedError):
            list(self.browser.friends())
        self.assertFalse(hasattr(self.bridge.world,'study_input'))
        self.assertFalse(self.bridge.trace)



class ExactParallelOCR(unittest.TestCase):
    def test_identical_frames_reuse_actual_ocr_but_filter_each_timestamp(self):
        import json
        from pathlib import Path
        a,b=jpeg(20),jpeg(240)
        rows=[[dict(text='Native caption',x=500,y=500)],
              [dict(text='New visible words',x=250,y=250)]]
        def spawn(args,**kwargs):
            self.assertEqual([a,b],[Path(p).read_bytes() for p in args[4:]])
            proc=Mock(returncode=0)
            proc.communicate.return_value=(json.dumps(rows),'')
            return proc
        controls={2:[dict(label='Native caption',bounds=[450,450,550,550])]}
        with patch('sys.platform','darwin'),patch('os.cpu_count',return_value=8),patch('subprocess.Popen',side_effect=spawn) as process:
            observed=study._keyframe_text_observations([(1,a),(2,a),(3,b),(4,a)],controls,lambda:None)
        self.assertEqual([{'native caption'},set(),{'new visible words'},{'native caption'}],observed)
        self.assertEqual(process.call_count,1)

    def test_parallel_process_failure_retries_exact_unique_frames_in_isolation(self):
        import json
        from pathlib import Path
        a,b=jpeg(10),jpeg(90)
        attempts=[]
        def spawn(args,**kwargs):
            attempts.append(int(args[3]))
            self.assertEqual([a,b],[Path(p).read_bytes() for p in args[4:]])
            proc=Mock(returncode=1 if len(attempts)==1 else 0)
            proc.communicate.return_value=(json.dumps([[dict(text='Original',x=0,y=0)],[]]),'')
            return proc
        with patch('sys.platform','darwin'),patch('os.cpu_count',return_value=8),patch('subprocess.Popen',side_effect=spawn):
            observed=study._keyframe_text_observations([(1,a),(2,b),(3,a)],{},lambda:None)
        self.assertEqual(attempts,[2,1])
        self.assertEqual(observed,[{'original'},set(),{'original'}])

    def test_precomputed_exact_frame_reused_and_missing_frame_recognized(self):
        import json
        from pathlib import Path
        a,b=jpeg(10),jpeg(90)
        ready={a:[dict(text='Earlier observed words',x=10,y=10)]}
        def spawn(args,**kwargs):
            self.assertEqual([b],[Path(p).read_bytes() for p in args[4:]])
            proc=Mock(returncode=0)
            proc.communicate.return_value=(json.dumps([[dict(text='New text',x=20,y=20)]]),'')
            return proc
        with patch('sys.platform','darwin'),patch('subprocess.Popen',side_effect=spawn):
            self.assertEqual(study._keyframe_text_observations([(3,a),(2,b),(1,a)],{},lambda:None,ready),
                             [{'earlier observed words'},{'new text'},{'earlier observed words'}])

    def test_streamed_observations_follow_actual_retained_frame_bytes_not_order(self):
        from types import SimpleNamespace
        a,b,c=jpeg(10),jpeg(90),jpeg(190)
        worker=study._PlaybackOCR.__new__(study._PlaybackOCR)
        worker._proc=Mock();worker._proc.poll.return_value=0
        worker._writer=Mock();worker._reader=Mock();worker._sealed=True
        worker._frames={a:0,b:1,c:2};worker._results={0:[dict(text='First')],2:[]}
        result=worker.finish([(13,c),(12,b),(11,a)],lambda:None)
        self.assertEqual(result,{c:[],a:[dict(text='First')]})


class WholeClipOCR(unittest.TestCase):
    def test_distinct_authored_text_survives_owner_visual_maximum(self):
        captions=['Love the rainy morning','My favorite green sweater','Started painting today',
                  'Remember how lucky we are','The city at dawn','Meet the new puppy',
                  'Fresh bread smells wonderful','Looking forward to summer','Learning another dance',
                  'Tried a new hairstyle','Always take the scenic route','Finished the big assignment']
        player=study._Playback(0)
        player.frames=[(i,jpeg(60+i)) for i in range(2*len(captions))]
        player.last=player.frames[-1][0]
        rows=[[line] for line in captions for _ in range(2)]
        native={i:dict(visibleText=[line],interfaceControls=[]) for i,line in enumerate(v for v in captions for _ in range(2))}
        with patch.object(study,'_keyframe_text_observations',return_value=rows):
            selected=player.midpoint(native,{})
        self.assertEqual(selected,[player.frames[11]])
        self.assertEqual(player.whole_clip_text,captions)
        self.assertGreater(len(player.whole_clip_text),len(player.selected_ocr))

    def test_midpoint_uses_actual_elapsed_time_and_retains_exact_image(self):
        player=study._Playback(0)
        player.frames=[(0,b'opening'),(1,b'near start'),(5,b'actual middle'),
                       (9,b'near end'),(10,b'endpoint')]
        player.last=10
        with patch.object(study,'_keyframe_text_observations',return_value=[[]]*5):
            self.assertEqual(player.midpoint({},{}),[(5,b'actual middle')])

    def test_midpoint_follows_wrapped_media_order_not_wall_capture_order(self):
        player=study._Playback(10)
        player.last=20
        player.wrap_at=16
        player.frames=[(16,b'start'),(19,b'early'),(10,b'near middle'),(11,b'middle'),
                       (14,b'near end'),(15,b'end')]
        with patch.object(study,'_keyframe_text_observations',return_value=[[]]*6):
            self.assertEqual(player.midpoint({},{}),[(10,b'near middle')])

    def test_visual_only_cycle_selects_within_last_observed_period(self):
        player=study._Playback(0)
        player.last=10
        player.visual_period=4
        player.frames=[(i,bytes([i])) for i in range(11)]
        with patch.object(study,'_keyframe_text_observations',return_value=[[]]*11):
            self.assertEqual(player.midpoint({},{}),[(8,b'\x08')])

    def test_alternate_readings_group_without_losing_fleeting_actual_text(self):
        frames=[(1,b'first'),(2,b'second'),(3,b'third')]
        native={2:dict(visibleText=['Real native statement!','Share'],interfaceControls=['Share'])}
        found=[['Keep #Hope!'],['Keep #H0pe!','A fleeting original caption.'],['Keep #Hope!']]
        result=study._whole_clip_text(frames,native,found)
        self.assertEqual(result,[{'text':'Keep #Hope!','alternateReadings':['Keep #H0pe!']},
                                 'A fleeting original caption.','Real native statement!'])

    def test_actual_ocr_spelling_and_order_are_retained_when_requested(self):
        import json
        a=jpeg(10)
        rows=[[dict(text='Second statement.',x=20,y=800),dict(text='First #Caption!',x=30,y=100)]]
        proc=Mock(returncode=0)
        proc.communicate.return_value=(json.dumps(rows),'')
        with patch('sys.platform','darwin'),patch('subprocess.Popen',return_value=proc):
            result=study._keyframe_text_observations([(1,a)],{},lambda:None,preserve_spelling=True)
        self.assertEqual(result,[['First #Caption!','Second statement.']])

class PostsNavigationEfficiency(unittest.TestCase):
    def test_mid_scroll_reanchors_before_model(self):
        b=study.Browser(None,lambda:None)
        def frame(backward,bounds,seq):
            return dict(package=next(iter(study.PACKAGES)),nodes=profile('@ari'),
                focusWindow={'windowId':22},scrollRegions=[dict(id='grid',label='GridView',
                    bounds=bounds,nativeActions=['forward','backward'] if backward else ['forward'])],
                frameSequence=seq,surface='same'),jpeg(220)
        mid=frame(True,[0,156,1000,948],1)
        top=frame(False,[0,500,1000,948],2)
        b._read=Mock(side_effect=[mid,mid])
        b._send=Mock(return_value=top)
        observed=dict(region='grid',surface='same')
        with patch.object(study,'_observed_selected_grid',side_effect=[None,None,observed]), patch.object(study,'_measured_study_scroll',return_value={'regionId':'grid'}):
            self.assertEqual(b._observe_default_posts(mid,'@ari'),top)
        b._send.assert_called_once()
        self.assertEqual(b._send.call_args.args[1],'swipe')
        self.assertEqual(b.visual_posts['mode'],'observed-grid-structure')


class ObservedPlaybackSpeed(unittest.TestCase):
    def test_speed_requires_actual_selected_ui(self):
        player=study.AndroidBrowser if hasattr(study,'AndroidBrowser') else next(c for c in vars(study).values() if isinstance(c,type) and hasattr(c,'_playback_speed_node'))
        ui=dict(nodes=[dict(label='2x',selected=False),dict(label='1.0×',checked=True),dict(label='2x video views')])
        self.assertFalse(player._speed_selected(player._playback_speed_node(ui,2)))
        self.assertTrue(player._speed_selected(player._playback_speed_node(ui,1)))
        ui['nodes'].append(dict(label='2x',selected=True))
        self.assertIsNone(player._playback_speed_node(ui,2))

class ObservedShareSheet(unittest.TestCase):
    def test_actual_share_hint_without_save_control(self):
        browser=study.Browser(None,lambda:None)
        from unittest.mock import patch
        ui=dict(nodes=[dict(label='Copy link')])
        visible=[dict(label='Send to'),dict(label='Press and hold a post to find playback speed and more'),dict(label='Share as GIF')]
        with patch('tiktok_study_notes._comment_ocr',return_value=visible):
            share,speed,hint,labels=browser._media_sheet((ui,b'jpeg'))
        self.assertTrue(share)
        self.assertTrue(hint)
        self.assertFalse(speed)
        self.assertNotIn('save video',labels)

class MediaHoldProof(unittest.TestCase):
    def test_moving_canvas_hold_uses_actual_rail_and_mapping_not_pixels(self):
        from android import interaction_proof as proof
        def n(label,x,y,b,click=True):
            return dict(label=label,x=x,y=y,bounds=b,clickable=click,editable=False)
        ui=dict(device='physical',physical=True,package='example.media',surface='app',view='old',
                focusWindow=dict(kind='resumed-activity',package='example.media',windowId=3,windowType=1,rotation=0),
                nodes=[n('Creator profile',930,300,[880,260,980,340]),n('Like video 4 likes',930,420,[880,380,980,460]),
                       n('Read or add comments',930,535,[880,495,980,575]),n('Share video',930,650,[880,610,980,690]),
                       n('Sound original',930,740,[880,700,980,780])])
        point,binding=proof.media_hold_binding(ui)
        a,b=jpeg(20),jpeg(240)
        mark=proof.create(ui,a,'hold',point,media=True)
        self.assertEqual(mark['version'],7)
        fresh=dict(ui,view='new')
        self.assertEqual(proof.verify(mark,fresh,b,'hold',point)['status'],'verified')
        self.assertEqual(proof.verify(mark,fresh,b,'tap',point)['status'],'rejected')
        changed=dict(fresh,focusWindow=dict(fresh['focusWindow'],windowId=4))
        self.assertEqual(proof.verify(mark,changed,b,'hold',point)['status'],'rejected')
        modal=dict(fresh,nodes=[*fresh['nodes'],n('Copy link',400,500,[320,450,480,550])])
        self.assertEqual(proof.verify(mark,modal,b,'hold',point)['status'],'rejected')
        unrelated=dict(fresh,nodes=[*fresh['nodes'],n('Different action',point['x'],point['y'],[point['x']-20,point['y']-20,point['x']+20,point['y']+20])])
        self.assertEqual(proof.verify(mark,unrelated,b,'hold',point)['status'],'rejected')
    def test_native_passive_rail_and_handle_can_bind_without_repeated_tip(self):
        from android import interaction_proof as proof
        def n(label,x,y,b,click=False):return dict(label=label,x=x,y=y,bounds=b,clickable=click,editable=False)
        ui=dict(device='physical',physical=True,package='example.media',surface='app',view='old',
                focusWindow=dict(kind='resumed-activity',package='example.media',windowId=3,windowType=1,rotation=0),
                nodes=[n('@creator',100,700,[40,680,160,720]),
                       n('Like video',930,420,[880,380,980,460]),
                       n('Comments',930,535,[880,495,980,575]),
                       n('Share',930,650,[880,610,980,690])])
        diagnostic={}
        point,_=proof.media_hold_binding(ui,diagnostic=diagnostic)
        self.assertEqual(diagnostic['railClickable'],0)
        self.assertTrue(diagnostic['authorAnchor'])
        self.assertEqual(proof.create(ui,jpeg(20),'hold',point,media=True)['version'],7)
        browser=study.Browser(None,lambda:None)
        self.assertEqual(browser._hold_media_point(ui),point)
    def test_inline_editor_and_passive_labels_outside_media_do_not_block_hold(self):
        from android import interaction_proof as proof
        def n(label,x,y,b,click=False,editable=False):
            return dict(label=label,x=x,y=y,bounds=b,clickable=click,editable=editable)
        ui=dict(device='physical',physical=True,package='example.media',surface='app',view='old',
                focusWindow=dict(kind='resumed-activity',package='example.media',windowId=3,windowType=1,rotation=0),
                nodes=[n('@creator',100,700,[40,680,160,720]),
                       n('Like video',930,420,[880,380,980,460]),n('Comments',930,535,[880,495,980,575]),
                       n('Share',930,650,[880,610,980,690]),
                       n('Add comment...',190,923,[54,915,329,931],True,True),
                       n('Copy link',250,100,[220,90,280,110])])
        diagnostic={}
        point,_=proof.media_hold_binding(ui,diagnostic=diagnostic)
        self.assertEqual(diagnostic['editableNodes'],1)
        self.assertEqual(diagnostic['reason'],'measured native media canvas')
        mark=proof.create(ui,jpeg(20),'hold',point,media=True)
        self.assertEqual(mark['version'],7)
        overlay=n('Editable field',point['x'],point['y'],[point['x']-10,point['y']-10,point['x']+10,point['y']+10],True,True)
        self.assertEqual(proof.verify(mark,dict(ui,nodes=[*ui['nodes'],overlay]),jpeg(240),'hold',point)['status'],'rejected')

class EffectivePlaybackSlope(unittest.TestCase):
    def test_verified_absolute_and_normalized_slopes_not_button_claim(self):
        verify=study.Browser._double_slope_verified
        self.assertTrue(verify((1.6,2.3,'seconds',100),None))
        self.assertFalse(verify((.8,1.3,'seconds',100),None))
        self.assertFalse(verify((1.,2.2,'seconds',100),None))
        self.assertTrue(verify((3.5,4.5,'fraction',1000),(1.8,2.2,'fraction',1000)))
        self.assertFalse(verify((3.5,4.5,'fraction',1000),None))
        self.assertFalse(verify((1.8,2.2,'fraction',1000),(1.8,2.2,'fraction',1000)))

class ActualPlaybackMenu(unittest.TestCase):
    def test_measured_split_label_and_normal_alias(self):
        browser=study.Browser(None,lambda:None)
        rows=[dict(label='Playback',bounds=[196,580,319,594]),
              dict(label='speed',bounds=[212,597,296,610]),
              dict(label='Report',bounds=[54,581,145,593])]
        from unittest.mock import patch
        with patch.object(browser,'_menu_ocr_rows',return_value=rows):
            action=browser._menu_action((dict(nodes=[]),b'jpeg'),('playback speed','speed'))
        # Whole measured phrase rather than an unrelated partial word.
        self.assertTrue(action and action.get('point'))
        normal=dict(label='Normal',selected=True)
        self.assertEqual(browser._playback_speed_node(dict(nodes=[normal]),1),normal)
        self.assertTrue(browser._speed_selected(normal))

    def test_actual_menu_split_phrase_is_combined_within_its_column(self):
        rows=[dict(label='Playback',bounds=[196,580,319,594]),
              dict(label='speed',bounds=[212,597,296,610]),
              dict(label='Clear',bounds=[383,581,454,591]),
              dict(label='display',bounds=[367,597,464,610])]
        groups=study.Browser._joined_menu_rows(rows)
        self.assertIn(('playback speed',[196,580,319,610]),groups)
        self.assertNotIn(('playback display',[196,580,464,610]),groups)

class ActualModalBackProof(unittest.TestCase):
    def test_same_native_modal_can_rebind_back_despite_moving_background(self):
        from android import interaction_proof as proof
        node=dict(label='Playback speed',x=500,y=700,bounds=[338,681,661,703],clickable=False,editable=False)
        ui=dict(device='physical',physical=True,package='example.media',surface='modal',view='old',
                focusWindow=dict(kind='resumed-activity',package='example.media',windowId=3,windowType=1,rotation=0),
                nodes=[node])
        box=dict(x1=.338,y1=.681,x2=.661,y2=.703)
        mark=proof.create(ui,jpeg(20),'back',{},boxes=[box],semantic=node)
        self.assertEqual(mark['version'],8)
        self.assertEqual(proof.verify(mark,dict(ui,view='new'),jpeg(240),'back',{})['status'],'verified')
        self.assertEqual(proof.verify(mark,dict(ui,nodes=[]),jpeg(240),'back',{})['status'],'rejected')
        changed=dict(ui,focusWindow=dict(ui['focusWindow'],windowId=4))
        self.assertEqual(proof.verify(mark,changed,jpeg(240),'back',{})['status'],'rejected')
        self.assertEqual(proof.verify(mark,ui,jpeg(20),'tap',{'x':500,'y':700})['status'],'rejected')

class NativeMenuReobservation(unittest.TestCase):
    def test_only_rebinds_same_actual_menu_item_before_dispatch(self):
        from unittest.mock import patch
        b=study.Browser(None,lambda:None)
        first=dict(label='Download',x=100,y=100,bounds=[80,80,120,120])
        fresh=dict(label='Download',x=110,y=110,bounds=[90,90,130,130])
        old=(dict(package='example',nodes=[first]),b'old')
        new=(dict(package='example',nodes=[fresh]),b'new')
        rejection=study.StudyUnavailable('Measured Android navigation target changed; reobserve')
        rejection.before_dispatch=True
        with patch.object(b,'_tap_public_readonly',side_effect=[rejection,new]) as tap, patch.object(b,'_read',return_value=new), patch.object(b,'_media_sheet',return_value=(False,True,False,{'download'})):
            self.assertEqual(b._tap_menu_action(old,dict(node=first,label='download'),('download',)),new)
            self.assertEqual(tap.call_args.args[1],fresh)
        rejection.before_dispatch=False
        with patch.object(b,'_tap_public_readonly',side_effect=rejection) as tap, patch.object(b,'_read') as observe:
            with self.assertRaises(study.StudyUnavailable):
                b._tap_menu_action(old,dict(node=first,label='download'),('download',))
            observe.assert_not_called()
            self.assertEqual(tap.call_count,1)

class NativeSpeedFreshReadback(unittest.TestCase):
    def test_current_actual_submenu_wins_over_stale_player(self):
        from unittest.mock import patch
        b=study.Browser(None,lambda:None)
        stale=(dict(view='player-before'),b'old')
        real=(dict(view='actual-speed-menu'),b'new')
        with patch.object(b,'_read',return_value=real), patch.object(b,'_speed_options',side_effect=lambda pair:pair==real), patch.object(b,'_speed_menu') as open_menu:
            self.assertEqual(b._confirmed_speed_menu(stale,('creator',())),real)
            open_menu.assert_not_called()

    def test_waits_fresh_paired_submenu_frame_after_heading(self):
        from unittest.mock import patch
        b=study.Browser(None,lambda:None)
        player=(dict(view='player'),b'player')
        transition=(dict(view='transition'),b'transition')
        submenu=(dict(view='selected-menu'),b'menu')
        with patch.object(b,'_read',side_effect=[player,submenu]), patch.object(b,'_speed_options',side_effect=lambda pair:pair==submenu), patch.object(b,'_speed_menu',return_value=transition):
            self.assertEqual(b._confirmed_speed_menu(player,('creator',())),submenu)

class SavedVideoCommentsOverlay(unittest.TestCase):
    def test_actual_share_overlay_dismissed_without_replaying_video(self):
        from unittest.mock import patch
        b=study.Browser(None,lambda:None)
        stale=dict(package='com.zhiliaoapp.musically',nodes=[])
        overlay=(dict(package='com.zhiliaoapp.musically',nodes=[]),b'modal')
        player=(dict(package='com.zhiliaoapp.musically',nodes=[]),b'player')
        ident=('creator',('sound',))
        with patch.object(study,'_movie',side_effect=lambda ui:(ident,'') if ui is stale or ui is player[0] else None), patch.object(b,'_study_operation'), patch.object(b,'_read',return_value=overlay), patch.object(b,'_media_sheet',return_value=(True,False,False,{'share to'})), patch.object(b,'_restore_movie',return_value=player) as restore, patch.object(b,'_comments_unavailable',return_value=True):
            self.assertEqual(b._public_creator_comments(stale,'creator'),(player[0],[]))
            restore.assert_called_once_with(overlay,ident)
