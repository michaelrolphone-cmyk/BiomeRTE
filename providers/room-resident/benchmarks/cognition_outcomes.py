"""Read-only companion to cognition_history.py. No resident imports or actions.

python3 benchmarks/cognition_outcomes.py /path/to/room.sqlite \
  --start 2026-12-27T09:00 --end 2026-12-27T10:00 --compact

Use half-open Boise windows. Count selection notices and dispatches separately.
A dispatch is not proof of execution. A failed operation is not proof of absent
grip. Native outcomes include all actors, reported separately from delegation.
Calls are grouped by start time. Events during their logged HTTP interval can
extend beyond the window. Overlap indicates potential stale evidence, not that
a proposal was applied, an observation was seen, or interference occurred.
No identifiers, text, coordinates, screen contents or model outputs are emitted.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import zlib

if __package__:
    from .cognition_history import decode, last_content, number, stats, timestamp
else:
    from cognition_history import decode, last_content, number, stats, timestamp


def _reason(row):
    # Structured approach evidence takes precedence. The two older errors
    # are literal native validation messages from room_fabric and room_paths.
    status = decode(decode(row.get('physical')).get('approach')).get('status')
    if status in ('obstructed', 'unreachable'):
        return status
    text = row.get('observation')
    if isinstance(text, str):
        reason = text.removeprefix('Not executed: ')
        if reason == 'The left hand is holding the phone':
            return 'occupiedHand'
        if reason.startswith(('There is no standing space ', 'No standing space clear of ',
                              'Furniture blocks the path')):
            return 'obstructed'
    return 'other'


def _grips(rows):
    counts = Counter()
    absent = []
    for row in rows:
        physical = decode(row.get('physical'))
        contact = physical.get('contact')
        if contact is None and row.get('confidence') == 'observed failure':
            # Earlier releases persisted this renderer outcome in World.finish.
            text = row.get('observation')
            if isinstance(text, str) and text.startswith('Measured fabric contact: '):
                contact = text.removeprefix('Measured fabric contact: ')
        counts['missed'] += contact in ('missed', 'contact-missed')
        counts['integrationRejected'] += contact == 'integration-rejected'
        if 'grip' in physical and physical['grip'] is None:
            counts['noGrip'] += 1
            last = decode(decode(row.get('fabricContact')).get('last'))
            absent.append(dict(targetDriftMm=last.get('targetDriftMm'),
                               handToClothMm=last.get('handToClothMm', physical.get('handToClothMm')),
                               travelM=physical.get('travelM')))
        elif decode(physical.get('grip')).get('hand') in ('left', 'right'):
            counts['gripPresent'] += 1
        else:
            counts['gripUnknown'] += 1
    return dict(results=len(rows), **{k: counts[k] for k in
                ('missed', 'integrationRejected', 'noGrip', 'gripPresent', 'gripUnknown')},
                noGripMetrics=stats(absent, ('targetDriftMm', 'handToClothMm', 'travelM')))


def _native(db, start, end, delegated):
    receipts = []
    invalid = matched = failed = 0
    for op, body in db.execute('SELECT operation,body FROM native_motion_outcomes '
                               'WHERE finished>=? AND finished<?', (start, end)):
        try:
            row = decode(zlib.decompress(body))
        except (TypeError, zlib.error):
            row = {}
        if not op or row.get('operationId') != op:
            invalid += 1
            continue
        if row.get('action') != 'grasp_fabric':
            continue
        receipt = decode(row.get('receipt'))
        if receipt.get('id') != op:
            invalid += 1
            continue
        receipts.append(receipt)
        matched += op in delegated
        failed += row.get('status') == 'failed'
    return dict(**_grips(receipts), failed=failed, linkedDelegatedResults=matched,
                invalidNativeRows=invalid)


def _ledger(db, start, end):
    counts, reasons = Counter(), Counter()
    timeline = defaultdict(list)
    phone, devices, grasps = {}, [], {}
    prior_rejection = {}
    for (body,) in db.execute('SELECT body FROM resident_experience_events ORDER BY seq'):
        row = decode(body)
        at, kind = row.get('at'), row.get('kind')
        goal, op = row.get('goalId'), row.get('operation')
        if not number(at):
            continue
        if kind == 'device observation' and isinstance(op, str) and op:
            receipt = row.get('receiptAt')
            if number(receipt) and receipt <= at:
                devices.append((op, at, receipt))
            continue
        if not isinstance(goal, str) or not goal:
            continue
        inside = start <= at < end
        if kind == 'resident physical goal':
            timeline[goal].append((at, 'goalEdit'))
            previous = row.get('previousGoalId')
            if isinstance(previous, str) and previous and previous != goal:
                timeline[previous].append((at, 'goalEdit'))
        elif kind == 'physical selection':
            timeline[goal].append((at, 'selection'))
            if not inside:
                continue
            counts['selectionNotices'] += 1
            if row.get('status') == 'not-started':
                counts['notStarted'] += 1
                reason = _reason(row)
                reasons[reason] += 1
                action = row.get('action')
                if reason != 'other' and isinstance(action, str) and action:
                    key = (reason, action)
                    revision = (goal, row.get('goalRevision'))
                    if key in prior_rejection and prior_rejection[key] != revision:
                        counts['sameBlockerAndActionAcrossRevisions'] += 1
                    prior_rejection[key] = revision
        elif kind == 'decision and dispatch result' and row.get('source') == 'resident SenseNova':
            if op and row.get('outcome') == 'started':
                timeline[goal].append((at, 'dispatch'))
                counts['dispatches'] += inside
        elif kind == 'action result' and isinstance(op, str) and op:
            timeline[goal].append((at, 'result'))
            if row.get('action') == 'phone':
                phone[op] = goal
            if inside and row.get('action') == 'grasp_fabric':
                grasps[op] = row
    delays = []
    for op, at, receipt in devices:
        if op in phone:
            timeline[phone[op]].append((at, 'deviceEvidence'))
            if start <= at < end:
                delays.append(dict(seconds=round(at - receipt, 3)))
    executed = [r for r in grasps.values() if r.get('executed') is True]
    report = {k: counts[k] for k in ('selectionNotices', 'dispatches', 'notStarted',
                                     'sameBlockerAndActionAcrossRevisions')}
    report['rejections'] = {k: reasons[k] for k in ('occupiedHand', 'obstructed', 'unreachable', 'other')}
    report['delegatedFabricGrasps'] = dict(results=len(grasps), executed=len(executed),
        failedAmongExecuted=sum(r.get('status') == 'operation-failed' for r in executed),
        executedContact=_grips(executed))
    report['phoneReceiptToLedgerSeconds'] = stats(delays, ('seconds',))['seconds']
    return report, timeline, grasps


def _overlap(db, start, end, timeline):
    """Match device events to the originating goal by operation, never by time alone."""
    counts = Counter()
    delays = []
    for at, ms, req, resp in db.execute(
            "SELECT started,elapsed,request,response FROM model_calls WHERE kind='resident_decision' "
            "AND started>=? AND started<?", (start, end)):
        counts['calls'] += 1
        obs = last_content(decode(req).get('messages'))
        choices = decode(resp).get('choices')
        first = decode(choices[0]) if isinstance(choices, list) and choices else {}
        reply = last_content([first.get('message')])
        if not obs or not reply:
            continue
        counts['decodedPairs'] += 1
        goal = decode(obs.get('novaGoal')).get('id')
        if not isinstance(goal, str) or not goal or not number(ms) or ms < 0:
            continue
        counts['timedPairsWithGoal'] += 1
        proposed = bool(decode(reply.get('novaGoal')))
        counts['withGoalProposal'] += proposed
        until = at + ms / 1000
        changes = [(t, kind) for t, kind in timeline.get(goal, ()) if at < t <= until]
        if changes:
            counts['withInterveningEvidence'] += 1
            counts['goalProposalWithInterveningEvidence'] += proposed
            counts.update({kind for _, kind in changes})
            delays.append(dict(seconds=round(until - min(t for t, _ in changes), 3)))
    return dict(**{k: counts[k] for k in ('calls', 'decodedPairs', 'timedPairsWithGoal', 'withGoalProposal',
        'withInterveningEvidence', 'goalProposalWithInterveningEvidence')},
        callsByInterveningEvent={k: counts[k] for k in ('goalEdit', 'dispatch', 'selection', 'result', 'deviceEvidence')},
        firstInterveningEventToReplySeconds=stats(delays, ('seconds',))['seconds'])


def audit(path, start, end):
    if end <= start:
        raise ValueError('Expected a positive window')
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        ledger = overlap = native = None
        grasps = {}
        if 'resident_experience_events' in tables:
            ledger, timeline, grasps = _ledger(db, start, end)
            if 'model_calls' in tables:
                overlap = _overlap(db, start, end, timeline)
        if 'native_motion_outcomes' in tables:
            native = _native(db, start, end, grasps)
            if ledger is None:
                native['linkedDelegatedResults'] = None
        return dict(windowEpoch=[start, end], metricsOrder=['known', 'min', 'median', 'max'],
                    journal=ledger, nativeFabricGraspsAllActors=native, quinnHttp=overlap)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('db', type=Path)
    parser.add_argument('--start', required=True, type=timestamp)
    parser.add_argument('--end', required=True, type=timestamp)
    parser.add_argument('--compact', action='store_true')
    args = parser.parse_args()
    print(json.dumps(audit(args.db, args.start, args.end), indent=None if args.compact else 2,
                     separators=(',', ':'), allow_nan=False))
