"""Read a single Room snapshot without running the resident or sending any prompts.

python3 benchmarks/grounding_audit.py /path/to/room.sqlite --first 6593 --last 6601 --compact

Call IDs are inclusive. Event numbers refer to resident_experience_events.seq.
Lanes, goals, packages and operations use report-local numbers. Times are Boise
local. Positions are zero-based characters in concatenated message text, before
chat template and image expansion. thoughtCalls groups all calls for a thought,
including reconsideration, without attributing dispatch to each proposal. HTTP
overlap is a lower bound on concurrent
requests, not GPU parallelism. An event during a request is not proof it was
available earlier or that it caused an error. Usage and wire limits are separate.
For private inspection on the owner machine, compare the SHA-256 of model_calls
request and response BLOBs by ID, then inspect the originals in the model log.
The report never emits message bodies, reasoning, goals, note text or screen data.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from zoneinfo import ZoneInfo

if __package__:
    from .cognition_history import decode, last_content, number, stats
else:
    from cognition_history import decode, last_content, number, stats


def _time(t):
    return datetime.fromtimestamp(t, ZoneInfo('America/Boise')).isoformat(timespec='milliseconds')


def _enum(value, options):
    return None if value is None else value if value in options.split() else 'other'


def _number(value):
    return value if number(value) else None


def _digest(value):
    if isinstance(value, str):
        value = value.encode()
    return hashlib.sha256(value).hexdigest() if isinstance(value, bytes) else None


def _identity():
    ids = {}

    def alias(value):
        if type(value) in (str, int) and value != '':
            return ids.setdefault(value, len(ids) + 1)
    return alias


def _positions(messages, ctx):
    keys = ('android', 'novaGoal', 'lastRoomOutcome', 'physicalWork', 'mediaCatalog',
            'available', 'criticalEvidence', 'experienceReview', 'decisionEvidence', 'predictions', 'freshEvidence')
    offset, spans, owner, system = 0, {}, None, 0
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get('content')
        parts = [content] if isinstance(content, str) else [
            p.get('text') for p in content if isinstance(p, dict) and p.get('type') == 'text'
        ] if isinstance(content, list) else []
        for part in parts:
            if not isinstance(part, str):
                continue
            if message.get('role') == 'system':
                system += len(part)
            if message.get('role') == 'user' and re.match(r'^Room message #\d+ — Room owner:', part):
                owner = offset
            if ctx and decode(part) == ctx:
                # Decode top-level members. Repeated nested keys and quoted
                # user text are not the location of a current measurement.
                pos = part.index('{') + 1
                decoder = json.JSONDecoder()
                for _ in ctx:
                    while part[pos] in ' \t\n\r,':
                        pos += 1
                    key, after = decoder.raw_decode(part, pos)
                    start = pos
                    pos = part.index(':', after) + 1
                    while part[pos].isspace():
                        pos += 1
                    _, pos = decoder.raw_decode(part, pos)
                    if key in keys:
                        spans[key] = [offset + start, pos - start]
            offset += len(part)
    return dict(textChars=offset, systemChars=system, lastOwnerStart=owner, startAndChars=spans)


def _usage(metrics, req, response):
    usage = decode(response.get('usage'))
    detail = decode(usage.get('completion_tokens_details'))
    prompt = _number(usage.get('prompt_tokens', metrics.get('inputTokens')))
    total = _number(usage.get('completion_tokens', metrics.get('completionTokens')))
    reasoning = _number(detail.get('reasoning_tokens', usage.get('reasoning_tokens')))
    source = 'provider' if reasoning is not None else None
    if reasoning is None:
        reasoning = _number(metrics.get('reasoningTokens'))
        if reasoning is not None:
            source = 'retokenized' if metrics.get('reasoningSource') == 'tokenized returned field' else 'metrics'
    window = _number(metrics.get('window'))
    return dict(**{k: _number(metrics.get(k)) for k in ('slotWaitMs', 'preparationAndWaitMs',
                'requested', 'allocated', 'answerReserve', 'promptReservation', 'window', 'requestedContext')},
                wireReasoning=_number(req.get('thinking_budget_tokens')), outputLimit=_number(req.get('max_tokens')),
                inputTokens=prompt, completionTokens=total, reasoningTokens=reasoning, reasoningSource=source,
                nonReasoningTokens=total-reasoning if total is not None and reasoning is not None and total >= reasoning else None,
                windowRemaining=window-prompt-total if window and prompt is not None and total is not None else None)


def _proposal(req, response, ctx, db, tables):
    choices = response.get('choices')
    choice = decode(choices[0]) if isinstance(choices, list) and choices else {}
    msg = decode(choice.get('message'))
    final = msg.get('content')
    trace = msg.get('reasoning_content') or msg.get('reasoning')
    if isinstance(final, str):
        tagged = re.match(r'^\s*<think>(.*?)</think>\s*', final, re.S)
        if tagged:
            trace, final = trace or tagged[1], final[tagged.end():]
        final = re.sub(r'^(?:```(?:json)?)|(?:```)$', '', final.strip()).strip()
    reply = decode(final)
    op = decode(reply.get('operation')) or reply
    links = op.get('replyToMessageIds')
    authors = []
    for link in links if isinstance(links, list) else []:
        found = None
        if 'messages' in tables and type(link) is int and 0 < link < 2**63:
            found = db.execute('SELECT sender FROM messages WHERE id=?', (link,)).fetchone()
        authors.append(_enum(found[0], 'owner coach resident') if found else 'unknown')
    return dict(decoded=bool(reply), operation=_enum(op.get('action'), ACTIONS),
                proposal=bool(decode(reply.get('novaGoal'))), linkedAuthors=authors,
                phoneOffered='phone' in decode(ctx.get('available')) if 'available' in ctx else None,
                structured=decode(req.get('response_format')).get('type') == 'json_schema',
                finish=_enum(choice.get('finish_reason'), 'length stop tool_calls content_filter'),
                traceChars=len(trace) if isinstance(trace, str) else None,
                finalChars=len(final) if isinstance(final, str) else None)


ACTIONS = 'phone room_message room_read read text think context_lookup memory review_progress review_experience grasp_fabric'
STATUS = ('no-action-selected action-unavailable not-started goal-reported-complete operation-complete '
          'operation-failed outcome-unknown active paused yielded ended started delivered')
EVENTS = ('resident physical goal', 'decision and dispatch result', 'physical selection',
          'action not executed', 'action result', 'device observation', 'foreground transition',
          'memory result', 'physical review presented')


def _evidence(row, operation):
    result = dict(operation=operation(row.get('operation')), action=_enum(row.get('action'), ACTIONS),
                  status=_enum(row.get('status'), STATUS))
    if row.get('action') == 'phone':
        result['verb'] = _enum(row.get('target'), 'tap home back open type swipe hold enter replace')
    if type(row.get('executed')) is bool:
        result['executed'] = row['executed']
    if row.get('confidence') == 'input accepted':
        result['inputAccepted'] = True
    if 'goalOutcome' in row:
        result['goalUnverified'] = row['goalOutcome'] in ('unverified', 'model-reported; unverified')
    return {k: v for k, v in result.items() if v is not None}


def _snapshot(ctx, goal, package, operation):
    g, work = decode(ctx.get('novaGoal')), decode(ctx.get('physicalWork'))
    latest = decode(g.get('latest'))
    rows = decode(g.get('review')).get('results')
    if isinstance(rows, list) and rows:
        latest = decode(rows[-1])
    receipt = decode(ctx.get('lastRoomOutcome'))
    prior = decode(g.get('lastOperation'))
    if not prior and isinstance(rows, list):
        prior = next((r for r in reversed(rows) if isinstance(r, dict) and r.get('operation')), {})
    return dict(goal=goal(g.get('id')), state=_enum(g.get('state'), STATUS), outcomes=_number(g.get('outcomes')),
                prediction=bool(g.get('expectedEffect') or decode(ctx.get('predictions')).get('novaGoal')),
                pending=operation(g.get('inFlight')), latest=_evidence(latest, operation),
                priorOperation=_evidence(prior, operation), foreground=package(decode(ctx.get('android')).get('package')),
                roomDelivered=receipt.get('ok') is True and receipt.get('action') == 'text'
                    and type(receipt.get('messageId')) is int if receipt.get('transport') == 'room-direct' else None,
                nativeProposal=work.get('phase') == 'native proposal' if 'phase' in work else None)


def _timeline(db, tables, calls, goal, operation, package, thought):
    since = min(c['_start'] for c in calls)
    until = max(c['_end'] or c['_start'] for c in calls)
    by_thought = defaultdict(list)
    for c in calls:
        if c['_thought'] is not None:
            by_thought[c['_thought']].append(c['id'])
    rows, origin = [], {}
    for seq, body in db.execute('SELECT seq,body FROM resident_experience_events ORDER BY seq'):
        event = decode(body)
        at, kind = event.get('at'), event.get('kind')
        if not number(at) or kind not in EVENTS:
            continue
        op, g = operation(event.get('operation')), goal(event.get('goalId'))
        if op and g and kind in ('decision and dispatch result', 'action result'):
            origin[op] = g
        # Worker events retain the original delegation's thought, sometimes
        # long after the window. Include the originating dispatch decision
        # even if the commit itself came just after the HTTP interval.
        linked = by_thought.get(thought(event.get('thoughtId')), [])
        if event.get('source') == 'resident SenseNova' and at > until:
            continue
        if not linked and not since <= at <= until:
            continue
        row = dict(seq=seq, at=_time(at), kind=kind, goal=g, thoughtCalls=linked, **_evidence(event, operation))
        if kind == 'decision and dispatch result':
            row['worker'] = event.get('source') == 'resident SenseNova'
            outcome = event.get('outcome')
            row['dispatch'] = outcome if outcome in ('delivered', 'not executed', 'started', 'thought only') else 'other'
        if kind in ('device observation', 'foreground transition'):
            row['foreground'] = package(decode(event.get('after')).get('package'))
        if 'Reply links must refer to observed incoming Room messages' in (event.get('feedback'), event.get('observation')):
            row['invalidIncomingLink'] = True
        receipt = decode(event.get('conversationReceipt'))
        if op and row.get('action') == 'text' and 'room_operation_receipts' in tables:
            saved = db.execute('SELECT outcome FROM room_operation_receipts WHERE operation=?', (event['operation'],)).fetchone()
            if saved:
                durable = decode(saved[0])
                if durable.get('id') == event['operation'] and durable.get('transport') == 'room-direct':
                    row['durableDelivery'] = durable.get('ok') is True and type(durable.get('messageId')) is int
        if op and operation(receipt.get('id')) == op and receipt.get('transport') == 'room-direct':
            row['delivered'] = receipt.get('ok') is True and type(receipt.get('messageId')) is int
        rows.append((at, row))
    for at, row in rows:
        if row['kind'] == 'device observation':
            row['goal'] = origin.get(row.get('operation'))
        for c in calls:
            if c['_end'] and c['_start'] < at <= c['_end'] and row['goal'] and row['goal'] == c['snapshot']['goal']:
                c['sameGoalDuringHttp'].append(row['seq'])
    return [row for _, row in sorted(rows, key=lambda pair: (pair[0], pair[1]['seq']))]


def audit(path, first=6593, last=6601):
    if not 0 < first <= last < 2**63:
        raise ValueError('Expected increasing positive call IDs')
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        lane, goal, operation, package, thought = (_identity() for _ in range(5))
        room = package('org.biomerte.room')
        intervals = {i: (s, s + ms / 1000) for i, s, ms in db.execute(
            "SELECT id,started,elapsed FROM model_calls WHERE kind='resident_decision'")
            if number(s) and number(ms) and ms > 0}
        source = 'model_calls LEFT JOIN resident_call_metrics ON call_id=id' if 'resident_call_metrics' in tables else 'model_calls'
        metrics = 'metrics' if 'resident_call_metrics' in tables else 'NULL'
        calls, groups = [], defaultdict(list)
        for i, at, ms, kind, status, raw, reply, m in db.execute(
                f'SELECT id,started,elapsed,kind,status,request,response,{metrics} FROM {source} WHERE id BETWEEN ? AND ? ORDER BY id',
                (first, last)):
            if kind != 'resident_decision' or not number(at):
                continue
            req, resp, met = decode(raw), decode(reply), decode(m)
            messages = req.get('messages') if isinstance(req.get('messages'), list) else []
            ctx = last_content(messages)
            key = lane(met.get('laneId') or ctx.get('thoughtLaneId') or met.get('lane', ctx.get('thoughtLane')))
            depth = _enum(met.get('depth') or ctx.get('thinkingDepth'), 'quick reflect deep critical intermediate')
            end = at + ms / 1000 if number(ms) and ms >= 0 else None
            overlapping = [j for j, (s, e) in intervals.items() if j != i and at < e and s < end] if end and end > at else None
            usage = dict(elapsedMs=_number(ms), **_usage(met, req, resp))
            groups[key, depth].append(usage)
            calls.append(dict(id=i, lane=key, depth=depth, started=_time(at), status=_number(status),
                model=_enum(req.get('model'), 'huihui-qwen3.5-9b-abliterated'),
                reconsidered=bool(met.get('reconsideration')), freshEvidence='freshEvidence' in ctx,
                requestSha256=_digest(raw), responseSha256=_digest(reply), positions=_positions(messages, ctx),
                sampling=dict(effort=_enum(req.get('reasoning_effort'), 'none minimal low medium high'),
                    **{k: _number(req.get(k)) for k in ('temperature', 'top_p', 'top_k', 'min_p',
                       'presence_penalty', 'frequency_penalty', 'repeat_penalty', 'repetition_penalty', 'seed')}),
                usage=usage, snapshot=_snapshot(ctx, goal, package, operation), final=_proposal(req, resp, ctx, db, tables),
                overlaps=overlapping, sameGoalDuringHttp=[], _start=at, _end=end, _thought=thought(met.get('thoughtId'))))
        ledger = _timeline(db, tables, calls, goal, operation, package, thought) if calls and 'resident_experience_events' in tables else None
        notes = None
        if calls and 'vault_notes' in tables:
            notes = Counter()
            for kind, count in db.execute('SELECT kind,count(*) FROM vault_notes WHERE stamp BETWEEN ? AND ? GROUP BY kind',
                     (min(c['_start'] for c in calls), max(c['_end'] or c['_start'] for c in calls))):
                notes[_enum(kind, 'episode fact skill preference') or 'other'] += count
        for c in calls:
            for k in ('_start', '_end', '_thought'):
                del c[k]
            if ledger is None or c['usage']['elapsedMs'] is None or c['snapshot']['goal'] is None:
                c['sameGoalDuringHttp'] = None
        return dict(requested=[first, last], retained=list(db.execute('SELECT min(id),max(id) FROM model_calls').fetchone()),
                    roomPackageAlias=room, calls=calls, timeline=ledger, vaultNotesByStamp=notes,
                    lanes=[dict(lane=k, depth=d, calls=len(v), knownMinMedianMax=stats(v, sorted(set(v[0])-{'reasoningSource'})))
                           for (k, d), v in groups.items()])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('db', type=Path)
    parser.add_argument('--first', type=int, default=6593)
    parser.add_argument('--last', type=int, default=6601)
    parser.add_argument('--compact', action='store_true')
    parser.add_argument('--section', choices=('calls', 'timeline', 'lanes'))
    args = parser.parse_args()
    report = audit(args.db, args.first, args.last)
    print(json.dumps(report[args.section] if args.section else report, allow_nan=False,
                     indent=None if args.compact else 2, separators=(',', ':')))
