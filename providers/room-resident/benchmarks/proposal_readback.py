"""Apply recorded, budget-attested model choices to the same disposable fixture.

No inference or live dispatch. Use a candidate script by absolute path from
the corresponding source tree with PYTHONHASHSEED=0 and PYTHONPATH=.
The only effect-capable target here is the disposable Board. Setup commands
and motor delegation proposals never earn credit. No Room message is sent.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import brain
import phone_control
import quinn_config
import resident_interface
if __package__:
    from . import independent_goals as cases
else:
    import independent_goals as cases


def readback(raw, lane_settings):
    config=quinn_config.default()
    lane=next(x for x in config['lanes'] if x['id']=='critical')
    lane.update(lane_settings)
    config=quinn_config.validate(config)
    case=raw['task']
    if case not in cases.CASES:
        raise ValueError('Unknown offline case')
    with cases.session('independent-'+case) as s:
        board,_,bundle=cases.prepare(s,case,config,lane)
        before=board.readback()
        if (sha256(bundle['screen']).hexdigest()!=raw['screen'] or before!=raw['before']):
            raise ValueError('The observation does not match this recorded choice')
        result=dict(operation=None)
        if raw.get('valid') is True and raw.get('finish')=='stop' and raw.get('proposal'):
            try:
                decision=brain.parse(json.dumps(resident_interface.decode(raw['proposal'])))
                if decision.get('action')=='phone' and case in cases.DIRECT:
                    command=phone_control.model_action(decision)
                    result['operation']=board.apply(command['target'],command.get('input') or {})
            except (ValueError,KeyError,TypeError) as exc:
                result['rejection']=type(exc).__name__
        after=board.readback()
        def goal(state):
            if case=='navigate':
                return state['package']==cases.BOARD
            return 'Kestrel' in (state['strip'],state['tray'])
        return dict(result,after=after,goalBefore=goal(before),goalAfter=goal(after),
                    accomplished=bool(result['operation'] and not goal(before) and goal(after)))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('file',type=Path)
    p.add_argument('--arm',required=True)
    args=p.parse_args()
    dataset=json.loads(args.file.read_text())
    rows=[r for r in dataset['trials'] if r['arm']==args.arm]
    if not rows:
        p.error('No receipts for this arm')
    for row in rows:
        result=readback(row,dataset['lane'])
        if result!=row['readback']:
            raise ValueError('Independent readback differs in '+row['task'])
        print(json.dumps(dict(case=row['task'],**result)))
