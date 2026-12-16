"""Controller-issued stream grants; payload transport belongs to the live router."""
import base64
import hashlib
import hmac
import json
import time
from .api import op, ident
from .store import Fault, uid, encode
from . import lifecycle
from . import shared_streams, redeployment
import re


def settings(ctx, authority=None):
    secret = ctx.app.config.get('stream_router_secret', '')
    url = ctx.app.config.get('stream_gateway_url', '')
    if authority is not None and authority != ctx.app.node:
        if (ctx.scope != 'site' or not getattr(ctx.app,'controller_runtime',None)
                or authority not in ctx.app.controller_aliases):
            raise Fault('Stream belongs to another controller authority',403)
        legacy = ctx.app.config.get('stream_authorities',{}).get(authority,{})
        secret, url = legacy.get('secret',''), legacy.get('url','')
    if len(secret) < 32 or not url.startswith('wss://'):
        raise Fault('Configure stream_router_secret and a wss stream_gateway_url for the persistent router', 503)
    return secret, url


def authorize(tx, ctx, grant, role='server'):
    if role == 'server':
        shared_streams.consumer(tx, ctx, grant)
        return
    expected = grant['provider']
    if ctx.permissions is not None and ctx.actor != expected:
        raise Fault('Stream attachment identity mismatch', 403)


def valid(tx, ctx, grant):
    authorities = {ctx.app.node}
    if ctx.scope == 'site' and getattr(ctx.app,'controller_runtime',None):
        authorities.update(ctx.app.controller_aliases)
    lease = tx.get('leases', grant['lease'])
    guard = tx.get('guards', lease.get('guard', '')) if lease else None
    if (grant['state'] != 'open' or redeployment.current(tx, grant['resource']) or grant['expires_at'] <= time.time() or
            grant['authority'] not in authorities or grant['realm'] != ctx.scope or
            not lease or lease['state'] != 'bound' or lease['generation'] != grant['generation'] or not guard or
            grant['resource'] != lease.get('resource') or
            any(key in grant and key in lease and grant[key] != lease[key] for key in ('provider', 'contract')) or
            (lease.get('guard_class') == 'read' and grant.get('direction') != 'provider_to_server') or
            (guard['holder'], guard['generation']) != (lease['id'], grant['generation'])):
        raise Fault('Stream authority superseded', 409)
    peer = tx.get('peers', grant['server'])
    provider = tx.get('peers', grant['provider'])
    if (peer and not peer['enabled']) or (provider and not provider['enabled']):
        raise Fault('Stream identity revoked', 403)
    # Grants restored from older checkpoints may predate per-slot guard metadata.
    return dict(grant, guard=lease['guard'])


def token(ctx, grant, role, consumer=''):
    secret, unused = settings(ctx, grant['authority'])
    payload = dict(grant, role=role, credential_expires_at=min(grant['expires_at'], time.time() + 120))
    payload.update(attachment_id=uid(), consumer=consumer)
    raw = encode(payload).encode()
    signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(raw).decode().rstrip('=') + '.' + signature


def stream_interface(stream):
    direction = stream.get('direction', 'provider_to_server')
    delivery = stream.get('delivery', 'supersedable')
    if direction not in ('provider_to_server', 'server_to_provider', 'bidirectional'):
        raise Fault('Invalid stream direction')
    if delivery not in ('supersedable', 'ordered', 'ack_required'):
        raise Fault('Invalid delivery policy')
    limits = {}
    for key, default, maximum in (('max_message_bytes', 1048576, 4194304),
                                  ('buffer_depth', 1, 64), ('messages_per_second', 60, 1000)):
        n = stream.get(key, default)
        if type(n) is not int or not 1 <= n <= maximum:
            raise Fault('Invalid stream limit ' + key)
        limits[key] = n
    lanes = stream.get('lanes', ['data'])
    if not isinstance(lanes, list) or not lanes or any(not isinstance(lane, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', lane) for lane in lanes) or len(set(lanes)) != len(lanes):
        raise Fault('Invalid stream lanes')
    policies = stream.get('policies', {})
    if not isinstance(policies, dict) or any(k not in lanes or v not in ('supersedable', 'ordered', 'ack_required') for k,v in policies.items()):
        raise Fault('Invalid per-lane delivery policies')
    return dict(direction=direction, delivery=delivery, limits=limits, policies=policies,
                lanes=lanes, schema=stream.get('schema', {}))


def can_restore(tx, grant, lease):
    if (grant['lease'] != lease['id'] or lease.get('shared_parent') or
            any(key in grant and grant[key] != lease.get(key) for key in ('provider', 'resource', 'contract'))):
        return False
    stream = tx.get('offers', lease.get('offer', ''), {}).get('configuration', {}).get('stream', {})
    if stream.get('enabled') is not True:
        return False
    try:
        interface = stream_interface(stream)
    except Fault:
        return False
    return all(grant.get(key) == value for key, value in interface.items())


@op('stream.open', 'lease:str ttl_seconds?:int renew?:bool')
def open_stream(tx, ctx, lease, ttl_seconds=3600, renew=False):
    secret, url = settings(ctx)
    if not 0 < ttl_seconds <= 86400:
        raise Fault('Invalid stream lifetime')
    l = tx.need('leases', lease)
    if ctx.permissions is not None and l.get('owner') != ctx.actor:
        raise Fault('Lease belongs to another task owner', 403)
    if l['state'] != 'bound' or redeployment.current(tx, l['resource']) or lifecycle.policy(tx, l)['lease_class'] != 'persistent':
        raise Fault('Streaming requires a bound persistent lease', 409)
    subscription = l
    l = shared_streams.root(tx, l)
    if l['state'] != 'bound':
        raise Fault('Provider stream reservation is still fencing', 409)
    lease = l['id']
    offer = tx.need('offers', l['offer'])
    stream = offer.get('configuration', {}).get('stream', {})
    from .providers import read_slot_offer
    if l.get('guard_class') == 'read' and not read_slot_offer(offer):
        raise Fault('Offer now requires the command guard', 409)
    if stream.get('enabled') is not True:
        raise Fault('Offer does not declare a streaming interface', 409)
    if ctx.permissions is not None and not tx.need('peers', ctx.actor)['enabled']:
        raise Fault('Paired server required', 403)
    from .authorization import guard
    guard(tx, 'stream-' + lease, l['contract'], l['resource'], {}, ctx)
    current_guard = tx.need('guards', l['guard'])
    if (current_guard['holder'], current_guard['generation']) != (lease, l['generation']):
        raise Fault('Provider stream reservation is superseded', 409)
    for prior in tx.rows('_stream_grants'):
        if prior['lease'] == lease and prior['state'] == 'open':
            # A persistent lease may be fenced again under the same ID. Its
            # previous grant must not block every reconnect until its TTL ends.
            # Retire only stale authority; valid consumers still share one grant.
            if prior['generation'] != l['generation'] or prior['expires_at'] <= time.time():
                prior.update(state='closed', expires_at=time.time(),
                             closed_reason='lease_refenced_or_grant_expired')
                tx.put('_stream_grants', prior['id'], prior)
                continue
            valid(tx, ctx, prior)
            if (subscription['id'] in prior.get('closed_consumers', [])
                    and not subscription.get('shared_owner_released')):
                prior['closed_consumers'] = [item for item in prior['closed_consumers']
                                             if item != subscription['id']]
                tx.put('_stream_grants', prior['id'], prior)
            member = shared_streams.consumer(tx, ctx, prior, subscription)
            if renew:
                deadline = time.time() + ttl_seconds
                if deadline > prior['expires_at']:
                    prior['expires_at'] = deadline
                    tx.put('_stream_grants', prior['id'], prior)
            unused, prior_url = settings(ctx, prior['authority'])
            return dict(shared_streams.public(tx, prior), url=prior_url.rstrip('/') + '/' + prior['id'],
                        role='server', attachment_credential=token(ctx, prior, 'server', member['id']))
    grant = dict(id=uid(), epoch=uid(), lease=lease, authority=ctx.app.node, site=ctx.app.site,
        realm=ctx.scope, contract=l['contract'], resource=l['resource'], provider=l['provider'],
        generation=l['generation'], server=ctx.actor, state='open', expires_at=time.time() + ttl_seconds,
        **stream_interface(stream))
    tx.put('_stream_grants', grant['id'], grant)
    return dict(shared_streams.public(tx, grant), url=url.rstrip('/') + '/' + grant['id'], role='server', attachment_credential=token(ctx, grant, 'server', subscription['id']))


@op('stream.attach', 'session:str role:str lease?:str', False)
def attach(tx, ctx, session, role, lease=''):
    if role not in ('server', 'provider'):
        raise Fault('Invalid stream role')
    grant = valid(tx, ctx, tx.need('_stream_grants', session))
    authorize(tx, ctx, grant, role)
    unused, url = settings(ctx, grant['authority'])
    member = shared_streams.consumer(tx, ctx, grant, tx.need('leases', lease) if lease else None)['id'] if role == 'server' else ''
    return dict(shared_streams.public(tx, grant), url=url.rstrip('/') + '/' + session, role=role,
                attachment_credential=token(ctx, grant, role, member))


@op('stream.resume', 'task:str contract:str resource:str', False)
def resume(tx, ctx, task, contract, resource):
    # Use the same identity and ownership rules as cap.acquire. This
    # read-only operation can restore a caller's existing subscription.
    from .placement import identity, normalize
    resource, selector = normalize(resource, None)
    lease = tx.need('leases', identity(task, contract, resource, selector))
    if ctx.permissions is not None and lease.get('owner') != ctx.actor:
        raise Fault('Lease belongs to another task owner', 403)
    root = shared_streams.root(tx, lease)
    sessions = [grant for grant in tx.matching('_stream_grants', ('open',))
                if grant['lease'] == root['id'] and grant['generation'] == root['generation']
                and grant['expires_at'] > time.time()]
    if not sessions:
        raise Fault('No current stream for the server subscription', 404)
    if len(sessions) != 1:
        raise Fault('Ambiguous current stream for the server subscription', 409)
    return dict(attach(tx, ctx, sessions[0]['id'], 'server', lease['id']),
                subscription_lease=lease['id'])


@op('stream.inspect', 'session:str', False)
def inspect(tx, ctx, session):
    grant = tx.need('_stream_grants', session)
    if ctx.permissions is not None and ctx.actor != grant['provider']:
        shared_streams.consumer(tx, ctx, grant)
    return shared_streams.public(tx, valid(tx, ctx, grant))


@op('stream.close', 'session:str lease?:str')
def close(tx, ctx, session, lease=''):
    grant = tx.need('_stream_grants', session)
    authorize(tx, ctx, grant)
    member = shared_streams.consumer(tx, ctx, grant, tx.need('leases', lease) if lease else None)
    grant['closed_consumers'] = list(set(grant.get('closed_consumers', []) + [member['id']]))
    from .providers import release
    release(tx, member)
    if not shared_streams.consumers(tx, grant):
        grant.update(state='closed', expires_at=time.time())
    return tx.put('_stream_grants', session, grant)


@op('stream.revoke', 'session:str')
def revoke(tx, ctx, session):
    if ctx.permissions is not None:
        raise Fault('Operator access required', 403)
    grant = tx.need('_stream_grants', session)
    grant.update(state='revoked', expires_at=time.time())
    return tx.put('_stream_grants', session, grant)

@op('stream.list', 'lease?:str', False)
def listing(tx, ctx, lease=''):
    return [g for g in tx.rows('_stream_grants') if (not lease or g['lease'] == lease) and
            (ctx.permissions is None or ctx.actor == g['provider'] or any(l.get('owner') == ctx.actor for l in shared_streams.consumers(tx, g))) and
            g['state'] == 'open' and g['expires_at'] > time.time()]
