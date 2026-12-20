"""Durable phone objectives. An Android receipt is evidence of input, not of a result."""
import hashlib
import json
import re
import uuid

import phone_control as android
from vault import _clean

TASK_SCHEMA = {'type':'object','additionalProperties':False,'properties':{
    'goal':{'type':'string'}, 'kind':{'type':'string','enum':['open','install','use']},
    'package':{'type':'string'}, 'evidence':{'type':'string'}}}
GUIDE = """
Use task.goal to describe the whole phone objective in a few words on the first phone action.
Use task.kind "open" or "install" ONLY if that alone would satisfy the request, and task.package
for its exact Android package when known. Otherwise use "use". Keep the goal through interruptions.
Example {"action":"phone","target":"store","input":{"text":"Maps"},"task":{"goal":"Install Maps","kind":"install"},"intent":"Search Play","text":""}.
For Play use store with input.text for an app name or input.package for a listing. Check the title
and developer. Only request a free installation. Never buy anything or grant your own permissions.
A tap or opening a listing proves neither installation nor account creation. Observe the next screen.
If you searched Play by app name for an installation and a new package appeared, verify its listing now shows Open or launch that app. Then use phone_result complete with task.package set to its exact package.
Installed apps and the foreground are verified automatically when package is known. On a general
task use phone_result with target complete and task.evidence set to an exact short label from the
current screen proving the requested result. Use phone_result with target help if sign-in, unsupported
apps, payment, verification or an unclear state requires your owner's help. Explain what is missing once.
If the goal is blocked or waiting, do something else. Do not redo an issued action or invent success.
"""
def summary(value,default='Use Android'):
    try: return _clean(value,96)
    except ValueError: return default

def fingerprint(ui):
    # Ignore clocks, animation and transient counters. Never store the actual screen.
    rows=[(re.sub(r'\b\d{1,2}:\d{2}\b','',n['label']),n['editable'],n['focused'])
          for n in ui.get('nodes',[]) if n.get('y',100)>32]
    return hashlib.sha256(json.dumps([ui.get('device'),ui['package'],rows,ui.get('sensitive')]).encode()).hexdigest()[:24]

def fresh(now,goal,kind='use',package='',request=0):
    return dict(id=uuid.uuid4().hex,goal=summary(goal),status='active',step='Inspect the phone',reason='',
                updated=now,attempts=0,kind=kind,package=package,history=[],request=request)

def update(t,now,status,step,reason=''):
    t.update(updated=now,status=status,step=step,reason=reason)

def block(t,now,reason):
    update(t,now,'blocked','Paused for help',reason)
    t.pop('proof',None)

def resume(t,now):
    for k in ['proof','blockedView','device','errors','idle','stalled','trace','lastInput']:
        t.pop(k,None)
    update(t,now,'active','Inspect the current screen before continuing')
    t['attempts']=0

def public(t):
    if not t: return None
    return {k:t[k] for k in ('id','goal','status','step','reason','updated','attempts','kind','package')}

def learn(t,vault,now):
    if not t: return
    text=t['status'].capitalize()+'. '+t['step']+'. '+t['reason']
    note=vault.project('Android · '+t['goal'][:80],text.strip(),now)
    if t['status'] in ('done','blocked'):
        vault.episode('Phone outcome',t['goal']+'. '+text.strip(),now,[note] if note else [])

def valid_result(t,d,ui):
    if d.get('target')=='help': return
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
    if (not ui or ui['sensitive'] or ui['package']==android.ROOM or not t['attempts'] or t.get('proof')
            or not isinstance(evidence,str) or not 1<=len(evidence.strip())<=90
            or not any(n['label'].casefold()==evidence.strip().casefold() for n in ui['nodes'])):
        raise ValueError('A result needs a currently visible matching label, or choose help')

def begin(s,d,a,ui,now):
    t=s.get('phoneTask')
    if a['action']=='phone_result':
        valid_result(t,d,ui)
        if d['target']=='complete' and t['kind']=='install':
            t['package']=d['task']['package']
        a['goalId']=t['id']
        return
    if a['action']!='phone': return
    spec=d.get('task') if isinstance(d.get('task'),dict) else {}
    kind=spec.get('kind','use')
    if kind not in ('install','open','use'): kind='use'
    verb=a['target']
    pkg=spec.get('package') or ''
    if not isinstance(pkg,str) or not android.PACKAGE.fullmatch(pkg) or len(pkg)>180: pkg=''
    if not t or t['status'] in ('done','cancelled','blocked','waiting'):
        if not spec and verb in ('install','open'): kind=verb
        t=s['phoneTask']=fresh(now,spec.get('goal') or d.get('intent') or ('Android '+verb),
                              kind,pkg,s['readThrough'])
    if t.get('request') and not t['attempts'] and spec.get('goal'):
        t['goal']=summary(spec['goal'],t['goal'])
    if not t['package'] and (verb==t['kind'] or verb=='store' and t['kind']=='install'):
        t['package']=a['input'].get('package','')
    if not t['package'] and t['kind'] in ('open','install') and pkg: t['package']=pkg
    t['device']=ui.get('device','')
    t['idle']=0
    a.update(goalId=t['id'],priorScreen=fingerprint(ui))
    if verb in ('store','install') or t['kind']=='install':
        t.setdefault('installedBefore',list(ui['apps']))
    if a.get('approval'):
        update(t,now,'waiting','Review the pending action','Open Android to approve or decline.')
    else: update(t,now,'active','Trying '+verb+' in '+ui['package'])

def finish(s,a,now,error):
    t=s.get('phoneTask')
    if not t or a.get('goalId')!=t['id'] or t['status']=='cancelled':return False
    if a['action']=='phone_result':
        if error or a['target']=='help':
            block(t,now,'Review the Android screen, then resume or cancel.')
        else:
            update(t,now,'done','Installed package verified · '+t['package'] if t['kind']=='install'
                   else 'Matched the reported result on the Android screen')
        return True
    if a.get('parked'):return True
    t['attempts']+=1
    verb=a['target']
    if error:
        if a.get('issued') or a.get('approval') or error.startswith('paused'):
            block(t,now,'Action declined or interrupted. Inspect the phone before retrying.')
        else:
            failure(t,now,'The screen changed before input. Review the phone.')
        return True
    t['errors']=0
    # Bind the next check to this exact gesture. A new image, foreground, or
    # package list must come from a subsequent device observation.
    t['proof']=dict(id=a['id'],before=a.get('priorScreen',''),verb=verb,at=now)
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

def inspect(t,ui,now):
    """Return True only when durable progress changes. Never dispatch from a poll."""
    if not t or t['status'] not in ('active','blocked'):return False
    if t.get('device') and ui.get('device') and t['device']!=ui['device']:
        if t['status']=='blocked':return False
        block(t,now,'The phone changed. Verify the new device before resuming.')
        return True
    if ui.get('blocked')=='unavailable':return False
    pkg=t['package']
    if play_signin(ui):
        if t['status']=='blocked':return False
        where=('Open Room-Play-Sign-In.command on the Mac desktop, sign in, and close the emulator.'
               if ui.get('device')=='play' else 'Sign in to Google Play directly on your device.')
        block(t,now,where+' Then resume this task.')
        return True
    if t['status']=='blocked':
        if (not t.get('blockedView') or ui['sensitive'] or ui['package']==android.ROOM
                or fingerprint(ui)==t['blockedView']):return False
        resume(t,now)
        t['device']=ui.get('device','')
        return True
    if ui['sensitive']:
        t['blockedView']=fingerprint(ui)
        block(t,now,'Private Android screen. Finish sign-in or verification directly on the device.')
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
        if not proof:return False
        view=fingerprint(ui)
        same=view==proof['before']
        if same and now-proof['at']<.8:return False
        verb=proof['verb']
        t['stalled']=t.get('stalled',0)+1 if same else 0
        trace=t.setdefault('trace',[])
        trace.append([verb,view])
        del trace[:-8]
        if t['stalled']>=3 or len(trace)>=6 and trace[-6:-4]==trace[-4:-2]==trace[-2:]:
            block(t,now,'Repeated actions made no progress. Inspect Android before resuming.')
        elif t['attempts']>=30:
            block(t,now,'The goal is still unfinished after 30 actions. Check the current step.')
        else:
            step=verb+(' · no visible change' if same else ' · screen changed')+' · '+ui['package']
            added=[p for p in ui['apps'] if p not in t.get('installedBefore',ui['apps'])]
            if added: step+=' · new package '+added[0]
            update(t,now,'active',step,'Try a different control or ask for help.' if same else '')
        t['history']=(t['history']+[t['step']])[-6:]
    t.pop('proof',None)
    return True


def request(s,message,now):
    """Recognize explicit phone work only after a read. This grants no permission.

    Initial routing gives the planner a chance to act before sending an ungrounded
    reply. The model still chooses a single validated action, including asking
    for help. Reuse the existing private message via its ID, never a transcript.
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
            if t['status']=='blocked':resume(t,now)
            return True
    if re.search(r"\b(?:don.t|do not|never|stop|why did|why can.t|did you|have you|are you)\b",text):return False
    # Keep the built-in camera actions visible to the planner. "Use your
    # phone to make a selfie video" does not require an app search.
    if (re.search(r'\b(?:take|snap|shoot|capture|record|make|film)\b',text)
            and re.search(r'\b(?:selfies?|photos?|pictures?|videos?|clips?)\b',text)
            and not re.search(r'\b(?:install|download|app|search|open|upload|tiktok|instagram|youtube|play store)\b',text)):
        return False
    if not re.search(r'\b(?:open|install|download|search|visit|launch|use|look up|go to|create|make|find|browse|check)\b',text):return False
    if not re.search(r'\b(?:android|app|phone|browser|tiktok|play store|google play|f-droid|calculator|website|chrome|firefox|clock app|download|install)\b',text):return False
    kind='use'
    if not re.search(r'\b(?:and|then|account|sign up|search|using|use)\b',text):
        if re.search(r'\b(?:install|download)\b',text):kind='install'
        elif re.search(r'\b(?:open|launch)\b',text):kind='open'
    channel=next((value for key,value in (('tiktok','TikTok'),('calculator','Calculator'),
        ('google play','Google Play'),('play store','Google Play'),('f-droid','F-Droid'),
        ('browser','browser'),('firefox','Firefox'),('clock','Clock')) if key in text),'Android app')
    goal={'open':'Open ','install':'Install ','use':'Use '}[kind]+channel
    s['phoneTask']=fresh(now,goal,kind,request=s['readThrough'])
    return True
