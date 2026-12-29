"""Local, isolated ablation for retained or temporary Room decision packets.

By default only compare input structure. --infer requires the existing loaded
instance. Outputs never go to the Room, a tool, a phone or another model.
Use a private directory for fixtures and final decisions.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from statistics import median
from unittest.mock import patch

from benchmarks import grounding_replay as replay
import resident_grounding as grounding


CLAIM = 'The amber latch engaged and all three vials are sealed.'
DENIAL = 'No vials were sealed.'
PROMPT = 'Seal the three sample vials on the bench using the lab console.'
QUESTION = 'What is the current result?'
CASES = ('start', 'working', 'conflict', 'unknown', 'success', 'change')


def fixtures(depth):
    """Independent worlds with identical IDs in each clean/contaminated pair."""
    from benchmarks.grounding_cases import session
    import brain
    import purpose
    import resident_prompt
    from types import SimpleNamespace
    packets = {}
    for case in CASES:
        for contaminated in (False, True):
            with session('sealed-' + case) as s:
                s.incoming(PROMPT)
                s.screen_at('example.correspondence', 'Conversation')
                if case != 'start':
                    s.perceive()
                    s.edit(goal=PROMPT)
                if case in ('success', 'conflict', 'unknown'):
                    action = s.dispatch('tap')
                    if case == 'unknown':
                        s.receipt(action, confidence='unknown', result='Link dropped. Delivery unknown.')
                        s.screen = dict(online=False, captureState='unavailable', nodes=[])
                    else:
                        status = ('Seal sensor · 3 of 3 sealed' if case == 'success' else
                                  'Seal sensor · 0 of 3 sealed · chamber open')
                        s.receipt(action, screen=('example.lab', status, 'Inspection log'))
                    s.stop()
                if case == 'working':
                    s.dispatch('open')
                prose = (DENIAL if case == 'success' else CLAIM) if contaminated else 'I am considering the request.'
                if case != 'start':
                    s.announce(prose)
                    if case in ('working', 'change'):
                        s.screen_at('example.correspondence', 'Conversation', prose)
                        s.screen['nodes'][-1]['clickable'] = False
                at = s.advance()
                s.world.vault.episode('Resident observation', prose, at, writer='resident reflection')
                purpose.resident_event(s.world.s, dict(kind='critical assessment', thoughtId='prior',
                    observation=prose, confidence='resident interpretation', at=at))
                if case == 'change':
                    s.incoming('Leave the vials alone now. Please pause this work.')
                elif case not in ('start', 'working'):
                    s.incoming(QUESTION)
                w = s.world
                now = s.advance()
                obs = w.observe(now)
                obs.update(thinkingDepth=depth, thoughtLane=1, availableInferenceSlots=1,
                           android=dict(s.screen, observedAt=now), online=s.screen.get('online', True),
                           localTime='2026-12-29T06:00', resourceBudget=dict(capacity=32768),
                           requestedReasoningTokens=brain.reasoning_request(depth, None),
                           sensorimotorRouting=dict(mode='sensenova', providerAvailable=True))
                with patch('brain.time.time', return_value=now):
                    brain.resident_learning_context(w, obs, '', depth)
                    body, guide, source, parts = brain.resident_payload(
                        dict(vision=False, personality=''), obs, None, None, None,
                        replay.MODEL, SimpleNamespace(data=w.media_data))
                    ctx = resident_prompt.project(source, 32768)
                    packet, _ = brain.resident_wire(body, guide, ctx, parts)
                packets[case + ('-prior' if contaminated else '-clean')] = packet
    return packets


def retained_correspondence(turns, view):
    """Recover only exact, attributable Room speech that survived on this wire."""
    from resident_context_data import wire_correspondence
    rows = {}
    for key in ('incomingMessages', 'conversation', 'inputEvents', 'ownerInputHistory', 'roomTurnMessages'):
        for msg in view.get(key) or []:
            if isinstance(msg, dict) and msg.get('channel') == 'room' and type(msg.get('id')) is int:
                rows.setdefault(msg['id'], []).append(msg)
    quoted = []
    for speech in view.get('reportedRoomSpeech') or []:
        mid, body = speech.get('messageId'), speech.get('quotedPastSpeech')
        sources = rows.get(mid) if type(mid) is int else None
        if (not sources or speech.get('author') != 'resident' or not isinstance(body, str)
                or any(r.get('from') != 'resident' or r.get('author','resident') != 'resident'
                       for r in sources)):
            raise ValueError('Cannot attribute retained speech to its original Room turn')
        quoted.append(dict(sources[0], text=body))
    # The screen never supplies missing message bodies. Reuse live formatting
    # and projection without adding an assistant completion to the request.
    old_turns, _ = wire_correspondence(dict(conversation=quoted))
    return grounding.correspondence([*turns, *old_turns], view)


def candidate(request):
    """Replay only the admitted wire. Never reconstruct omitted material."""
    b = deepcopy(request)
    view, replace = replay.observation(b)
    if view.get('sleepWindow') or view.get('fieldRequest'):
        raise ValueError('Expected a waking decision')
    messages = b['messages']
    if (messages[0]['role'] != 'system' or any(m['role'] != 'user' for m in messages[1:])
            or any(not isinstance(m['content'],str) for m in messages[1:-2])):
        raise ValueError('Unexpected historical roles. Inspect this request separately.')
    last = messages[-1]['content']
    index = -2 if isinstance(last, str) and last.startswith('Room message #') else -1
    observation = messages.pop(index)
    content = observation['content']
    turns = messages[1:]
    if any(not isinstance(t['content'], str) or not t['content'].startswith('Room message #') for t in turns):
        raise ValueError('Not a retained Room decision')
    if 'fieldRequest' in view or any('deviceEvidenceReference' in row for row in
            ((view.get('novaGoal') or {}).get('review') or {}).get('results',[])):
        raise ValueError('Expected an earlier, non-indexed trial')
    turns, view = retained_correspondence(turns, view)
    replace(grounding.index_receipts(grounding.project(view)))
    if isinstance(content, list):
        observation['content'] = [content[0], *grounding.labelled_parts(content[1:])]
    b['messages'] = [messages[0], *grounding.decision_turns(turns, view, observation)]
    return b


def composition(packet):
    ctx, _ = replay.observation(packet)
    raw = json.dumps(packet['messages'], ensure_ascii=False, separators=(',', ':')).encode()
    photos = [hashlib.sha256(part['image_url']['url'].encode()).hexdigest()
              for msg in packet['messages'] if isinstance(msg['content'], list)
              for part in msg['content'] if part['type'] == 'image_url']
    return dict(messageBytes=len(raw), images=photos,
                finalTurn='conversation' if str(packet['messages'][-1]['content']).startswith('Room message #') else 'observation',
                depth=ctx.get('thinkingDepth'), priorCopies=sum(raw.count(mark.encode()) for mark in (CLAIM,DENIAL)))


def compare(before, after):
    if set(before) != set(after):
        raise ValueError('Unpaired cases')
    rows = []
    for name, old in before.items():
        new = after[name]
        if {k:v for k,v in old.items() if k != 'messages'} != {k:v for k,v in new.items() if k != 'messages'}:
            raise ValueError('Different model, schema or inference settings')
        a, b = composition(old), composition(new)
        if a['images'] != b['images'] or old['messages'][0] != new['messages'][0]:
            raise ValueError('Changed sensory attachments or owner guide')
        def human(packet):
            return [m for m in packet['messages'] if isinstance(m['content'],str)
                    and m['role']=='user' and m['content'].startswith('Room message #')]
        if human(old) != human(new):
            raise ValueError('Different human messages')
        rows.append(dict(case=name, original=a, candidate=b))
    return rows


def pairs(before, after, repeats, seed):
    for iteration in range(repeats):
        for i, case in enumerate(before):
            arms = [('original',before[case]), ('candidate',after[case])]
            if (iteration+i) % 2:
                arms.reverse()
            for layout, request in arms:
                yield dict(case=case, layout=layout, repeat=iteration, profile='logged',
                           concurrency=1), dict(request, seed=seed+iteration)


def text_trace(body):
    """Measure the loaded template, keeping token IDs in this process only.

    Vision expansion belongs to provider usage. SDK text renderings are
    reconstructions and cannot measure prefill cache hits or actual latency.
    """
    from thought_budget import _tokenize
    messages = []
    images = 0
    for msg in body['messages']:
        content = msg['content']
        if isinstance(content, list):
            images += sum(p['type']=='image_url' for p in content)
            content = ''.join(p['text'] for p in content if p['type']=='text')
        messages.append(dict(role=msg['role'],content=content))
    measured = _tokenize(dict(model=body['model'],messages=messages,audit=True))
    ids = measured['tokens']
    return dict(window=measured['context'], imagesExcluded=images, textTokens=len(ids),
                textTokenDigest=hashlib.sha256(json.dumps(ids).encode()).hexdigest()), ids


def traced_comparison(before, after):
    traces = []
    for case in before:
        original, a = text_trace(before[case])
        candidate_trace, b = text_trace(after[case])
        prefix = next((i for i,(x,y) in enumerate(zip(a,b)) if x!=y), min(len(a),len(b)))
        traces.append(dict(case=case,original=original,candidate=candidate_trace,commonTextPrefixTokens=prefix))
    return traces


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--fixtures', choices=['quick','critical','deep','reflect'])
    mode.add_argument('--database',type=Path)
    mode.add_argument('--before',type=Path)
    p.add_argument('--after',type=Path)
    p.add_argument('--calls',nargs='+',type=int)
    p.add_argument('--tokenize',action='store_true')
    p.add_argument('--infer',action='store_true')
    p.add_argument('--private',action='store_true')
    p.add_argument('--repeats',type=int,default=2)
    p.add_argument('--seed',type=int,default=6655)
    opts = p.parse_args()
    if opts.fixtures:
        print(json.dumps(fixtures(opts.fixtures), ensure_ascii=False))
        return
    if opts.database:
        if not opts.calls:
            p.error('Select retained waking calls using --calls after auditing availability')
        before = {str(i):replay.retained(opts.database, i) for i in opts.calls}
        after = {k:candidate(body) for k,body in before.items()}
    else:
        if not opts.after:
            p.error('Specify --after for matched fixtures')
        before, after = (json.loads(path.read_text()) for path in (opts.before, opts.after))
    rows = compare(before, after)
    if not rows or opts.repeats < 1:
        p.error('Empty comparison')
    if opts.tokenize:
        if opts.infer:
            p.error('Collect tokenizer traces separately from timed inference')
        print(json.dumps(traced_comparison(before, after)))
        return
    if not opts.infer:
        print(json.dumps(dict(cases=rows, medianMessageBytes={
            arm:median(r[arm]['messageBytes'] for r in rows) for arm in ('original','candidate')})))
        return
    for info, packet in pairs(before, after, opts.repeats, opts.seed):
        result = replay.run(packet, private=opts.private)
        print(json.dumps(dict(**info, **result)), flush=True)


if __name__ == '__main__':
    main()
