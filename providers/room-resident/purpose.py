"""Private working memory. Owner receipts identify goals; actions never confer authority."""
import re

GUIDE = """
Your ongoing personal aim is to make real friends through shared interests. Take initiative
and use what you learn about people. Seek mutual interest, not a tally. A like or a sent
comment is not friendship. Give the current owner request priority. Use remainingGoal for what remains when the schema asks for it. Treat purpose.instructions
as one assignment, newest corrections first in priority. A reply, opening an app, or a
draft is not completion. Compare actual outcomes with every requested part. Decide the next
useful step yourself. If one approach stalls, change approach while keeping the goal.
If you are asked to decide, use your own judgment instead of asking the same question.
Respect stops, limits, private information and others' boundaries. Do not invent results.
When free, return to your interests and relationships. Never use a past task as permission.
"""
SOCIAL = re.compile(r'\b(?:mak(?:e|ing)|meet(?:ing)?|find(?:ing)?) (?:some |more |new )*friends\b',re.I)
STOP = re.compile(r"^(?:please )?(?:stop|cancel|forget it|never ?mind|leave it|quit|pause)\b",re.I)
CONTINUE = re.compile(r"^(?:please )?(?:you (?:decide|choose|pick)|up to you|your (?:choice|call)|"
                      r"keep going|carry on|go ahead|continue|try again|resume|use your (?:judgment|judgement))\b",re.I)
DETAIL = re.compile(r"^(?:and |also |then |please )*(?:comment on their|follow them|like their|"
                    r"focus on|look for|tell them|only (?:like|follow|comment)|when you comment)\b",re.I)


ROOM = re.compile(
    r"^(?:(?:please|now|then|next|can you|could you|would you|i want you to)[, ]+)*"
    r"(?:take|snap|shoot|capture|record|film|practice|dance|do|wear|change|put on|try on|"
    r"apply|pose|stand|sit|walk|move|turn|adjust|pick up|show|make|use|set)\b"
    r".*?\b(?:selfie|photo|picture|video|ring light|outfit|makeup|make up|hair|dance|routine|"
    r"pose|gymnastics|yoga|clothes|top|pants|dress|room|mirror|vanity|bed|lamp|rug|lights?)\b",re.I)


def room_request(text):
    return bool(ROOM.search(text) and not re.search(
        r"\b(?:tik[ -]?tok|post|upload|publish|app|install|search|follow|comment|don't|do not|never)\b",text,re.I))


def interrupt(s,ident,body,now):
    """Retire the previous objective without replaying any gesture from it."""
    t=s.get('phoneTask') or {}
    if (not room_request(body) or t.get('viewer') or t.get('status') not in ('active','blocked','waiting')
            or t.get('request',0)>=ident):return False
    t.update(status='cancelled',updated=now,step='Superseded by a newer Room request')
    t.pop('proof',None)
    s['intent']='Attend to the latest Room request'
    return True


def correction(text):
    return bool(re.search(r"\b(?:supposed to|i (?:asked|told|meant|said)|you forgot|you missed|"
                          r"you were meant to|still haven't|that was wrong)\b",text,re.I)
                and not re.search(r"\b(?:stop|cancel|pause|quit|forget|don't|do not|never)\b",text,re.I))


def aside(text):
    return bool(re.match(r"^(?:why (?:did|are|have)|what (?:are|did|happened)|how (?:is|are|did)|"
                         r"are you (?:still|done)|did you|have you|thanks|okay|thank you|good job)\b",text,re.I)
                and not re.search(r"\b(?:stop|cancel|instead|pause|quit|don't|do not|never|forget)\b",text,re.I))


def read(s, ident, body):
    text=' '.join(body.split())
    old=s.get('purpose') or {}
    if old and aside(text):return
    if STOP.search(text):
        s['purpose']=None
        return
    social=bool(SOCIAL.search(text) and re.search(r'\btik[ -]?tok\b',text,re.I)
                and not re.search(r"\b(?:don't|don’t|never|not|stop|avoid|quit|cancel)\b",text,re.I)
                and not text.endswith('?'))
    if old and (correction(text) or CONTINUE.search(text) or old['social'] and (social or DETAIL.search(text))):
        old['ids']=[old['ids'][0],*(old['ids'][1:]+[ident])[-6:]]
        return
    if CONTINUE.search(text):
        s['purpose']=None
        return
    if not social and (text.endswith('?') and not re.match(r'(?i)(?:please |can you |will you |would you |could you )',text)
                       or re.fullmatch(r'(?i)(?:thanks|ok|okay|thank you|good job)[.! ]*',text)):
        s['purpose']=None
        return
    s['purpose']=dict(ids=[ident],social=social,verified={},reviews=0,events=[],unchanged=0)
    if room_request(text):
        s['purpose']['room']=True
        if re.search(r'\bselfie\b',text,re.I):
            s['purpose']['selfie']=True
            s['purpose']['lit']=bool(re.search(r'\b(?:with|using) (?:the |your |a )?ring light',text,re.I))


def captured(w,row):
    """A rear image or unlit shot does not meet a lit selfie request."""
    if not re.search(r'\bselfie\b',row[1],re.I):
        return bool(w.db.execute('SELECT 1 FROM renders WHERE created>=?',(row[2],)).fetchone())
    lit=bool(re.search(r'\b(?:with|using) (?:the |your |a )?ring light',row[1],re.I))
    return bool(w.db.execute("""SELECT 1 FROM renders WHERE created>=? AND json_valid(recipe)
                    AND json_extract(recipe,'$.kind')='photo' AND json_extract(recipe,'$.lens')='front'
                    AND (?=0 OR (json_extract(recipe,'$.state.ringLight.on')=1
                    AND json_extract(recipe,'$.state.ringLight.brightness')>0))""",(row[2],lit)).fetchone())


def restore(w):
    """Recover only an unfinished, receipt-bound task on the first upgrade."""
    s=w.s
    if 'reviewedCorrections' not in s and not s['activity']:
        s['reviewedCorrections']=True
        g=s.get('purpose') or {}
        if not g.get('social') and not g.get('room') and (s.get('phoneTask') or {}).get('status') not in ('active','blocked','waiting'):
            rows=w.db.execute("""SELECT id,body,stamp FROM messages WHERE sender='owner'
                       AND id<=? ORDER BY id DESC LIMIT 6""",(s['readThrough'],)).fetchall()
            # Only cross questions and corrections, never a stop or another assignment.
            for index,row in enumerate(rows):
                if aside(row[1]) or correction(row[1]):continue
                if (index and room_request(row[1]) and re.search(r'\bselfie\b',row[1],re.I)
                        and 0<=s['time']-row[2]<3600 and not captured(w,row)):
                    read(s,row[0],row[1])
                    for ident,body,_ in reversed(rows[:index]):read(s,ident,body)
                break
    if not s.get('purpose') and not s['activity']:
        task=s.get('phoneTask') or {}
        if task.get('status') in ('active','blocked') and not task.get('viewer'):
            last=w.db.execute("SELECT id,body,stamp FROM messages WHERE sender='owner' AND id<=? ORDER BY id DESC LIMIT 1",
                              (s['readThrough'],)).fetchone()
            if last and task.get('request',0)<last[0] and room_request(last[1]):
                if interrupt(s,last[0],last[1],s['time']):
                    if not captured(w,last):
                        read(s,last[0],last[1])
                    return
    if 'purpose' in s:return
    s['purpose']=None
    task=s.get('phoneTask') or {}
    if (task.get('status') not in ('active','blocked') or task.get('viewer')
            or task.get('routine') or not task.get('request')):return
    rows=w.db.execute("""SELECT id,body FROM messages WHERE sender='owner' AND id<=?
                         ORDER BY id DESC LIMIT 7""",(s['readThrough'],)).fetchall()
    trial={}
    for ident,body in reversed(rows):read(trial,ident,body)
    goal=trial.get('purpose')
    if goal and goal['social'] and task['request'] in goal['ids']:
        s['purpose']=goal
        if task.get('retryCount'):
            goal['events'].append('Earlier approach stalled. Leave unverified drafts unsent and try another clip.')
        # Do not mutate an in-flight gesture or import its text as a new instruction.
        goal['reconcile']=True


def update_phone(s,task,now):
    goal=s.get('purpose')
    if not goal or not goal['social'] or not task or task.get('viewer') or task.get('routine'):return
    if task.get('request') not in goal['ids'] or task.get('status') not in ('active','blocked'):return
    if task.get('proof') or s.get('activity') or not goal.get('reconcile'):return
    del goal['reconcile']
    task.update(status='active',updated=now,step='Reassess the screen and continue making friends',
                mode='friendship',goal='Make friends on TikTok through shared interests',directed=True)
    return True


def context(w):
    g=w.s.get('purpose')
    if not g:return None
    rows=w.db.execute("SELECT id,body FROM messages WHERE sender='owner' AND id IN ("+
                      ','.join('?' for _ in g['ids'])+") ORDER BY id",g['ids']).fetchall()
    if not rows:return None
    out=dict(instructions=[r[1] for r in rows],recentOutcomes=g['events'][-5:],
             turnsWithoutProgress=g['unchanged'])
    if g.get('room'):out['priority']='Use room actions. The previous Android job has ended.'
    if g.get('selfie'):
        out['needed']='A confirmed front photo'+(' with the ring light lit' if g['lit'] else '')
        light=w.s.get('ringLight') or {}
        out['lightReady']=bool(light.get('on') and light.get('brightness'))
    if g.get('rejectedCount',0)>=2:out['avoid']=g['rejectedAction']
    if g.get('next'):out['remainingEstimate']=g['next']
    if g['social']:
        out.update(aim='Find people with shared interests and build genuine friendships',
                   clipsConsidered=g['reviews'],verified=dict(g['verified']),
                   considerNext=[k for k in ('like','follow','comment') if not g['verified'].get(k)])
    if g['unchanged']>=2:out['rethink']='This tactic is not working. Choose a different route or person.'
    return out


def record(s,event,progress=False):
    g=s.get('purpose')
    if not g:return
    if progress:
        g['evidence']=True
        g.pop('rejectedCount',None)
    g['unchanged']=0 if progress else g['unchanged']+1
    g['events']=(g['events']+[event[:130]])[-6:]


def outcome(s,kind,verified):
    g=s.get('purpose')
    if not g or not g['social']:return
    if verified:g['verified'][kind]=g['verified'].get(kind,0)+1
    record(s,kind+(' verified' if verified else ' unconfirmed; do not repeat on this clip'),verified)


def rejected(s,decision):
    g=s['purpose']
    action=decision.get('action')
    if not isinstance(action,str) or not re.fullmatch('[a-z_]{1,30}',action):return
    g['rejectedCount']=1+(g.get('rejectedCount',0) if action==g.get('rejectedAction') else 0)
    g['rejectedAction']=action
    record(s,action+' rejected, no change. Recheck available tools.')


def reflect(s,decision):
    """One short outstanding result, never an instruction or proof of completion."""
    g=s.get('purpose')
    if not g:return
    g.pop('rejectedCount',None)
    text=decision.get('remainingGoal')
    if not isinstance(text,str):return
    text=' '.join(text.split())
    if text and len(text)<=180 and not re.search(r'@|://|\d{4}|password|credential|token',text,re.I):
        g['next']=text
    elif not text and not g['social'] and not g.get('selfie') and g.get('evidence'):
        s['purpose']=None


def observe_phone(s,t):
    g=s.get('purpose')
    if not g or not t or t.get('request') not in g['ids']:return
    if t['status']=='done':
        if not g['social']:
            s['purpose']=None
        return
    if t['status']=='blocked' or t.get('stalled'):
        record(s,'No progress: '+t.get('step',''))


def resolve_settings(s,d):
    """Resolve an omitted optional power field only for an explicit lighting goal."""
    if (d.get('action')!='ring_light' or d.get('target')!='set'
            or not (s.get('purpose') or {}).get('lit')):return d
    light=s.get('ringLight') or {}
    # 'set' changes parameters only. Optional placement fields belong to
    # 'move'; a decoder emitting them must not move the light or lose power.
    result={k:v for k,v in d.items() if k not in ('support','x','z')}
    result.setdefault('on',True)
    if not light.get('brightness'):result.setdefault('brightness',65)
    if not result['on'] or result.get('brightness',1)==0:
        raise ValueError('The requested light must be on for this shot')
    if all(light.get(key)==result.get(key,light.get(key)) for key in
           ('on','brightness','height','pan','tilt','kelvin')):
        raise ValueError('Lighting already matches. Check the front camera instead.')
    return result
