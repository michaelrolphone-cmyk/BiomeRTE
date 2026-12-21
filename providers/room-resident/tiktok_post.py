"""Plan one verified step for one Room album item. No screen text grants publication."""
import re

import phone_navigation as nav


_FILE = r'[a-f0-9]{32}\.(?:jpg|mp4)'
_LATEST = r'(?:(?:the|my|your|our) )?(?:latest|last|newest|most recent)(?: room)?'
_SOURCE = rf'(?:{_LATEST}(?: (?:selfie|photo|picture|video|clip|capture|media))?|{_FILE})'


def parse(text, current=''):
    """Require a specific item or a latest-item selector. An upload alone stays navigation."""
    if not isinstance(text, str) or len(text)>500:
        return None
    # Never rewrite the caption, or count an app name inside it as a destination.
    parts = re.split(r',? (?:with (?:the |a )?caption(?: of)?|captioned|caption)\b *:? *',
                     text.strip(), maxsplit=1, flags=re.I)
    caption = parts[1].strip() if len(parts)==2 else ''
    if len(parts)==2:
        closing = {'"':'"',"'":"'","“":"”","‘":"’"}.get(caption[:1])
        if closing:
            # A quoted caption must end cleanly. Never absorb a trailing
            # qualification such as 'as a draft' into the published text.
            end = caption.rfind(closing)
            if end<=0:
                return None
            suffix = caption[end+1:].strip(' .!?')
            if suffix:
                parts[0] += ' '+suffix
            caption = caption[1:end]
        if not caption or re.search(r"\b(?:don['’]?t|never|do not|without|instead of) (?:post|publish|share)\b",
                                    caption, re.I):
            return None
        if not closing and re.search(r"\b(?:drafts?|instead|but|unless|then|cancel|hold off|wait)\b",
                                     caption,re.I):
            return None
    cmd = ' '.join(parts[0].casefold().split()).strip(' .!?')
    cmd = re.sub(r'^(?:please |(?:can|would|could) you (?:please )?|i want you to )','',cmd)
    cmd = re.sub(r'(?:,? please| for me)$','',cmd)
    cmd = re.sub(r'\btik[ -]?tok\b','tiktok',cmd)
    if current not in nav.TIKTOK and not re.search(r'\btiktok\b',cmd):
        return None
    cmd = re.sub(r'^(?:(?:open|use) tiktok(?: and| to| then)|(?:in|on) tiktok),? ','',cmd)
    cmd = re.sub(r' (?:to|on|in|for) tiktok$', '', cmd)
    publish = re.fullmatch(rf'(?:post|publish) (?:to tiktok )?({_SOURCE})',cmd)
    draft = re.fullmatch(rf'(?:draft|(?:prepare|make|create|save) (?:a )?(?:tiktok )?'
                         rf'(?:draft|post)(?: for tiktok)? (?:of|from|using|with)) ({_SOURCE})',cmd)
    if not draft:
        draft = re.fullmatch(rf'(?:save|prepare|post|upload) ({_SOURCE})(?: (?:to|on) tiktok)? '
                             r'(?:as (?:a )?(?:tiktok )?draft|to (?:tiktok )?drafts)',cmd)
    match = draft or publish
    if not match:
        return None
    source = {'selfie':'selfie','photo':'photo','picture':'photo','video':'video',
              'clip':'video'}.get(match[1].split()[-1],'latest')
    result = dict(kind='draft' if draft else 'post', source=source, caption=caption)
    if re.fullmatch(_FILE,match[1]):
        result['media'] = match[1]
    return result


def valid_caption(value):
    # The bridge uses Android 'input text'. Longer strings and collapsed spaces
    # cannot be checked exactly against the normalized 100-character readback.
    return (isinstance(value,str) and re.fullmatch(r'[ -~]{0,100}',value) is not None
            and ' '.join(value.split())==value and '%s' not in value)


_EDITOR = {'add sound','add sounds','edit','effects','stickers','filters','adjust clips','edit cover'}
_DETAILS = {'drafts','save to drafts','select cover','edit cover','add location','more options',
            'who can watch this video','who can view this post','everyone can view this post',
            'everyone can watch this video','add link','tag people','hashtags','mentions'}
_POST = {'post','post now','publish'}
_DRAFT = {'drafts','save to drafts'}
_EXIT = {'discard','discard changes','save draft?','resume editing','continue editing','start over',
         'allow','agree','confirm','cancel','log in','sign up','not now','retry','try again'}
_HINT = re.compile(r'(?:add (?:a )?(?:caption|description)|caption|description|describe (?:your|this) '
                   r'(?:photo|video|post)|write a (?:long )?description|writing a long description can '
                   r'help get (?:3 times|3x) more views on average)[.…]*')
_SUCCESS = {
    'post': re.compile(r'(?:(?:your )?(?:video|photo|post) (?:has been |was |is )?)?'
                       r'(?:posted|published)(?: successfully)?[.!]?'),
    'draft': re.compile(r'(?:(?:your )?(?:video|photo|post) (?:has been |was |is )?)?'
                        r'(?:saved to (?:your )?drafts|draft saved|saved as a draft)[.!]?')
}


def _button(nodes, names, low=660):
    hits = [n for n in nodes if not n['editable'] and n['y']>=low and nav._label(n) in names]
    direct = [n for n in hits if n.get('clickable')]
    hits = direct or hits
    if len(hits)==1 and sum(n['x']==hits[0]['x'] and n['y']==hits[0]['y'] for n in nodes)==1:
        return hits[0]


def _tap(node, step, **patch):
    return dict(target='tap',input=dict(x=node['x'],y=node['y']),step=step,after=patch)


_OPTIONAL = {
    'notifications': {'turn on notifications','get notified','enable notifications',
                      'turn on push notifications','stay updated with notifications'},
    'contacts': {'find your friends','sync contacts','find friends from your contacts'},
}


def _skip_prompt(r,nodes,labels):
    # A negative answer is safe only on an identified optional sheet.
    kinds = [name for name,titles in _OPTIONAL.items() if titles & labels]
    if len(kinds)!=1 or (labels & _EXIT)-{'not now','allow'}:
        return
    skip = _button(nodes,{'not now','maybe later','no thanks','skip'},220)
    if not skip or not skip.get('clickable'):
        return
    skipped = r.get('skippedPrompts',[])
    if kinds[0] in skipped:
        return dict(wait='Waiting for the optional TikTok prompt to close')
    return _tap(skip,'Skip optional TikTok '+kinds[0],skippedPrompts=skipped+kinds)


def _hide_keyboard(r,ui,field):
    # A focused field alone cannot distinguish a keyboard from a full-screen
    # editor. Back without evidence of an IME can abandon the composition.
    if r.get('hidKeyboard') or not r.get('typed') or not field['focused']:
        return
    hide = _button(ui['nodes'],{'hide keyboard','dismiss keyboard','hide on-screen keyboard'},550)
    if hide:
        return _tap(hide,'Hide the keyboard to recheck the TikTok actions',hidKeyboard=True)
    if ui.get('keyboardVisible') is True or _button(ui['nodes'],{'switch keyboard','choose input method'},850):
        return dict(target='back',input={},step='Hide the keyboard to recheck the TikTok actions',
                    after={'hidKeyboard':True})


def _banner(kind,nodes):
    # After submission, TikTok may show a short action banner over the feed.
    # Match both parts of that banner, never arbitrary content in the feed.
    view = {'view post','view video','see post'} if kind=='post' else {'view drafts','go to drafts'}
    links = [n for n in nodes if n.get('clickable') and not n['editable'] and
             n['x']>600 and n['y']<235 and nav._label(n) in view]
    return len(links)==1 and any(
        not n['editable'] and not n.get('clickable') and n['x']<links[0]['x'] and
        abs(n['y']-links[0]['y'])<36 and
        _SUCCESS[kind].fullmatch(n['label'].strip().casefold()) for n in nodes)


def _receipt(kind, nodes, labels):
    if labels & {'retry','try again','post failed','failed to post','upload failed',
                 'couldn’t post','couldn\'t post','not posted','confirm','discard'}:
        return dict(blocked='TikTok needs attention. Check the last submission before trying again.')
    confirmed = any(not n['editable'] and not n.get('clickable') and
                    _SUCCESS[kind].fullmatch(n['label'].strip().casefold()) for n in nodes)
    feed = labels & {'home','for you','following','inbox','comment','send','search'}
    if (confirmed and not labels & _POST and not any(n['editable'] for n in nodes)
            and (not feed or _banner(kind,nodes))):
        return dict(done='TikTok confirmed the saved draft' if kind=='draft'
                    else 'TikTok confirmed the post')
    return dict(wait='Waiting for TikTok to confirm the draft' if kind=='draft'
                else 'Waiting for TikTok to confirm the post')


def step(r, ui):
    """Apply 'after' only after a successful bridge receipt, then inspect a fresh UI."""
    kind, app, caption = r.get('kind'), r.get('package'), r.get('caption','')
    if (kind not in _SUCCESS or app not in nav.TIKTOK or
            not isinstance(r.get('media'),str) or not re.fullmatch(_FILE,r['media'])):
        return dict(blocked='Choose one verified Room photo or video for TikTok.')
    if not valid_caption(caption):
        return dict(blocked='Use up to 100 printable ASCII characters with single spaces and no %s.')
    if not ui or ui.get('sensitive') or ui.get('blocked') or ui.get('physical') or ui.get('device')!='play':
        return dict(blocked='A visible, enrolled Play phone is required for the TikTok editor.')
    nodes = ui.get('nodes',())
    labels = {nav._label(n) for n in nodes if not n['editable']}
    if r.get('submitted'):
        if ui['package']!=app:
            return dict(wait='Waiting for the TikTok submission result')
        return _receipt(kind,nodes,labels)
    if not r.get('composed'):
        if app not in ui.get('apps',()):
            return dict(blocked='Install TikTok on the Play phone first.')
        if ui['package']==app and (labels & _POST and (labels & _DETAILS or any(n['editable'] for n in nodes))
                                   or 'next' in labels and labels & _EDITOR):
            return dict(blocked='Finish or close the open TikTok editor before composing another item.')
        return dict(target='compose',input={'package':app,'media':r['media']},
                    step='Open the selected Room item in TikTok',after={'composed':True})
    if ui['package']!=app or not nodes:
        return dict(wait='Waiting for the TikTok editor')
    if labels & {'home','for you','following','inbox','search','send','comment','reply','share to'}:
        return dict(wait='Waiting for the TikTok post editor')
    if any(titles & labels for titles in _OPTIONAL.values()):
        return _skip_prompt(r,nodes,labels) or dict(blocked='Check the optional TikTok prompt.')
    if labels & _EXIT:
        return dict(blocked='Review the prompt in TikTok before continuing.')
    fields = [n for n in nodes if n['editable']]
    if not fields and not labels & _POST:
        next_btn = _button(nodes,{'next'})
        if (next_btn and labels & _EDITOR and not r.get('advanced') and
                not r.get('focusedCaption') and not r.get('typed')):
            return _tap(next_btn,'Continue from the TikTok media preview',advanced=True)
        return dict(wait='Waiting for TikTok post details')
    # Some photo posts also have an optional title. Do not enter a caption there.
    details = labels & _DETAILS and labels & _POST
    if not details and not (r.get('typed') and labels & (_DETAILS | _POST)):
        return dict(wait='Waiting for a recognizable TikTok post screen')
    edits = [n for n in fields if n['label'].casefold().rstrip('.…')!='add a catchy title']
    if len(edits)!=1:
        return dict(wait='Waiting for a unique caption field')
    field = edits[0]
    blank = (_HINT.fullmatch(field['label'].casefold()) and not field.get('textUnits') or
             field.get('textUnits')==0 and _HINT.fullmatch(field.get('hint','').casefold()))
    if r.get('typed'):
        if field['label']!=caption or field.get('textUnits',len(caption))!=len(caption):
            return dict(wait='Waiting for the exact caption to appear')
    elif not blank:
        return dict(blocked='Check the existing TikTok caption before continuing.')
    elif caption:
        if not field['focused']:
            if sum((n['x'],n['y'])==(field['x'],field['y']) for n in nodes)!=1:
                return dict(blocked='The TikTok caption overlaps another control.')
            if r.get('focusedCaption'):
                return dict(wait='Waiting for caption focus')
            return _tap(field,'Focus the TikTok caption',focusedCaption=True)
        if sum(n['focused'] for n in fields)!=1:
            return dict(blocked='Only one TikTok field can receive the caption.')
        return dict(target='type', input={'text':caption},step='Type the requested TikTok caption',
                    after={'typed':True})
    if not details:
        return _hide_keyboard(r,ui,field) or dict(wait='Waiting for the TikTok action row')
    # The keyboard can raise the action row. Ground it in both controls
    # when it is above its usual position, never in a header titled Post.
    button = _button(nodes,_DRAFT if kind=='draft' else _POST)
    if not button and field['focused']:
        draft, post = _button(nodes,_DRAFT,380), _button(nodes,_POST,380)
        if draft and post and abs(draft['y']-post['y'])<50:
            button = draft if kind=='draft' else post
    if not button:
        if not any(nav._label(n) in (_POST | _DRAFT) and n['y']>=380 for n in nodes):
            hide = _hide_keyboard(r,ui,field)
            if hide:
                return hide
        return dict(wait='Waiting for one visible TikTok '+('Drafts' if kind=='draft' else 'Post')+' button')
    return _tap(button,'Save the TikTok draft' if kind=='draft' else 'Submit the requested TikTok post',
                submitted=True)
