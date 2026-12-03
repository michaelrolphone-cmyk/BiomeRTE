"""Evidence for one claimed delegation, independent of its terminal decision."""
import hmac
import time

from .api import op, validate, schema
from .store import Fault, digest, text
from . import shared_streams

EXPIRED = 'Delegation worker contact expired; external effects are unknown'
WINDOW = 'automation.grok-lease.window'


def principal(ctx):
    return getattr(ctx, 'authenticated_actor', ctx.actor)


def bind_claim(tx, ctx, wait, proof):
    if proof:
        if not 32 <= len(proof) <= 128:
            raise Fault('Use a private high-entropy claim proof of 32 to 128 characters')
        tx.put('_delegation_claim_proofs', wait['id'], digest(proof))
    wait['claim_actor'] = principal(ctx)


def check_live_claim(tx, ctx, wait, proof):
    if wait.get('claim_actor') and wait['claim_actor'] != principal(ctx):
        raise Fault('Delegation claimed by another authenticated actor', 403)
    secret = tx.get('_delegation_claim_proofs', wait['id'])
    if secret and not hmac.compare_digest(digest(proof), secret):
        raise Fault('Original private claim proof required', 403)
    return bool(secret)


def authorize_claim(tx, ctx, wait, claimant, proof='', claim_request_id=''):
    if not claimant or wait.get('claimant') != claimant:
        raise Fault('Delegation claimant mismatch', 403)
    actor = principal(ctx)
    if check_live_claim(tx, ctx, wait, proof):
        return 'claim_credential'
    # Legacy callers can attach an account-attributed report using their original
    # signed claim request. A shared operator key does not identify a bot session.
    if not claim_request_id:
        raise Fault('Original signed claim request ID required', 403)
    original = tx.get('_receipt', digest([ctx.actor, claim_request_id]), {})
    result = original.get('result') or {}
    if (original.get('operation') not in ('delegation.claim', 'delegation.worker.claim') or
            original.get('authenticated_actor') != actor or result.get('id') != wait['id'] or
            result.get('claimant') != claimant):
        raise Fault('Original signed claim receipt does not match', 403)
    return 'original_account_claim_receipt'


def record_late(tx, ctx, wait, claimant, result, error, proof, claim_request_id):
    if wait.get('error') != EXPIRED or wait.get('state') != 'failed' or not wait.get('contact_deadline'):
        raise Fault('Delegation already resolved', 409)
    attribution = authorize_claim(tx, ctx, wait, claimant, proof, claim_request_id)
    if result is not None:
        validate(schema(wait['answer_schema']), result)
        outcome = {'reported_result':result}
    else:
        outcome = {'reported_error':text(error, 'error', 4000)}
    current = wait.get('late_outcome')
    if current:
        if all(current.get(k) == v for k, v in outcome.items()) and current['actor'] == principal(ctx):
            return wait
        raise Fault('Conflicting late delegation report', 409)
    wait['late_outcome'] = dict(outcome, claimant=claimant, actor=principal(ctx),
                                attribution=attribution, recorded_at=time.time())
    link_run(tx, wait)
    return tx.put('waits', wait['id'], wait)


def link_run(tx, wait):
    run = tx.need('runs', wait['run'])
    refs = run.setdefault('delegation_evidence', [])
    if wait['id'] not in refs:
        refs.append(wait['id'])
        tx.put('runs', run['id'], run)


@op('delegation.link_evidence', 'id:str key:str rev:str')
def link_evidence(tx, ctx, id, key, rev):
    """Attach an immutable operator observation to its original delegation and run."""
    if ctx.permissions is not None:
        raise Fault('Operator evidence attribution required', 403)
    from .process import delegation
    from .knowledge import get
    wait = delegation(tx, id)
    rec = get(tx, ctx, key, rev)
    body = rec.get('body')
    if (rec.get('type') != 'delegation_evidence' or not isinstance(body, dict) or
            (body.get('delegation_id'), body.get('run'), body.get('claimant')) !=
            (id, wait['run'], wait.get('claimant'))):
        raise Fault('Evidence does not identify this exact run and claim', 409)
    refs = wait.setdefault('evidence_revisions', [])
    if any(r['rev'] == rev for r in refs):
        return wait
    if len(refs) >= 32:
        raise Fault('Delegation evidence reference limit reached', 409)
    refs.append({'key':key, 'rev':rev, 'linked_by':principal(ctx), 'attribution':'operator_observation'})
    link_run(tx, wait)
    return tx.put('waits', id, wait)


def window_body(tx, ctx, body, correlation):
    """Produce a bound-window announcement from two current, guarded controller rows."""
    from .process import delegation
    if not (body.get('event') in ('both_bound','start','window_start') or
            'bound_at' in body or 'bound' in body or
            ('leases' in body and not body.get('event') and not body.get('type'))):
        return {k:v for k,v in body.items() if k not in ('claim_proof','claim_request_id')}, False
    wait = delegation(tx, text(body.get('delegation_id'), 'delegation_id'))
    claimant = body.get('claimant')
    authorize_claim(tx, ctx, wait, claimant, body.get('claim_proof',''), body.get('claim_request_id',''))
    context = wait.get('context', {})
    now = time.time()
    if (wait.get('to') != 'grok' or wait['state'] != 'open' or
            tx.need('runs', wait['run'])['state'] != 'running' or
            wait.get('contact_deadline', now+1) <= now or not correlation or
            context.get('correlation') != correlation):
        raise Fault('No live Grok claim for this correlation', 409)
    expected = context.get('lease_window')
    requested = body.get('leases')
    if not isinstance(expected, list) or len(expected) != 2 or not isinstance(requested, list) or len(requested) != 2:
        raise Fault('Declare two exact lease_window entries in delegation context and send their lease IDs', 409)
    rows = []
    for entry, ref in zip(expected, requested):
        lease_id = (ref.get('lease') or ref.get('id')) if isinstance(ref, dict) else ref
        if not isinstance(lease_id, str) or not isinstance(entry, dict):
            raise Fault('Invalid lease window member', 409)
        lease = tx.need('leases', lease_id)
        if (lease.get('owner') != ctx.actor or lease.get('authenticated_owner', lease.get('owner')) != principal(ctx)):
            raise Fault('Lease belongs to another authenticated principal', 403)
        if (lease.get('contract') not in ('robot.vision.status:1', 'robot.vision.stream:1') or
                any(not entry.get(k) or entry[k] != lease.get(k) for k in ('task','contract','resource'))):
            raise Fault('Lease does not match the requested task, contract and resource', 409)
        anchor = shared_streams.root(tx, lease)
        guard = tx.get('guards', anchor.get('guard',''), {})
        if (lease.get('state') != 'bound' or lease.get('shared_owner_released') or anchor.get('state') != 'bound' or
                guard.get('holder') != anchor['id'] or guard.get('generation') != anchor['generation'] or
                guard.get('resource') != lease['resource']):
            raise Fault('Lease window requires two currently bound provider fences', 409)
        rows.append({'lease':lease_id, 'resource':lease['resource'], 'task':lease['task'], 'contract':lease['contract'],
                     'state':'bound', 'generation':anchor['generation'], 'observed_at':now})
    if rows[0]['resource'] == rows[1]['resource'] or rows[0]['task'] == rows[1]['task']:
        raise Fault('Two distinct robot resources and tasks required', 409)
    for row in rows:
        lease = tx.need('leases', row['lease'])
        windows = lease.setdefault('delegation_windows', {})
        if wait['id'] not in windows and len(windows) >= 32:
            raise Fault('Lease delegation window limit reached', 409)
        windows[wait['id']] = row['generation']
        tx.put('leases', row['lease'], lease)
    return {'delegation_id':wait['id'], 'run':wait['run'], 'claimant':claimant, 'event':'both_bound',
            'bound_at':now, 'leases':rows}, True


def record_release(tx, ctx, lease, previous_generation):
    # cap.release has passed ownership and generation checks, and performed an
    # actual transition. Retain its signed request beyond operational receipt TTL.
    for wait_id, observed_generation in lease.get('delegation_windows', {}).items():
        wait = tx.get('waits', wait_id)
        if not wait:
            continue
        receipts = wait.setdefault('lease_release_receipts', [])
        if any(r['lease'] == lease['id'] and r['observed_generation'] == observed_generation for r in receipts):
            continue
        row = {'lease':lease['id'], 'task':lease['task'], 'resource':lease['resource'],
               'observed_generation':observed_generation, 'previous_generation':previous_generation,
               'released_generation':lease['generation'], 'released_at':lease.get('released_at', time.time()),
               'actor':principal(ctx), 'state':'subscription_released' if lease.get('shared_owner_released') else lease['state']}
        signed = getattr(ctx, 'signed_release', None)
        if signed is not None:
            row['signed_request'] = signed
        receipts.append(row)
        tx.put('waits', wait_id, wait)
        link_run(tx, wait)
