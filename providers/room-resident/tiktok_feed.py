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


# Recovery can only navigate or decline optional UI. Keep the selected feed,
# target identity and every observed video across a routing reset.
_SEARCH_FLAGS = ('openingSearch', 'typed', 'searched', 'users', 'focused', 'openedProfile')
_DISMISS = {'not now', 'maybe later', 'no thanks', 'dismiss', 'skip', 'close'}
_OPTIONAL = re.compile(r'\b(?:notifications?|sync contacts|find friends|find your friends|'
                       r'connect contacts|invite friends|turn on profile views?|personalize your feed)\b')
_UNSAFE = re.compile(r'^(?:discard|save (?:as |to )?draft|drafts?|continue editing|resume editing|'
                     r'edit (?:video|photo)|record|add sound|caption|post now|publish|'
                     r'send message|buy|pay|confirm|delete|verify|log in|sign (?:up|in)|'
                     r'are you sure|unsaved|password|enter code)\b')


def parse(text, current=''):
    """Only a complete, directed sentence can request a state change."""
    if not isinstance(text, str) or len(text) > 500:
        return None
    cmd = ' '.join(text.lower().split()).strip(' .!?')
    cmd = re.sub(r'(?<![@\w.])tik[ -]?tok\b', 'tiktok', cmd)
    explicit = current in nav.TIKTOK or re.search(r'(?<![@\w.])tiktok\b', cmd)
    if not explicit and not re.search(r'\b(?:fyp|for you (?:page|feed))\b', cmd):
        return None
    cmd = re.sub(r'^(?:please |(?:can|could|would) you (?:please )?|i want you to )+', '', cmd)
    cmd = re.sub(r'(?:,? please| for me| on (?:your |the )?(?:android|phone))$', '', cmd)
    cmd = re.sub(r'^(?:(?:open|launch|use) (?:the )?tiktok(?: app)?(?:,? and | to |,? then )'
                 r'|(?:on|in) tiktok,? )', '', cmd)
    cmd = re.sub(r' (?:on|in) tiktok$', '', cmd)
    if not explicit:
        return _browse_request(cmd)
    # A paired instruction refers only to the video present at inbox time.
    if re.fullmatch(r'(?:(?:that|this) (?:girl|boy|woman|man|creator) is (?:cute|great|funny|cool)[.!] )?'
                    r'(?:please )?follow (?:her|him|them|this creator) and like (?:her|his|their|this|the) video', cmd):
        return dict(kind='like',thenFollow=True)
    if re.fullmatch(r'follow (?:her|him|them|the creator of this video)',cmd):return dict(kind='follow')
    if re.fullmatch(r'like (?:her|his|their) video',cmd):return dict(kind='like')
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

    return _browse_request(cmd)


def topic_matches(nodes, topic):
    """Count a caption match without retaining screen text or author identities."""
    if not topic:
        return False
    words = set()
    for node in nodes:
        if not (555 <= node['y'] <= 884 and node['x'] < 770) or node.get('editable'):
            continue
        label = _label(node)
        if (label.startswith(('original sound','search','profile','posted by','creator','follow'))
                or node.get('clickable') and '#' not in label):
            continue
        caption = re.sub(r'@[\w.]+|https?://\S+', '', label)
        words.update(re.findall(r'[^\W_]+', caption))
    for option in re.split(r',|\bor\b', topic.casefold()):
        terms = re.findall(r'[^\W_]+', option)
        if terms and (''.join(terms) in words or all(term in words or term+'s' in words for term in terms)):
            return True
    return False


def valid_topic(value):
    return (isinstance(value, str) and 0 < len(value.strip()) <= 100
            and value.isprintable()
            and '@' not in value and any(c.isalnum() for c in value))


def _browse_request(cmd):
    # Keep ordinary "find ... on TikTok" on the search route. A feed-specific
    # discovery request means inspect successive posts without opening Search.
    cmd = re.sub(r'^go (?:and )?(?=browse|scroll|watch|explore)', '', cmd)
    cmd = re.sub(r'\b(?:fyp|for[- ]you(?: page)?)\b', 'for you', cmd)
    tabs = re.findall(r'\b(for you|following)\b', cmd)
    if len(tabs) > 1 or re.search(r'\b(?:accounts?|users?|people|creators?|friends?|profiles?)\b|@', cmd):
        return
    match = re.fullmatch(r'(browse|watch|explore|view|play|scroll through|scroll|swipe through|'
                         r'look through|check out|find|identify|look for|show me|go to|open) (.+)', cmd)
    if not match:
        return
    verb, rest = match.groups()
    if verb in ('find','identify','look for','show me','go to','open','scroll') and not tabs:
        return
    if re.search(r'\b(?:follow|like|save|share|comment|post to|message|send|unfollow|except|instead|not|'
                 r'next|previous|profile|settings|edit|upload|download|delete|install|open|launch)\b', rest):
        return
    rest = re.sub(r"\b(?:(?:on|in|through|from) )?(?:(?:the|your|my) )?"
                  r"(?:tiktok(?:['’]s)?(?: (?:for you|following))?|for you|following)"
                  r"(?: (?:page|feed|tab))?\b", " ", rest)
    rest = ' '.join(rest.split())
    if verb in ('open','go to') and rest:
        return
    count = 5
    size = re.match(r'^(?:for )?(\d+|'+ '|'.join(NUMBERS) +r'|a few|some|a)\b', rest)
    if size:
        value = size[1]
        count = int(value) if value.isdecimal() else dict(NUMBERS, a=1).get(value, 5)
        rest = rest[size.end():].strip()
    if not 1 <= count <= MAX_VIDEOS:
        return
    result = dict(kind='browse', count=count, tab=tabs[0].title() if tabs else 'For You')
    rest = re.sub(r'^(?:and |to )?(?:look for|looking for|find|identify|for) ', '', rest)
    nouns = r'(?:videos?|clips?|content|posts?)'
    rest = re.sub(r'^(?:relevant |interesting )?'+nouns+r'(?: and '+nouns+r')?'
                  r'(?: (?:about|on|by|who post(?: about)?|related to|relevant to|featuring|for))?(?: |$)', '', rest)
    rest = re.sub(r' '+nouns+r'(?: and '+nouns+r')?$', '', rest).strip()
    if rest and rest not in ('feed','page','the feed','your feed','my feed','relevant','interesting'):
        if not valid_topic(rest) or re.search(r'\b(?:then|and then)\b', rest):
            return
        result['topic'] = rest
    return result


def _label(node):
    if 'not selected' in node['label'].lower():
        node = dict(node, label=re.sub(r',? not selected\b', '', node['label'], flags=re.I))
    label = nav._label(node).strip('\u200e\u200f')
    return 'for you' if label in ('for you page', 'fyp') else label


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


def _video_labels(nodes):
    # Never count a new frame, changing counters, playback time or live
    # subtitles as a swipe result. Use the creator/caption area of the feed.
    labels = sorted({_label(n) for n in nodes if 555 <= n['y'] <= 884 and n['x'] < 770
                     and re.search(r'[^\W\d_]', n['label']) and not n.get('editable')
                     and _label(n) not in _DISMISS | {'allow'}
                     and not re.fullmatch(r'button|play|pause|comments?|share|save|like|follow|'
                                          r'favorites?|see more|more|less|show (?:more|less)|'
                                          r'[\d,.]+[kmb](?: likes)?|\d+\s*(?:[smhd]|min|sec)(?: ago)?',
                                          _label(n))})
    return labels


def _legacy_video(nodes):
    labels=_video_labels(nodes)
    return _digest('\n'.join(labels)) if labels else None


def _video(nodes):
    # Prefer a complete creator, soundtrack and caption signature. Live
    # subtitles and timed overlays are not evidence of another item.
    rail=[_label(n) for n in nodes if n['x']>=765 and n.get('clickable')]
    profile=_one(v for v in rail if v.endswith(' profile'))
    sound=_one(v for v in rail if v.startswith('sound'))
    if profile and sound:
        # A caption row may contain clickable and static spans. Keep
        # both. A toast or subtitle on a separate row is not part of it.
        rows={n['y'] for n in nodes if n.get('clickable') and n['x']<770 and 735<=n['y']<=884}
        caption=_video_labels([n for n in nodes if n['y'] in rows])
        if len(caption)>=2:return _digest('\n'.join([profile,sound,*caption]))
    return _legacy_video(nodes)


def prior_keys(nodes):
    # Earlier releases also hashed transient overlays. Use old keys only
    # to suppress repeats, never to grant authority over another target.
    return {key for key in (_video(nodes),_legacy_video(nodes),
            _legacy_video([n for n in nodes if n['y']>=735])) if key}


def _anchors(nodes):
    # An overlay can add text in the caption region. Bind every original
    # label to its exact position before opening it. No raw text is stored.
    labels=set(_video_labels(nodes))
    return sorted({_digest(str((n['x'],n['y'],_label(n)))) for n in nodes
                   if _label(n) in labels and not n.get('editable')})


def bind(r, ui):
    """Pin a context-dependent request without storing any screen strings."""
    if (r.get('kind') in ('like', 'follow', 'save', 'comment') and not r.get('handle') and not r.get('item')
            and ui and ui.get('package') in nav.TIKTOK and not ui.get('sensitive')):
        nodes = ui.get('nodes', ())
        if ui.get('blocked') or any(n.get('editable') for n in nodes) or _panel_close(nodes):return dict(r)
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
    # Some builds expose the tab controls but never mark a selection.
    # Allow the requested tab after its tap receipt and a fresh feed. An
    # explicit conflicting selection always wins over that fallback.
    other = any(_selected(n) for n in tabs if n is not target)
    if other and _selected(target):
        return dict(wait='Waiting for one selected TikTok feed.')
    if not _selected(target) and (other or not r.get('switched') and
                                  (len(tabs) > 1 or tab == 'Following')):
        if r.get('switched') or r.get('seen'):
            return dict(wait='Waiting for the selected '+tab+' feed.')
        return _tap(nodes, target, 'Select '+tab, switched=True, delay=2)
    watched = r.get('watched', [])
    item = _video(nodes)
    if not item or prior_keys(nodes).intersection(watched):
        return dict(wait='Waiting for a distinct TikTok video.')
    seen = len(watched) + 1
    matches = r.get('matches', 0) + int(topic_matches(nodes, r.get('topic', '')))
    after = dict(seen=seen, watched=watched+[item], matches=matches)
    if seen >= count:
        done = f'Viewed {seen} {tab} video'+('s' if seen != 1 else '')
        if r.get('topic'):
            done += f' · {matches} topic match'+('es' if matches != 1 else '')
        return dict(done=done, after=after)
    return dict(target='swipe', input=dict(x=455, y=740, x2=455, y2=270),
                step=f'Viewed {seen}/{count} · next video',
                after=dict(after, delay=3))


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
    'like': (r'like(?: (?:this )?video)?', r'video liked|liked|unlike(?: video)?|remove like'),
    'save': (r'add to favou?rites|favou?rite|bookmark', r'saved|bookmarked|favou?rited|'
             r'remove from favou?rites|remove bookmark'),
    'follow': (r'follow(?: back| creator| user)?', r'following|unfollow|requested|friends'),
}
RESULT = {'like':'Video liked', 'save':'Video in Favorites', 'follow':'Following creator'}


def _state(n, kind, handle):
    label = _label(n)
    label = re.sub(r'(?:,? (?:button|not selected|not liked|[\d,.]+[kmb]?(?: likes?| favou?rites?)?))+$',
                   '', label)
    if kind=='like':
        label=re.sub(r'^(like video|unlike video|liked)\.$',r'\1',label)
    if kind == 'follow' and (re.search(r'\btab\b', n['label'], re.I)
                             or re.search(r'\d', _label(n).split('@')[0])):
        # A Following statistic or a tab is never a relationship receipt.
        return None
    if kind == 'follow' and handle:
        label = re.sub(r',? '+re.escape(handle)+'$', '', label)
    off, on = ACTIONS[kind]
    if re.fullmatch(on, label):
        return True
    if re.fullmatch(off, label):
        return bool(_selected(n))
    return None


def reaction_at(ui,action):
    # A toggle and its nested icon can expose different accessible names.
    # Check both before allowing a navigation gesture anywhere in the player.
    if (action.get('target') not in ('tap','hold') or ui.get('package') not in nav.TIKTOK
            or not _feed(ui['nodes']) or any(n.get('editable') for n in ui['nodes'])):return
    x,y=action['input']['x'],action['input']['y']
    for n in ui['nodes']:
        if n['x']<765 or not 200<n['y']<875 or abs(x-n['x'])>34 or abs(y-n['y'])>25:continue
        for kind in ACTIONS:
            if _state(n,kind,None) is not None:return kind
        if _label(n).startswith(('follow ','following ','unfollow ')):return 'follow'


def _engage(r, nodes):
    kind, handle = r['kind'], r.get('handle')
    profile = _profile(nodes) if kind == 'follow' else None
    if handle and profile != handle:
        if r.get('acted'):
            return dict(wait='Checking the original profile. No repeat tap.')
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
        if r.get('acted'):return dict(wait='Waiting for the original item after input. No repeat tap.')
        return dict(blocked='The TikTok item changed. Check the current item.')
    # TikTok also labels the rail controls "Follow <display name>" and
    # "Like video. 1,234 likes". Require a matching creator profile label.
    if not profile and kind=='follow':
        names={_label(n)[:-8] for n in controls if _label(n).endswith(' profile')}
        if len(names)==1:
            name=next(iter(names))
            controls=[dict(n,label=_label(n).removesuffix(' '+name))
                      if _label(n) in ('follow '+name,'following '+name) else n for n in controls]
    candidates = [(n, _state(n, kind, profile)) for n in controls]
    # A button can expose both a clickable accessible description and
    # an inert icon label. Collapse only the adjacent decoration under
    # one unambiguous action. A second button or distant label still vetoes.
    buttons = [n for n,state in candidates if state is not None and n.get('clickable')]
    if len(buttons)==1:
        button=buttons[0]
        active=_state(button,kind,profile)
        def decoration(n,state):
            if (n.get('clickable') or abs(n['x']-button['x'])>20
                    or abs(n['y']-button['y'])>20):return False
            # The selected icon can change its own label after a successful
            # action. Agreement is observation only, never an extra input.
            if kind=='like' and active and state:return True
            return (not n.get('checked') and not n.get('selected') and _label(n)==kind
                    and _label(button).startswith((kind+' ', 'un'+kind+' ')))
        candidates=[(n,state) for n,state in candidates if not decoration(n,state)]
    hit = _one(pair for pair in candidates if pair[1] is not None)
    if hit and hit[1]:
        if kind == 'follow' and _label(hit[0]).split(' ')[0] == 'requested':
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
    labels = {_label(n) for n in nodes}
    if (labels & {'log in', 'sign up', 'verify', 'allow', 'confirm', 'not now',
                  'cancel', 'dismiss', 'try again', 'are you sure?', 'no thanks', 'maybe later'}
            or (labels & _DISMISS and any(_OPTIONAL.search(label) for label in labels))
            or (not _feed(nodes) and any(_UNSAFE.search(label) for label in labels))):
        return dict(blocked='TikTok is showing a prompt or editor.')
    # TikTok exposes the same rail control twice, once with its accessible
    # description and once as the layout id gl_. Keep competing real labels.
    if r.get('kind') in ('like','comment') and _feed(nodes):
        rail={(n['x'],n['y']) for n in nodes if n['x']>=765 and n.get('clickable')
              and _label(n).startswith(('like video','unlike video','read or add comments'))}
        nodes=[n for n in nodes if n['label']!='gl_' or (n['x'],n['y']) not in rail]
    if r.get('kind') == 'comment':return _comment(r,nodes,ui.get('surface'))
    if r.get('kind') == 'browse':
        if r.get('returnPanel'):
            if panel_option(r,ui):
                return recovery(r,ui,1) or dict(blocked='Panel navigation already attempted.')
            return dict(blocked='Panel changed. Reconsider the current screen.')
        return _browse(r, nodes)
    if isinstance(r.get('handle'), str):
        r = dict(r, handle=r['handle'].lower())
    if r.get('kind') not in ACTIONS or ('handle' in r and
            (r['kind'] != 'follow' or not isinstance(r['handle'], str) or
             not re.fullmatch(HANDLE, r['handle']))):
        return dict(blocked='Unknown TikTok routine or invalid creator handle.')
    return _engage(r, nodes)


def _panel_close(nodes):
    # Require an actual, single accessible dismiss control in the panel
    # header. Never infer a button from a customary corner position.
    return _one(n for n in nodes if n.get('clickable') and not n.get('editable')
                and _label(n) in ('close','close comments','close comments panel','dismiss')
                and n['y']<500)


def panel_option(r,ui):
    # Navigation can leave a panel open after a different task used it.
    # Expose one reversible operation only when we can prove it is empty.
    if (not ui or ui.get('sensitive') or ui.get('blocked') or ui.get('physical')
            or ui.get('device')!='play' or ui.get('package') not in nav.TIKTOK
            or r.get('package')!=ui['package'] or r.get('kind')!='browse'
            or r.get('submitted') or r.get('acted')):return
    nodes=ui.get('nodes',[])
    labels={_label(n) for n in nodes}
    if (any(_UNSAFE.search(v) or v.startswith(('reply to ','replying to ')) for v in labels)
            or labels & {'send','cancel','allow','confirm','discard','publish'}):return
    fields=[n for n in nodes if n.get('editable')]
    if len(fields)!=1:return
    field=fields[0]
    if (field.get('textUnits',0) or field.get('y',0)<450
            or not re.fullmatch(r'(?:add|write|leave) (?:a )?comment[. …]*',_label(field))):return
    if not (any(re.fullmatch(r'(?:[\d,.]+[km]? )?comments?(?:[., ]+[\d,.]+[km]?)?',v) for v in labels)
            or sum(_label(n)=='reply' for n in nodes)>=2):return
    if _panel_close(nodes) and 'panelClose' not in r.get('routesTried',[]):
        return 'Use the visible Close control on the empty panel. Inspect the underlying screen before continuing.'
    if not r.get('returnedPanel'):
        return 'Use Android Back to leave the empty panel. Verify what changed. No text will be entered or submitted.'


def recovery(r, ui, attempt):
    """Try one reversible action. Only its receipt consumes this recovery route."""
    kind = r.get('kind')
    if (not ui or ui.get('device') != 'play' or ui.get('physical') or ui.get('blocked')
            or ui.get('sensitive') or r.get('acted') or r.get('submitted')
            or kind not in ('search', 'browse', 'follow', 'like', 'save')):
        return None
    package = r.get('package') or ui['package']
    if package not in nav.TIKTOK:
        return None
    reset = dict(delay=min(max(attempt, 1), 3))
    if kind == 'search' or r.get('handle'):
        reset.update(dict.fromkeys(_SEARCH_FLAGS, False), searchReset=True)
    if kind == 'browse':
        reset.update(home=False, switched=False)
    tried = r.get('routesTried', [])

    def route(key, target, label, node=None, data=None, **after):
        if key in tried:
            # A navigation gesture can be accepted but intercepted by an overlay.
            # Only after a backed-off retry on a recognized player, vary the
            # drag within its interior. Never replay a tap, submission or edit.
            if target != 'swipe' or attempt <= 2 or not data:
                return None
            # Rank unobstructed vertical lanes between visible controls,
            # excluding the original path. Keep the same direction and extent.
            occupied = {0, 1000, data['x']}
            occupied.update(n['x'] for n in nodes if data['y2'] <= n['y'] <= data['y'])
            edges = sorted(occupied)
            lanes = sorted(((hi-lo, (hi+lo)//2) for lo,hi in zip(edges,edges[1:])), reverse=True)
            used = [k for k in tried if k.startswith(key+'@')]
            x = next((x for width,x in lanes if width >= 100 and key+'@'+str(x) not in used), None)
            if x is None or len(used) >= min(2, attempt - 2):
                return None
            data = dict(data, x=x, x2=x)
            key += '@'+str(x)
        patch = dict(reset, routesTried=tried+[key], **after)
        if kind == 'browse' and target == 'swipe':
            # A retry on the same feed retains its acknowledged tab choice.
            patch.pop('switched', None)
        if target == 'tap':
            plan = _tap(nodes, node, label, **patch)
            return plan if plan.get('target') else None
        return dict(target=target, input=data or {}, step=label, after=patch)

    nodes = ui.get('nodes', ())
    if ui['package'] != package:
        if ui['package'] in (*nav.LAUNCHERS, nav.android.ROOM) and package in ui.get('apps', ()):
            return route('launch', 'open', 'Return to TikTok', data=dict(package=package), opened=True)
        return None
    if r.get('returnPanel'):
        option=panel_option(r,ui)
        if not option or r.get('returnPanel') not in (True,option):return None
        button=_panel_close(nodes)
        if button and 'panelClose' not in tried:
            return route('panelClose','tap','Close the empty panel',button,returnPanel=False,
                         switched=r.get('switched',False))
        return route('emptyPanel','back','Leave the empty panel',returnPanel=False,returnedPanel=True,
                     switched=r.get('switched',False))
    labels = {_label(n) for n in nodes}
    # TikTok's permanent bottom Post shortcut is visible even during normal
    # playback. An editor's Post control must still prevent recovery gestures.
    if _feed(nodes) and not any(n.get('editable') for n in nodes):
        labels = {_label(n) for n in nodes if not (n['y'] > 880 and _label(n) == 'post')}
    if (labels & {'save', 'post', 'next', 'reply', 'send', 'edit', 'agree', 'start over', 'retry'}
            or any(_UNSAFE.search(label) for label in labels)):
        return None
    fields = [n for n in nodes if n.get('editable')]
    results = bool(labels & {'no results found', 'search results'} or
                   'top' in labels and labels & {'users', 'accounts', 'videos'})
    search = any(n['y'] < 230 and _label(n) in ('search', 'search tiktok') for n in nodes)
    if fields and not (len(fields) == 1 and fields[0]['y'] < 230 and
                       (results or search or fields[0].get('hint', '').lower().startswith('search')
                        or r.get('typed') and _label(fields[0]) == r.get('handle'))):
        return None

    if labels & _DISMISS:
        optional = any(_OPTIONAL.search(label) for label in labels)
        button = _one(n for n in nodes if not n.get('editable') and _label(n) in _DISMISS
                      and (optional or n.get('clickable') and _label(n) in
                           ('not now', 'maybe later', 'no thanks', 'dismiss')))
        if button:
            # Do not loop on a modal even if captions or counters change behind it.
            return route('dismiss-'+_label(button), 'tap', 'Skip the optional TikTok prompt', button)
        return None
    if labels & {'cancel', 'allow', 'try again', 'ok'}:
        return None

    if results or fields or (search and not _feed(nodes)):
        stage = 'results' if results else 'keyboard' if fields and fields[0].get('focused') else 'search'
        return route(stage, 'back', 'Leave the previous TikTok search')
    if _profile(nodes) or labels & {'settings and privacy', 'watch history', 'activity center',
                                    'account information', 'share to', 'recent searches'}:
        return route('subpage', 'back', 'Return from the TikTok subpage')
    if _feed(nodes):
        if kind == 'browse':
            tab = r.get('tab', 'For You').lower()
            target = _one(n for n in nodes if n['y'] < 230 and _label(n).removesuffix(' page') == tab)
            other = any(_selected(n) and n['y'] < 230 and n is not target and
                        _label(n) in ('for you','following','friends','live','shop','stem')
                        for n in nodes)
            if target and other and _selected(target):
                return None
            if target and not _selected(target) and (other or not r.get('switched')):
                return route('tab', 'tap', 'Reselect the requested TikTok feed', target, switched=True)
            item = _video(nodes)
            if target and not item and (_selected(target) or r.get('switched')) and (
                    labels & {'like', 'like video', 'comments', 'share', 'pause', 'play'}):
                # A live stream or an unlabeled clip can interrupt the FYP.
                # Skip a few only on a recognized player, never credit a view.
                misses = r.get('unidentified', 0)
                if misses < 3:
                    return route('skip-'+str(misses), 'swipe', 'Skip an unidentified clip',
                                 data=dict(x=455, y=740, x2=455, y2=270),
                                 unidentified=misses+1)
            if target and item and item in r.get('watched', ()):
                return route('swipe-'+item, 'swipe', 'Move past the repeated video',
                             data=dict(x=455, y=740, x2=455, y2=270))
        if kind == 'search' or r.get('handle'):
            button = _one(n for n in nodes if n['y'] < 230 and _label(n) in ('search', 'search tiktok'))
            if button:
                return route('restartSearch', 'tap', 'Reopen TikTok search', button, openingSearch=True)
        return None
    home = _one(n for n in nodes if n['y'] > 780 and _label(n) == 'home')
    if home and labels & {'inbox', 'profile', 'friends'}:
        return route('home', 'tap', 'Return to TikTok Home', home, home=True)
    if not nodes and package in ui.get('apps', ()):
        return route('launch', 'open', 'Reopen the unresponsive TikTok app',
                     data=dict(package=package), opened=True)
    return None


def discovery(task, ui):
    """Only general creator discovery. Explicit tabs and named searches keep their routes."""
    if (not ui or ui.get('sensitive') or ui.get('physical') or ui.get('package') not in nav.TIKTOK
            or task.get('routine') or task.get('checking') or not task.get('directed')):
        return False
    if task.get('mode')=='friendship':return True
    text=' '.join(task.get('requestText','').casefold().split())
    if re.search(r'@|\b(?:friends (?:tab|page|feed)|search for|following tab|inbox)\b',text):
        return False
    return bool(re.search(r'\b(?:make|meet|discover|find|look for|follow) (?:some |more |new |other |girl |interesting |potential )*(?:friends|people|creators|users|accounts|profiles)\b',text))


def discovery_step(task, ui):
    if not discovery(task,ui):return
    if task.get('mode')=='friendship' and any(n.get('editable') for n in ui['nodes']):
        if sum('back · no visible change' in h for h in task.get('recent',[])[-2:])>=2:
            return
        if not any(_label(n) in ('discard','confirm','save draft','delete') for n in ui['nodes']):
            return nav._action('back','Leave the unverified editor without sending')
    nodes=ui['nodes']
    top=[n for n in nodes if n['y']<230]
    bottom=[n for n in nodes if n['y']>850]
    home=next((n for n in bottom if _label(n)=='home'),None)
    feed=next((n for n in top if _label(n)=='for you'),None)
    fields=[n for n in nodes if n.get('editable')]
    if not home and any(_label(n)=='search' for n in top) and (
            any(_label(n) in ('you may like','refresh','ask tako','recent searches') for n in nodes)
            or any(n.get('hint','').lower().startswith('search') for n in top)):
        if all(n['y']<230 for n in fields):
            return nav._action('back','Leave TikTok search for the For You feed')
    if fields or not home:return
    if not feed:
        if any(_selected(n) and _label(n)=='friends' for n in bottom+top):
            return nav._action('tap','Return from Friends to Home',x=home['x'],y=home['y'])
        return
    if not any(_selected(n) and _label(n)=='for you' for n in top):
        if any(_selected(n) and _label(n) in ('following','friends','shop','live','stem','community') for n in top):
            return nav._action('tap','Select For You',x=feed['x'],y=feed['y'])
    # An already visible feed is a planning opportunity. Never substitute
    # an unrelated gesture for the model's chosen control.
    return None


def rail_identity(nodes):
    # A sheet can cover the caption. Bind creator, soundtrack, reaction
    # state and control positions. Opening a thread refreshes its totals.
    rail=[n for n in nodes if n['x']>=765 and 200<n['y']<875 and not n.get('editable')]
    signature=[]
    for pattern in (r'.+ profile',r'(?:un)?like video[.,] [\d.,]+[kmb]? likes?|video liked',
                    r'read or add comments[.,] [\d.,]+[kmb]? comments?'):
        n=_one(n for n in rail if re.fullmatch(pattern,_label(n)))
        if not n:return
        signature.append((n['x'],n['y'],_label(n)))
    sound=_one(n for n in rail if n.get('clickable') and _label(n).startswith('sound'))
    if signature[1][2]=='video liked' and not sound:return
    if sound:
        # Normalize only validated counter suffixes with independent
        # creator and audio evidence. Retain every coordinate and verb.
        for i in (1,2):
            x,y,label=signature[i]
            signature[i]=(x,y,re.sub(r'[\d.,]+[kmb]? (likes?|comments?)$',r'# \1',label))
        signature.append((sound['x'],sound['y'],_label(sound)))
    return _digest(str(signature))


def evidence(ui):
    if not ui or ui.get('sensitive') or ui.get('blocked') or ui.get('physical'):return {}
    nodes=ui['nodes']
    fields=[n for n in nodes if n.get('editable')]
    return dict(nodes=len(nodes),panel=bool(_panel_close(nodes)),fields=len(fields),
                focused=sum(bool(n.get('focused')) for n in fields),
                send=sum(_label(n) in ('send','send comment','post comment') for n in nodes),
                rail=bool(rail_identity(nodes)),feed=_feed(nodes),
                states=[_state(n,'like',None) for n in nodes if n['x']>=765
                        and _state(n,'like',None) is not None])


def _comment(r, nodes, surface=None):
    """Open only the pinned video's drawer. Never send a reply or replace a draft."""
    labels = {_label(n) for n in nodes}
    body = r['text']
    if labels & {'discard','cancel','confirm','allow','not now','log in','sign up','send message'}:
        return dict(blocked='Close the prompt before commenting.')
    if not r.get('drawer'):
        if _panel_close(nodes) or not _feed(nodes) or _video(nodes) != r.get('item') or any(n.get('editable') for n in nodes):
            return dict(blocked='Return to the original TikTok video.')
        button = _one(n for n in nodes if n['x']>=765 and 200<n['y']<875
                      and re.fullmatch(r'(?:read or add )?comments?(?:[., ]+[\d,.]+[km]?(?: comments?)?)?', _label(n)))
        if not button:return dict(wait='Looking for the comments button.')
        return _tap(nodes,button,'Open comments on this video',drawer=True,anchors=_anchors(nodes),
                    rail=rail_identity(nodes),sourceSurface=surface,
                    originSlots=[[n['x'],n['y']] for n in nodes if _label(n) in _video_labels(nodes)])
    header = any(re.fullmatch(r'(?:[\d,.]+[km]? )?comments?(?:[., ]+[\d,.]+[km]?)?',label)
                 for label in labels)
    def composer(n):
        return any(re.fullmatch(r'(?:add|write|leave) (?:a )?comment[. …]*',v.strip().casefold())
                   for v in (n.get('hint',''),n['label']))
    if not header:
        header=bool(_panel_close(nodes) and sum(_label(n)=='reply' for n in nodes)>=2 and
                    any(n.get('editable') for n in nodes))
    if not header or any(v.startswith(('reply to ','replying to ')) for v in labels):
        return dict(wait='Waiting for the original video comments panel.')
    if r.get('sourceSurface') and surface!=r['sourceSurface']:
        return dict(blocked='Original window changed while commenting.')
    rail=rail_identity(nodes)
    if r.get('rail') and rail and r['rail']!=rail:
        return dict(blocked='Underlying controls changed while commenting.')
    if _feed(nodes) and _video(nodes) != r['item']:
        retained=r.get('anchors') and set(r['anchors']).issubset(_anchors(nodes))
        # Android truncates dense windows. Require the same window, original
        # rail and a real modal, with no conflicting source at an old slot.
        covered=(surface and surface==r.get('sourceSurface') and rail and rail==r.get('rail')
                 and _panel_close(nodes) and any(n.get('editable') for n in nodes)
                 and not any([n['x'],n['y']] in r.get('originSlots',[]) and
                    _digest(str((n['x'],n['y'],_label(n)))) not in r['anchors'] for n in nodes))
        if not (retained or covered):
            return dict(blocked='Original video cannot be confirmed behind the panel.')
    fields = [n for n in nodes if n.get('editable')]
    field = _one(fields)
    # Android may expose the same text in a focused overlay and an inert copy.
    if len(fields)==2:
        active=_one(n for n in fields if n.get('focused') and n.get('clickable'))
        if active and all(n is active or (not n.get('focused') and not n.get('clickable')
                and n['label']==active['label'] and n['y']>active['y']) for n in fields):
            field=active
    present = any(not n.get('editable') and n['label']==body for n in nodes)
    if r.get('submitted'):
        if present and field and composer(field) and field.get('textUnits',0)==0 and field['label']!=body:
            return dict(done='Comment visible in the thread')
        return dict(wait='Comment submitted once. Waiting for visible confirmation.')
    if present:return dict(blocked='Matching comment already visible. No duplicate sent.')
    if not r.get('typed'):
        if not fields:
            field = _one(n for n in nodes if n['y']>450 and composer(n))
        if not field or not composer(field) or field.get('textUnits',0)>0:
            return dict(wait='Waiting for an empty comment box.')
        if not field.get('editable') or not field.get('focused'):
            if r.get('focusing'):return dict(wait='Waiting for comment focus.')
            return _tap(nodes,field,'Focus the comment box',focusing=True)
        return dict(target='type',input=dict(text=body),step='Enter the requested comment',after=dict(typed=True))
    if (not field or field['label']!=body or field.get('textUnits',len(body))!=len(body)
            or not field.get('focused')):
        return dict(wait='Checking exact comment text.')
    send=_one(n for n in nodes if not n.get('editable') and _label(n) in ('send','post','post comment','send comment')
              and n['x']>field['x'] and abs(n['y']-field['y'])<85)
    if not send:return dict(wait='Looking for one comment send button.')
    return _tap(nodes,send,'Post the verified comment',submitted=True)
