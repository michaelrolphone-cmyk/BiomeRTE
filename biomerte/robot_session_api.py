"""Agent operations for one exclusive, persistent robot provider lease."""
import time

from . import providers
from .api import ident, op
from .store import Fault, uid

CONTRACT = 'robot.session.control:1'
MAX_SESSION_S = 7200


def ttl(seconds):
    if type(seconds) is not int or not 1 <= seconds <= 90:
        raise Fault('Session renewal window must be 1–90 seconds')
    return seconds


def owned(tx, ctx, key, generation=None):
    lease = tx.need('leases', key)
    if lease['contract'] != CONTRACT or lease.get('owner') != ctx.actor:
        raise Fault('Robot session belongs to another actor or contract', 403)
    if generation is not None and generation != lease['generation']:
        raise Fault('Superseded robot session generation', 409)
    return lease


def issue(tx, ctx, lease, action, arguments, op_id, seconds=90, close=False):
    inputs = dict(action=action, arguments=arguments, ttl_s=ttl(seconds))
    result = providers.dispatch(tx, ctx, lease['id'], inputs, ident(op_id),
                                release_after_result=close, generation=lease['generation'])
    return {'session_id': lease['id'], 'generation': lease['generation'],
            'operation': op_id, 'state': result['state'], 'status_query': result['status_query']}


@op('session.acquire', 'robot:str task:str purpose:str ttl_s?:int')
def acquire(tx, ctx, robot, task, purpose, ttl_s=90):
    """Reserve the robot and enqueue the fenced provider open on the same transaction."""
    ttl(ttl_s)
    if not purpose.strip() or len(purpose) > 512:
        raise Fault('A short robot session purpose is required')
    offers = [o for o in tx.matching('offers', 'contract', (CONTRACT,))
              if o.get('state') == 'ready' and
              (o['resource'] == robot or o.get('configuration', {}).get('robot_id') == robot)]
    if len(offers) != 1:
        raise Fault('Expected exactly one ready robot session resource', 409)
    result = providers.acquire(tx, ctx, task, CONTRACT, resource=offers[0]['resource'], enqueue=False)
    lease = tx.need('leases', result['id'])
    session = lease.get('robot_session')
    if session and session['generation'] == lease['generation']:
        if session['purpose'] != purpose:
            raise Fault('Session task already serves another purpose', 409)
        return status(tx, ctx, lease['id'])
    opened = time.time()
    receipt = issue(tx, ctx, lease, 'open', {}, 'robot-open-' + uid(), ttl_s)
    lease['robot_session'] = dict(generation=lease['generation'], purpose=purpose, opened=opened,
                                  expires=opened + ttl_s, last=receipt['operation'])
    tx.put('leases', lease['id'], lease)
    return receipt


@op('session.status', 'session_id:str', False)
def status(tx, ctx, session_id):
    """Read the lease and most recent provider acknowledgement without extending custody."""
    lease = owned(tx, ctx, session_id)
    window = lease.get('robot_session', {})
    last = tx.get('actions', window['last'], {}) if window.get('last') else {}
    outcome = (last.get('result') or {}).get('result') or {}
    state = lease['state']
    if state != 'released':
        if time.time() >= window.get('expires', 0):
            state = 'suspended'
        elif last.get('state') == 'succeeded' and isinstance(outcome, dict) and outcome.get('session_id') == session_id:
            state = outcome.get('state', state)
        elif last.get('state') in ('failed', 'uncertain', 'abandoned') or outcome.get('error'):
            state = 'suspended'
        else:
            state = 'awaiting_provider'
    return dict(session_id=session_id, generation=lease['generation'], state=state,
                resource=lease['resource'], lease_state=lease['state'], expires_at=window.get('expires'),
                last_operation=last.get('id'), provider_result=outcome)


def active_window(tx, ctx, key, generation):
    lease = owned(tx, ctx, key, generation)
    window = lease.get('robot_session') or {}
    if (lease['state'] not in ('bound', 'fencing') or window.get('generation') != generation
            or window.get('expires', 0) <= time.time() or window.get('closing')):
        raise Fault('Robot session suspended, closing or released', 409)
    return lease, window


@op('session.renew', 'session_id:str generation:int ttl_s?:int')
def renew(tx, ctx, session_id, generation, ttl_s=90):
    lease, window = active_window(tx, ctx, session_id, generation)
    expiry = min(window['opened'] + MAX_SESSION_S, time.time() + ttl(ttl_s))
    if expiry <= time.time():
        raise Fault('Robot session reached its maximum duration', 409)
    providers.touch_reservation(tx, lease)
    receipt = issue(tx, ctx, lease, 'renew', {}, 'robot-renew-' + uid(), ttl_s)
    window.update(expires=expiry, last=receipt['operation'])
    tx.put('leases', session_id, lease)
    return dict(receipt, expires_at=expiry)


@op('session.invoke', 'session_id:str generation:int action:str operation:str arguments?:obj')
def invoke(tx, ctx, session_id, generation, action, operation, arguments=None):
    lease, window = active_window(tx, ctx, session_id, generation)
    if action in ('open', 'renew', 'close', 'status'):
        raise Fault('Use the dedicated robot session lifecycle operation')
    return issue(tx, ctx, lease, action, arguments or {}, operation)


@op('session.release', 'session_id:str generation:int')
def release(tx, ctx, session_id, generation):
    lease = owned(tx, ctx, session_id, generation)
    if lease['state'] == 'released':
        return status(tx, ctx, session_id)
    window = lease.get('robot_session') or {}
    if window.get('closing'):
        return status(tx, ctx, session_id)
    receipt = issue(tx, ctx, lease, 'close', {}, 'robot-close-' + uid(), close=True)
    window.update(last=receipt['operation'], closing=True)
    lease['robot_session'] = window
    tx.put('leases', session_id, lease)
    return receipt
