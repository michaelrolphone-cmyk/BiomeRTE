"""Provider-side responder for an expressly opted-in inputless sensor contract."""
import time


async def respond(call, observe, provider, resource, contract):
    """Wait for one challenge and sign the actual source observation via call()."""
    scope = dict(provider=provider, resource=resource, contract=contract)
    challenge = await call('provider.read.wait', scope)
    if not challenge:
        return
    if (any(challenge.get(k) != v for k, v in scope.items())
            or not isinstance(challenge.get('nonce'), str)
            or type(challenge.get('issued_at_ms')) is not int):
        raise ValueError('Invalid fresh sample request')
    sample = await observe(contract)
    if (type(sample.get('observed_at_ms')) is not int or
            not challenge['issued_at_ms'] <= sample['observed_at_ms'] <= time.time_ns() // 1_000_000):
        raise ValueError('Sensor observation predates the current request or is in the future')
    args = dict(scope, **{k: challenge[k] for k in ('nonce', 'lease', 'generation')},
                observed_at_ms=sample['observed_at_ms'], source_id=sample['source_id'], result=sample['result'])
    return await call('provider.read.sample', args)
