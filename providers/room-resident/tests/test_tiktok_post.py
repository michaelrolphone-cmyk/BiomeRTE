"""Synthetic Android controls only. Never launch TikTok or publish real media."""
import unittest

import phone_control
import phone_navigation
import tiktok_post as posting


APP, OTHER = phone_navigation.TIKTOK
FILE = 'ac'*16 + '.jpg'
CAPTION = 'Hi there! #FirstPost'


def node(label,x=500,y=500,**flags):
    return dict(label=label,x=x,y=y,**flags)


def screen(*nodes, **extra):
    return phone_control.observation(dict(dict(package=APP, device='play', apps=[APP],
                                               view='a'*64,nodes=list(nodes)),**extra))


def details(*nodes,caption='Describe your post...',focus=False,button_y=940,**flags):
    return screen(node('Post',500,60),node(caption,190,240,editable=True,focused=focus,**flags),
                  node('Drafts',240,button_y,clickable=True),node('Post',760,button_y,clickable=True),
                  node('Who can view this post',330,560),*nodes)


class Directives(unittest.TestCase):
    def test_explicit_publication_and_caption(self):
        self.assertEqual(posting.parse('Can you post your latest selfie to TikTok with the caption “'+
                                       CAPTION+'”'), dict(kind='post',source='selfie',caption=CAPTION))
        self.assertEqual(posting.parse('Post your latest photo with caption "Good morning!" to TikTok'),
                         dict(kind='post',source='photo',caption='Good morning!'))
        self.assertEqual(posting.parse('On TikTok, publish the last Room clip')['source'],'video')
        self.assertEqual(posting.parse('Post the latest picture',APP)['source'],'photo')
        self.assertEqual(posting.parse('Post '+FILE+' on TikTok')['media'],FILE)

    def test_prepare_never_publishes(self):
        for msg in ('Save my last Room photo to TikTok drafts','Draft your latest video on TikTok',
                    'make a TikTok draft from the latest selfie',
                    'prepare a post for TikTok with your latest video',
                    'post your latest video to TikTok with caption "OK" as a draft',
                    'post your newest clip to TikTok as a draft'):
            with self.subTest(msg=msg):
                self.assertEqual(posting.parse(msg)['kind'],'draft')
        for msg in ('post a video on TikTok','upload a video to TikTok','how do you post on TikTok?',
                    'do not post your latest selfie on TikTok','post your latest selfie',
                    'I may post your latest selfie to TikTok','post the last selfie to TikTok and follow @foo',
                    'post your latest photo with caption: TikTok','post your latest photo to TikTok with caption:',
                    'post your latest photo to TikTok with caption "hi" unless I say stop',
                    'post your latest photo to TikTok with caption Hello as a draft',
                    'post your latest photo to TikTok with caption hi but do not post'):
            with self.subTest(msg=msg):
                self.assertIsNone(posting.parse(msg))


class Composer(unittest.TestCase):
    def setUp(self):
        self.r = dict(package=APP,media=FILE,kind='post',caption=CAPTION)

    def issue(self,ui,target,expected):
        original = dict(self.r)
        action = posting.step(self.r,ui)
        self.assertEqual(self.r,original)
        self.assertEqual(action.get('target'),target,action)
        self.assertEqual(action['input'],expected)
        self.r.update(action['after'])

    def test_post_from_exact_file_with_keyboard_and_positive_confirmation(self):
        initial = screen(package=phone_control.ROOM)
        self.issue(initial,'compose',dict(package=APP,media=FILE))
        self.assertIn('wait',posting.step(self.r,initial))
        preview = screen(node('Effects'),node('Next, button',830,910))
        self.issue(preview,'tap',dict(x=830,y=910))
        self.assertIn('wait',posting.step(self.r,preview))
        self.issue(details(),'tap',dict(x=190,y=240))
        self.assertIn('wait',posting.step(self.r,details()))
        self.issue(details(focus=True,textUnits=0),'type',dict(text=CAPTION))
        for wrong in (details(focus=True), details(caption=CAPTION.lower()),
                      details(caption=CAPTION,textUnits=len(CAPTION)+3)):
            self.assertIn('wait',posting.step(self.r,wrong))
        ready = details(caption=CAPTION,focus=True,button_y=470)
        self.issue(ready,'tap',dict(x=760,y=470))
        self.assertTrue(self.r['submitted'])
        for unproven in (ready,screen(node('Home')),screen(node('Your video was posted'),node('For You')),
                         screen(node('Posted',editable=True)),screen(node('Saved to drafts')),
                         screen(node('Posting...')),screen(node('Posted'),package=OTHER)):
            self.assertIn('wait',posting.step(self.r,unproven))
        self.assertIn('blocked',posting.step(self.r,screen(node('Retry'))))
        self.assertIn('done',posting.step(self.r,screen(node('Your photo has been posted!'))))

    def test_draft_is_distinct_even_on_photo_composer(self):
        self.r.update(kind='draft',caption='',composed=True)
        self.issue(details(node('Add a catchy title',400,180,editable=True),
                           caption='Write a long description...'),'tap',dict(x=240,y=940))
        self.assertIn('wait',posting.step(self.r,screen(node('Posted'))))
        self.assertIn('done',posting.step(self.r,screen(node('Saved to drafts'))))

    def test_missing_app_existing_draft_private_device_invalid_media_or_caption(self):
        for ui in (screen(apps=[]),screen(physical=True),screen(sensitive=True),screen(device='redroid'),
                   details(),screen(node('Add sound'),node('Next',810,830))):
            self.assertIn('blocked',posting.step(self.r,ui))
        for patch in (dict(package='com.fake'),dict(media='../../'+FILE),dict(media=''),dict(media=22),
                      dict(kind='browse'),dict(caption=23)):
            self.assertIn('blocked',posting.step(dict(self.r,**patch),screen()))
        for text in ('100%s','two  spaces','🐈'*700):
            self.assertEqual(posting.step(dict(self.r,caption=text),screen())['target'],'compose')

    def test_ambiguous_or_unrelated_editors_and_prompts_never_send_input(self):
        self.r.update(composed=True,caption='')
        for ui in (screen(node('Post',710,930)),screen(node('Next',740,800)),
                   details(node('Post',880,920,clickable=True)),details(node('Reply')),
                   details(node('Confirm')),details(node('Text field',420,240,editable=True)),
                   details(caption='prior caption',hint='Describe your post'),
                   details(caption='Caption I never requested'),dict(details(),package=OTHER),
                   screen(node('Following'),node('Effects'),node('Next',790,930))):
            outcome = posting.step(self.r,ui)
            self.assertTrue({'wait','blocked'}.intersection(outcome),outcome)

    def test_recover_keyboard_without_retyping_or_abandoning_the_editor(self):
        self.r.update(composed=True,typed=True)
        base = [node('Post',500,55),node(CAPTION,300,210,editable=True,focused=True)]
        self.assertIn('wait',posting.step(self.r,screen(*base)))
        covered = screen(*base,node('Hide keyboard',915,944))
        self.issue(covered,'tap',dict(x=915,y=944))
        self.assertIn('wait',posting.step(self.r,covered))
        self.assertIn('wait',posting.step(self.r,details(caption='Wrong caption')))
        self.issue(details(caption=CAPTION),'tap',dict(x=760,y=940))
        self.assertIn('wait',posting.step(self.r,covered))

    def test_back_only_once_with_positive_keyboard_and_correct_field(self):
        self.r.update(composed=True,typed=True,kind='draft')
        def editor(text):
            return screen(node('Post',500,65),node('More options',350,270),
                          node(text,240,180,editable=True,focused=True),node('Switch keyboard',920,958))
        self.assertIn('wait',posting.step(self.r,editor('Wrong caption')))
        self.issue(editor(CAPTION),'back',{})
        self.assertIn('wait',posting.step(self.r,editor(CAPTION)))
        self.issue(details(caption=CAPTION),'tap',dict(x=240,y=940))

    def test_skip_optional_prompt_once_never_accept_access_or_submit_twice(self):
        self.r.update(composed=True,caption='')
        sheet = [node('Turn on notifications'),node('Allow',700,810,clickable=True),
                 node('Not now',300,810,clickable=True)]
        self.assertIn('blocked',posting.step(self.r,details(*sheet,node('Confirm',100,900))))
        self.assertIn('blocked',posting.step(self.r,details(*sheet[1:])))
        self.issue(details(*sheet),'tap',dict(x=300,y=810))
        self.assertIn('wait',posting.step(self.r,details(*sheet)))
        self.issue(details(),'tap',dict(x=760,y=940))
        self.assertIn('wait',posting.step(self.r,details(*sheet)))

    def test_banner_must_pair_confirmation_with_matching_action(self):
        self.r.update(composed=True,submitted=True)
        feed = [node('Home',125,945),node('For You',570,80),node('Your video was posted',275,166)]
        for link in (node('View post',785,840,clickable=True),node('View post',785,170),
                     node('View drafts',785,170,clickable=True)):
            self.assertIn('wait',posting.step(self.r,screen(*feed,link)))
        self.assertIn('done',posting.step(self.r,screen(*feed,node('View post',785,165,clickable=True))))
