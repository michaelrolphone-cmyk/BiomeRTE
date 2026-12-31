"""Count retained model proposals and independent journal facts without replaying an action.

Reprojects the new comparison fields over the existing, already selected wire
data. This cannot reconstruct omitted inputs, model output or counterfactual
behavior. Never export message text, image data, credentials or reasoning.
"""
import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3

import phone_control
from resident_decision_state import link_visible_speech, relate, source_mentions
from resident_wire_compact import expand


def decode(value):
    try:
        if isinstance(value,bytes) and value.startswith(b'\x1f\x8b'):
            value = gzip.decompress(value)
        data = json.loads(value)
        return data if isinstance(data,dict) else {}
    except (ValueError,TypeError):
        return {}


def observation(request):
    for message in request.get('messages') or []:
        parts=message['content']
        if isinstance(parts,str):
            parts=[{'text':parts}]
        ctx=decode(parts[0].get('text')) if parts else {}
        if 'android' in ctx or 'novaGoal' in ctx:
            return expand(ctx),parts
    return {},[]


def audit(db, first, last):
    active=Counter()
    rooms=Counter()
    exposures=Counter()
    traces=Counter()
    summaries=Counter()
    source=hashlib.sha256()
    periods=[]
    native=Counter()
    for mid,ts,raw,reply in db.execute(
            "SELECT id,started,request,response FROM model_calls WHERE kind='resident_decision' AND id BETWEEN ? AND ? ORDER BY id",
            (first,last)):
        source.update(hashlib.sha256(raw if isinstance(raw,bytes) else raw.encode()).digest())
        periods.append((mid,ts))
        req,resp=decode(raw),decode(reply)
        ctx,parts=observation(req)
        ui=ctx.get('android') or {}
        package=ui.get('package')
        msg=((resp.get('choices') or [{}])[0].get('message') or {})
        choice=decode(msg.get('content'))
        op=choice.get('operation') or {}
        action=op.get('action') if isinstance(op,dict) else None
        active[str(package)]+=1
        receipt=resp.get('nativePrediction') or {}
        if receipt:
            matched=(receipt.get('transport')=='lmstudio-sdk' and
                     receipt.get('appliedReasoningBudget')==req.get('thinking_budget_tokens') and
                     receipt.get('appliedOutputLimit')==req.get('max_tokens'))
            native[str((ctx.get('thinkingDepth'),package,matched))]+=1
        if package!=phone_control.ROOM:
            continue
        rooms[str(action)]+=1
        exposures['yielded']+=int((ctx.get('novaGoal') or {}).get('state')=='yielded')
        exposures['Android image']+=int(any('Android screen' in part.get('text','')
            and i+1<len(parts) and parts[i+1].get('type')=='image_url' for i,part in enumerate(parts)))
        quotes=ctx.get('reportedRoomSpeech') or []
        matches=(ctx.get('roomScreenEvidence') or {}).get('matches') or []
        exposures['matched resident']+=int(any(row.get('author')=='resident' for region in matches
            for row in region['matchingRoomMessages']))
        exposures['quotes']+=len(quotes)
        if quotes:
            linked={i for key in ('incomingMessages','conversation','inputEvents','ownerInputHistory','roomTurnMessages')
                    for m in ctx.get(key) or [] if isinstance(m,dict) and m.get('from') in ('owner','coach')
                    for i in m.get('replyToMessageIds') or []}
            link_visible_speech(ctx,linked)
            exposures['visible quote linked']+=sum('displayedAt' in r for r in quotes)
        exposures['app labels']+=int(bool(ui.get('appIdentities')))
        prior=(ctx.get('decisionEvidence') or {}).get('android') or {}
        exposures['existing comparison']+=int(bool(prior.get('goalComparison')))
        source_mentions(ctx,[m for m in req['messages'] if m.get('role')=='user' and isinstance(m['content'],str)])
        phone=(relate(ctx).get('decisionEvidence') or {}).get('android') or {}
        comp=phone.get('goalComparison') or {}
        exposures['comparison on retained inputs']+=int(bool(comp))
        exposures['other app mentioned or requested']+=int('not focused' in (comp.get('focusComparison') or {}).values())
        exposures['open available']+=int('open' in comp.get('availableToSenseNova',[]))
    if not periods:
        raise ValueError('No retained decisions in this interval')
    start,end=periods[0][1],periods[-1][1]
    groups=Counter()
    for (value,) in db.execute("SELECT body FROM resident_experience_events WHERE json_extract(body,'$.at') BETWEEN ? AND ?", (start,end)):
        row=decode(value)
        if row.get('source')=='resident SenseNova' or row.get('kind')=='physical selection':
            traces[str((row.get('kind'),row.get('status'),row.get('executed')))]+=1
            if row.get('target')=='tap' and row.get('executed') is False:
                groups[(row.get('goalId'),row.get('goalRevision'),row.get('observationSource'),row.get('observation'))]+=1
        if row.get('kind')=='device observation' and row.get('operation'):
            summaries[str(((row.get('before') or {}).get('package'),(row.get('after') or {}).get('package')))]+=1
    return dict(interval=[periods[0],periods[-1]],calls=len(periods),requestChain=source.hexdigest(),
                foreground=active,nativeBudgetMatch=native,roomProposals=rooms,roomInput=exposures,
                motorJournal=traces,rejectedTapGroups=[(key[2],n) for key,n in groups.most_common(10)],
                linkedPackagePairs=summaries)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('db',type=Path)
    parser.add_argument('first',type=int)
    parser.add_argument('last',type=int)
    args=parser.parse_args()
    with sqlite3.connect(args.db.resolve().as_uri()+'?mode=ro',uri=True) as conn:
        conn.execute('BEGIN')
        print(json.dumps(audit(conn,args.first,args.last)))
