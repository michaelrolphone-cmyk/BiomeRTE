"""Read-only, aggregate audit of retained Room evidence. Does not import or run the resident.

python3 benchmarks/cognition_history.py /path/to/room.sqlite \
  --start 2026-12-26T20:00 --end 2026-12-27T00:00 --package com.android.vending

Timestamps without offsets are Boise time. Counts use [start, end). A dispatch
is paired by operation ID with its result, including across window boundaries.
The tap square is a descriptive statistic, not a similarity or retry policy.
No prompt, response, note, goal, package name, coordinate or identifier is printed.
Model statistics count calls started in the window. Concurrency is an observed
lower bound from retained completed HTTP intervals, including overlapping starts.
No device change, returned claim, memory exposure or time overlap establishes
goal success, learning, or causal interference.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
import gzip
import json
import math
from pathlib import Path
import sqlite3
from statistics import median
from zoneinfo import ZoneInfo
from zlib import error as ZlibError


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo('America/Boise'))
    return dt.timestamp()


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def decode(value):
    if isinstance(value, dict):
        return value
    try:
        if isinstance(value, bytes) and value.startswith(b'\x1f\x8b'):
            value = gzip.decompress(value)
        obj = json.loads(value)
        return obj if isinstance(obj, dict) else {}
    except (TypeError, ValueError, OSError, EOFError, ZlibError):
        return {}


def stats(rows, names):
    """Each metric has its own coverage. Empty or unreported is never zero."""
    result = {}
    for name in names:
        values = [r[name] for r in rows if number(r.get(name))]
        result[name] = ([len(values), min(values), median(values), max(values)] if values else None)
    return result


def densest_square(points, span):
    # A maximizing box may be shifted to start at a sample on each axis.
    best = 0
    for x in {x for x, _ in points}:
        ys = sorted(b for a, b in points if x <= a <= x + span)
        lo = 0
        for hi, y in enumerate(ys):
            while y - ys[lo] > span:
                lo += 1
            best = max(best, hi - lo + 1)
    return best


def journal(db, start, end, span, package):
    by_kind = defaultdict(list)
    started, finished = {}, {}
    missing_time = 0
    # A result may be flushed later than another thread's goal entry. Use
    # event timestamps for overlap and sequence only to break timestamp ties.
    for seq, body in db.execute('SELECT seq,body FROM resident_experience_events ORDER BY seq'):
        row = decode(body)
        at, op, kind = row.get('at'), row.get('operation'), row.get('kind')
        if not number(at):
            missing_time += 1
            continue
        if op and kind == 'decision and dispatch result' and row.get('source') == 'resident SenseNova' and row.get('outcome') == 'started':
            started[op] = (at, seq)
        if op and kind == 'action result' and row.get('goalId'):
            finished[op] = (at, seq)
        if start <= at < end and kind in ('resident physical goal', 'physical selection', 'action result',
                                         'device observation', 'foreground transition'):
            row['_stamp'] = (at, seq)
            by_kind[kind].append(row)

    goals = by_kind['resident physical goal']
    texts = [' '.join(g['intent'].split()).casefold() for g in goals if isinstance(g.get('intent'), str)]
    intervals = [(at, finished[op]) for op, at in started.items() if op in finished and at[0] < end and finished[op][0] >= start]
    statuses = Counter(r.get('status') for r in by_kind['physical selection'])
    results = {r['operation']: r for r in by_kind['action result'] if r.get('operation') and r.get('goalId')}
    executed = {op: r for op, r in results.items() if r.get('executed') is True}
    phone = {op: r for op, r in executed.items() if r.get('action') == 'phone'}
    taps = defaultdict(list)
    for row in phone.values():
        if row.get('target') == 'tap':
            p = row.get('parameters') or {}
            point = (p.get('x'), p.get('y'))
            taps[row['goalId']].append(point if all(map(number, point)) else None)
    largest = max(taps.values(), key=len, default=[])
    points = [p for p in largest if p is not None]
    devices = by_kind['device observation']
    packages = [decode(r.get('after')).get('package') for r in devices]
    measured = {r['operation'] for r in devices if r.get('operation') in phone
                and number(r.get('receiptAt')) and r['receiptAt'] <= r['at']
                and r.get('confidence') == 'observed change' and r.get('after')}
    return dict(goalUpdates=len(goals), distinctGoalIds=len({r['goalId'] for r in goals if r.get('goalId')}),
                repeatedGoalText=len(texts) - len(set(texts)),
                updatesDuringKnownOperation=sum(any(a <= g['_stamp'] < b for a, b in intervals) for g in goals),
                startsWithoutRetainedResult=sum(start <= at[0] < end and op not in finished for op, at in started.items()),
                completionReports=statuses['goal-reported-complete'], noAction=statuses['no-action-selected'],
                unavailable=statuses['action-unavailable'], selectionRejected=statuses['not-started'],
                delegatedResults=len(results), executed=len(executed), phoneExecuted=len(phone),
                executionUnknown=sum(r.get('executed') is None for r in results.values()),
                notExecuted=sum(r.get('executed') is False for r in results.values()),
                acceptedPhoneInputs=sum(r.get('confidence') == 'input accepted' for r in phone.values()),
                deviceObservations=len(devices), withPackage=sum(bool(p) for p in packages),
                distinctPackages=len({p for p in packages if p}),
                requestedPackageMatches=packages.count(package) if package else None,
                foregroundTransitions=len(by_kind['foreground transition']),
                phoneOpsWithCorrelatedChange=len(measured), goalAchievement=None,
                largestTapGoal=dict(taps=len(largest), coordinates=len(points), exactRepeats=len(points) - len(set(points)),
                                    squareSpan1000=span, insideDensestSquare=densest_square(points, span)),
                undatedOrInvalidRowsInLedger=missing_time)


def last_content(messages):
    if not isinstance(messages, list) or not messages or not isinstance(messages[-1], dict):
        return {}
    content = messages[-1].get('content')
    # A fresh text-only turn may follow the serialized observation.
    if (isinstance(content, str) and content.startswith('Room message #')
            and len(messages) > 1 and isinstance(messages[-2], dict)):
        content = messages[-2].get('content')
    if isinstance(content, list):
        content = next((v.get('text') for v in content if isinstance(v, dict) and v.get('type') == 'text'), None)
    return decode(content)


def quinn(db, tables, start, end):
    if 'model_calls' not in tables:
        return None
    columns = 'started,elapsed,status,error,request,response'
    source = 'model_calls'
    if 'resident_call_metrics' in tables:
        columns += ',metrics'
        source += ' LEFT JOIN resident_call_metrics ON call_id=id'
    else:
        columns += ',NULL'
    calls = defaultdict(list)
    edges = []
    first, last = db.execute("SELECT min(started),max(started) FROM model_calls WHERE kind='resident_decision'").fetchone()
    for at, ms, status, error, req, resp, met in db.execute(
            f"SELECT {columns} FROM {source} WHERE kind='resident_decision' AND started<? ORDER BY id", (end,)):
        if number(ms) and ms > 0 and at + ms / 1000 > start:
            edges.extend(((max(start, at), 1), (min(end, at + ms / 1000), -1)))
        if at < start:
            continue
        m, request, response = decode(met), decode(req), decode(resp)
        context = last_content(request.get('messages'))
        usage = decode(response.get('usage'))
        details = decode(usage.get('completion_tokens_details'))
        choices = response.get('choices')
        choice = decode(choices[0]) if isinstance(choices, list) and choices else {}
        reply = last_content([choice.get('message')])
        delegated, proposed = decode(context.get('novaGoal')), decode(reply.get('novaGoal'))
        lane = m.get('laneId') or context.get('thoughtLaneId') or m.get('lane') or context.get('thoughtLane')
        depth = m.get('depth') or context.get('thinkingDepth') or 'unknown'
        if depth not in ('quick', 'reflect', 'deep', 'critical', 'intermediate', 'unknown'):
            depth = 'other'
        # Use opaque numbers for owner-defined lane identifiers.
        m.update(ms=ms, error=bool(error or (status and status >= 400)),
                 inputTokens=usage.get('prompt_tokens', m.get('inputTokens')),
                 completionTokens=usage.get('completion_tokens', m.get('completionTokens')),
                 reasoningTokens=details.get('reasoning_tokens', usage.get('reasoning_tokens', m.get('reasoningTokens'))),
                 wireReasoning=request.get('thinking_budget_tokens'), outputLimit=request.get('max_tokens'),
                 decoded=bool(context), goalVisible=bool(delegated.get('id')),
                 goalFeedback=any(delegated.get(k) for k in ('latest', 'review', 'lastOperation')),
                 skillsVisible=bool(context.get('learnedSkills')), goalProposed=bool(proposed),
                 slots=context.get('availableInferenceSlots'),
                 spatialRegionsVisible=bool(decode(context.get('spatialAttention')).get('regions')),
                 proposedWhileBusy=bool(proposed and delegated.get('inFlight')),
                 sameGoalProposed=bool(proposed.get('goal') and proposed['goal'] == delegated.get('goal')),
                 replyDecoded=bool(reply), truncated=choice.get('finish_reason') == 'length')
        calls[(lane, depth)].append(m)
    peak = active = 0
    for _, delta in sorted(edges):
        active += delta
        peak = max(peak, active)
    lanes, summary = {}, []
    for (lane, depth), rows in calls.items():
        sections = Counter()
        for row in rows:
            for key, value in (row.get('projectedBytes') or {}).items():
                if key in ('novaGoal', 'activityContinuity', 'experienceReview', 'criticalEvidence', 'workingMemory',
                           'learnedSkills', 'spatialAttention', 'android', 'available', 'actionFeedback', 'mediaCatalog'):
                    sections[key] += value
        summary.append(dict(lane=lanes.setdefault(lane, len(lanes)+1) if lane is not None else None, depth=depth,
                            calls=len(rows), **{key: sum(bool(r.get(key)) for r in rows) for key in
                            ('decoded', 'replyDecoded', 'goalVisible', 'goalFeedback', 'skillsVisible', 'spatialRegionsVisible', 'goalProposed',
                             'proposedWhileBusy', 'sameGoalProposed', 'truncated', 'error')},
                            projectedBytesTop=dict(sections.most_common(4)), metrics=stats(rows, (
                                'ms', 'preparationAndWaitMs', 'window', 'slots', 'promptReservation', 'inputTokens', 'requested',
                                'allocated', 'wireReasoning', 'reasoningTokens', 'answerReserve', 'outputLimit', 'completionTokens'))))
    return dict(retainedStarts=[first, last], peakKnownHttpOverlap=peak if edges else None, lanes=summary)


def nova(runs, start, end):
    # Includes other uses of this provider. No temporal join to native actions.
    if not runs.is_dir():
        return None
    rows, invalid = [], 0
    for path in runs.glob('*/inference-receipts/*.json'):
        try:
            row = decode(path.read_bytes())
        except OSError:
            row = {}
        if not number(row.get('startedAt')):
            invalid += 1
            continue
        if start <= row['startedAt'] < end and row.get('stage') == 'controller-transport':
            rows.append(dict(status=row.get('status'), seconds=row.get('elapsedSeconds'),
                             workerSeconds=(row.get('worker') or {}).get('wallSeconds'), **(row.get('usage') or {})))
    return dict(controllerCalls=len(rows), completed=sum(r['status'] == 'complete' for r in rows),
                invalidReceiptsInDirectory=invalid, metrics=stats(rows, ('seconds', 'workerSeconds', 'input_tokens', 'output_tokens')))


def audit(path, start, end, *, span=24, package=None, runs=None):
    if end <= start or span < 0:
        raise ValueError('Expected a positive window and a nonnegative normalized span')
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        result = dict(windowEpoch=[start, end], metricsOrder=['known', 'min', 'median', 'max'],
                      journal=journal(db, start, end, span, package) if 'resident_experience_events' in tables else None,
                      quinn=quinn(db, tables, start, end))
    if runs is not None:
        result['senseNovaAllUses'] = nova(Path(runs), start, end)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('db', type=Path)
    parser.add_argument('--start', required=True, type=timestamp)
    parser.add_argument('--end', required=True, type=timestamp)
    parser.add_argument('--span-1000', type=int, default=24)
    parser.add_argument('--package', help='Only count matches. No package names are output.')
    parser.add_argument('--runs', type=Path, help='Optional sensenova-decision/runs directory')
    parser.add_argument('--compact', action='store_true')
    args = parser.parse_args()
    report = audit(args.db, args.start, args.end, span=args.span_1000, package=args.package, runs=args.runs)
    print(json.dumps(report, indent=None if args.compact else 2, separators=(',', ':')))
