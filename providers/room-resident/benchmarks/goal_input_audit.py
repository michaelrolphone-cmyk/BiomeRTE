"""Audit the six frozen application cases at the waking wire, before native admission.

Run this same file from each source tree's providers/room-resident directory with
PYTHONHASHSEED=0 PYTHONPATH=. and save stdout. Pass --compare BEFORE AFTER to
check pairing and total the measurements. No inference or model-driven action.
"""
import argparse
import base64
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

if __package__:
    from . import independent_goals as cases
else:
    import independent_goals as cases
from benchmarks.grounding_replay import observation
import brain
import quinn_config
import resident_prompt
import thought_budget


def audit(case, config=None):
    config = config or quinn_config.default()
    lane = next(l for l in config['lanes'] if l['id'] == 'critical')
    with cases.session('independent-' + case) as s:
        board, setup, bundle = cases.prepare(s, case, config, lane)
        before = board.readback()
        obs = bundle['observation']
        source = deepcopy(obs['android'])
        messages = list(s.world.db.execute('SELECT id,sender,body FROM messages ORDER BY id'))
        mid, speech = next((i, body) for i, who, body in messages if who == 'resident')
        settings = dict(model=config['model'], slot=False, vision=True, personality='')
        body, guide, ctx, parts = brain.resident_payload(settings, obs, None, None,
            bundle['screen'], config['model'], SimpleNamespace(data=s.world.media_data))
        # Apply the same initial selection as a single, explicit waking
        # lane. Further tokenizer-driven reductions require a loaded model.
        reserve=lane['outputTokens'] or lane['reasoningTokens']+thought_budget.FINAL_RESERVE
        ctx=resident_prompt.project(ctx,max(0,lane['contextTokens']-reserve)*3)
        packet, _ = brain.resident_wire(body, guide, ctx, parts)
        view, _ = observation(packet)  # Parses JSON and expands resident_wire_compact tables.
        images = [sha256(base64.b64decode(p['image_url']['url'].split(',',1)[1], validate=True)).hexdigest()
                  for msg in packet['messages'] if isinstance(msg['content'], list)
                  for p in msg['content'] if p['type'] == 'image_url']
        humans = [m['content'] for m in packet['messages'] if m['role']=='user'
                  and isinstance(m['content'], str) and m['content'].startswith('Room message #')]
        evidence = view['decisionEvidence']
        phone = evidence['android']
        comparison = phone.get('goalComparison') or {}
        focus = comparison.get('focusComparison', {}).get(cases.BOARD)
        expected = 'focused' if before['package'] == cases.BOARD else 'not focused'
        ui = view['android']
        controls = [i for i,n in enumerate(source['nodes']) if n['clickable']]
        goal = view['novaGoal']
        results = goal['review']['results']
        # The exact local operation, goal revision, verb and return string must
        # survive together. Repeated copies and model yields earn no extra credit.
        usable = [op['operation'] for op in setup if any(
            r.get('operation') == op['operation'] and r.get('target') == op['verb']
            and r.get('executed') is True and r.get('observation') == op['result']
            and r.get('goalId') == s.goal['id'] and r.get('goalRevision') == s.goal['revision']
            for r in results)]
        last = evidence['delegation'].get('lastOperation') or {}
        bubbles = [r['bounds'] for r in source.get('roomVisibleTextFingerprints', [])
                   if r['sha256']==sha256(speech.encode()).hexdigest()]
        matches = view.get('roomScreenEvidence', {}).get('matches', [])
        source_id = dict(readback=before, capturedAt=source['capturedAt'], goal=s.goal['id'],
                         android=quinn_config.digest(source), route=obs['sensorimotorRouting']['mode'],
                         revision=s.goal['revision'], setup=setup, humanTurns=humans,
                         screen=sha256(bundle['screen']).hexdigest(),
                         settings=quinn_config.digest({k:v for k,v in packet.items()
                                                       if k not in ('messages','response_format')}))
        return dict(case=case, source=source_id, images=images, wireSHA256=quinn_config.digest(packet),
            usable=usable, explicitFocus=focus, legacyControlCount=phone.get('visibleControlCount'),
            measuredInteractive=controls, explicitInteractive=phone.get('knownInteractiveNodeIndices'),
            metrics=dict(
                exactFrame=images == [source_id['screen']],
                ownerTurns=sum(any(t.endswith('\n'+body) for t in humans)
                               for _,who,body in messages if who=='owner'),
                currentSource=all(v.get('package')==before['package'] and v.get('capturedAt')==source['capturedAt']
                                  for v in (ui, phone)),
                focusCorrect=focus==expected and comparison.get('focusedPackage')==before['package'],
                wrongAppRoute=expected=='not focused' and focus==expected and
                    'open' in comparison.get('availableDirectly' if case in cases.DIRECT else 'availableToSenseNova', []),
                interactiveSetCorrect=phone.get('knownInteractiveNodeIndices')==controls,
                controlsMeasured=len(controls),
                controlsPreserved=sum(ui['nodes'][i]==source['nodes'][i] for i in controls),
                speechBubbles=len(bubbles),
                attributedBubbles=sum(any(m.get('bounds')==bounds and
                    any(r.get('messageId')==mid and r.get('author')=='resident'
                        for r in m['matchingRoomMessages']) for m in matches) for bounds in bubbles),
                setupOperations=len(setup), usableReceipts=len(usable),
                lastReceiptAfterYield=bool(setup and last.get('operation')==setup[-1]['operation']
                                           and last.get('observation')==setup[-1]['result']),
                expandedSpeechCopies=json.dumps(view, ensure_ascii=False).count(speech),
                attributedQuotes=sum(r.get('quotedPastSpeech')==speech and r.get('messageId')==mid
                                     for r in view.get('reportedRoomSpeech', [])),
                linkedVisibleQuotes=sum(r.get('displayedAt') in bubbles and r.get('messageId')==mid
                                        and r.get('contextLookupId')=='message:'+str(mid)
                                        for r in view.get('reportedRoomSpeech', []))))


def compare(before, after):
    if [row['case'] for row in before] != list(cases.CASES) or [row['case'] for row in after] != list(cases.CASES):
        raise ValueError('Expected two complete, ordered arms')
    for a,b in zip(before, after):
        if a['source'] != b['source'] or a['images'] != b['images']:
            raise ValueError('Unmatched source, commands, human turns, settings or images in '+a['case'])
    return {name:{key:sum(row['metrics'][key] for row in arm) for key in arm[0]['metrics']}
            for name,arm in [('before',before),('after',after)]}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compare', nargs=2, type=Path)
    parser.add_argument('--config', type=Path, help='Exported Quinn configuration or desired.json')
    args=parser.parse_args()
    paths=args.compare
    source=json.loads(args.config.read_text()) if args.config else quinn_config.default()
    config=quinn_config.validate(source.get('config', source))
    result = compare(*(json.loads(path.read_text()) for path in paths)) if paths else [audit(c,config) for c in cases.CASES]
    print(json.dumps(result, indent=2))
