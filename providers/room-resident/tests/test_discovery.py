import unittest
from unittest.mock import patch
import brain
import phone_tasks
import tiktok_feed as feed


def node(label,x,y,selected=False):
    return dict(label=label,x=x,y=y,selected=selected)


class Discovery(unittest.TestCase):
    def setUp(self):
        self.task=dict(status='active',directed=True,requestText='Make friends on TikTok')
        self.ui=dict(package=feed.nav.TIKTOK[0],sensitive=False,physical=False,apps=[],nodes=[
            node('Home',100,930,True),node('Home',100,944,True),node('Friends',300,944),
            node('For You',751,145,True),node('Follow Example',927,359),node('Example profile',927,327)])

    def test_real_layout(self):
        obs=dict(available=dict(phone=['swipe','tap','back'],wait=[]),phoneTask=self.task,android=self.ui)
        for x,y in [(300,944),(100,930),(500,500),(751,145),(927,359),(927,327)]:
            tap=dict(action='phone',target='tap',input=dict(x=x,y=y))
            with patch.object(brain,'_complete',return_value=tap):
                step=brain.choose(dict(model='local',slot=False,vision=False,personality=''),obs)
            self.assertEqual(step,tap)
        for target,data in [('back',{}),('swipe',dict(x=320,y=710,x2=350,y2=208))]:
            decision=dict(action='phone',target=target,input=data)
            with patch.object(brain,'_complete',return_value=decision):
                self.assertEqual(brain.choose(dict(model='local',slot=False,vision=False,personality=''),obs),decision)

    def test_inert_overlay_does_not_break_cycle_detection(self):
        import phone_control
        def state(title,overlay):
            nodes=self.ui['nodes']+[dict(node('Sound: Song',925,763),clickable=True),
                dict(node(title,139,804),clickable=True),node('caption',358,804),node(overlay,254,755)]
            nodes[5]=dict(nodes[5],clickable=True)
            return phone_control.observation(dict(self.ui,view='e'*64,nodes=nodes))
        first=state('one','Hello')
        view=phone_tasks.fingerprint(first)
        a=dict(action='phone',target='swipe',input=dict(x=320,y=710,x2=350,y2=208))
        for overlay in ('changing','subtitles'):
            other=phone_tasks.fingerprint(state('one',overlay))
            self.assertEqual(other,view)
            phone_tasks.observe_route(self.task,dict(key=phone_tasks.input_key(a,first),before=view,verb='swipe'),other)
        self.assertTrue(phone_tasks.repeats_route(self.task,a,first))
        self.assertFalse(phone_tasks.repeats_route(self.task,a,state('two','Hello')))
        self.assertFalse(phone_tasks.repeats_route(self.task,dict(a,input=dict(a['input'],x=450)),first))

    def test_escape_and_switch(self):
        self.ui['nodes']=[node('Search',885,94),node('You may like',354,167)]
        self.assertEqual(phone_tasks.next_step(self.task,self.ui)['target'],'back')
        self.ui['nodes']=[node('Home',100,930),node('Home',100,944),node('Friends',300,930,True)]
        self.assertEqual(phone_tasks.next_step(self.task,self.ui)['input']['x'],100)
        self.ui['nodes']+=[node('For You',751,145),node('Following',433,145,True)]
        self.assertEqual(phone_tasks.next_step(self.task,self.ui)['input']['x'],751)

    def test_scope(self):
        for text in ['Open Friends tab','Follow @someone','Search for creators','Open TikTok']:
            self.assertFalse(feed.discovery(dict(self.task,requestText=text),self.ui))
        self.assertTrue(feed.discovery(dict(self.task,requestText='Find new users to follow'),self.ui))
        self.assertFalse(feed.discovery(self.task,dict(self.ui,sensitive=True)))
