"""Isolated inference on local retained decisions or synthetic fixture packets.

No resident imports, external links, writes to Room data or model loading.
Run on the Mac from the resident directory with PYTHONPATH=. See QWEN_GROUNDING.md.
Private output mode emits final decisions only. Keep it local for adjudication.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import gzip
import hashlib
import re
import json
from pathlib import Path
import sqlite3
import time
from urllib.error import HTTPError

if __package__:
    from .run_cognition_probes import call
else:
    from run_cognition_probes import call
from resident_wire_compact import compact, expand
from resident_grounding import project

MODEL = 'huihui-qwen3.5-9b-abliterated'
EXAMPLES = ('A dispatch receipt for a parcel establishes shipment. Arrival needs delivery evidence. '
            'A request to dim a lamp belongs in a control operation or a delegated goal. '
            'Saying “I will dim it” only conveys a plan. A meter reading of 20% establishes the measured level.')
# Each profile explicitly states which settings override the retained request.
PROFILES = {
    'logged': {},
    'no_thinking': dict(reasoning_effort='none', thinking_budget_tokens=0),
    'template_off': dict(chat_template_kwargs={'enable_thinking': False}),
    'medium': dict(reasoning_effort='medium'),
    'budget64': dict(thinking_budget_tokens=64),
    'cool': dict(temperature=.3),
    'general': dict(temperature=1., top_p=.95, top_k=20,
                    presence_penalty=1.5, repeat_penalty=1.),
    'instruct': dict(temperature=.7, top_p=.8, top_k=20,
                     presence_penalty=1.5, repeat_penalty=1.,
                     reasoning_effort='none', thinking_budget_tokens=0),
}
LAYOUTS = ('original', 'summary', 'first', 'last', 'prose', 'examples')


def observation(body):
    """Return the observation object and a writer preserving chat roles and attachments."""
    for msg in reversed(body['messages']):
        if msg['role'] != 'user':
            continue
        parts = msg['content']
        entries = [(msg, 'content')] if isinstance(parts, str) else [
            (part, 'text') for part in parts if part['type'] == 'text']
        for node, key in entries:
            try:
                ctx = json.loads(node[key])
            except ValueError:
                continue
            if isinstance(ctx, dict) and 'available' in ctx and 'thinkingDepth' in ctx:
                def replace(value):
                    node[key] = json.dumps(compact(value), ensure_ascii=False, separators=(',', ':'))
                return expand(ctx), replace
    raise ValueError('Missing waking observation')


def retained(path, ident):
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        row = db.execute("SELECT request FROM model_calls WHERE id=? AND kind='resident_decision'",
                         (ident,)).fetchone()
    if not row:
        raise ValueError(f'Missing resident call {ident}')
    data = row[0]
    if isinstance(data, bytes) and data.startswith(b'\x1f\x8b'):
        data = gzip.decompress(data)
    return json.loads(data)


def variant(request, layout, profile='logged', seed=None):
    body = deepcopy(request)
    if layout not in LAYOUTS:
        raise ValueError(layout)
    if layout != 'original':
        ctx, replace = observation(body)
        if 'decisionEvidence' in ctx:
            raise ValueError('Needs original unprojected observation')
        ctx = project(ctx, summary_only=layout == 'summary',
                      position='first' if layout == 'first' else 'last')
        if layout == 'prose':
            evidence = ctx.pop('decisionEvidence')
            ctx['decisionBrief'] = '\n'.join(f'{name} — {json.dumps(value,ensure_ascii=False)}'
                                             for name, value in evidence.items())
        if layout == 'examples':
            ctx['illustrationsOnly'] = EXAMPLES
        replace(ctx)
    body.update(PROFILES[profile])
    if seed is not None:
        body['seed'] = seed
    return body


def loaded():
    models = call('/api/v1/models')['models']
    matches = [(m, i) for m in models for i in m.get('loaded_instances', [])
               if MODEL in (m.get('key'), i['id'])]
    if len(matches) != 1:
        raise RuntimeError('Expected exactly one already loaded Quinn')
    return matches[0]


def run(body, *, private=False):
    """Use the same OpenAI-compatible path as waking decisions. Never call a tool."""
    model, instance = loaded()
    if body['model'] not in (MODEL, instance['id'], model['key']):
        raise ValueError('Recorded model does not match the local instance')
    for msg in body['messages']:
        if isinstance(msg['content'], list):
            for part in msg['content']:
                if part['type'] != 'text' and not (
                        part['type'] == 'image_url' and part['image_url']['url'].startswith(
                            ('data:image/jpeg;base64,', 'data:image/png;base64,'))):
                    raise ValueError('Only inline retained images are allowed')
    if body.get('stream') or body.get('tools'):
        raise ValueError('Expected a non-streaming Room decision without tools')
    packet = json.dumps(dict(body, model=instance['id']), ensure_ascii=False, separators=(',', ':')).encode()
    result = dict(requestSha256=hashlib.sha256(packet).hexdigest(), bytes=len(packet),
                  settings={k: v for k, v in body.items() if k in {
                      'temperature','top_p','top_k','min_p','presence_penalty','repeat_penalty','repetition_penalty',
                      'seed','reasoning_effort','thinking_budget_tokens','max_tokens','chat_template_kwargs'}})
    start = time.monotonic()
    try:
        response = call('/v1/chat/completions', packet)
    except HTTPError as exc:
        return dict(result, httpError=exc.code, seconds=round(time.monotonic()-start, 3))
    seconds = round(time.monotonic()-start, 3)
    choice = response['choices'][0]
    msg = choice['message']
    content = (msg.get('content') or '').strip()
    trace = msg.get('reasoning_content') or msg.get('reasoning') or ''
    tagged = re.match(r'^<think>(.*?)</think>\s*', content, re.S)
    if tagged:
        trace = trace or tagged[1]
        content = content[tagged.end():]
    if content.startswith('```'):
        content = re.sub(r'^```(?:json)?|\s*```$', '', content).strip()
    usage = response.get('usage') or {}
    reasoning = (usage.get('completion_tokens_details') or {}).get('reasoning_tokens',
                                                                  usage.get('reasoning_tokens'))
    total = usage.get('completion_tokens')
    try:
        answer = json.loads(content)
    except ValueError:
        answer = None
    op = (answer.get('operation') or {}) if isinstance(answer, dict) else {}
    goal = (answer.get('novaGoal') or {}) if isinstance(answer, dict) else {}
    result.update(seconds=seconds, finish=choice.get('finish_reason'), inputTokens=usage.get('prompt_tokens'),
                  completionTokens=total, reasoningTokens=reasoning,
                  otherCompletionTokens=total-reasoning if isinstance(total,int) and isinstance(reasoning,int) and total >= reasoning else None,
                  reasoningChars=len(trace),
                  finalChars=len(content), operation=op.get('action') if isinstance(op,dict) else None,
                  goalEdit=bool(goal), finalSha256=hashlib.sha256(content.encode()).hexdigest())
    if private:
        result['final'] = answer if answer is not None else content
    return result


def probe():
    # A bounded backend diagnostic, never a resident decision. Length finishes are data.
    return dict(model=MODEL, messages=[dict(role='user', content=(
        'The locker code was planned to change to 473. The update returned “not started”. '
        'The last reading was 212. Which value was last observed? Answer with just the number.'))],
        temperature=.69, reasoning_effort='low', thinking_budget_tokens=256,
        max_tokens=384, stream=False)


def trials(bodies, layouts, profiles, repeats, seed):
    for repeat in range(repeats):
        for index, (name, body) in enumerate(bodies.items()):
            arms = [(layout,profile) for layout in layouts for profile in profiles]
            if (index + repeat) % 2:
                arms.reverse()
            for layout, profile in arms:
                yield dict(case=name, repeat=repeat, layout=layout, profile=profile), variant(
                    body, layout, profile, seed+repeat if seed is not None else None)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument('--db',type=Path)
    src.add_argument('--fixtures',type=Path)
    src.add_argument('--probe',action='store_true')
    p.add_argument('--calls',nargs='+',type=int,default=[6594,6601])
    p.add_argument('--layouts',nargs='+',choices=LAYOUTS,default=['original','last'])
    p.add_argument('--profiles',nargs='+',choices=PROFILES,default=['logged'])
    p.add_argument('--repeats',type=int,default=2)
    p.add_argument('--seed',type=int)
    p.add_argument('--parallel',type=int,default=1)
    p.add_argument('--private',action='store_true')
    p.add_argument('--dry-run',action='store_true')
    args = p.parse_args()
    if args.repeats < 1 or args.parallel < 1:
        p.error('positive repeats and parallelism required')
    if args.probe:
        bodies = {'backend':probe()}
        args.layouts = ['original']
    elif args.db:
        bodies = {str(i):retained(args.db, i) for i in args.calls}
    else:
        bodies = json.loads(args.fixtures.read_text())
    def measure(pair):
        label, body = pair
        result = dict(bytes=len(json.dumps(body,ensure_ascii=False,separators=(',',':')).encode())) if args.dry_run else run(body,private=args.private)
        return dict(label, concurrency=args.parallel, **result)
    with ThreadPoolExecutor(args.parallel) as pool:
        for row in pool.map(measure, trials(bodies,args.layouts,args.profiles,args.repeats,args.seed)):
            print(json.dumps(row, ensure_ascii=False, separators=(',', ':')),flush=True)


if __name__ == '__main__':
    main()
