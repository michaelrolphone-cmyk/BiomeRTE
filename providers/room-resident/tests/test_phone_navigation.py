import unittest

import phone_control as android
from phone_navigation import choose, editing_profile, route, TIKTOK

APP = TIKTOK[0]
APPS = [APP, 'com.google.android.deskclock', 'com.android.settings',
        'com.android.chrome', 'com.google.android.apps.photos', android.PLAY]


def node(label, x=440, y=95, **attrs):
    return dict({'label':label, 'x':x, 'y':y, 'editable':False, 'focused':False}, **attrs)


def screen(*nodes, package=APP, **extra):
    return dict({'package':package, 'apps':APPS, 'sensitive':False, 'nodes':list(nodes),
                 'view':'2'*64, 'physical':False, 'internet':True, 'catalog':[]}, **extra)


def after(*verbs, package=APP):
    history = [v+' · screen changed · '+package for v in verbs]
    return dict(status='active', attempts=len(verbs), history=history,
                step=history[-1] if history else 'Inspect the phone')


class PhoneNavigationTests(unittest.TestCase):
    def test_installed_aliases_only(self):
        for name, package in zip(['Tik Tok','clock','settings','browser','Google Photos','Play Store'],APPS):
            with self.subTest(name=name):
                plan = route('Could you open the '+name+' app?', APPS)
                self.assertEqual(plan['kind'],'open')
                ui = screen(package=android.ROOM)
                action = choose(plan, ui, after())
                self.assertEqual(action['input'], {'package':package})
                self.assertEqual(android.plan(ui, dict(action, view=ui['view']))['input'], action['input'])
                self.assertIsNone(choose(plan, ui, after('open')))
                self.assertIsNone(choose(plan, screen(package=package), after('open')))
        self.assertIsNone(route('Launch Calculator',APPS))
        self.assertIsNone(route('Open TikTok', ['other.app']))
        self.assertIsNone(route('Open TikTok and install YouTube', APPS))
        self.assertIsNone(route("Don't open TikTok",APPS))
        self.assertIsNone(route('Why did you set up your TikTok profile?',APPS))

    def test_use_never_collapses_to_a_launch(self):
        for request in ['Open TikTok and watch cat videos','Open my profile on TikTok',
                        'Open TikTok to choose a username', 'Open TikTok and search for birds']:
            self.assertEqual(route(request,APPS)['kind'],'use',request)

    def test_home_back_require_verified_change(self):
        for command, verb, destination in [
                ('Go to the home screen','home','com.google.android.apps.nexuslauncher'),
                ('Press back','back',APP)]:
            plan = route(command, APPS)
            self.assertEqual(choose(plan,screen(),after())['target'],verb)
            ui = screen(node('Home'),package=destination)
            self.assertEqual(choose(plan,ui,after(verb,package=destination))['target'],'complete')
            self.assertIsNone(choose(plan,ui,dict(after(verb),step=verb+' · no visible change · '+destination)))
            self.assertIsNone(choose(plan,ui,after('tap',package=destination)))

    def test_profile_setup_navigates_to_editor_only(self):
        msg = 'Open TikTok, set up your username and profile. You are already logged in.'
        plan = route(msg, APPS)
        self.assertEqual(plan,dict(goal='Set up TikTok profile',kind='use',package=APP,mode='profile_setup'))
        feed = screen(node('Profile',911,920),node('For You'))
        self.assertFalse(editing_profile(feed))
        self.assertEqual(choose(plan,feed,after('open'))['input'],dict(x=911,y=920))
        profile = screen(node('Profile',901,934,selected=True),node('Edit profile',413,342))
        self.assertFalse(editing_profile(profile))
        self.assertEqual(choose(plan,profile,after('open','tap'))['input'],dict(x=413,y=342))
        for editor in [screen(node('Edit profile'),node('Username'),node('Bio')),
                       screen(node('Change photo'),node('Username')),
                       screen(node('Text field',editable=True,focused=True)),
                       screen(node('Name'),node('Save'),node('Text field',editable=True))]:
            self.assertTrue(editing_profile(editor))
            self.assertIsNone(choose(plan,editor,after('open','tap','tap')))
        self.assertFalse(editing_profile(dict(editor,sensitive=True)))
        self.assertFalse(editing_profile(dict(editor,package=android.PLAY)))

    def test_profile_setup_and_view_are_distinct(self):
        profile = screen(node('Edit profile'),node('Profile',900,920))
        view = route('Show me your TikTok profile', APPS)
        self.assertEqual(choose(view,profile,after('tap'))['task']['evidence'],'Edit profile')
        for request in ['Edit your Tik Tok profile','Open TikTok and pick a username',
                        'Set up your profile on TikTok', 'Update your TikTok bio']:
            plan = route(request, APPS)
            self.assertEqual(plan['mode'],'profile_setup')
            self.assertEqual(choose(plan,profile,after('open'))['target'],'tap')

    def test_unsafe_ambiguous_or_unconfirmed_screens(self):
        plan = route('Go to TikTok Profile', APPS)
        profile = node('Profile',909,923)
        for ui in [screen(profile,sensitive=True),screen(profile,blocked='unavailable'),
                   screen(profile,node('Profile',811,910)),screen(node('Profile',400,425)),
                   screen(node('Follow',900,920)),screen(node('Profile, selected',911,930),package=android.PLAY)]:
            self.assertIsNone(choose(plan,ui,after('open')))
        for field in [dict(proof={'verb':'open'}),dict(checking=True),dict(status='waiting'),
                      dict(status='blocked'),dict(status='cancelled')]:
            self.assertIsNone(choose(plan,screen(profile),dict(after('open'),**field)))

    def test_feed_and_one_swipe(self):
        ui = screen(node('Home',110,940),node('For You'),node('Following',300,86))
        plan = route('Watch TikTok',APPS)
        self.assertEqual(choose(plan,ui,after('open'))['task']['evidence'],'For You')
        for msg, reverse in [('Scroll TikTok',False),('Swipe down on TikTok',True),
                             ('Next video',False),('Watch the previous video on TikTok',True)]:
            plan = route(msg,APPS,APP)
            swipe = choose(plan,ui,after('open'))
            self.assertEqual(swipe['target'],'swipe')
            self.assertEqual(swipe['input']['y'] < swipe['input']['y2'],reverse)
            self.assertEqual(choose(plan,ui,after('swipe'))['target'],'complete')
            self.assertIsNone(choose(plan,ui,dict(after('swipe'),step='swipe · no visible change · '+APP)))
            self.assertIsNone(choose(plan,screen(node('Comments')),after('swipe')))

    def test_search_reobserves_focus_and_requires_results(self):
        for request in ['Search TikTok for Red Fox','Open TikTok and search for Red Fox',
                        'Find Red Fox on TikTok']:
            plan = route(request,APPS)
            self.assertEqual(plan['query'],'Red Fox')
            self.assertNotIn(plan['query'],plan['goal'])
        search = node('Search',930,83)
        self.assertEqual(choose(plan,screen(search),after('open'))['input'], dict(x=930,y=83))
        field = node('Search',375,95,editable=True)
        self.assertEqual(choose(plan,screen(field,search),after('tap'))['input'],dict(x=375,y=95))
        field['focused']=True
        self.assertEqual(choose(plan,screen(field),after('tap'))['input'],dict(text='Red Fox'))
        self.assertIsNone(choose(plan,screen(field),after('tap','type')))
        self.assertIsNone(choose(plan,screen(dict(field,label='Message')),after('tap')))
        self.assertIsNone(choose(plan,screen(dict(field,label='Text field')),after('tap')))
        self.assertIsNone(choose(plan,screen(dict(field,label='Red Fox')),after('open')))
        field['label']='Red Fox'
        self.assertEqual(choose(plan,screen(field,search),after('type'))['input'],dict(x=930,y=83))
        self.assertEqual(choose(plan,screen(field),after('type'))['target'],'enter')
        self.assertIsNone(choose(plan,screen(field),after('type','enter')))
        results=screen(field,node('Top'),node('Users'),node('Videos'))
        self.assertEqual(choose(plan,results,after('type','enter'))['target'],'complete')
        self.assertIsNone(choose(plan,dict(results,package=android.PLAY),after('type','enter')))
        self.assertIsNone(route('Search TikTok for birds and follow people',APPS))

    def test_composer_navigation_stops_before_publication(self):
        plan = route('Upload a video to TikTok',APPS)
        feed = screen(node('Create',500,930))
        self.assertEqual(choose(plan,feed,after('open'))['target'],'tap')
        editor = screen(node('Add sound'),node('Upload',810,860))
        action = choose(plan,editor,after('open','tap'))
        self.assertTrue(android.plan(editor,dict(action,view=editor['view']))['approval'])
        picker = screen(node('Select multiple'),node('Post',800,910))
        self.assertIsNone(choose(plan,picker,after('open','tap','tap')))
        self.assertIsNone(choose(plan,screen(node('Post',505,936)),after('open')))
        navigation = route('Open TikTok upload',APPS)
        self.assertEqual(choose(navigation,picker,after('tap'))['target'],'complete')
