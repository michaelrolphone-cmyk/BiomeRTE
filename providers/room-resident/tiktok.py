"""One owner request selects a finite routine. Only its planner can choose the next input."""
import re
import hashlib
import json

import phone_control as android
import phone_navigation as nav
import tiktok_feed as feed
import tiktok_post as post

GOALS = dict(comment='Comment on this TikTok',browse='Browse TikTok', search='Search TikTok', follow='Follow a TikTok creator',
             like='Like the current TikTok', save='Save to TikTok Favorites',
             draft='Save a TikTok draft', post='Post to TikTok')
MEDIA = ('post','draft')


def current_item(r):
    return r['kind'] in ('like','save','follow','comment') and not r.get('handle')


def parse(text, current):
    if isinstance(text,str) and current in nav.TIKTOK:
        match=re.fullmatch(r'(?:please )?(?:post a )?comment(?: on (?:this|that|the current) (?:video|tiktok|clip))?\s*:\s*(.+)',text.strip(),re.I)
        if match:
            body=match[1]
            if post.valid_caption(body):return dict(kind='comment',text=body)
    return feed.parse(text,current) or post.parse(text,current)


def shortcut(raw):
    """The browser supplies choices only. Never import runtime or permission flags."""
    if not isinstance(raw,dict) or not isinstance(raw.get('kind'),str) or raw['kind'] not in GOALS:
        raise ValueError('Choose a TikTok action')
    k=raw['kind']
    r=dict(kind=k)
    if k=='browse':
        n,tab=raw.get('count',5),raw.get('tab','For You')
        if type(n)!=int or not 1<=n<=feed.MAX_VIDEOS or tab not in ('For You','Following'):
            raise ValueError('Choose a feed and 1–30 videos')
        r.update(count=n,tab=tab)
    elif k=='follow' and 'handle' in raw:
        name=raw['handle']
        if not isinstance(name,str) or not re.fullmatch(feed.HANDLE,name.lower()):
            raise ValueError('Use a TikTok @handle')
        r['handle']=name.lower()
    elif k=='comment':
        if not raw.get('text') or not post.valid_caption(raw['text']):
            raise ValueError('Use 1–100 printable ASCII characters with single spaces and no %s')
        r['text']=raw['text']
    elif k=='search':
        query=raw.get('query')
        if (not isinstance(query,str) or not re.fullmatch(r'[ -~]{1,100}',query)
                or not query.strip() or '%s' in query):
            raise ValueError('Use a short plain text query')
        r['query']=' '.join(query.split())
    elif k in MEDIA:
        r.update(media=raw.get('media'),caption=raw.get('caption',''))
        if not isinstance(r['media'],str) or not re.fullmatch(r'[a-f0-9]{32}\.(jpg|mp4)',r['media']):
            raise ValueError('Select a synced Room item')
        if not post.valid_caption(r['caption']):
            raise ValueError('Use up to 100 printable ASCII characters with single spaces and no %s')
    if set(raw)-set(r):
        raise ValueError('Unexpected TikTok option')
    return r


def prepare(r,ui,db):
    """Resolve once, before any navigation. A pending latest capture must never select an older file."""
    if not ui or ui.get('device')!='play' or ui.get('physical'):
        raise ValueError('Connect the Room Play phone first.')
    pkg=ui['package'] if ui['package'] in nav.TIKTOK else next((p for p in nav.TIKTOK if p in ui['apps']),None)
    if not pkg or pkg not in ui['apps']:
        raise ValueError('Install TikTok on the Play phone first.')
    r['package']=pkg
    if current_item(r) and not r.get('item'):
        raise ValueError('Open the intended TikTok video or creator and ask again.')
    if r['kind'] in MEDIA:
        if not post.valid_caption(r.get('caption','')):
            raise ValueError('Use up to 100 printable ASCII characters with single spaces and no %s.')
        if db is None:
            raise ValueError('The Room camera roll is unavailable.')
        if not r.get('media'):
            source=r.get('source','latest')
            kind='photo' if source=='selfie' else source
            row=db.execute("""SELECT id,json_extract(recipe,'$.kind') FROM renders
                WHERE (?='latest' OR json_extract(recipe,'$.kind')=?)
                AND (? != 'selfie' OR json_extract(recipe,'$.lens')='front')
                ORDER BY created DESC,rowid DESC LIMIT 1""",(kind,kind,source)).fetchone()
            if not row:
                raise ValueError('No matching Room capture. Choose a synced photo or video.')
            r['media']=row[0]+('.mp4' if row[1]=='video' else '.jpg')
        check_media(r,db)


def check_media(r,db):
    if not db.execute("""SELECT 1 FROM renders WHERE id=? AND status='ready' AND phone=1
            AND json_extract(recipe,'$.kind')=?""",
            (r['media'][:-4],'video' if r['media'].endswith('.mp4') else 'photo')).fetchone():
        raise ValueError('This exact capture is not ready on the phone. Resume after it syncs.')


def _search(t,r,ui):
    # Reuse the grounded search navigator. Keep viewer search text out of the chat.
    route=dict(mode='search',package=r['package'],query=r['query'],goal=GOALS['search'])
    plan=nav.choose(route,ui,dict(t,step=(t.get('history') or [''])[-1]))
    if plan and plan['target']=='complete':
        return dict(done='Verified TikTok search results')
    if plan:
        return dict(target=plan['target'],input=plan['input'],step=plan['intent'],after={})
    return dict(wait='Waiting for TikTok search controls or results')


def _plan(t,ui,now):
    r=t['routine']
    if t['status']!='active' or t.get('proof') or now<t.get('due',0):
        return None
    if not ui or ui.get('blocked')=='unavailable':
        return dict(wait='Waiting for a fresh phone screen')
    if ui.get('device')!='play' or ui.get('physical') or ui.get('sensitive') or ui.get('blocked'):
        return dict(blocked='Check the private or unavailable screen on the Play phone.')
    if not r.get('package') or r['package'] not in ui['apps']:
        return dict(blocked='TikTok is unavailable on the paired phone.')
    if ui['package'] in android.PERMISSION_APPS:
        # Browsing and a scoped share URI don't need broad device access.
        # Never dismiss a different app's dialog or infer assent from a prompt.
        prompt=' '.join(n['label'] for n in ui['nodes']).lower()
        resource=re.search(r'\b(contacts|notifications|location|microphone|camera|photos|videos)\b',prompt)
        deny=[n for n in ui['nodes'] if nav._label(n).replace('’',"'") in ("don't allow",'deny')]
        if (resource and re.search(r'\ballow tik[ -]?tok to\b',prompt) and len(deny)==1
                and not r.get('submitted') and not r.get('acted')):
            key=resource[1]
            declined=r.get('declined',[])
            if key in declined:return dict(wait='Waiting for TikTok to return after the Android prompt')
            return dict(target='tap',input=dict(x=deny[0]['x'],y=deny[0]['y']),
                        step='Skip optional TikTok access to '+key,after={'declined':declined+[key]})
        return dict(blocked='Check the permission prompt on the phone.')
    if t['attempts']>=45:
        return dict(blocked='No verified outcome within the TikTok action limit.')
    if r['kind'] in MEDIA:
        if not ui.get('canCompose'):
            return dict(blocked='The paired phone has no TikTok editor connection.')
        return post.step(r,ui)
    if ui['package']!=r['package']:
        if r.get('opened') or t['attempts']>len(r.get('declined',[])):
            return dict(wait='Waiting for TikTok to return')
        return dict(target='open',input=dict(package=r['package']),step='Open TikTok',after={'opened':True})
    if r['kind']=='search':
        return _search(t,r,ui)
    return feed.step(r,ui)


def plan(t,ui,now):
    step=_plan(t,ui,now)
    if not step:return
    r=t['routine']
    if t.get('verifyOnly') and 'target' in step:
        return dict(wait='Checking the prior outcome')
    if 'blocked' in step or 'wait' in step and (now-t.get('waitSince',now)>=6 or
                                               t.get('retryCount') and not t.get('attempts')):
        alternate=feed.recovery(r,ui,t.get('retryCount',0)+1)
        if alternate:return alternate
    return step


def authorize(t,ui,a,now,db):
    expected=plan(t,ui,now)
    if not expected or expected.get('target')!=a['target'] or expected['input']!=a['input']:
        raise ValueError('This input does not match the current TikTok step')
    if a['target']=='compose':
        check_media(t['routine'],db)
    # Only the host supplies the checkpoint following this action.
    # Preserve exact screen binding on every effect, including caption entry.
    if a['target'] not in ('swipe','open'):
        a.pop('binding',None)
    a.update(approval='',routineStep=expected.get('after',{}),routineLabel=expected['step'])
    if a['target']=='tap' and (a['routineStep'].get('acted') or a['routineStep'].get('drawer')):
        a['controlContext']=control_context(ui,t['routine'])


def counter_labels(nodes):
    # Some accessibility trees expose the same count both in the control
    # description and as a separate numeric child. Mask a numeric child
    # only when it matches its adjacent, explicitly named count.
    labels={}
    counters=[]
    for i,n in enumerate(nodes):
        if n.get('editable') or n['x']<765 or not 200<n['y']<875:continue
        match=re.fullmatch(r'(Like video[.,] |Read or add comments[.,] |)([\d,.]+[kmb]?)( likes?| comments?)',
                           n['label'],re.I)
        if match:
            labels[i]=match[1]+'#'+match[3]
            counters.append((n,match[2]))
    for i,n in enumerate(nodes):
        if not n.get('editable') and any(n['label']==value and abs(n['x']-parent['x'])<=20
                and 0<n['y']-parent['y']<=45 for parent,value in counters):
            labels[i]='#'
    return labels


def control_context(ui,r):
    # Only changing engagement counts in the action rail are volatile.
    # Bind all other labels, flags, positions, the app, window and original item.
    if (not ui or ui.get('device')!='play' or not ui.get('surface') or ui.get('physical')
            or ui.get('sensitive') or ui.get('blocked') or ui['package']!=r.get('package')
            or not r.get('item') or feed._video(ui['nodes'])!=r['item']):return
    labels=counter_labels(ui['nodes'])
    rows=[]
    for i,n in enumerate(ui['nodes']):
        if n.get('editable'):return
        rows.append(dict(n,label=labels[i]) if i in labels else n)
    return hashlib.sha256(json.dumps([ui['surface'],r['item'],rows],sort_keys=True).encode()).hexdigest()


def refresh(t,ui,a,now):
    if (not t or not a.get('controlContext') or a.get('approval') or a.get('issued')
            or t.get('id')!=a.get('goalId') or t.get('status')!='active' or t.get('proof')
            or t.get('verifyOnly') or t.get('unsafeResume') or not t.get('routine')
            or a['controlContext']!=control_context(ui,t['routine'])):return False
    step=plan(t,ui,now) or {}
    if (step.get('target')!='tap' or step.get('input')!=a['input']
            or step.get('after')!=a['routineStep'] or step.get('step')!=a['routineLabel']):return False
    a['view']=ui['view']
    return True
