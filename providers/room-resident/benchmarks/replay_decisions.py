"""Matched Mac-only decisions on retained observations. No dispatch or writes.

Replay only to the same already loaded local Quinn, retaining the original system
and inline images. Reconstruct progress from events dated before each request.
Timestamps cannot prove those rows had already flushed at the time.
"""
import argparse
import base64
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3

from benchmarks.cognition_history import decode, last_content, timestamp, number
from benchmarks.run_cognition_probes import decide
import resident_progress


def local_request(request, budget):
    for message in request['messages']:
        parts = message['content']
        if isinstance(parts, str):
            continue
        for part in parts:
            if part['type'] == 'text':
                continue
            if part['type'] != 'image_url':
                raise ValueError('Unknown attachment')
            prefix, _, data = part['image_url']['url'].partition(',')
            if prefix not in ('data:image/jpeg;base64', 'data:image/png;base64') or not data:
                raise ValueError('Missing inline image')
            base64.b64decode(data, validate=True)
    return dict(model='huihui-qwen3.5-9b-abliterated', messages=deepcopy(request['messages']),
                stream=False, temperature=0, seed=701, thinking_budget_tokens=budget,
                reasoning_effort='low' if budget else 'none',
                response_format=deepcopy(request['response_format']))


def history_at(events, start, goal):
    mind = {'novaGoal': {'id': goal}}
    for row in events:
        if row['at'] >= start:
            break
        if row.get('kind') == 'device observation':
            resident_progress.observe_device(mind, row)
        elif row.get('goalId') and row.get('action'):
            if row['kind'] == 'physical selection' and row.get('status') == 'not-started':
                resident_progress.record_selection(mind, row)
            elif row['kind'] == 'action result' and row.get('operation'):
                resident_progress.record(mind, row)
    return resident_progress.view(mind)


def select(db, start, end, metric):
    events = []
    for (body,) in db.execute('SELECT body FROM resident_experience_events ORDER BY seq'):
        row = decode(body)
        if number(row.get('at')) and start <= row['at'] < end and row.get('kind') in (
                'physical selection', 'action result', 'device observation'):
            events.append(row)
    events.sort(key=lambda r: r['at'])
    best = None
    key, field = ('method', 'accepted') if metric == 'acceptance' else ('selectionMethod', 'attempts')
    for at, req, resp in db.execute("SELECT started,request,response FROM model_calls "
            "WHERE kind='resident_decision' AND started>=? AND started<? ORDER BY started,id", (start,end)):
        request = decode(req)
        context = last_content(request.get('messages'))
        goal = decode(context.get('novaGoal'))
        if not goal.get('id') or not request.get('response_format'):
            continue
        choices = decode(resp).get('choices') or []
        answer = last_content([choices[0].get('message')]) if choices else {}
        if not answer:
            continue
        evidence = history_at(events, at, goal['id'])
        score = evidence.get(key, {}).get(field, 0)
        if score and (best is None or score > best[0]):
            best = score, request, context, evidence, answer
    if best is None:
        raise ValueError('No eligible retained state')
    return best


def candidate(body, context, evidence):
    result = deepcopy(body)
    observation = deepcopy(context)
    goal = observation['novaGoal']
    for key in ('method', 'selectionMethod', 'lastRejectedChoice'):
        if key in evidence:
            goal[key] = evidence[key]
    if 'last' in evidence:
        goal['lastOperation'] = evidence['last']
    observation['novaGoal'] = observation.pop('novaGoal')
    messages = result['messages']
    msg = messages[-1] if last_content([messages[-1]]) else messages[-2]
    text = json.dumps(observation, ensure_ascii=False, separators=(',', ':'))
    if isinstance(msg['content'], str):
        msg['content'] = text
    else:
        next(p for p in msg['content'] if p['type'] == 'text')['text'] = text
    schema = result['response_format']['json_schema']['schema']
    fields = schema['properties']
    schema['properties'] = {**{k: fields[k] for k in ('operation', 'novaGoal') if k in fields}, **fields}
    return result


def summary(result, goal):
    edit, op = decode(result.get('edit')), decode(result.get('operation'))
    usage = decode(result.get('usage'))
    action = op.get('action')
    return dict(operation=action if action in ('think','context_lookup','room_message','review_progress',
                'review_experience','memory') else 'other' if action else None,
                changesGoal=bool(edit.get('goal')), guidance=bool(edit.get('guidance')),
                repeatsGoal=bool(edit.get('goal') and edit['goal'] == goal.get('goal')),
                resumes=edit.get('state') == 'active' and goal.get('state') != 'active',
                stops=edit.get('state') in ('paused','ended'), seconds=result.get('seconds'),
                decoded=result.get('decoded'), inputTokens=usage.get('prompt_tokens'),
                reasoningTokens=decode(usage.get('completion_tokens_details')).get('reasoning_tokens'))


def trial(db_path, start, end, metric, budget):
    with closing(sqlite3.connect(db_path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        score, request, context, evidence, original = select(db, start, end, metric)
    prior = local_request(request, budget)
    arms = [('prior',prior), ('withProgress',candidate(prior,context,evidence))]
    if metric == 'rejection':
        arms.reverse()
    goal = context['novaGoal']
    recorded = summary(dict(edit=original.get('novaGoal'), operation=original.get('operation'), decoded=True), goal)
    for variant, body in arms:
        yield dict(metric=metric, runLength=score, original=recorded, arm=variant, budget=budget,
                   **summary(decide(body), goal))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('db', type=Path)
    p.add_argument('--start', type=timestamp, required=True)
    p.add_argument('--end', type=timestamp, required=True)
    p.add_argument('--metric', choices=['acceptance','rejection'], required=True)
    p.add_argument('--budget', type=int, default=0)
    args = p.parse_args()
    try:
        for row in trial(args.db, args.start, args.end, args.metric, args.budget):
            print(json.dumps(row, allow_nan=False), flush=True)
    except Exception as exc:
        # Even a server error can quote private content.
        raise SystemExit('Replay unavailable: '+type(exc).__name__) from None
