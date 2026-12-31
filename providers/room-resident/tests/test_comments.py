import test_tiktok_world as fixtures
from test_tiktok_world import node, video, APP
import tiktok
import unittest


def clip(name='blue'):
    return video(name)+[node('Read or add comments. 66 comments',925,510,clickable=True),node('gl_',925,510,clickable=True)]


def drawer(text='', focused=True):
    return [node('6 comments',410,355),node(text or 'Add comment...',370,815,
            editable=True,focused=focused,textUnits=len(text)),node('Send',900,810)]



class Comments(unittest.TestCase):
    setUp=fixtures.TikTokWorld.setUp
    screen=fixtures.TikTokWorld.screen
    read=fixtures.TikTokWorld.read
    run_step=fixtures.TikTokWorld.run_step

    def test_inbox_to_receipt(self):
        self.screen(*clip())
        t=self.read('Comment on this video: Nice work!')
        self.assertEqual(self.run_step('tap'),dict(x=925,y=510))
        self.screen(*drawer(focused=False))
        self.run_step('tap')
        self.screen(*drawer())
        self.assertEqual(self.run_step('type'),dict(text='Nice work!'))
        self.screen(*drawer('Nice work!'))
        self.assertEqual(self.run_step('tap'),dict(x=900,y=810))
        self.screen(*drawer('Nice work!'))
        self.run_step()
        self.assertNotEqual(t['status'],'done')
        self.screen(*drawer(),node('Nice work!',200,555))
        self.run_step()
        self.assertEqual(t['status'],'done')

    def test_stale_draft(self):
        self.screen(*clip())
        item=self.w.snapshot(self.now)['handset']['videoItem']
        self.screen(*clip('other'))
        self.assertRaises(ValueError,self.w.phone_goal,dict(action='tiktok',view=self.ui['view'],
            item=item,routine=dict(kind='comment',text='Hello!')),self.now)

    def test_no_wrong_send(self):
        r=dict(kind='comment',text='Nice!',drawer=True,typed=True)
        for nodes in [drawer('Other'),drawer('Nice!')+[node('Replying to Alice')],
                      drawer('Nice!')+[node('Send',850,823)],drawer('Nice!')[1:]]:
            self.assertNotIn('target',tiktok.feed.step(r,dict(package=APP,nodes=nodes)))
        self.assertNotIn('target',tiktok.feed.step(dict(r,submitted=True),dict(package=APP,nodes=drawer('Nice!'))))

    def test_empty_modal_navigation_needs_choice_and_fresh_confirmation(self):
        r=dict(kind='browse',tab='For You',package=APP,seen=3,switched=True)
        ui=dict(package=APP,device='play',nodes=drawer(focused=False)[:-1])
        self.assertTrue(tiktok.feed.panel_option(r,ui))
        self.assertIsNone(tiktok.feed.recovery(r,ui,2))
        r.update(returnPanel=True)
        recovery=tiktok.feed.recovery(r,ui,1)
        self.assertEqual(recovery['target'],'back')
        self.assertEqual(tiktok.feed.step(r,ui),recovery)
        self.assertNotIn('target',tiktok.feed.step(r,dict(ui,nodes=clip())))
        self.assertNotIn('seen',recovery['after'])
        for nodes in (drawer('Draft')[:-1],drawer(),ui['nodes']+[node('Discard')],ui['nodes']+[node('Replying to a person')]):
            self.assertIsNone(tiktok.feed.recovery(r,dict(ui,nodes=nodes),2))
        self.assertIsNone(tiktok.feed.recovery(dict(r,**recovery['after']),ui,3))

    def test_distinct_close_after_back_does_not_replay_or_guess(self):
        r=dict(kind='browse',package=APP,returnedPanel=True,routesTried=['emptyPanel'])
        ui=dict(package=APP,device='play',nodes=drawer(focused=False)[:-1])
        self.assertIsNone(tiktok.feed.panel_option(r,ui))
        ui['nodes'].append(node('Close',920,350,clickable=True))
        r['returnPanel']=tiktok.feed.panel_option(r,ui)
        result=tiktok.feed.step(r,ui)
        self.assertEqual(result['input'],dict(x=920,y=350))
        self.assertIsNone(tiktok.feed.panel_option(dict(r,**result['after']),ui))
        ui['nodes'].append(node('Close',855,355,clickable=True))
        self.assertNotIn('target',tiktok.feed.step(r,ui))

    def test_drawer_additions_require_all_underlying_anchors(self):
        ui=dict(package=APP,nodes=clip())
        r=tiktok.feed.bind(dict(kind='comment',text='Nice!'),ui)
        r.update(tiktok.feed.step(r,ui)['after'])
        extra=drawer()[1:]+[node('Reply',200,660),node('Reply',200,780),node('Close',920,310,clickable=True)]
        self.assertEqual(tiktok.feed.step(r,dict(ui,nodes=clip()+extra))['target'],'type')
        self.assertNotIn('target',tiktok.feed.step(r,dict(ui,nodes=clip('other')+extra)))
        self.assertNotIn('target',tiktok.feed.step(r,dict(ui,nodes=clip()+extra[:-1])))

    def test_parse(self):
        self.assertEqual(tiktok.parse('Comment: Great!',APP),dict(kind='comment',text='Great!'))
        for text in ['']:
            self.assertRaises(ValueError,tiktok.shortcut,dict(kind='comment',text=text))
        for text in ['Two  spaces','100%s','✨'*700]:
            self.assertEqual(tiktok.shortcut(dict(kind='comment',text=text))['text'],text)
        for msg in ['Do not comment: Great!', 'What did she comment: Really?']:
            self.assertIsNone(tiktok.parse(msg,APP))

    def test_recorded_rail_and_interruption(self):
        nodes=clip() + [node('Follow Example',927,359),node('Example profile',927,327),
                        node('Like video. 4,057 likes',925,426,clickable=True),node('gl_',925,426,clickable=True)]
        self.screen(*(n for n in nodes if n['label']!='Like'))
        for kind,y in [('like',426),('follow',359),('comment',510)]:
            r=tiktok.feed.bind(dict(kind=kind,text='Example'),self.ui)
            self.assertEqual(tiktok.feed.step(r,self.ui)['input']['y'],y)
        t=self.read('Comment: Great!')
        self.run_step('tap')
        self.w.pause(True,self.now)
        self.assertEqual(t['status'],'cancelled')

    def test_owner_shortcut(self):
        self.screen(*clip())
        h=self.w.snapshot(self.now)['handset']
        self.w.phone_goal(dict(action='tiktok',view=h['view'],item=h['videoItem'],
                              routine=dict(kind='comment',text='Bravo!')),self.now)
        self.assertEqual(self.run_step('tap'),dict(x=925,y=510))
        self.screen(*drawer('Existing draft'))
        self.run_step()

    def test_thread_refresh_retains_creator_sound_and_selected_state(self):
        f=tiktok.feed
        before=video()[:2]+[node('Studio profile',927,327,clickable=True),
            node('Sound: Track',925,763,clickable=True),node('Video liked',925,426,clickable=True),
            node('Like',928,417,selected=True)]
        def count(n):return node('Read or add comments. %d comments'%n,925,510,clickable=True)
        ui=dict(nodes=before+[count(28),node('Studio',139,804,clickable=True),node('Dance',358,804)],
                package=APP,surface='c'*64)
        r=f.bind(dict(kind='comment',text='Nice rhythm!'),ui)
        r.update(f.step(r,ui)['after'])
        panel=before+[count(32),node('Close',900,325,clickable=True),node('Reply',180,650),
                      node('Reply',180,730)]
        def step(nodes):return f.step(r,dict(ui,nodes=nodes))
        self.assertEqual(step(panel+drawer())['target'],'type')
        for x,label in ((927,'Other profile'),(925,'Sound: Another track')):
            changed=[dict(n,label=label) if n['x']==x and n['y'] in (327,763) else n for n in panel]
            self.assertNotIn('target',step(changed+drawer()))
        r.update(typed=True)
        self.assertTrue(step(panel+drawer('Nice rhythm!'))['after']['submitted'])
        r.update(submitted=True)
        refreshed=[count(33) if n['y']==510 else n for n in panel]+drawer()
        self.assertNotIn('done',step(refreshed))
        self.assertIn('done',step(refreshed+[node('Nice rhythm!',150,610)]))
