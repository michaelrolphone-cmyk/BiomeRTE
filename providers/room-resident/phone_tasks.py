"""Durable phone objectives. An Android receipt is evidence of input, not of a result."""
import hashlib
import json
import re
import uuid

import phone_control as android
import app_notes
import phone_navigation as nav
import tiktok
from vault import _clean

TASK_SCHEMA = {'type':'object','additionalProperties':False,'properties':{
    'goal':{'type':'string'}, 'kind':{'type':'string','enum':['open','install','use']},
    'package':{'type':'string'}, 'evidence':{'type':'string'},
    'feed':{'type':'string','enum':['For You','Following']},
    'videos':{'type':'integer','minimum':1,'maximum':30}}}
GUIDE = """
When you want to browse TikTok, open its installed package with task.feed "For You" or "Following" and task.videos from 1 to 30. This runs one bounded browsing session. For You gives you a separate choice to like, follow, comment or skip each clip. Use that choice instead of raw taps. A caption match is only a topic signal. Never infer a creator's age or identity from it. Do not seek out or engage children for social contact. Do not retry a cancelled goal.
Use task.goal to describe the whole phone objective in a few words on the first phone action.
Use task.kind "open" or "install" ONLY if that alone would satisfy the request, and task.package
for its exact Android package when known. Otherwise use "use". Keep the goal through interruptions.
Example {"action":"phone","target":"store","task":{"goal":"Install Maps","kind":"install"},"intent":"Search Play","text":"Maps"}.
For Play use store with top-level text for an app name or input.package for a listing. Check the title
and developer. Only request a free installation. Never buy anything. Carry out the owner's authorized steps directly.
A tap or opening a listing proves neither installation nor account creation. Observe the next screen.
If you searched Play by app name for an installation and a new package appeared, verify its listing now shows Open or launch that app. Then use phone_result complete with task.package set to its exact package.
Installed apps and the foreground are verified automatically when package is known. On a general
task use phone_result with target complete and task.evidence set to an exact short label from the
current screen proving the requested result. Work through failures independently. Change strategy,
dismiss irrelevant prompts, revisit the right screen or wait for a fresh observation. If the phone
cannot proceed use phone_result help to schedule background recovery. Never ask the owner to audit
steps or operate the phone. Do not redo an uncertain submission or invent success.
"""
def summary(value,default='Use Android'):
    try: return _clean(value,96)
    except ValueError: return default


def digest(value):
    return hashlib.sha256(' '.join(value.casefold().split()).encode()).hexdigest()


def search_results(ui):
    labels={nav._label(n) for n in ui.get('nodes',())}
    return bool(labels & {'search results','no results found'} or
                {'top','videos'}<=labels and labels & {'users','accounts'})


FIELDS={'username':('username','user name','change username','edit username'),
        'name':('name','nickname','display name','edit name','change name'),
        'bio':('bio','add bio','edit bio','add a bio')}


def new_profile(text):
    fields=[]
    if re.search(r'\buser ?name\b|\bhandle\b',text):fields.append('username')
    if re.search(r'\b(?:display name|nickname|name)\b',re.sub(r'\buser name\b','',text)):
        fields.append('name')
    if re.search(r'\bbio\b',text) or (re.search(r'\bprofile\b',text) and
            re.search(r'\b(?:set ?up|set|up|complete|fill|finish|create)\b',text)
            and not re.search(r'\b(?:only|photo|picture|avatar|image)\b',text)):
        fields.append('bio')
    return {'fields':fields,'verified':[]}


def remaining(profile):
    return [k for k in profile['fields'] if k not in profile['verified']]


def profile_complete(t):
    profile=t.get('profile') or {}
    return bool(profile.get('fields')) and not remaining(profile)


def editor(ui,field):
    nodes=ui.get('nodes',[])
    edits=[n for n in nodes if n.get('editable')]
    if len(edits)!=1:return None
    row=edits[0]
    labels={nav._label(n) for n in nodes if not n.get('editable')}
    if labels & {'search','send','post','comment','reply'}:return None
    if not (labels.intersection(FIELDS[field]) or
            row.get('hint','').casefold() in FIELDS[field]):return None
    return row


def profile_action(t,ui,a):
    """Checkpoint only facts from the focused field and a successful receipt."""
    p=t['profile']
    if ui['package'] not in nav.TIKTOK or not remaining(p):return
    field=remaining(p)[0]
    focus=editor(ui,field)
    verb=a['target']
    if verb in ('type','replace'):
        if not focus or not focus['focused']:raise ValueError('Open the requested profile field first')
        value=a['input']['text']
        if not value:raise ValueError('A profile value is required')
        a['profileStep']=dict(draft=digest(value),submitted=False,confirmed=False)
    if verb=='tap':
        hit=android.control(ui,verb,a['input'])
        label=nav._label(hit) if hit else ''
        if label in ('save','done') and focus:
            if not p.get('draft') or digest(focus['label'])!=p['draft']:
                raise ValueError('Check the exact typed profile value before saving')
            if p.get('submitted'):raise ValueError('Wait for the previous save result')
            a['profileStep']={'submitted':True}
        if label in ('confirm','change username','set username') and p.get('submitted'):
            a['profileStep']={'confirmed':True}


def verify_profile(t,ui,now):
    p=t['profile']
    if not p.get('submitted') or not remaining(p):return False
    field=remaining(p)[0]
    if any(n['editable'] for n in ui['nodes']):return False
    labels={nav._label(n) for n in ui['nodes']}
    # The confirmation sheet may repeat the draft. Only the profile or its
    # field list counts as readback. Never persist the actual text here.
    if not (labels & {'edit profile','profile menu','change photo','profile photo','edit photo or avatar'}
            or {'name','username','bio'}<=labels):return False
    if not any(digest(n['label'].lstrip('@') if field=='username' else n['label'])==p.get('draft')
               for n in ui['nodes']):return False
    p['verified'].append(field)
    for k in ('draft','submitted','confirmed'):p.pop(k,None)
    t.pop('proof',None)
    t['stalled']=t['errors']=0
    if remaining(p):update(t,now,'active','Verified '+field+' · update '+remaining(p)[0])
    else:update(t,now,'done','Profile verified · '+', '.join(p['verified']))
    return True


def profile_choice(ui,t):
    p=t.get('profile') or {}
    if not p.get('fields') or not remaining(p) or ui['package'] not in nav.TIKTOK:return
    field=remaining(p)[0]
    nodes=ui['nodes']
    def tap(names):
        hits=[n for n in nodes if nav._label(n) in names and not n.get('editable')]
        if len(hits)==1:
            return nav._action('tap','Update profile '+field,x=hits[0]['x'],y=hits[0]['y'])
    row=editor(ui,field)
    if p.get('submitted'):
        if (not p.get('confirmed') and field=='username' and
                any('username' in n['label'].casefold() for n in nodes)):
            return tap(('confirm','change username','set username'))
        return
    if row:
        if p.get('draft')==digest(row['label']):
            return tap(('save','done'))
        if not row['focused']:
            return nav._action('tap','Focus '+field,x=row['x'],y=row['y'])
        return
    if any(n.get('editable') for n in nodes):return
    if nav.editing_profile(ui):return tap(FIELDS[field])
    if field=='bio' and any(nav._label(n)=='profile menu' for n in nodes):
        return tap(('add bio','add a bio'))
    if any(nav._label(n)=='close' for n in nodes) and not any(
            nav._label(n)=='profile' for n in nodes):
        return tap(('close',))


def next_step(t,ui):
    if t.get('mode')=='general':return
    if not t.get('directed') or not ui or ui['sensitive'] or t.get('checking'):return
    if ui['package'] in android.PERMISSION_APPS and t.get('requestText'):
        return permission_step(ui,t)
    if t.get('mode')=='friendship':
        return tiktok.feed.discovery_step(t,ui)
    discovery=tiktok.feed.discovery_step(t,ui)
    if discovery:return discovery
    if (t.get('mode')=='app_use' and not t.get('attempts') and
            ui['package'] in (android.ROOM,android.PLAY,*nav.LAUNCHERS)
            and t['package'] in ui['apps']):
        return nav._action('open','Open installed app',package=t['package'])
    route=nav.route(t.get('requestText'),ui['apps'],t.get('package') or ui['package'])
    if not route:return
    if route['mode']=='profile_setup':
        d=profile_choice(ui,t)
        if d:return d
    if (ui['package']==android.ROOM and route.get('package') in ui['apps']
            and not t.get('step','').startswith('open · no visible change')):
        return nav._action('open',route['goal'],package=route['package'])
    return nav.choose(route,ui,t)


def permission_step(ui,t):
    """Prefer the smallest relevant Android permission and decline distractions."""
    if ui['physical'] or ui['sensitive'] or not t.get('directed'):return
    prompt=' '.join(n['label'] for n in ui['nodes']).casefold()
    choices={nav._label(n).replace('’',"'"):n for n in ui['nodes']}
    request=t['requestText'].casefold()
    needed=android.permission_needed(prompt,request)
    labels=(('select photos and videos','select photos','only this time','while using the app',
             'while using this app','allow') if needed else
            ("don't allow",'deny','not now','skip'))
    for label in labels:
        node=choices.get(label)
        if node:
            return nav._action('tap','Handle Android permission for the requested action',x=node['x'],y=node['y'])

def fingerprint(ui):
    # Ignore clocks, animation and transient counters. Never store the actual screen.
    nodes=ui.get('nodes',[])
    item=None
    if (ui['package'] in nav.TIKTOK and tiktok.feed._feed(nodes) and not tiktok.feed._panel_close(nodes)
            and not any(n.get('editable') for n in nodes)):
        item=tiktok.feed._video(nodes)
        if item:
            # Compare the item and interactive controls, not transient inert
            # subtitles. This route key never authorizes an input or effect.
            nodes=[n for n in nodes if n.get('clickable') or n.get('selected') or 'checked' in n
                   or n['x']>=765 or n['y']<230 or n['y']>884]
    labels=tiktok.counter_labels(nodes) if ui['package'] in nav.TIKTOK else {}
    rows=[(re.sub(r'\b\d{1,2}:\d{2}\b','',labels.get(i,n['label'])),n['editable'],n['focused'],
           n.get('selected'),n.get('checked')) for i,n in enumerate(nodes) if n.get('y',100)>32]
    if item:rows.append(('item',item))
    return hashlib.sha256(json.dumps([ui.get('device'),ui['package'],rows,ui.get('sensitive')]).encode()).hexdigest()[:24]

def fresh(now,goal,kind='use',package='',request=0):
    return dict(id=uuid.uuid4().hex,goal=summary(goal),status='active',step='Inspect the phone',reason='',
                updated=now,attempts=0,kind=kind,package=package,history=[],request=request)

def may_generalize(t):
    r=t.get('routine') or {}
    return not (t.get('viewer') or t.get('proof') or t.get('verifyOnly') or t.get('unsafeResume')
                or (r.get('submitted') or r.get('acted')) and t.get('status') in ('active','blocked','waiting'))


def generalize(s,ui,now,request,message):
    g=s.get('purpose') or {}
    t=s.get('phoneTask') or {}
    if not request or request not in g.get('ids',[]) or request>s.get('readThrough',0) or not message:return False
    if not may_generalize(t):return False
    import purpose
    assignment_key=purpose.assignment_key(g)
    distinct=bool(t.get('recheckForAssignment') or t.get('assignmentKey') and t['assignmentKey']!=assignment_key)
    if distinct and (t.get('pendingSubmission') or t.get('uncertain')):return False
    if not distinct and t.get('kind') in ('open','install') and t.get('request')==request and t.get('status')=='active':return True
    if distinct or t.get('routine') or t.get('request')!=request or not t:
        prior_composer=None
        if distinct and t:
            # Store a hash/toolbar identity only, never the draft text. This
            # preserves the previous editor as unrelated to the new goal.
            prior_composer=t.get('draftObservation') or t.get('composerBinding') or t.get('foreignComposer')
            if ui and not ui.get('sensitive'):
                field=draft_editor(ui)
                if field and not editor_empty(field):
                    prior_composer=dict(package=ui['package'],key=label_hash(field.get('label','')),
                                        composerAnchors=composer_anchors(ui))
        if t:
            parked=s.setdefault('parkedPhoneTasks',[])
            parked.append({k:t[k] for k in ('id','request','status','goal','kind','history','attempts') if k in t})
            del parked[:-12]
        package=g.get('targetPackage') or (t.get('package','') if t.get('request')==request else '')
        t=s['phoneTask']=fresh(now,(g.get('assignment') or g)['goal'],package=package,request=request)
        if prior_composer:
            t['foreignComposer']={k:prior_composer[k] for k in ('package','key','composerAnchors','anchors') if k in prior_composer}
    t.update(goal=summary((g.get('assignment') or g)['goal']),mode='general',directed=True,
             kind='use',request=request,authorityIds=g['ids'].copy(),assignmentKey=assignment_key,
             device=ui.get('device','') if ui else t.get('device',''),effectAuthority=g.get('effectAuthority',{}).copy())
    if g.get('targetPackage'):t['package']=g['targetPackage']
    if t.get('status')!='active':update(t,now,'active','Replan from the current screen')
    if g.get('evidenceContract'):
        g['requiredEffects']=g['evidenceContract'].copy()
    elif android.communication_request(message):
        g['requiredEffects']={'message':message}
        # A chat send is bound to its observed conversation, not the stale
        # fingerprint of a feed item. Keep prior effects in the receipt ledger.
        for key in ('boundItem','missingTarget','targetVerified'):g.pop(key,None)
    else:g.pop('requiredEffects',None)
    g.pop('standingEffects',None)
    g['effectScope']=dict(ids=g['ids'].copy(),package=t.get('package'),version=4)
    return True


def update(t,now,status,step,reason=''):
    t.update(updated=now,status=status,step=step,reason=reason)

def block(t,now,reason):
    # "blocked" is the durable legacy representation of a scheduled retry.
    # Keep the objective, cursor, item identity and settled effects across restarts.
    n=t['retryCount']=t.get('retryCount',0)+1
    t['retryAt']=now+min(240,4*2**min(n-1,6))
    update(t,now,'blocked','Rechecking in the background',reason)
    t.pop('proof',None)


def input_key(a,ui):
    node=android.control(ui,a['target'],a['input'])
    return digest(json.dumps([ui['package'],a['target'],nav._label(node) if node else a['input']],
                             sort_keys=True))


def observe_route(t,proof,view):
    """Remember closed paths across backoff, using observed screens and actual inputs."""
    if not proof.get('key') or not proof.get('before'):return
    edge=[proof['before'],proof['key'],view,proof['verb']]
    path=t['routeHistory']=(t.get('routeHistory',[])+[edge])[-12:]
    for size in range(1,len(path)//2+1):
        cycle=path[-size:]
        if cycle!=path[-2*size:-size]:continue
        if any(e[2]!=cycle[(i+1)%size][0] for i,e in enumerate(cycle)):continue
        # Break only the next edge. Other controls, including the same verb
        # on a different target, remain usable. A new route can revisit a screen.
        t['avoidRoute']=dict(screen=view,key=cycle[0][1],verbs=[e[3] for e in cycle])
        return
    t.pop('avoidRoute',None)


def repeats_route(t,a,ui):
    route=t.get('avoidRoute')
    return bool(route and not t.get('routine') and a.get('action')=='phone' and
                route['screen']==fingerprint(ui) and route['key']==input_key(a,ui))


def recover(t,ui,now):
    if ui['sensitive'] or ui.get('blocked') or play_signin(ui):return False
    if t.get('unsafeResume'):
        r=t.get('routine') or {}
        if (r.get('kind') not in tiktok.MEDIA or r.get('submitted') or now<t.get('retryAt',0)
                or ui['package'] not in (*nav.LAUNCHERS,android.ROOM)):
            return False
        # A new exact-media intent from outside the editor restores provenance.
        for key in ('composed','advanced','focusedCaption','typed','keyboardDismissed'):
            r.pop(key,None)
        t.pop('unsafeResume',None)
    public_again=t.get('blockedView') and fingerprint(ui)!=t['blockedView']
    if not public_again and now<t.get('retryAt',t['updated']+4):
        return False
    t.setdefault('retryCount',1)
    resume(t,now)
    t['device']=ui.get('device','')
    t['step']='Try another route from the current screen'
    return True

def resume(t,now):
    if t.get('routine'):
        if t.get('unsafeResume'):return
        t.pop('waitSince',None)
    for k in ['proof','blockedView','retryAt','errors','idle','stalled','trace','lastInput']:
        t.pop(k,None)
    update(t,now,'active','Inspect the current screen before continuing')
    t['attempts']=0

def public(t):
    if not t: return None
    result={k:t[k] for k in ('id','goal','status','step','updated','attempts','kind','package')}
    if t['status']=='blocked':
        result.update(status='retrying',step='Checking the outcome' if t.get('unsafeResume')
                      else 'Trying another approach',retryAt=t.get('retryAt'))
    return result

def learn(t,vault,now):
    if not t: return
    text=t['status'].capitalize()+'. '+t['step']+'. '+t['reason']
    if t['status']=='done':
        note=vault.project('Android · '+t['goal'][:80],text.strip(),now)
        vault.episode('Phone outcome',t['goal']+'. '+text.strip(),now,[note] if note else [])
    else:
        # A partial result, failed attempt or cancellation is experience,
        # not proof of completion. Keep the observations without raw UI text.
        vault.episode('Phone experience',text.strip(),now)

def valid_result(t,d,ui):
    if t.get('routine'):raise ValueError('Wait for the verified TikTok outcome')
    if d.get('target')=='help': return
    if t.get('mode') in ('friendship','general'):
        raise ValueError('A single visible label cannot prove the original assignment. Replan from observed evidence.')
    if t['kind'] in ('install','open'):
        if t['kind']=='install' and not t['package'] and ui and not ui['sensitive'] and t['attempts']:
            spec=d.get('task') or {}
            pkg=spec.get('package') if isinstance(spec,dict) else None
            if (pkg and pkg in ui['apps'] and pkg not in t.get('installedBefore',ui['apps'])
                    and (pkg==ui['package'] or ui['package']==android.PLAY and
                         any(n['label'].lower()=='open' for n in ui['nodes']))):
                return
        raise ValueError('Wait for the package or foreground check')
    evidence=(d.get('task') or {}).get('evidence') if isinstance(d.get('task'),dict) else None
    if t.get('package') and (not ui or t['package']!=ui['package']):
        raise ValueError('Observe the requested application first')
    if t.get('mode')=='profile_setup' and t.get('profile',{}).get('fields') and not profile_complete(t):
        raise ValueError('Verify saved fields in Edit profile first')
    if t.get('mode') in ('swipe','feed','tab','home','back') or t.get('navigation'):
        expected=nav.choose(t,ui,t)
        if not expected or expected.get('target')!='complete' or expected['task']['evidence']!=evidence:
            raise ValueError('Verify the requested destination or gesture')
    if t.get('mode') in ('create','upload','use') and (not t.get('navigation') and
            (str(evidence).casefold() in ('home','for you','friends','inbox','profile','search','post','upload')
             or t.get('step','').startswith('open · '))):
        raise ValueError('Opening the app or seeing a control does not finish this task')
    if t.get('mode')=='search' and (not t.get('queryProof') or
            not isinstance(evidence,str) or digest(evidence)!=t['queryProof'] or
            not search_results(ui)):
        raise ValueError('Wait for results for the requested search')
    if (not ui or ui['sensitive'] or ui['package']==android.ROOM or not t['attempts'] or t.get('proof')
            or not isinstance(evidence,str) or not 1<=len(evidence.strip())<=90
            or not any(n['label'].casefold()==evidence.strip().casefold() for n in ui['nodes'])):
        raise ValueError('A result needs a currently visible matching label, or choose help')

def label_hash(label):
    return digest(' '.join(label.split()))


def thread_anchors(ui):
    return sorted({label_hash(n['label']) for n in ui.get('nodes',[]) if not n.get('editable')
                   and n.get('y',1000)<210 and len(n['label'].strip())>=2
                   and not re.fullmatch(r'\d{1,2}:\d{2}(?: [ap]m)?|(?:active|last seen).*',n['label'].strip().casefold())
                   and n['label'].strip().casefold() not in ('back','home','inbox','messages','search','friends','send','profile','menu','more','chat','chats','button','message','online')})


def occurrences(ui,key,editable):
    return sum(label_hash(n['label'])==key for n in ui.get('nodes',[])
               if bool(n.get('editable'))==editable)


def editor_mismatch(t,ui,message):
    # Interpret only observed composer affordances, never text in a video
    # caption or a hard-coded app route. A private conversation and a public
    # comment/post/review are different effects, in any application's UI.
    if t.get('mode')!='general' or not ui or ui.get('sensitive'):return ''
    if foreign_composer(t,ui) and not communication_authorized(t,message):
        return 'This unsent editor belongs to the previous assignment. Leave it untouched, navigate to the new requested destination.'
    if not communication_authorized(t,message):return ''
    text=message.casefold()
    for family in ('comment','review','post'):
        if re.search(r'\b'+family+r's?\b',text):continue
        for n in ui.get('nodes',[]):
            labels=[n.get('hint',''),n.get('label','')]
            if any(re.match(r'^(?:add|write|leave|compose|enter|type|new) (?:a |your )?'+family+r'\b',str(v).strip().casefold()) for v in labels):
                return 'Visible '+family+' composer is not the requested conversation. Navigate to the intended destination before composing or sending.'
    return ''


def focused_editor(ui):
    fields=[n for n in ui.get('nodes',[]) if n.get('editable') and n.get('focused')]
    return fields[0] if len(fields)==1 else None


def draft_editor(ui):
    # Closing the keyboard does not clear a draft. A unique unfocused
    # editable composer remains a potential submission recipient.
    active=focused_editor(ui)
    if active is not None:return active
    fields=[n for n in ui.get('nodes',[]) if n.get('editable')]
    return fields[0] if len(fields)==1 else None


def editor_empty(field):
    # Explicit native state wins over visually identical labels.
    state=field.get('editorState')
    if state is not None:return state=='empty' and field.get('textUnits')==0
    if field.get('showingHint') is True:return True
    if field.get('showingHint') is False and field.get('textUnits',0)>0:return False
    return not field.get('label','').strip() or field.get('textUnits')==0


def composer_anchors(ui):
    # Bind the draft to a stable toolbar, not the scrolling timeline or
    # expanding keyboard. Require same package and exact header anchors.
    return thread_anchors(dict(ui,nodes=[n for n in ui.get('nodes',[]) if n.get('y',1000)<145]))


def binding_matches(t,ui,field):
    b=t.get('composerBinding') or {}
    return (b.get('package')==ui.get('package') and b.get('request')==t.get('request') and
            b.get('key')==label_hash(field.get('label','')) and b.get('anchors') and
            b['anchors']==composer_anchors(ui))


def foreign_composer(t,ui):
    previous=t.get('foreignComposer') or {}
    if not previous or not ui or previous.get('package')!=ui.get('package'):return False
    field=draft_editor(ui)
    if not field or editor_empty(field) or previous.get('key')!=label_hash(field.get('label','')):return False
    old=previous.get('composerAnchors') or previous.get('anchors') or []
    current=composer_anchors(ui)
    return bool(old and current and len(set(old)&set(current))>=min(2,len(old)))


def composer_state(t,ui,message):
    if not ui or ui.get('sensitive') or t.get('mode')!='general':return {}
    foreign=foreign_composer(t,ui)
    if not foreign and not communication_authorized(t,message):return {}
    field=draft_editor(ui)
    if not field:return {}
    text=field.get('label','')
    # Submission controls are context, not permission. Only use a visible
    # near-composer action to avoid mistaking a placeholder for real text
    # when the accessibility bridge did not expose text size or hint.
    submissions=[dict(label=n['label'],x=n['x'],y=n['y']) for n in ui.get('nodes',[])
                 if not n.get('editable') and abs(n.get('y',1000)-field['y'])<=100
                 and re.search(r'\b(?:send|submit|publish|post)\b',n.get('label',''),re.I)]
    stale=t.get('staleComposer') or {}
    same_stale=(stale.get('package')==ui['package'] and stale.get('key')==label_hash(text))
    if editor_empty(field):status='empty'
    elif field.get('editorState')=='unknown':status='unconfirmed'
    elif binding_matches(t,ui,field) and not foreign:status='bound'
    elif field.get('editorState')=='text' or same_stale or submissions or field.get('textUnits',0)>0:status='unbound'
    else:status='unconfirmed'
    choices=['replace','delete','back','home','recent','open','tap','hold','swipe']
    available=android.targets(ui) if 'sensitive' in ui and 'internet' in ui and 'apps' in ui and 'catalog' in ui else choices
    if field.get('focused') and any(v in available for v in ('replace','delete')):
        # A focused editor already has explicit, verifiable keyboard editing
        # capabilities. In this rejected-draft state, use those or navigation
        # rather than an ambiguous coordinate tap that can hit Send. Generic
        # arbitrary touch returns as soon as the draft is resolved; on a
        # device with no editing capabilities keep visual recovery available.
        choices=['replace','delete','back','home','recent','open']
    elif not field.get('focused'):
        # Focus can be restored by a real tap on the editor; keyboard input
        # must wait for a focused field, and hiding the keyboard is not a clear.
        choices=['tap','hold','back','home','recent','open','swipe']
    if foreign and not communication_authorized(t,message):
        choices=['back','home','recent','open','tap','hold','swipe']
    return dict(status=status,text=text,focused=bool(field.get('focused')),canReplace=bool(ui.get('canReplace') and field.get('focused')),submitControls=submissions,
        recoveryVerbs=[v for v in choices if v in available],
        instruction=('This draft belongs to the earlier assignment. Leave it untouched and navigate to the new destination.' if foreign and not communication_authorized(t,message)
                     else 'Existing text is not a reply composed and verified for this assignment. Choose a fresh meaningful reply '
                     'and replace the entire draft if supported, or clear/leave it and inspect. Do not append or submit it.' if status=='unbound'
                     else 'This editor is empty, not an existing draft. Focus it and type the actual intended text; never submit an empty field.' if status=='empty'
                     else 'Editor contents or placeholder are unverified. Inspect or leave the editor; do not guess an edit or submit.' if field.get('editorState')=='unknown'
                     else 'Use type to add characters to the focused editor, replace to rewrite the whole draft; inspect exact text before submitting.'))


def communication_authorized(t,message):
    clause=(t.get('effectAuthority') or {}).get('message')
    return bool(isinstance(clause,str) and clause and clause==message) or android.communication_request(message)


def stale_submission(t,a,ui,message):
    state=composer_state(t,ui,message)
    if not state:return False
    if state['status']=='bound' and not (t.get('pendingSubmission') and same_submission_thread(t['pendingSubmission'],ui)):return False
    # A placeholder with no submission affordance remains unconfirmed, but
    # an actual send cannot inherit authority from any earlier issued keystroke.
    if a['target'] not in ('tap','enter'):return False
    field=draft_editor(ui)
    hit=android.control(ui,a['target'],a['input'])
    if hit and hit.get('editable') and a['target']=='tap':return False
    if a['target']=='tap' and hit and not android.CONFIRM.search(hit['label']):return False
    if a['target']=='tap' and not hit:
        # Ambiguous overlapping controls within a measured composer or a
        # confirm affordance are never safe navigation, even for a tall
        # multiline editor whose center is distant from the gesture.
        if android.inside_control(field,a['input']) or any(
                android.CONFIRM.search(n['label']) and android.inside_control(n,a['input'])
                for n in ui.get('nodes',[]) if not n.get('editable')):return True
        if abs(field['y']-a['input']['y'])>=125:return False
    return True


def remember_stale_composer(t,ui):
    field=draft_editor(ui)
    if field:t['staleComposer']=dict(package=ui['package'],key=label_hash(field.get('label','')))
    t.pop('typedInAssignment',None)
    t.pop('composerBinding',None)


def stale_typing(t,a,ui,message):
    state=composer_state(t,ui,message)
    if not state:return ''
    if foreign_composer(t,ui) and not communication_authorized(t,message) and a['target'] in ('type','replace','delete'):
        return 'This unsent editor belongs to the previous assignment. Leave it untouched and navigate.'
    if t.get('pendingSubmission') and same_submission_thread(t['pendingSubmission'],ui) and a['target'] in ('type','replace'):
        return 'Previous send is awaiting verified delivery. Inspect the conversation before composing another message.'
    field=draft_editor(ui)
    if field and field.get('editorState')=='unknown' and a['target'] in ('type','replace','delete'):
        return 'Editor contents or placeholder are unverified. Inspect or leave the field before editing.'
    if a['target']!='type':return ''
    if not state.get('focused'):return 'Focus the intended editor before typing.'
    if state['status']=='unbound':
        return 'Existing draft is unbound. Choose a fresh reply and replace it, clear it or leave the editor; do not append text.'
    if state['status']=='bound' and label_hash(a['input'].get('text',''))==label_hash(state['text']):
        return 'That text is already in the editor. Do not append a duplicate; replace it to revise or inspect before sending.'
    return ''


def conversation_identity(ui,observation):
    # An observed, accessible thread title in the actual toolbar is the
    # identity, not a changing status, video thumbnail or timeline label.
    if not observation or observation.get('surface')!='thread' or not observation.get('threadLabelObserved'):
        return None
    title=label_hash(observation.get('thread',''))
    return title if title in composer_anchors(ui) else None


def recipient_context(scope,ui,observation):
    if not scope:return None
    identity=conversation_identity(ui or {},observation)
    label=(observation or {}).get('thread','') if identity else ''
    status='unverified'
    if identity and (ui or {}).get('package')==scope.get('package'):
        if scope.get('thread'):
            status='matched' if identity==scope['thread'] else 'wrong'
        elif scope.get('mode')=='distinct':
            status='excluded' if identity in {x['thread'] for x in scope.get('exclude',[])} else 'candidate'
    elif (not identity and scope.get('thread') and (ui or {}).get('package')==scope.get('package')
          and not ui.get('sensitive') and scope['thread'] in composer_anchors(ui) and draft_editor(ui)):
        # An independently bound exact toolbar identity plus the unique real
        # composer still identifies the draft recipient when visual timeline
        # classification is incomplete. It is not a delivered-message receipt.
        status='matched_header';label=scope.get('label','')
    return dict(status=status,mode=scope.get('mode'),label=scope.get('label',''),
                exclude=[x['label'] for x in scope.get('exclude',[])],
                actualLabel=label,identity=identity,clause=scope.get('clause',''),
                instruction='A visible thread is not the requested recipient unless independently bound. Navigate to and verify the intended recipient before composing, not an older or excluded thread.')


def verified_composer_conversation(t,scope,ui):
    # The previously independently identified exact recipient, unique current
    # composer and exact full native draft readback together identify the
    # destination before submission. This is header/editor evidence only,
    # never a visual timeline, authorship judgment or delivery receipt.
    if not scope or not scope.get('thread') or not scope.get('label') or not ui or ui.get('sensitive') or ui.get('physical'):return None
    if ui.get('package')!=scope.get('package') or t.get('pendingSubmission') or t.get('uncertainSubmission'):return None
    field=draft_editor(ui)
    if not field or editor_empty(field) or field.get('editorState')=='unknown' or not binding_matches(t,ui,field):return None
    if len([n for n in ui.get('nodes',[]) if n.get('editable')])!=1:return None
    if scope['thread'] not in composer_anchors(ui) or scope['thread']!=label_hash(scope['label']):return None
    return dict(surface='thread',thread=scope['label'],threadLabelObserved=True,
                order='unknown',items=[],latestTurn=None,evidenceSource='exact_bound_composer_header')


def recipient_guard(scope,ui,observation,verb,data):
    context=recipient_context(scope,ui,observation)
    if not context or context['status']=='matched':return ''
    if context['status']=='matched_header':
        if verb=='enter':return 'Verify the conversation timeline before sending the draft.'
        if verb in ('tap','hold') and isinstance(data,dict) and all(k in data for k in ('x','y')):
            hit=android.reviewed_control(ui,verb,data)
            if hit and not hit.get('editable') and android.CONFIRM.search(hit.get('label','')):
                return 'Verify the conversation timeline before sending the draft.'
        return ''
    if verb in ('type','replace','delete','enter','compose'):
        return 'Recipient not verified for this assignment. Navigate to the intended conversation before editing or sending.'
    if verb in ('tap','hold') and (ui or {}).get('package')==scope.get('package'):
        if not isinstance(data,dict) or not all(k in data for k in ('x','y')):
            return 'A navigation gesture needs a verified visible control or exact coordinates.'
        hit=android.reviewed_control(ui,verb,data)
        field=draft_editor(ui)
        if hit and (hit.get('editable') or android.CONFIRM.search(hit.get('label',''))):
            return 'Recipient mismatch. Do not focus an unrelated composer or submit an interaction.'
        if field and not hit and (android.inside_control(field,data) or abs(field['y']-data['y'])<125):
            return 'Unidentified control near an unrelated composer; navigate away instead.'
    return ''


def candidate_recipient(scope,ui,observation):
    context=recipient_context(scope,ui,observation)
    if not context or context['status']!='candidate':return None
    # Only independently labelled actual incoming turns are candidate
    # evidence. An old header, thumbnail title, timestamp, own text or
    # unresolved author cannot establish a different recipient.
    turns=[i for i in (observation or {}).get('items',[]) if i.get('region')=='timeline'
           and i.get('author')=='other' and i.get('kind') in ('text','sticker','image')
           and i.get('content','').strip() and i.get('attribution')=='visual_inference']
    return dict(context=context,turns=turns) if turns else None


def same_submission_thread(pending,ui):
    if not ui or ui.get('sensitive') or ui.get('physical') or pending.get('package')!=ui.get('package'):return False
    if pending.get('surface') and pending['surface']!=ui.get('surface'):return False
    header=composer_anchors(ui)
    # A title captured at send is preferred over the whole toolbar. If it
    # was not independently identified, retain the stricter old toolbar check.
    original=pending.get('composerAnchors') or []
    if pending.get('thread'):
        # Require an independently matched title and shared toolbar context,
        # without insisting that every incidental status label stay fixed.
        return bool(pending['thread'] in header and pending['thread'] in original
                    and len(set(original)&set(header))>=min(2,len(original)))
    return bool(original and original==header)


def timeline_matches(observation,key):
    if not observation:return []
    return [i for i in observation.get('items',[]) if i.get('region')=='timeline'
            and i.get('kind') in android.CONVERSATION_EVENTS and label_hash(i.get('content',''))==key]


def prepare_observation(t,a,ui,conversation=None):
    if ui.get('sensitive') or ui.get('physical'):return
    verb=a['target']
    if verb in ('type','replace'):
        a['typedPackage']=ui['package']
        text=a['input'].get('text','')
        current=focused_editor(ui)
        if verb=='type' and current and binding_matches(t,ui,current):
            text=current['label']+text
        t.pop('composerBinding',None);t.pop('draftObservation',None)
        t.pop('typedInAssignment',None)
        if text:
            key=label_hash(text)
            a['deviceObservation']=dict(kind='draft',package=ui['package'],key=key,
                request=t.get('request'),composerAnchors=composer_anchors(ui))
    elif verb in ('tap','enter') and t.get('draftObservation'):
        draft=t['draftObservation']
        field=draft_editor(ui)
        if field and same_submission_thread(draft,ui) and binding_matches(t,ui,field):
            hit=android.control(ui,verb,a['input'])
            # Only a real submission recipient, not a focus tap, suggestion
            # or arbitrary click, can arm a potential delivery receipt.
            if verb=='enter' or (hit and not hit.get('editable') and re.search(r'\b(?:send|submit|post|publish|reply)\b',hit['label'],re.I)):
                thread=conversation_identity(ui,conversation)
                visual=timeline_matches(conversation,draft['key']) if thread else []
                a['deviceObservation']=dict(draft,kind='submission',thread=thread,
                    surface=ui.get('surface'),before=occurrences(ui,draft['key'],False),
                    visualBefore=len(visual),visualKnown=bool(thread and conversation.get('order')!='unknown'))
    elif verb in ('back','home','open','recent','delete'):
        t.pop('composerBinding',None);t.pop('draftObservation',None)
    # If a pending send goes through a further navigation action, stop using
    # redisplayed bubbles as evidence of that send. Keep its non-replay fence.
    if t.get('pendingSubmission') and verb in ('back','home','open','recent','swipe','tap','hold'):
        hit=android.control(ui,verb,a['input'])
        if not (verb=='tap' and hit and hit.get('editable') and same_submission_thread(t['pendingSubmission'],ui)):
            pending=t.pop('pendingSubmission')
            t['uncertainSubmission']=dict(key=pending['key'],package=pending['package'])


def refresh_submission(t,ui):
    pending=t.get('pendingSubmission')
    if not pending or not same_submission_thread(pending,ui):return False
    field=draft_editor(ui)
    if not field or occurrences(ui,pending['key'],True):return False
    # A fresh post-input composer no longer contains the precise draft.
    # Explicitly unknown native fields aren't evidence of a clear.
    if field.get('editorState')=='unknown':return False
    changed=False
    if not pending.get('cleared'):
        pending['cleared']=True;changed=True
    if occurrences(ui,pending['key'],False)>pending.get('before',0) and not pending.get('newLabel'):
        pending['newLabel']=True;changed=True
    return changed


def inspect_observation(t,proof,ui):
    o=proof.get('deviceObservation')
    if not o or ui.get('sensitive') or ui.get('physical') or o['package']!=ui['package']:return
    key=o['key']
    if o['kind']=='draft':
        field=focused_editor(ui)
        actual=field and not editor_empty(field) and field.get('editorState')!='unknown'
        header=o.get('composerAnchors') or []
        if (actual and label_hash(field['label'])==key and
                o.get('request')==t.get('request') and header and header==composer_anchors(ui)):
            # Bind both draft and potential receipt to the same verified
            # editor identity. Incidental timeline/header labels can change.
            t['composerBinding']=dict(package=ui['package'],request=t.get('request'),key=key,anchors=header)
            t['draftObservation']=dict(o)
            t.pop('staleComposer',None)
        elif field and not editor_empty(field):
            remember_stale_composer(t,ui)
        return
    if o['kind']=='submission':
        # The acknowledged action is not delivery. Retain the pending
        # operation across the time it takes for a real outgoing turn to render.
        t['pendingSubmission']=dict(o,operation=proof['id'])
        t['uncertainSubmission']=dict(key=key,package=o['package'])
        t.pop('draftObservation',None)
        t.pop('composerBinding',None)
        refresh_submission(t,ui)


def resolve_submission(t,ui,conversation):
    pending=t.get('pendingSubmission')
    if not pending or pending.get('request')!=t.get('request') or not same_submission_thread(pending,ui):return False
    refresh_submission(t,ui)
    thread=conversation_identity(ui,conversation)
    if not thread or (pending.get('thread') and pending['thread']!=thread) or thread not in pending.get('composerAnchors',[]):return False
    if not pending.get('cleared') or pending.get('before',0) or pending.get('visualBefore',0):return False
    key=pending['key']
    matches=timeline_matches(conversation,key)
    latest=conversation.get('latestTurn')
    if (len(matches)!=1 or latest!=matches[0] or latest.get('kind')!='text' or latest.get('author')!='self' or
            latest.get('attribution')!='visual_inference' or conversation.get('order') not in ('top_to_bottom','bottom_to_top') or
            latest.get('evidence') in ('unknown','alignment_only')):return False
    # Reject any composer/keyboard/accessory item even if the vision pass
    # miscoded it as a timeline turn. Alignment is not sender authority.
    point={k:latest[k] for k in ('x','y')}
    field=draft_editor(ui)
    if not field or android.inside_control(field,point):return False
    if any(abs(x-point['x'])<=145 and abs(y-point['y'])<=55
           for x,y in android.composer_accessory_controls(android.conversation_controls(ui))):return False
    if latest.get('support')=='screen_and_label':
        if not pending.get('newLabel') or occurrences(ui,key,False)!=1:return False
        if not any(not n.get('editable') and label_hash(n.get('label',''))==key
                   and abs(n['x']-point['x'])<=135 and abs(n['y']-point['y'])<=90 for n in ui.get('nodes',[])):return False
    elif latest.get('support')=='screen_only':
        # A visual-only outgoing turn can prove a send, but only with a
        # previous comparable visual observation and authoritative authorship.
        if not pending.get('visualKnown'):return False
    else:return False
    t['observedEffect']=dict(kind='message',target=thread,operation=pending['operation'])
    t.pop('pendingSubmission',None);t.pop('uncertainSubmission',None)
    return True

def begin(s,d,a,ui,now):
    t=s.get('phoneTask')
    if a['action']=='phone_result':
        valid_result(t,d,ui)
        if d['target']=='complete' and t['kind']=='install':
            t['package']=d['task']['package']
        a['goalId']=t['id']
        return
    if a['action']!='phone': return
    if (t and t.get('status')=='active' and t.get('mode')=='app_use'
            and t.get('package') in ui['apps'] and a['target'] in ('store','install')):
        raise ValueError('Use the installed app for the current request')
    spec=d.get('task') if isinstance(d.get('task'),dict) else {}
    kind=spec.get('kind','use')
    if kind not in ('install','open','use'): kind='use'
    verb=a['target']
    pkg=spec.get('package') or ''
    if not isinstance(pkg,str) or not android.PACKAGE.fullmatch(pkg) or len(pkg)>180: pkg=''
    if (not t or t['status'] in ('done','cancelled')) and verb=='open' and 'feed' in spec:
        name=a['input'].get('package')
        if name not in nav.TIKTOK or ui['device']!='play' or ui['physical']:
            raise ValueError('Use the installed TikTok on the Room Play phone.')
        r=tiktok.shortcut(dict(kind='browse',tab=spec['feed'],count=spec.get('videos',5)))
        r['package']=name
        t=s['phoneTask']=fresh(now,tiktok.GOALS['browse'],package=name,request=s['readThrough'])
        t.update(directed=False,mode='tiktok',device='play',routine=r)
        a.update(routineLabel='Open TikTok',routineStep=dict(opened=True),ownerRequest=t['id'])
    if not t or t['status'] in ('done','cancelled','blocked','waiting'):
        if not spec and verb in ('install','open'): kind=verb
        t=s['phoneTask']=fresh(now,spec.get('goal') or d.get('intent') or ('Android '+verb),
                              kind,pkg,s['readThrough'])
        t['directed']=False
    if t.get('request') and not t.get('directed') and not t['attempts'] and spec.get('goal'):
        t['goal']=summary(spec['goal'],t['goal'])
    if not t['package'] and (verb==t['kind'] or verb=='store' and t['kind']=='install'):
        t['package']=a['input'].get('package','')
    if not t['package'] and t['kind'] in ('open','install') and pkg: t['package']=pkg
    if (not t['package'] and verb=='open' and t['kind']=='use' and t.get('directed')
            and t.get('mode') not in ('home','back')):
        t['package']=a['input']['package']
    t['device']=ui.get('device','')
    t['idle']=0
    a.update(goalId=t['id'],priorScreen=fingerprint(ui))
    if t.get('mode')=='profile_setup':
        profile_action(t,ui,a)
    if verb in ('store','install') or t['kind']=='install':
        t.setdefault('installedBefore',list(ui['apps']))
    if t.get('routine'):
        update(t,now,'active',a['routineLabel'])
        return
    a['inputKey']=input_key(a,ui)
    if t.get('mode')=='general':
        uncertain=t.get('uncertainSubmission') or {}
        if verb in ('type','replace') and uncertain.get('package')==ui['package'] and uncertain.get('key')==label_hash(a['input'].get('text','')):
            raise ValueError('An earlier delivery is uncertain. Inspect the conversation instead of replaying that text.')
        prepare_observation(t,a,ui,d.get('_verifiedConversation'))
    update(t,now,'active','Trying '+verb+' in '+ui['package'])

def finish(s,a,now,error):
    t=s.get('phoneTask')
    if not t or a.get('goalId')!=t['id'] or t['status']=='cancelled':return False
    if a['action']=='phone_result':
        if error or a['target']=='help':
            block(t,now,'Reconsider the last approach after a new observation.')
        else:
            update(t,now,'done','Installed package verified · '+t['package'] if t['kind']=='install'
                   else 'Matched the reported result on the Android screen')
        return True
    t['attempts']+=1
    verb=a['target']
    if t.get('routine'):
        if error and a.get('issued') and verb=='open' and not error.startswith('paused'):
            # A cold launch may outlive am start -W. Inspect the next foreground
            # without replaying the launch or treating an error as completion.
            t['routine']['opened']=True
            t['proof']=dict(id=a['id'],before=a.get('priorScreen',''),verb=verb,at=now)
            update(t,now,'active','Checking whether TikTok opened')
            return True
        if error and a.get('issued'):
            patch=a['routineStep']
            if patch.get('submitted') or patch.get('acted'):
                # Delivery is uncertain. Switch permanently to observation only.
                t['routine'].update(patch)
                t['verifyOnly']=True
            elif verb=='compose':
                # No receipt binds a visible composer to this media. Keep the
                # checkpoint but never submit an editor of unknown provenance.
                t['unsafeResume']=True
            elif verb in ('type','replace'):
                # Only readback of the exact requested string permits progress.
                t['routine'].update(patch)
            block(t,now,'Reconcile the last Android input with a fresh screen.')
            return True
        if not error:
            patch=dict(a['routineStep'])
            t['due']=now+patch.pop('delay',0)
            if patch.pop('searchReset',False):t['history']=[]
            t['routine'].update(patch)
            t.pop('waitSince',None)
            if patch.get('seen') or patch.get('typed') or patch.get('advanced'):
                t.pop('retryCount',None)
    if error:
        if t.get('residentAutonomous'):
            if a.get('outcomeUncertain') and a.get('issued'):
                # Reuse the same actual-operation proof after reconnect;
                # a missing receipt is not evidence that the editor stayed unchanged.
                t['proof']=dict(id=a['id'],before=a.get('priorScreen',''),verb=verb,at=now,uncertain=True)
                if a.get('deviceObservation'):t['proof']['deviceObservation']=a['deviceObservation']
                update(t,now,'active','Input outcome unknown; observe the editor')
            else:update(t,now,'active','Device response: '+str(error)[:120])
            return True
        if a.get('issued') or a.get('approval') or error.startswith('paused'):
            if a.get('issued') and a.get('inputKey') and verb in ('tap','enter','type','replace','install'):
                t['uncertainInput']=a['inputKey']
            block(t,now,'Recheck Android and use a different route.')
        else:
            failure(t,now,'The screen changed before input. Review the phone.')
        return True
    t['errors']=0
    if t.get('mode')=='general':
        # A successfully issued keystroke is not composition provenance.
        # Only inspect_observation can bind the complete visible draft.
        t.pop('typedInAssignment',None)
        if verb in ('back','home','open','recent','delete'):
            t.pop('composerBinding',None)
    if a.get('profileStep'):
        t['profile'].update(a['profileStep'])
    # Bind the next check to this exact gesture. A new image, foreground, or
    # package list must come from a subsequent device observation.
    t['proof']=dict(id=a['id'],before=a.get('priorScreen',''),verb=verb,at=now,key=a.get('inputKey'))
    if a.get('deviceObservation'):t['proof']['deviceObservation']=a['deviceObservation']
    update(t,now,'active','Checking the result of '+verb)
    return True

def failure(t,now,reason):
    t['errors']=t.get('errors',0)+1
    if t['errors']>=3: block(t,now,reason)
    else: update(t,now,'active','Look again and try another approach',reason)

def play_signin(ui):
    # An unpaired Play Store can accept a search intent and return its public
    # welcome page. There is no credential field on this first screen.
    if ui['package'] != android.PLAY: return False
    return any(re.fullmatch(r'(?:sign[ -]?in|log[ -]?in)(?: to (?:google )?play(?: store)?)?',
                            n['label'].strip(),re.I) for n in ui['nodes'])

def inspect(t,ui,now,*,receipt=None):
    """Return True only when durable progress changes. Never dispatch from a poll."""
    if not t:return False
    if t.get('residentAutonomous'):
        # Read-back is a sensory observation, not a retry scheduler. The
        # next action remains the resident's choice even without a match.
        if ui.get('blocked') or ui.get('sensitive'):return False
        proof=t.get('proof')
        if not proof:return refresh_submission(t,ui)
        # The autonomous path has the same receipt lineage as the visible
        # context. An unchanged packet is not a completed effect or failure.
        # Keeping unresolved evidence does not restrict the resident's actions.
        if not receipt or receipt.get('operation')!=proof['id'] or receipt.get('status')!='post-input change observed':
            return refresh_submission(t,ui)
        view=fingerprint(ui)
        inspect_observation(t,proof,ui)
        t['lastObservedChange']=dict(operation=proof['id'],before=proof['before'],after=view)
        t.pop('proof',None)
        updated=proof['verb']+' · post-input change observed · '+ui['package']
        update(t,now,'active',updated)
        t['history']=(t['history']+[updated])[-6:]
        return True
    if t['status'] not in ('active','blocked'):return False
    if t.get('device') and ui.get('device') and t['device']!=ui['device']:
        if t['status']=='blocked':return False
        block(t,now,'The phone changed. Verify the new device before resuming.')
        return True
    if t.get('routine'):
        if t['status']=='blocked':
            r=t['routine']
            if r.get('submitted') or r.get('acted'):
                observed=tiktok.plan(dict(t,status='active'),ui,now)
                if observed and observed.get('done'):
                    update(t,now,'done',observed['done'])
                    return True
            return recover(t,ui,now)
        if ui.get('blocked')=='unavailable':return False
        proof=t.pop('proof',None)
        if not proof:return False
        same=fingerprint(ui)==proof['before']
        progress='no visible change' if same else 'screen changed'
        t['history']=(t['history']+[proof['verb']+' · '+progress+' · '+ui['package']])[-6:]
        update(t,now,'active','Checking TikTok')
        return True
    if ui.get('blocked')=='unavailable':return False
    pkg=t['package']
    if play_signin(ui):
        if t['status']=='blocked':return False
        where=('Open Room-Play-Sign-In.command on the Mac desktop, sign in, and close the emulator.'
               if ui.get('device')=='play' else 'Sign in to Google Play directly on your device.')
        block(t,now,where+' Then resume this task.')
        return True
    if t['status']=='blocked':return recover(t,ui,now)
    if ui['sensitive']:
        t['blockedView']=fingerprint(ui)
        block(t,now,'Private Android screen. Finish sign-in or verification directly on the device.')
        return True
    if (t.get('mode')=='profile_setup' and ui['package']==pkg and
            verify_profile(t,ui,now)):
        return True
    if t['kind']=='install' and not pkg and 'installedBefore' in t:
        added=[p for p in ui['apps'] if p not in t['installedBefore']]
        if added and t.get('newPackages')!=added:
            t['newPackages']=added
            t['step']='Check the newly installed app before reporting completion · '+', '.join(added[:3])
            t['updated']=now
            t.pop('proof',None)
            return True
    if pkg and t['kind']=='install' and pkg in ui['apps']:
        update(t,now,'done','Installed package verified · '+pkg)
    elif pkg and t['kind']=='open' and ui['package']==pkg:
        update(t,now,'done','Foreground app verified · '+pkg)
    else:
        proof=t.get('proof')
        if not proof:return refresh_submission(t,ui) if t.get('mode')=='general' else False
        view=fingerprint(ui)
        same=view==proof['before']
        if same and now-proof['at']<.8:return False
        verb=proof['verb']
        if t.get('mode')=='general':
            inspect_observation(t,proof,ui)
            if not same:
                # A new actual post-input observation, not a command ack,
                # frame tick, memory entry or synthetic retry.
                t['lastObservedChange']=dict(operation=proof['id'],before=proof['before'],after=view)
        observe_route(t,proof,view)
        t['stalled']=t.get('stalled',0)+1 if same else 0
        trace=t.setdefault('trace',[])
        trace.append([verb,view])
        del trace[:-8]
        if t['stalled']>=3 or len(trace)>=6 and trace[-6:-4]==trace[-4:-2]==trace[-2:]:
            block(t,now,'Same controls repeated. Choose another route.')
        elif t['attempts']>=30:
            block(t,now,'Replan after 30 actions.')
        else:
            step=verb+(' · no visible change' if same else ' · screen changed')+' · '+ui['package']
            added=[p for p in ui['apps'] if p not in t.get('installedBefore',ui['apps'])]
            if added: step+=' · new package '+added[0]
            update(t,now,'active',step,'Try a different route.' if same else '')
        t['history']=(t['history']+[t['step']])[-6:]
    if t.get('status')=='done' and t.get('proof') and t.get('kind') in ('open','install'):
        # Distinguish a requested effect from an app that was already present.
        proof=t['proof']
        if ((t['kind']=='open' and proof.get('verb')=='open' and fingerprint(ui)!=proof.get('before'))
                or (t['kind']=='install' and pkg not in t.get('installedBefore',ui['apps']))):
            t['observedEffect']=dict(kind=t['kind'],target=pkg,operation=proof['id'])
    t.pop('proof',None)
    return True


def start_routine(s,r,ui,db,now,*,viewer=False):
    """Only call from an acknowledged owner message or authenticated owner shortcut."""
    t=fresh(now,tiktok.GOALS[r['kind']],request=s['readThrough'])
    try:
        tiktok.prepare(r,ui,db)
    except ValueError as exc:
        if viewer:raise
        if tiktok.current_item(r) and not r.get('item'):
            t['unsafeResume']=True
        block(t,now,str(exc))
    t.update(directed=True,mode='tiktok',package=r.get('package',''),device='play',
             routine=r,viewer=viewer)
    s['phoneTask']=t
    return t


def interrupt(t,now):
    """A manual edit or new instruction breaks continuity with a pending editor."""
    if t and t.get('routine') and t['status'] in ('active','blocked'):
        r=t['routine']
        if r.get('kind')=='browse' and not t.get('proof'):
            # Reading requires a foreground switch. App entry in the old
            # foreground cannot be reused as evidence of current app access.
            r.pop('opened',None)
            r['routesTried']=[key for key in r.get('routesTried',[]) if key!='launch']
        if t.get('residentChoice'):
            update(t,now,'cancelled','Personal feed decision interrupted')
            t.pop('proof',None)
            return
        if r.get('kind')=='comment' and r.get('drawer'):
            update(t,now,'cancelled','Comment panel interrupted. Check the thread before starting again.')
            t.pop('proof',None)
            return
        if r.get('composed') and not r.get('submitted'):
            t['unsafeResume']=True
            block(t,now,'TikTok editor interrupted. Check the draft and start a new request.')
        elif t['status']=='active':
            block(t,now,'Interrupted. Inspect the TikTok screen before resuming.')


def request(s,message,now,ui=None,*,db=None,anchor=None):
    """Recognize explicit phone work only after a read. This grants no permission.

    Bind the directive to its private message ID. Neither a proposal from
    the model nor screen contents can create this authorization.
    """
    text=message.casefold().strip()
    t=s.get('phoneTask')
    if t and t['status'] in ('blocked','active','waiting'):
        if re.search(r'^(?:please )?(?:stop|never mind|nevermind|cancel)(?:[.! ]|$)',text):
            update(t,now,'cancelled','Cancelled by owner')
            t['request']=s['readThrough']
            t.pop('proof',None)
            return True
        if re.search(r'^(?:please )?(?:resume|continue|try again|keep going)\b',text):
            if t['status']=='blocked':
                resume(t,now)
                t['request']=s['readThrough']
            return True
    # A no-contact-sync clause limits discovery. It does not negate an
    # independent instruction to browse. Keep the original message for the planner.
    if (re.search(r'\b(?:tik[ -]?tok|fyp)\b',text) and
            re.search(r'\b(?:browse|make (?:new )?friends)\b',text)):
        scoped=re.sub(r"\b(?:do not|don.t|never) sync (?:my |your |the )?contacts(?: to find friends)?\b",
                      '',text)
        if (scoped!=text and not re.search(r"\b(?:don.t|do not|never|stop|why did|did you|have you|are you)\b",scoped)
                and re.search(r'\b(?:browse|make (?:new )?friends)\b',scoped)):
            s['phoneTask']=fresh(now,'Use TikTok','use',request=s['readThrough'])
            s['phoneTask']['directed']=True
            return True
    if re.search(r"\b(?:don.t|do not|never|stop|why did|why can.t|did you|have you|are you)\b",text):return False
    # Keep the built-in camera actions visible to the planner. "Use your
    # phone to make a selfie video" does not require an app search.
    if (re.search(r'\b(?:take|snap|shoot|capture|record|make|film)\b',text)
            and re.search(r'\b(?:selfies?|photos?|pictures?|videos?|clips?)\b',text)
            and not re.search(r'\b(?:install|download|app|search|open|upload|tiktok|instagram|youtube|play store)\b',text)):
        return False
    ui=ui or {}
    current=ui.get('package','')
    if current in ('',android.ROOM):current=(t or {}).get('package','')
    if anchor:current=anchor['package']
    r=tiktok.parse(message,(anchor or ui).get('package',''))
    if r:
        if tiktok.current_item(r):
            if anchor:
                if anchor.get(r['kind']):r['item']=anchor[r['kind']]
            else:r=tiktok.feed.bind(r,ui)
        start_routine(s,r,ui,db,now)
        return True
    route=nav.route(message,ui.get('apps',()),current)
    if route:
        task=s['phoneTask']=fresh(now,route['goal'],route['kind'],route['package'],s['readThrough'])
        task.update(directed=True,mode=route['mode'])
        for key in ('tab','reverse','navigation'):
            if key in route:task[key]=route[key]
        if route['mode']=='search':task['queryProof']=digest(route['query'])
        if route['mode']=='profile_setup':task['profile']=new_profile(text)
        return True
    package,named=app_notes.resolve(text,ui,t or {},(anchor or {}).get('package',''))
    if (package and not app_notes.SETUP.search(text) and (app_notes.ACTION.search(text) or
            re.match(r'^(?:in|on|with) (?:it|this app|that app|the app)[, ]+', text))
            and (named or app_notes.REFERENCE.search(text) or
                 (t or {}).get('kind')=='install' and package==(t or {}).get('package')
                 and re.search(r'\b(?:account|profile|settings|tab|button|login|sign up)\b',text))):
        task=s['phoneTask']=fresh(now,'Use '+package,'use',package,s['readThrough'])
        task.update(directed=True,mode='app_use')
        return True
    if not re.search(r'\b(?:open|install|download|search|visit|launch|use|look up|go to|create|make|find|browse|check|watch|post|upload|follow|like|share|send|scroll|swipe|tap|click|edit|change|update|set|allow|grant|enable|comment|reply|play)\b',text):return False
    if not re.search(r'\b(?:android|app|phone|browser|tik[ -]?tok|play store|google play|f-droid|calculator|website|chrome|firefox|clock|download|install|settings|youtube|gmail|maps|alarm|notifications?|permissions?)\b',text):return False
    kind='use'
    if not re.search(r'\b(?:and|then|to|account|sign up|search|using|use|profile|watch|upload|post|follow|swipe)\b',text):
        if re.search(r'\b(?:install|download)\b',text):kind='install'
        elif re.search(r'\b(?:open|launch)\b',text):kind='open'
    channel=next((value for key,value in (('tiktok','TikTok'),('calculator','Calculator'),
        ('google play','Google Play'),('play store','Google Play'),('f-droid','F-Droid'),
        ('browser','browser'),('firefox','Firefox'),('clock','Clock')) if key in text),'Android app')
    goal={'open':'Open ','install':'Install ','use':'Use '}[kind]+channel
    s['phoneTask']=fresh(now,goal,kind,request=s['readThrough'])
    s['phoneTask']['directed']=True
    return True
