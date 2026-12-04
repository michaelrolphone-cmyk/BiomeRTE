"""Ownership receipts for the BPMN idle maintenance and review activities."""
from .api import op
from .assistant_routing import selectable_work
from .store import Fault, digest


def owned_run(tx, ctx, name):
    origin = getattr(ctx, 'workflow', None)
    if not origin or origin['name'] != name:
        raise Fault('Maintenance activity requires its owning workflow', 403)
    run = tx.need('runs', origin['run_id'])
    if run['name'] != name or run['state'] != 'running' or run['rev'] != origin['revision']:
        raise Fault('Maintenance workflow ownership changed', 409)
    return run


def bound_idle(tx, frame, parent):
    cycle, role = frame['cycle_id'], frame['responsibility_id']
    receipt = tx.need('assistant_finalizations', cycle)
    coverage = receipt['coverage']
    cycle_input = tx.need('assistant_cycle_inputs', cycle)
    r = tx.need('assistant_responsibilities', role)
    return (coverage.get('owner_run') == parent and r.get('coverage') == coverage
            and cycle_input['responsibility_id'] == role and r['desired'] == 'run'
            and r['epoch'] == receipt['epoch'] == frame['owner_epoch'] == cycle_input['owner_epoch']
            and not r.get('active_cycle'))


def available(tx, role):
    from .assistant_maintenance_queue import quality_projects
    if not quality_projects(tx, role):
        return False
    if any(selectable_work(tx, item, role) or (item.get('assigned') == role and item['state'] == 'running')
           for item in tx.matching('work', states=('open', 'running'))):
        return False
    if any(row['responsibility_id'] == role for kind in ('assistant_episodes', 'assistant_background')
           for row in tx.matching(kind, states=('running',))):
        return False
    active = tx.get('assistant_maintenance_active', role)
    if active:
        receipt = tx.need('assistant_maintenance_receipts', active)
        owner = tx.need('assistant_responsibilities', role)
        if (receipt['owner_epoch'] == owner['epoch'] and receipt['phase'] == 'scan'
                and tx.get('runs', receipt['run_id'], {}).get('state') == 'running'):
            return False
    return True


def record_due(tx, r, cycle):
    from .assistant_maintenance_queue import quality_projects
    if quality_projects(tx, r['id']) and not due_wake(tx, r['id'], r['epoch']):
        policy = tx.get('assistant_quality_policies', r['id'], {})
        tx.put('assistant_maintenance_due', r['id'], {'cycle_id': cycle, 'epoch': r['epoch'],
                                                     'policy_revision': policy.get('revision')})


def due_wake(tx, role, epoch):
    pending = tx.get('assistant_maintenance_due', role, {})
    policy = tx.get('assistant_quality_policies', role, {})
    if pending.get('epoch') == epoch and pending['policy_revision'] == policy.get('revision'):
        if tx.need('assistant_idle_wakes', pending['cycle_id'])['period_elapsed']:
            return pending


@op('assistant.maintenance_facts', 'frame:obj', False)
def facts(tx, ctx, frame):
    run = owned_run(tx, ctx, 'assistant.cycle_commit')
    pending = due_wake(tx, frame['responsibility_id'], frame['owner_epoch'])
    ready = bool(pending and not frame.get('assignment') and bound_idle(tx, frame, run['id'])
                 and available(tx, frame['responsibility_id']))
    return {'period_elapsed': bool(pending), 'available': ready}


@op('assistant.maintenance_admit', 'frame:obj')
def admit(tx, ctx, frame):
    run = owned_run(tx, ctx, 'assistant.quality_scan')
    if not run['parent']:
        raise Fault('Maintenance requires a finalized idle cycle', 403)
    parent = tx.need('runs', run['parent'])
    cycle, role = frame['cycle_id'], frame['responsibility_id']
    if (parent['name'] != 'assistant.cycle_commit'
            or not any(t['at'] == 'run_scan' and t.get('child') == run['id'] for t in parent['tokens'])
            or not bound_idle(tx, frame, parent['id'])):
        return {'admitted': False}
    old = tx.get('assistant_maintenance_receipts', cycle)
    if old:
        return {'admitted': old['run_id'] == run['id']}
    pending = due_wake(tx, role, frame['owner_epoch'])
    if not pending or not available(tx, role):
        return {'admitted': False}
    receipt = {'run_id': run['id'], 'responsibility_id': role, 'cycle_id': cycle,
               'timer_cycle': pending['cycle_id'], 'owner_epoch': frame['owner_epoch'], 'phase': 'scan'}
    tx.drop('assistant_maintenance_due', role)
    tx.put('assistant_maintenance_receipts', cycle, receipt)
    tx.put('assistant_maintenance_active', role, cycle)
    return {'admitted': True}


def owned_scan(tx, ctx, frame):
    run = owned_run(tx, ctx, 'assistant.quality_scan')
    receipt = tx.need('assistant_maintenance_receipts', frame['cycle_id'])
    role = frame['responsibility_id']
    responsibility = tx.need('assistant_responsibilities', role)
    if (receipt['run_id'] != run['id'] or receipt['responsibility_id'] != role
            or receipt['owner_epoch'] != frame['owner_epoch'] or receipt['owner_epoch'] != responsibility['epoch']
            or responsibility['desired'] != 'run'):
        raise Fault('Stale maintenance scan owner', 409)
    return responsibility


@op('assistant.maintenance_review_slot', 'frame:obj')
def review_slot(tx, ctx, frame):
    """Release the source scan lane and coalesce repeated outstanding reviews."""
    from .assistant_maintenance_queue import fingerprint, review_history
    owned_scan(tx, ctx, frame)
    cycle, role = frame['cycle_id'], frame['responsibility_id']
    receipt = tx.need('assistant_maintenance_receipts', cycle)
    finding = tx.need('assistant_quality_findings', frame['finding_id'])
    key = digest([role, frame['owner_epoch'], finding['policy_revision'], fingerprint(finding)])
    prior_id = tx.get('assistant_maintenance_reviews', key)
    if (review_history(tx, finding)
            or prior_id and prior_id != receipt['run_id'] and tx.get('runs', prior_id, {}).get('state') == 'running'):
        return {'requested': False}
    receipt.update(phase='review', finding_id=frame['finding_id'])
    tx.put('assistant_maintenance_receipts', cycle, receipt)
    tx.put('assistant_maintenance_reviews', key, receipt['run_id'])
    return {'requested': True}
