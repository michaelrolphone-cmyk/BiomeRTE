"""Small, receipt-driven TikTok routines. No inference or device I/O here.

'after' is a patch for the caller to apply on successful Android receipt.
Progress across videos and engagement results require a new observation.
"""
import hashlib
import re

import phone_navigation as nav

HANDLE = r'@[a-z0-9_](?:[a-z0-9_.]{0,22}[a-z0-9_])?'
MAX_VIDEOS = 30
NUMBERS = dict(zip('one two three four five six seven eight nine ten'.split(), range(1, 11)))
MEDIA = r'(?:this|that|the current)(?: one| video| clip| post| tiktok(?: video)?)?'
CREATOR = r'(?:this|that|the(?: current)?) (?:creator|account|profile|user)'


def parse(text, current=''):
    """Only a complete, directed sentence can request a state change."""
    if not isinstance(text, str) or len(text) > 500:
        return None
    cmd = ' '.join(text.lower().split()).strip(' .!?')
    cmd = re.sub(r'(?<![@\w.])tik[ -]?tok\b', 'tiktok', cmd)
    if current not in nav.TIKTOK and not re.search(r'(?<![@\w.])tiktok\b', cmd):
        return None
    cmd = re.sub(r'^(?:please |(?:can|could|would) you (?:please )?|i want you to )+', '', cmd)
    cmd = re.sub(r'(?:,? please| for me| on (?:your |the )?(?:android|phone))$', '', cmd)
    cmd = re.sub(r'^(?:(?:open|launch|use) (?:the )?tiktok(?: app)?(?:,? and | to |,? then )'
                 r'|(?:on|in) tiktok,? )', '', cmd)
    cmd = re.sub(r' (?:on|in) tiktok$', '', cmd)
    follow = re.fullmatch(r'follow ('+HANDLE+r')', cmd)
    if follow:
        return dict(kind='follow', handle=follow[1])
    if re.fullmatch(r'follow '+CREATOR+r'(?: of '+MEDIA+r')?', cmd):
        return dict(kind='follow')
    if re.fullmatch(r'like '+MEDIA, cmd):
        return dict(kind='like')
    if re.fullmatch(r'(?:save|bookmark|favou?rite) '+MEDIA+r'(?: to (?:my |your )?favou?rites)?'
                    r'|add '+MEDIA+r' to (?:my |your )?favou?rites', cmd):
        return dict(kind='save')

    if not re.match(r'^(?:browse|watch|explore|view|play|scroll through)\b', cmd):
        return None
    rest = re.sub(r'^(?:browse|watch|explore|view|play|scroll through)\b', '', cmd).strip()
    tab = re.search(r'\b(for you|following)\b', rest)
    rest = re.sub(r"\btiktok(?:['’]s)?\b|\b(?:on|in|the|your|my|for you|following|page|feed)\b", ' ', rest)
    spec = re.fullmatch(r'(?:for )?(?:(\d{1,2}|'+ '|'.join(NUMBERS) +r'|a|some|a few) ?)?'
                        r'(?:videos?|clips?|posts?|content)?', ' '.join(rest.split()))
    if spec and not re.search(r'\b(?:for you|following)\b.*\b(?:for you|following)\b', cmd):
        value = spec[1] or 'some'
        count = int(value) if value.isdecimal() else dict(NUMBERS, a=1).get(value, 5)
        if 1 <= count <= MAX_VIDEOS:
            return dict(kind='browse', count=count, tab=tab[1].title() if tab else 'For You')


def _label(node):
    if 'not selected' in node['label'].lower():
        node = dict(node, label=re.sub(r',? not selected\b', '', node['label'], flags=re.I))
    return nav._label(node)


def _one(rows):
    rows = list(rows)
    return rows[0] if len(rows) == 1 else None


def _tap(nodes, node, description, **after):
    if not node or sum((n['x'], n['y']) == (node['x'], node['y']) for n in nodes) != 1:
        return dict(blocked='Cannot identify one TikTok control for this step.')
    return dict(target='tap', input=dict(x=node['x'], y=node['y']), step=description, after=after)


def _selected(n):
    return n.get('selected') or n.get('checked') or re.search(r'(?<!not )\bselected\b', n['label'], re.I)


def _feed(nodes):
    return (any(n['y'] < 230 and _label(n) in ('for you', 'for you page') for n in nodes)
            and any(n['y'] > 780 and _label(n) == 'home' for n in nodes))


def _profile(nodes):
    """Return a profile identity only with its header and statistics visible."""
    if any(n.get('editable') for n in nodes):
        return None
    labels = {_label(n) for n in nodes if n['y'] < 550}
    if 'edit profile' in labels or not {'followers', 'likes'} <= labels:
        return None
    return _one(_label(n) for n in nodes if n['y'] < 335 and re.fullmatch(HANDLE, _label(n)))


def _digest(label):
    return hashlib.sha256(label.encode()).hexdigest()


def _video(nodes):
    # Never count a new frame, changing counters, playback time or live
    # subtitles as a swipe result. Use the creator/caption area of the feed.
    labels = sorted({_label(n) for n in nodes if 555 <= n['y'] <= 884 and n['x'] < 770
                     and re.search(r'[^\W\d_]', n['label']) and not n.get('editable')
                     and not re.fullmatch(r'button|play|pause|comments?|share|save|like|follow|'
                                          r'favorites?|see more|more|less|show (?:more|less)|'
                                          r'[\d,.]+[kmb](?: likes)?|\d+\s*(?:[smhd]|min|sec)(?: ago)?',
                                          _label(n))})
    return _digest('\n'.join(labels)) if labels else None


def bind(r, ui):
    """Pin a context-dependent request without storing any screen strings."""
    if (r.get('kind') in ('like', 'follow', 'save') and not r.get('handle') and not r.get('item')
            and ui and ui.get('package') in nav.TIKTOK and not ui.get('sensitive')):
        nodes = ui.get('nodes', ())
        profile = _profile(nodes) if r['kind'] == 'follow' else None
        item = _digest(profile) if profile else _video(nodes) if _feed(nodes) else None
        if item:
            return dict(r, item=item)
    return dict(r)


def _browse(r, nodes):
    count = r.get('count', 5)
    tab = r.get('tab', 'For You')
    if type(count) is not int or not 1 <= count <= MAX_VIDEOS or tab not in ('For You', 'Following'):
        return dict(blocked='Choose a TikTok feed and 1–30 videos.')
    fields = [n for n in nodes if n.get('editable')]
    if not _feed(nodes):
        labels = {_label(n) for n in nodes}
        if labels & {'post', 'drafts', 'discard', 'save', 'next', 'edit', 'send', 'record', 'reply'}:
            return dict(blocked='Close the editor before browsing TikTok.')
        search = any(n['y'] < 230 and _label(n) in ('search', 'search tiktok') for n in nodes)
        results = {'top','videos'} <= labels and labels & {'users','accounts'}
        if fields and not (len(fields)==1 and fields[0]['y'] < 230 and
                           (search or results or fields[0].get('hint','').lower().startswith('search'))):
            return dict(blocked='Close the editor before browsing TikTok.')
        home = _one(n for n in nodes if n['y'] > 780 and _label(n) == 'home')
        if home and not fields and not _selected(home) and not r.get('home') and not r.get('seen'):
            return _tap(nodes, home, 'Open the TikTok feed', home=True)
        if not home and (search or results or _profile(nodes)) and r.get('backs', 0) < 3 and not r.get('seen'):
            return dict(target='back', input={}, step='Return to the TikTok feed',
                        after=dict(backs=r.get('backs', 0)+1, delay=1))
        return dict(wait='Waiting for the TikTok feed.')
    if fields:
        return dict(blocked='Close the editor before browsing TikTok.')
    tabs = [n for n in nodes if n['y'] < 230 and _label(n) in
            ('for you', 'for you page', 'following', 'friends', 'live', 'shop', 'stem')]
    target = _one(n for n in tabs if _label(n).removesuffix(' page') == tab.lower())
    if not target:
        return dict(wait='Waiting for the '+tab+' tab.')
    if not _selected(target) and (len(tabs) > 1 or tab == 'Following'):
        if r.get('switched') or r.get('seen'):
            return dict(wait='Waiting for the selected '+tab+' feed.')
        return _tap(nodes, target, 'Select '+tab, switched=True, delay=2)
    watched = r.get('watched', [])
    item = _video(nodes)
    if not item or item in watched:
        return dict(wait='Waiting for a distinct TikTok video.')
    seen = len(watched) + 1
    if seen >= count:
        return dict(done=f'Viewed {seen} {tab} video'+('s' if seen != 1 else ''))
    return dict(target='swipe', input=dict(x=455, y=740, x2=455, y2=270),
                step=f'Viewed {seen}/{count} · next video',
                after=dict(seen=seen, watched=watched+[item], delay=3))


def _search(r, nodes):
    """Open an exact account match. Never follow directly from result cards."""
    handle = r['handle']
    if r.get('openedProfile'):
        return dict(wait='Waiting for the requested creator’s profile.')
    fields = [n for n in nodes if n.get('editable')]
    labels = {_label(n) for n in nodes}
    if 'no results found' in labels:
        return dict(blocked='TikTok found no matching account.')
    search = _one(n for n in nodes if n['y'] < 230 and not n.get('editable')
                  and _label(n) in ('search', 'search tiktok'))
    if r.get('searched') or (r.get('typed') and {'users', 'top'} <= labels):
        query = any(n['y'] < 230 and _label(n) == handle for n in nodes)
        users = _one(n for n in nodes if n['y'] < 350 and _label(n) in ('users', 'accounts'))
        if query and users and ('top' in labels or 'search results' in labels):
            if not r.get('users') and not _selected(users):
                return _tap(nodes, users, 'Show TikTok accounts', users=True, delay=1)
            hit = _one(n for n in nodes if n['y'] > users['y'] and n['x'] < 770 and
                       not n.get('editable') and _label(n) in (handle, handle[1:]))
            if hit:
                return _tap(nodes, hit, 'Check the exact creator profile', openedProfile=True)
        return dict(wait='Waiting for an exact creator match in TikTok search.')
    field = _one(fields)
    if not fields:
        if search and not r.get('openingSearch') and not r.get('typed'):
            return _tap(nodes, search, 'Open TikTok search', openingSearch=True)
        return dict(wait='Waiting for the TikTok search field.')
    if (not field or field['y'] >= 230 or labels & {'send', 'reply', 'post'}
            or not (search or _label(field).startswith('search')
                    or field.get('hint', '').lower().startswith('search')
                    or (r.get('typed') and _label(field) == handle))):
        return dict(blocked='No unambiguous TikTok search field.')
    if not field.get('focused'):
        if not r.get('focused') and not r.get('typed'):
            return _tap(nodes, field, 'Focus TikTok search', focused=True)
        return dict(wait='Waiting for TikTok search focus.')
    if r.get('typed'):
        if _label(field) != handle:
            return dict(wait='Waiting for the exact typed handle.')
        if search:
            return _tap(nodes, search, 'Search for the requested creator', searched=True)
        return dict(target='enter', input={}, step='Search for the requested creator',
                    after=dict(searched=True))
    if field.get('textUnits') != 0 and _label(field) not in ('search', 'search tiktok', 'text field'):
        return dict(blocked='The TikTok search field already contains text.')
    return dict(target='type', input=dict(text=handle), step='Enter the creator handle',
                after=dict(typed=True))


# Keep the accepted controls tight. E.g. Save video downloads a file, and
# "likes" is a statistic. Neither is a request to change a feed toggle.
ACTIONS = {
    'like': (r'like(?: (?:this )?video)?', r'liked|unlike(?: video)?|remove like'),
    'save': (r'add to favou?rites|favou?rite|bookmark', r'saved|bookmarked|favou?rited|'
             r'remove from favou?rites|remove bookmark'),
    'follow': (r'follow(?: back| creator| user)?', r'following|unfollow|requested|friends'),
}
RESULT = {'like':'Video liked', 'save':'Video in Favorites', 'follow':'Following creator'}


def _state(n, kind, handle):
    label = _label(n)
    label = re.sub(r'(?:,? (?:button|not selected|not liked|[\d,.]+[kmb]?(?: likes?| favou?rites?)?))+$',
                   '', label)
    if kind == 'follow' and handle:
        label = re.sub(r',? '+re.escape(handle)+'$', '', label)
    off, on = ACTIONS[kind]
    if re.fullmatch(on, label):
        return True
    if re.fullmatch(off, label):
        return bool(_selected(n))
    return None


def _engage(r, nodes):
    kind, handle = r['kind'], r.get('handle')
    profile = _profile(nodes) if kind == 'follow' else None
    if handle and profile != handle and not r.get('acted'):
        return _search(r, nodes)
    if any(n.get('editable') for n in nodes):
        return dict(blocked='Close the editor before using a feed control.')
    if profile:
        item = _digest(profile)
        stats = max(n['y'] for n in nodes if _label(n) in ('followers', 'likes') and n['y'] < 550)
        controls = [n for n in nodes if stats < n['y'] < 640]
    elif _feed(nodes) and not handle:
        item = _video(nodes)
        controls = [n for n in nodes if n['x'] >= 765 and 200 < n['y'] < 875]
    else:
        return dict(wait='Waiting for a recognizable TikTok video or creator.')
    if not item:
        return dict(wait='Waiting for the current video identity.')
    if r.get('item') and r['item'] != item:
        return dict(blocked='The TikTok item changed. Check the current item.')
    candidates = [(n, _state(n, kind, profile)) for n in controls]
    hit = _one(pair for pair in candidates if pair[1] is not None)
    if hit and hit[1]:
        if _label(hit[0]) == 'requested':
            return dict(done='Follow request pending')
        return dict(done=RESULT[kind])
    if r.get('acted'):
        return dict(wait='Checking TikTok for the '+kind+' result. No repeat tap.')
    if not hit:
        return dict(wait='Waiting for one clear '+kind+' control.')
    return _tap(nodes, hit[0], {'like':'Like this video', 'follow':'Follow this creator',
                                'save':'Add this video to Favorites'}[kind], item=item, acted=True)


def step(r, ui):
    if not ui or ui.get('sensitive') or ui.get('blocked') or ui.get('package') not in nav.TIKTOK:
        return dict(blocked='TikTok is unavailable or private.')
    nodes = ui.get('nodes', ())
    if any(_label(n) in ('log in', 'sign up', 'verify', 'allow', 'confirm', 'not now',
                         'cancel', 'dismiss', 'try again', 'are you sure?') for n in nodes):
        return dict(blocked='Resolve the TikTok prompt before continuing.')
    if r.get('kind') == 'browse':
        return _browse(r, nodes)
    if isinstance(r.get('handle'), str):
        r = dict(r, handle=r['handle'].lower())
    if r.get('kind') not in ACTIONS or ('handle' in r and
            (r['kind'] != 'follow' or not isinstance(r['handle'], str) or
             not re.fullmatch(HANDLE, r['handle']))):
        return dict(blocked='Unknown TikTok routine or invalid creator handle.')
    return _engage(r, nodes)
