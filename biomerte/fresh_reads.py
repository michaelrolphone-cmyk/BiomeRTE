"""Signed, transient fresh samples for expressly opted-in, inputless sensor offers."""
import asyncio
import time
import uuid

from .api import op, validate
from .store import Fault, digest, encode
from . import providers, redeployment

OPERATIONS = frozenset(('cap.read', 'provider.read.wait', 'provider.read.sample'))
MAX_PENDING = 32
MAX_BYTES = 128 * 1024
WAIT_S = 3
PROVIDER_WAIT_S = 8
RELAY_REDELIVERY_S = 1.0
LAN_CHANNEL = object()  # A JSON message cannot claim the private listener's identity.


def scope(tx, ctx, provider, resource, contract):
    if not getattr(ctx, 'fresh_admission', False):
        raise Fault('Fresh reads require a signed managed controller connection', 409)
    offer = tx.need('offers', digest([provider, contract, resource]))
    config = offer.get('configuration') or {}
    if (not providers.read_only_offer(offer) or not providers.admitted(tx, providers.effective_offer(tx, ctx, offer))
            or redeployment.current(tx, resource)):
        raise Fault('Offer is unavailable for fresh sensor samples', 409)
    definition = tx.need('contracts', contract)
    if definition['inputs'] or tx.get('_authorization_protected', digest([contract, resource])):
        raise Fault('This contract requires the ordinary action authorization path', 403)
    if config.get('fresh_samples') is not True:
        raise Fault('Read-only offer uses the audited action path', 409)
    return definition


def bound(tx, ctx, lease, generation, consumer):
    row = tx.need('leases', lease)
    tx._session_write_allowed('leases', lease, row)
    if row.get('offer') != digest([row['provider'], row['contract'], row['resource']]):
        raise Fault('Fresh sample lease no longer matches its offer', 409)
    actor = getattr(ctx, 'authenticated_actor', ctx.actor)
    if consumer and (row.get('owner') != ctx.actor or row.get('authenticated_owner', row['owner']) != actor):
        raise Fault('Signed actor does not own this reservation', 403)
    guard = tx.need('guards', row['guard'])
    if (row['state'] != 'bound' or row['generation'] != generation or guard['generation'] != generation
            or guard['holder'] != row['id'] or row.get('shared_parent')):
        raise Fault('Fresh sample lease generation is no longer bound', 409)
    idle = providers.reservation_policy(tx, row).get('idle_seconds')
    if idle:
        activity = tx.get('_reservation_activity', lease)
        if (not activity or activity.get('generation') != generation
                or time.time() >= activity['at'] + idle):
            raise Fault('Fresh sample reservation expired', 409)
    return row


@op('cap.read', 'lease:str generation:int not_before_ms:int', False)
def read(tx, ctx, lease, generation, not_before_ms):
    """Read a new signed sensor observation at or after a UTC millisecond cutoff."""
    row = bound(tx, ctx, lease, generation, True)
    if not 0 < not_before_ms <= time.time_ns() // 1_000_000:
        raise Fault('Freshness cutoff must be a past UTC millisecond timestamp')
    scope(tx, ctx, row['provider'], row['resource'], row['contract'])
    return {k: row[k] for k in ('id', 'generation', 'guard', 'offer', 'provider', 'resource', 'contract')}


@op('provider.read.wait', 'provider:str resource:str contract:str', False)
def wait(tx, ctx, provider, resource, contract):
    """Await one authorized fresh-sample request for this exact sensor offer."""
    if ctx.actor != provider or ctx.permissions is None:
        raise Fault('An independent signed provider identity is required', 403)
    providers.executor(tx, ctx, provider)
    scope(tx, ctx, provider, resource, contract)
    return {}


@op('provider.read.sample', 'provider:str resource:str contract:str lease:str generation:int nonce:str observed_at_ms:int source_id:str result:obj', False)
def submit(tx, ctx, provider, resource, contract, lease, generation, nonce, observed_at_ms, source_id, result):
    """Supply one signed observation from a sensor in response to a controller nonce."""
    if ctx.actor != provider or ctx.permissions is None:
        raise Fault('An independent signed provider identity is required', 403)
    providers.executor(tx, ctx, provider)
    definition = scope(tx, ctx, provider, resource, contract)
    row = bound(tx, ctx, lease, generation, False)
    if (row['provider'], row['resource'], row['contract']) != (provider, resource, contract):
        raise Fault('Sample does not match the held offer', 403)
    if (len(nonce) != 32 or not 0 < len(source_id) <= 200 or
            not 0 < observed_at_ms <= time.time_ns() // 1_000_000 or
            len(encode(result).encode()) > MAX_BYTES):
        raise Fault('Invalid fresh sample provenance, size or observation timestamp')
    validate(definition['outputs'], result)
    return {}


class Rendezvous:
    def __init__(self):
        self.requests = {}
        self.waiting = {}
        self.checks = []
        self.check_task = None

    async def authorize(self, daemon, envelopes):
        daemon.require_effect()
        future = asyncio.get_running_loop().create_future()
        self.checks.append((envelopes, future))
        if self.check_task is None or self.check_task.done():
            self.check_task = asyncio.create_task(self.check_snapshots(daemon))
        values = await future
        daemon.require_effect()
        return values

    async def check_snapshots(self, daemon):
        while self.checks:
            batch, self.checks = self.checks, []
            try:
                values = await daemon.execution.read(daemon.authority.fresh_authorize,
                                                      [envelopes for envelopes, future in batch])
            except Exception as error:
                values = [error] * len(batch)
            for (_, future), value in zip(batch, values):
                if not future.done():
                    if isinstance(value, Exception):
                        future.set_exception(value)
                    else:
                        future.set_result(value)

    async def authorize_read(self, daemon, envelopes, deadline):
        """Witness the bound reader and all signers before disclosing a challenge or sample."""
        execution = daemon.execution
        while asyncio.get_running_loop().time() < deadline:
            before = execution.sequence
            values = await self.authorize(daemon, envelopes)
            current = execution.transaction_finished
            if current is not None:
                await asyncio.shield(current)
            if execution.published > before:
                # Publication could have trimmed changes since the signed read's snapshot.
                continue
            reader = values[0]
            lease, resource = reader['id'], reader['resource']
            keys = {('lease', lease), ('stream_lease', lease), ('guard', reader['guard']),
                    ('offer', reader['offer']), ('stream_config', resource),
                    ('credential', reader['provider']), ('fresh_activity', lease),
                    ('fresh_contract', reader['contract']), ('fresh_allocation', 'current'),
                    ('fresh_protection', digest([reader['contract'], resource]))}
            keys.update(('credential', envelope['auth']['actor']) for envelope in envelopes)
            required = execution.required_witness(keys)
            if required <= execution.published:
                return values
            execution.witness_requested.set()
            if not await execution.wait_for(required):
                break
        raise Fault('Fresh sensor lease still awaits its durability fence', 503)

    @staticmethod
    def relay_hint(item):
        if item['sample'].done():
            return None
        if item['sent_at'] is None:
            return item['hint']
        if not item['retried'] and time.monotonic() - item['sent_at'] >= RELAY_REDELIVERY_S:
            return item['retry_hint']
        return None

    def claim(self, key, *, relay=False):
        for item in self.requests.values():
            if item['scope'] != key or item['sample'].done():
                continue
            if item['sent_at'] is None:
                item['sent_at'] = time.monotonic()
                return item['challenge']
            if relay and self.relay_hint(item):
                # A lost LAN response may be taken once over the ordinary poll.
                # Both copies retain the same nonce; only one result can win.
                item['retried'] = True
                return item['challenge']
        return None

    def hints(self, provider):
        return [dict(resource=item['scope'][1], contract=item['scope'][2], hint=hint)
                for item in self.requests.values() if item['scope'][0] == provider
                and (hint := self.relay_hint(item))]

    def deliver(self, key):
        provider = self.waiting.get(key)
        if provider is not None and not provider.done():
            challenge = self.claim(key)
            if challenge is not None:
                provider.set_result(challenge)

    async def call(self, daemon, envelope, deadline, *, channel=None):
        operation, args = envelope['operation'], envelope['arguments']
        if len(encode(envelope).encode()) > MAX_BYTES + 8192:
            raise Fault('Fresh sensor envelope exceeds its size budget')
        if operation == 'cap.read':
            admission, = await self.authorize_read(daemon, (envelope,), deadline)
        else:
            await self.authorize(daemon, (envelope,))
        loop = asyncio.get_running_loop()
        if operation == 'provider.read.wait':
            key = (args['provider'], args['resource'], args['contract'])
            if channel is not LAN_CHANNEL:
                # Relayed calls are demand-triggered by the existing provider
                # poll and return immediately. Only LAN owns standing waits.
                challenge = self.claim(key, relay=True)
                if challenge is None:
                    return {}
                await self.authorize_read(daemon, (challenge['subscriber'], envelope), deadline)
                return {k:v for k,v in challenge.items() if k != 'subscriber'}
            if key in self.waiting or len(self.waiting) >= MAX_PENDING:
                raise Fault('Fresh provider wait capacity reached', 429)
            future = self.waiting[key] = loop.create_future()
            try:
                self.deliver(key)
                async with asyncio.timeout_at(min(deadline, loop.time() + PROVIDER_WAIT_S)):
                    challenge = await future
                await self.authorize_read(daemon, (challenge['subscriber'], envelope), deadline)
                return {k:v for k,v in challenge.items() if k != 'subscriber'}
            except TimeoutError:
                return {}
            finally:
                self.waiting.pop(key, None)
        if operation == 'provider.read.sample':
            request = self.requests.get((args['lease'], args['generation']))
            if (request is None or request['challenge']['nonce'] != args['nonce']
                    or request['sent_at'] is None or request['sample'].done()):
                raise Fault('Fresh sample challenge is no longer current', 409)
            if args['observed_at_ms'] < request['challenge']['issued_at_ms']:
                raise Fault('Sensor observation predates this challenge', 409)
            # JSON intermediaries may rewrite 1.0, -0.0 or exponent notation.
            # Keep the exact canonical UTF-8 signing input from the verified
            # envelope so a client can verify it independently after transport.
            signed_payload = encode({key: value for key, value in envelope.items() if key != 'auth'})
            request['sample'].set_result((envelope, signed_payload))
            return {'accepted': True}
        key = (admission['id'], admission['generation'])
        offer = (admission['provider'], admission['resource'], admission['contract'])
        request = self.requests.get(key)
        if request is None:
            if len(self.requests) >= MAX_PENDING:
                raise Fault('Fresh sensor read capacity reached', 429)
            challenge = dict(provider=offer[0], resource=offer[1], contract=offer[2], lease=key[0],
                             generation=key[1], nonce=uuid.uuid4().hex, issued_at_ms=time.time_ns() // 1_000_000,
                             subscriber=envelope)
            request = self.requests[key] = dict(scope=offer, challenge=challenge, sent_at=None, retried=False,
                                                hint=uuid.uuid4().hex, retry_hint=uuid.uuid4().hex,
                                                sample=loop.create_future(), subscribers=0)
        request['subscribers'] += 1
        try:
            self.deliver(offer)
            try:
                async with asyncio.timeout_at(min(deadline, loop.time() + WAIT_S)):
                    sample, signed_payload = await asyncio.shield(request['sample'])
            except TimeoutError:
                raise Fault('Fresh sample did not arrive before the deadline', 503)
            if sample['arguments']['observed_at_ms'] < args['not_before_ms']:
                raise Fault('Observation is older than the requested freshness cutoff', 409)
            # One new committed snapshot rechecks both original signatures, site
            # scopes, the lease generation, provider membership and placement.
            await self.authorize_read(daemon, (envelope, sample), deadline)
            return {'sample': sample, 'signed_payload': signed_payload}
        finally:
            request['subscribers'] -= 1
            if not request['subscribers']:
                self.requests.pop(key, None)
