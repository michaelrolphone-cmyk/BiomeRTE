"""Check random concurrent lease histories against a single-owner resource model."""
import argparse
import asyncio
import itertools
import json
import pathlib
import random
import tempfile
import time
from collections import Counter
from types import SimpleNamespace

from biomerte.app import Application, initialize
from biomerte.managed_execution import ManagedExecution, resource_key
from biomerte.placement import identity
from biomerte.store import Fault


def generate(resource, state, index, rng):
    holder, generation = state
    contenders = [(f'client-{i}', identity(f'client-{i}', 'core.echo:1', resource, {})) for i in range(6)]
    rng.shuffle(contenders)
    def acquire(task, lease):
        return dict(name='cap.acquire', lease=lease, args=dict(contract='core.echo:1', resource=resource,
                                                               task=task, enqueue=False))
    if not holder:
        return [acquire(*c) for c in contenders[:4]]
    candidate = next(c for c in contenders if c[1] != holder)
    invoke_generation = generation - (rng.random() < .2)
    operations = [acquire(*candidate),
                  dict(name='cap.renew', lease=holder, args=dict(lease=holder, generation=generation)),
                  dict(name='cap.invoke', lease=holder, args=dict(lease=holder, operation='call-'+str(index),
                       inputs={'value': index}, generation=invoke_generation, release_after_result=False)),
                  dict(name='cap.release', lease=holder, args=dict(lease=holder, generation=generation))]
    rng.shuffle(operations)
    return operations


def transition(state, event):
    holder, generation = state
    name, lease = event['name'], event['lease']
    status, new_generation = event['response']
    if name == 'cap.acquire':
        allowed, next_state = not holder, (lease, generation+1)
    elif name == 'cap.release':
        allowed = holder == lease and generation == event['args']['generation']
        next_state = ('', generation+1)
    elif name == 'cap.renew':
        allowed = holder == lease and generation == event['args']['generation']
        next_state = (lease, generation+1)
    else:
        allowed = holder == lease and generation == event['args']['generation']
        next_state = state
    if not allowed:
        return state if status == 409 else None
    if status == 200 and new_generation == next_state[1]:
        return next_state
    return None


def linearizes(start, end, batch):
    # Windows touch disjoint resources. An event ending before another starts
    # must precede it in every candidate serialization. Each barrier checks the
    # guard AND every lease row, including after the very last release.
    for order in itertools.permutations(batch):
        if any(a['start_ns'] > b['end_ns'] for i,a in enumerate(order) for b in order[i+1:]):
            continue
        state = start
        for event in order:
            state = transition(state, event)
            if state is None:
                break
        if state == end:
            return True
    return False


async def check(count, seed):
    rng = random.Random(seed)
    stats = Counter()
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as directory:
        config = initialize(directory, 'lease-history')
        app = Application(directory, controller_runtime=dict(authority_kind='controller', service_id='history',
                                                           authority_id=config['node'], site=config['site']))
        engine = ManagedExecution(SimpleNamespace(app=app, require_effect=lambda: None))
        resources = ['load-'+str(i) for i in range(3)]
        states = {r:('', 0) for r in resources}
        for resource in resources:
            app.call('cap.offer', dict(provider='builtin', contract='core.echo:1',
                                       resource=resource, capacity=1), resource+'-offer')
        def observed(tx, resource):
            guard = tx.get('guards', resource, {'holder':'','generation':0})
            active = [r for r in tx.rows('leases') if r['resource']==resource and r['state'] in ('bound','fencing')]
            assert len(active) <= 1, ('double grant', resource, active)
            assert [(r['id'],r['generation']) for r in active] == (
                [(guard['holder'], guard['generation'])] if guard['holder'] else []), ('guard/lease mismatch',resource)
            return guard['holder'], guard['generation']

        async def execute(event):
            name, args = event['name'], event['args']
            msg = dict(type='call', envelope=dict(operation=name, arguments=args))
            event['start_ns'] = time.monotonic_ns()
            try:
                value, _, _ = await engine.write(resource_key(msg), lambda: app.call(
                    name, args, 'history-'+str(event['index'])), message=msg)
                assert value.get('lease' if name=='cap.invoke' else 'id') == event['lease']
                assert value['state'] == {'cap.acquire':'bound','cap.renew':'bound',
                                          'cap.release':'released','cap.invoke':'succeeded'}[name]
                event['response'] = (200, value['generation'])
            except Fault as error:
                event['response'] = (error.status, None)
            event['end_ns'] = time.monotonic_ns()
            stats[(name,event['response'][0])] += 1
        total = rounds = 0
        try:
            while total < count:
                batch = []
                for resource in resources:
                    for event in generate(resource, states[resource], total, rng)[:count-total]:
                        event.update(resource=resource, index=total)
                        batch.append(event)
                        total += 1
                rng.shuffle(batch)
                await asyncio.gather(*(execute(e) for e in batch))
                for resource in resources:
                    end = await engine.read(app.stores['site'].execute,
                                            lambda tx: observed(tx, resource), False, True)
                    events = [e for e in batch if e['resource']==resource]
                    if not linearizes(states[resource], end, events):
                        raise AssertionError(dict(resource=resource, initial=states[resource], final=end, history=events))
                    states[resource] = end
                rounds += 1
        finally:
            await engine.close()
            for store in app.stores.values():
                store.close()
    return dict(format='managed-lease-history/1', seed=seed, operations=total, resources=3, rounds=rounds,
                call_counts={f'{op} {s}':n for (op,s),n in sorted(stats.items())}, violations=0,
                elapsed_s=round(time.monotonic()-started,3),
                boundary='ManagedExecution writer and SQLite WAL; trusted local operator; placement held constant; witness transport excluded')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ops',type=int,default=10000)
    parser.add_argument('--seed',type=int,default=712)
    parser.add_argument('--out',type=pathlib.Path,required=True)
    args=parser.parse_args()
    report=asyncio.run(check(args.ops,args.seed))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report,indent=2)+'\n')
