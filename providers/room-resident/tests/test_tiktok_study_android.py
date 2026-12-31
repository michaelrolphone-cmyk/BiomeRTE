"""Offline replay against the real Room validator and paired study command path."""
import io
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
import phone_control as android
import tiktok_study_android as study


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
            nodes = [n('For You',510,90),n('Friends',210,950),n('Home',90,950),n('Profile, tab',903,950)]
        elif page == 'mine':
            nodes = profile('@sophia',True)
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
        self.ui = android.observation(dict(package=package,device='play',physical=False,
            focusWindow=dict(kind='resumed-activity',package=package,resumedPackage=package,windowId=1),
            nodes=nodes,view=self.screen_view,capturedAt=self.screen_at,apps=[study.PACKAGES[0]],
            frameSequence=self.seq,bridgeInstance='bridge',captureState='current'))
        self.world.device.lineage['afterReceipt'] = self.after

    def display(self, now):
        return jpeg(self.seq%225)

    def wait(self, seconds):
        command = None
        if getattr(self.world,'study_input',None):
            command = study.dispatch(self.world,time.time(),self.display(0))
        if command:
            target, uid, data = command['target'],command['id'],command['input']
            self.trace.append((self.page,target,data))
            if target == 'back':
                self.page = {'list2':'mine','list1':'mine','posts':'list1','movie':'posts',
                             'likes':'posts','reposts':'list1','potter':'follows','follows':'posts'}[self.page]
            elif target == 'open':
                assert self.page == 'launcher' and data['package'] == study.PACKAGES[0]
                self.page = 'feed'
            elif target == 'swipe':
                assert self.page == 'list1' and data['y'] > data['y2']
                self.page = 'list2'
            elif target == 'tap':
                self.page = {('feed',903):'mine',('mine',245):'list1',('list1',261):'posts',
                             ('posts',245):'follows',('posts',813):'likes',('posts',490):'reposts',
                             ('posts',166):'movie',('posts',500):'movie',('follows',260):'potter'}[
                                 self.page,data['x']]
                self.position = 0
            else:
                raise AssertionError(target)
            assert study.acknowledge(self.world,uid,True)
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

