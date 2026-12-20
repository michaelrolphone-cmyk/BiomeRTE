import unittest
import json

import phone_control as android
from tiktok_feed import parse, step, bind, nav


def n(label, x=925, y=455, **flags):
    return dict(label=label, x=x, y=y, **flags)


def screen(*nodes):
    return android.observation(dict(package=nav.TIKTOK[0], nodes=list(nodes), view='2'*64, device='play'))


def feed(*controls, creator='@cat', tab='For You'):
    return screen(n('Home', 80, 930), n('For You', 550, 100, selected=tab=='For You'),
                  n('Following', 300, 100, selected=tab=='Following'), n(creator, 205, 725), *controls)


def advance(r, ui, target):
    action = step(r, ui)
    assert action.get('target') == target, action
    assert android.clean_input(target, action['input'], ui) == action['input']
    return dict(r, **action['after'])


class Feed(unittest.TestCase):
    def test_directives(self):
        for msg, kind in [('like this TikTok video','like'), ('like this TikTok','like'),
                          ('Bookmark this TikTok','save'), ('Follow this creator on TikTok','follow'),
                          ('Save this video to favorites on TikTok','save')]:
            self.assertEqual(parse(msg), dict(kind=kind))
        self.assertEqual(parse('Follow @A.b_4 on TikTok'), dict(kind='follow', handle='@a.b_4'))
        self.assertEqual(parse('like this', nav.TIKTOK[1]), dict(kind='like'))
        self.assertEqual(parse('Could you browse Tik Tok for 3 videos?'),
                         dict(kind='browse', tab='For You', count=3))
        self.assertEqual(parse('Watch five videos on the TikTok Following feed'),
                         dict(kind='browse', tab='Following', count=5))

    def test_ambiguous_or_unbounded(self):
        for msg in ["Don't like this TikTok", 'I like this TikTok', 'like this', 'follow @tiktok',
                    'unfollow @alice on TikTok', 'follow @a and @b on TikTok', 'like all TikToks',
                    'browse 31 videos on TikTok', 'browse 0 videos on TikTok', 'save TikTok',
                    'Like this TikTok and follow the creator', 'Did you follow @a on TikTok?']:
            self.assertIsNone(parse(msg), msg)

    def test_count_verified_swipes_with_no_caption_storage(self):
        r = parse('Browse TikTok for 3 videos')
        r = advance(r, feed(n('48', 940, 610)), 'swipe')
        self.assertNotIn('@cat', json.dumps(r))
        self.assertIn('wait', step(r, feed(n('49', 940, 610))))
        r = advance(r, feed(creator='@bird'), 'swipe')
        self.assertIn('wait', step(r, feed()))
        self.assertIn('done', step(r, feed(creator='@fox')))

    def test_selected_tab_and_back_bounds(self):
        r = parse('Browse the TikTok Following feed')
        search = screen(n('Search', 330, 95, editable=True))
        for i in range(3):
            r = advance(r, search, 'back')
        self.assertIn('wait', step(r, search))
        r = advance(r, feed(), 'tap')
        self.assertIn('wait', step(r, feed()))
        advance(r, feed(tab='Following'), 'swipe')
        for ui in [screen(n('Search', 300, 95), n('Post')), screen(n('Caption', editable=True)),
                   screen(n('Cancel')), dict(search, sensitive=True), dict(search, package='other.package')]:
            self.assertIn('blocked', step(r, ui))

    def test_positive_actions_are_idempotent(self):
        for kind, off, on in [('like',n('Like video, 212 likes'),n('Unlike')),
                              ('like',n('Like, not selected'),n('Like',selected=True)),
                              ('save',n('Add to Favorites'),n('Remove from Favorites')),
                              ('save',n('Bookmark',checked=False),n('Bookmark',checked=True)),
                              ('follow',n('Follow creator'),n('Following'))]:
            with self.subTest(kind=kind, control=off):
                r = bind(dict(kind=kind),feed(off))
                self.assertIn('blocked', step(r,feed(off,creator='@other')))
                self.assertIn('done', step(r,feed(on)))
                r = advance(r,feed(off),'tap')
                self.assertIn('wait', step(r,feed(off)))
                self.assertIn('done', step(r,feed(on)))
                self.assertIn('blocked', step(r,feed(on,creator='@other')))

    def test_unknown_controls_not_tapped(self):
        for ui in [feed(n('124 likes')), feed(n('Like',235,610)), feed(n('Like'), n('Like',890,412)),
                   feed(n('Like'),n('Post',925,455)),feed(n('Like'),n('Comment',editable=True))]:
            self.assertNotIn('target',step(dict(kind='like'),ui))
        self.assertNotIn('target',step(dict(kind='save'),feed(n('Save video'))))

    def test_named_creator_requires_exact_profile(self):
        r = parse('Follow @owl on TikTok')
        r = advance(r,feed(n('Search',920,90), n('Follow')), 'tap')
        field = n('Search', 390,90, editable=True, focused=True)
        r = advance(r,screen(field),'type')
        field['label'] = '@owl'
        self.assertNotIn('target',step(r,screen(dict(field,label='@owls'))))
        r = advance(r,screen(field),'enter')
        results = [field, n('Users',420,173,selected=True), n('Top',220,173), n('Follow',856,399)]
        self.assertIn('wait',step(r,screen(*results,n('@owls',335,398))))
        r = advance(r,screen(*results,n('@owl',335,398)),'tap')
        def profile(name, action):
            return screen(n(name,500,202),n('Followers',510,300), n('Likes',660,300),
                          n('Following',320,300),n(action,500,422))
        self.assertIn('wait',step(r,profile('@owls','Follow')))
        r = advance(r,profile('@owl','Follow'),'tap')
        self.assertIn('wait',step(r,profile('@owl','Follow')))
        self.assertIn('done',step(r,profile('@owl','Following')))
