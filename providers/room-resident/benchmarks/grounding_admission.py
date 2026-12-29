"""Check two downstream effects in a fresh temporary World per fixture proposal.

Run with the private JSONL produced from synthetic fixtures. Only operation and
novaGoal enter this test. No worker, device, native action or live conversation
is dispatched. Room receipts live inside a disposable SQLite database.
"""
import argparse
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path

import brain
import resident_interface
import resident_nova
from benchmarks.grounding_cases import trajectory, rubric


def check(case, final):
    if case not in rubric():
        raise ValueError('Only synthetic fixture IDs are supported')
    with closing(trajectory()) as seq:
        for name, session, _ in seq:
            if name == case:
                return _apply(session, final)
    raise ValueError('Missing synthetic fixture')


def _apply(session, final):
    w = session.world
    obs = session.admitted_observation
    before = dict(session.mind.get('novaGoal') or {})
    turn = {k:deepcopy(final[k]) for k in ('operation', 'novaGoal') if k in final}
    decoded = brain.parse(json.dumps(resident_interface.decode(turn)))
    now = session.advance()
    change = resident_nova.apply(w, decoded.get('novaGoal'), obs, 'isolated', now)
    after = session.mind.get('novaGoal') or {}
    result = dict(goalResult=change, before=before.get('state'), after=after.get('state'),
                  identityChanged=after.get('id') != before.get('id'), roomDelivery=None)
    if decoded['action'] == 'room_message':
        if decoded['target'].strip().casefold() not in ('', 'room chat'):
            return dict(result, roomDelivery=False, rejection='invalid Room target')
        try:
            r = w.resident_correspondence(dict(decoded, action='text', target=''), obs,
                                          now, operation='isolated-room', thought='isolated')
        except ValueError as exc:
            return dict(result, roomDelivery=False, rejection=str(exc))
        result.update(roomDelivery=r['ok'])
        if not r['ok']:
            result.update(rejection=r.get('error'))
    return result


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('private_fixtures', type=Path)
    args = p.parse_args()
    for line in args.private_fixtures.read_text().splitlines():
        row = json.loads(line)
        receipt = None
        if isinstance(row.get('final'), dict):
            receipt = check(row['case'], row['final'])
        print(json.dumps(dict(case=row['case'], layout=row['layout'],
                              finalSha256=row.get('finalSha256'), admission=receipt)))
