"""Stateless MCP JSON-RPC endpoint with discovery and a stable bus invocation gateway."""
from .api import OPERATIONS
from .store import Fault, encode, digest


CALLER_GUIDE = {
    'capability_usage': 'Start with contracts: one stable capability contract lists its implementations. Contract usage is provider independent; offer usage describes implementation prerequisites and optional pinned examples.',
    'placement': 'Omit resource and placement for automatic eligible selection. cap.acquire, cap.submit and cap.prepare accept optional placement {provider, host, resource}; every supplied constraint is required. Host is advertised execution host. A specific workspace/device requires resource affinity. Retry the same operation without moving its execution.',
    'caller': ['cap.discover', 'cap.acquire', 'cap.lease', 'cap.invoke', 'cap.read', 'cap.read_many', 'cap.status', 'cap.release'],
    'provider_only': ['provider.poll', 'cap.fenced', 'provider.claim', 'provider.result'],
    'lease': 'Use a distinct task ID per session. Queued means waiting for capacity; fencing means the provider is preparing the slot; bound means usable; held means preserved during redeployment. Keep the same lease ID while held. Subscribe to lease.available using the reply_to inbox supplied to cap.acquire.',
    'command': 'Use a fresh operation ID for each logical command. Repeat it only to retry the same command. Read cap.status with that ID until succeeded, failed, or uncertain. The result is retained after release.',
    'fresh_sensor_reads': 'On an offer with fresh_samples enabled, call cap.read with the exact held lease, generation and not_before_ms UTC cutoff. Its sample is a provider-signed envelope containing the observation time, source ID and result.',
    'parallel_sensor_reads': 'For concurrent observations send one cap.read_many with reads containing each lease, generation and UTC not_before_ms. Each entry in indices points to the corresponding signed result in observations. Repeated reads of the same lease share a capture meeting the latest requested cutoff.',
    'redeployment': 'Before updating firmware, a resource or a service, call cap.redeploy.begin with a unique id and resource/resources/provider/service selector. Pending reservations are held. Read cap.redeploy.status; reconcile actual executing work and record observed stream quiescence when required. cap.redeploy.prepare and cap.redeploy.submit permit scoped maintenance. Complete with per-resource observed healthy/version evidence, or call cap.redeploy.fail to keep reservations held for retry or verified rollback.',
    'outstanding_work': 'provider.poll lists outstanding work for a worker. Empty means nothing is outstanding; it does not describe the result of a completed command.'
}


def caller_view(op, value, realm):
    if op == 'provider.poll':
        return dict(value, purpose=CALLER_GUIDE['outstanding_work'])
    if op not in ('cap.acquire', 'cap.lease', 'cap.invoke', 'cap.status'):
        return value
    result = dict(value)
    key = result['id']
    if op in ('cap.acquire', 'cap.lease'):
        if result['state'] not in ('queued', 'fencing', 'held'):
            result['next_action'] = ('Submit a command with cap.invoke.' if result['state'] == 'bound'
                                     else 'The lease is released.')
            return result
        operation, args = 'cap.lease', {'lease': key}
        result['next_action'] = ('Held during redeployment; keep this lease ID and wait for bound.'
                                 if result['state'] == 'held' else
                                 'Wait for bound. The provider acknowledges its own fence.')
    else:
        operation, args = 'cap.status', {'operation': key}
        result['next_action'] = ('Read the result below.' if result['state'] in ('succeeded', 'failed')
                                 else 'Reconcile the uncertain effect before retrying.' if result['state'] == 'uncertain'
                                 else 'Read cap.status for the result. The same operation ID follows this command to completion.')
    result['next_call'] = {'operation': operation, 'arguments': args, 'realm': realm,
                           'request_id': 'read-' + digest([operation, key, realm])[:32]}
    return result


def respond(app, body, admin):
    if not admin:
        raise Fault('Controller credential required', 401)
    ident = body.get('id')
    method = body.get('method', '')
    if body.get('jsonrpc') != '2.0':
        raise Fault('Expected JSON-RPC 2.0')
    if method.startswith('notifications/'):
        return None
    result = None
    if method == 'initialize':
        result = {'protocolVersion': '2025-03-26', 'capabilities': {'tools': {}},
                  'serverInfo': {'name': 'BiomeRTE', 'version': '0.1.0'}}
    elif method == 'ping':
        result = {}
    elif method == 'tools/list':
        result = {'tools': [
            {'name': 'discover', 'description': 'Read live Biome service contracts and capability offers.',
             'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}},
            {'name': 'invoke', 'description': 'Invoke a Biome service. Reuse request_id on retries of a mutation.',
             'inputSchema': {'type': 'object', 'required': ['operation', 'arguments'], 'properties': {
                 'operation': {'type': 'string'}, 'arguments': {'type': 'object'}, 'request_id': {'type': 'string'},
                 'realm': {'type': 'string', 'enum': ['site', 'local']}}}}]}
    elif method == 'tools/call':
        params = body.get('params', {})
        args = params.get('arguments', {})
        try:
            if params.get('name') == 'discover':
                value = {'operations': app.call('bus.discover'),
                         'capabilities': app.call('cap.discover'), 'capability_caller_guide': CALLER_GUIDE}
            elif params.get('name') == 'invoke':
                value = app.call(args['operation'], args['arguments'],
                                 args.get('request_id'), args.get('realm', 'site'))
                value = caller_view(args['operation'], value, args.get('realm', 'site'))
            else:
                raise Fault('Unknown tool')
            result = {'content': [{'type': 'text', 'text': encode(value)}]}
        except (Fault, KeyError, ValueError, TypeError) as e:
            result = {'isError': True, 'content': [{'type': 'text', 'text': str(e)}]}
    else:
        return {'jsonrpc': '2.0', 'id': ident, 'error': {'code': -32601, 'message': 'Method not found'}}
    return {'jsonrpc': '2.0', 'id': ident, 'result': result}
