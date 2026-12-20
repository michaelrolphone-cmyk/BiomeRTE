"""Versioned executable processes. Routines and BPMN imports target the same graph."""
import copy
import json
import math
import operator
import time
from .api import op, ident, schema, validate, invoke
from .store import Fault, uid, digest, text
from . import providers, continuation, delegation_evidence, process_config
from .work import ready

TYPES = set('start end fail set choose fork join service call human message delegate signal timer each select'.split())
DELEGATION_CONTACT_SECONDS = 900
WORKER_OPERATIONS = frozenset('delegation.worker.' + verb for verb in ('feed', 'get', 'claim', 'complete'))
INTERNAL = set(
    'knowledge.put knowledge.get knowledge.search bus.send bus.publish artifact.put artifact.get work.list continuation.prepare authorization.prepare authorization.resolve'.split())


def val(expr, variables, depth=0):
    if depth > 32:
        raise Fault('Expression too deep')
    ev = lambda x: val(x, variables, depth + 1)
    if isinstance(expr, list):
        return [ev(e) for e in expr]
    if not isinstance(expr, dict):
        return expr
    if set(expr) == {'$'}:
        value = variables
        for key in expr['$'].split('.'):
            if isinstance(value, list) and key.isdigit():
                value = value[int(key)]
            elif isinstance(value, dict) and key in value:
                value = value[key]
            else:
                raise Fault('Unknown variable: ' + expr['$'])
        return copy.deepcopy(value)
    if set(expr) == {'op', 'args'}:
        args = [ev(e) for e in expr['args']]
        ops = {'eq': operator.eq, 'ne': operator.ne, 'gt': operator.gt, 'ge': operator.ge,
               'lt': operator.lt, 'le': operator.le, 'add': operator.add, 'sub': operator.sub,
               'and': lambda a, b: bool(a and b), 'or': lambda a, b: bool(a or b),
               'not': operator.not_, 'len': len}
        if expr['op'] not in ops:
            raise Fault('Unsupported expression')
        return ops[expr['op']](*args)
    return {key: ev(v) for key, v in expr.items()}


def failed_address(binding, variables):
    # A missing dynamic binding still takes the BPMN error branch.
    try:
        value = val(binding, variables)
        return value if isinstance(value, str) else None
    except (Fault, IndexError, TypeError, AttributeError):
        return None


def targets(n):
    k = n['type']
    if k in ('end', 'fail'):
        return []
    if k == 'choose':
        return [b['to'] for b in n['cases']] + [n['default']]
    if k == 'fork':
        return n['branches']
    return [n['next']] + ([n['body']] if k == 'each' else [])


def validate_graph(g):
    nodes = g['nodes']
    if not isinstance(nodes, dict) or len(nodes) > 256 or not nodes:
        raise Fault('A process needs 1–256 nodes')
    schema(g.get('inputs', {}))
    schema(g.get('outputs', {}))
    seen = set()
    pending = [g['start']]
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        ident(key)
        if key not in nodes or nodes[key].get('type') not in TYPES:
            raise Fault('Unknown node or type: ' + key)
        seen.add(key)
        n = nodes[key]
        if n['type'] == 'fork' and (len(n['branches']) < 2 or len(set(n['branches'])) != len(n['branches'])):
            raise Fault('Parallel split needs distinct branches')
        if n['type'] == 'service' and (bool(n.get('contract')) == bool(n.get('operation')) or
                                       n.get('operation') and n['operation'] not in INTERNAL):
            raise Fault('Service needs one contract or supported internal operation')
        if n.get('capture_outcome') or n.get('lease_scope') or 'success_equals' in n:
            if n['type'] != 'service' or not n.get('contract') or n.get('lease_scope') != 'activity':
                raise Fault('Outcome capture and activity leases require a capability service task')
            if 'success_equals' in n and not n.get('capture_outcome'):
                raise Fault('A success condition requires outcome capture')
        if n['type'] == 'delegate':
            if not isinstance(n.get('to'), str) or 'request' not in n:
                raise Fault('A delegate node needs a supported receiver and a request')
            ident(n['to'])
            if 'claim_route' in n or 'worker_actor' in n:
                if n.get('claim_route') not in ('operator', 'worker'):
                    raise Fault('Select an operator or worker delegation route')
                if (n['claim_route'] == 'worker') != ('worker_actor' in n):
                    raise Fault('Only a worker delegation requires a worker_actor')
            schema(n.get('outputs', {}))
        if n['type'] == 'call':
            ident(n['process'])
        pending.extend(targets(n))
        if 'on_error' in n:
            pending.append(n['on_error'])
    if seen != set(nodes) or not any(n['type'] in ('end', 'fail') for n in nodes.values()):
        raise Fault('Unreachable activity or missing end event')


@op('process.publish', 'name:str graph:obj')
def publish(tx, ctx, name, graph):
    """Publish an immutable graph revision. Existing runs retain their revision and call graph."""
    ident(name)
    graph = process_config.lower_config(graph)
    validate_graph(graph)
    if name == process_config.VALIDATOR and graph != process_config.validation_graph():
        raise Fault('Reserved configuration validation process')
    calls = {}
    for n in graph['nodes'].values():
        if n['type'] == 'call':
            if n['process'] == process_config.VALIDATOR and n['process'] not in calls:
                validator = process_config.validation_graph()
                if tx.get('definitions', n['process']) is None:
                    publish(tx, ctx, n['process'], validator)
                elif tx.need('definitions', n['process'])['rev'] != digest([n['process'], validator, {}]):
                    raise Fault('Configuration validation process differs from its expected definition')
            child = tx.need('definitions', n['process'])
            calls[n['process']] = child['rev']
    rev = digest([name, graph, calls])
    rec = {'id': rev, 'name': name, 'graph': graph, 'calls': calls}
    tx.put('process_versions', rev, rec)
    tx.put('definitions', name, {'id': name, 'rev': rev, 'inputs': graph.get('inputs', {}),
                                 'outputs': graph.get('outputs', {})})
    tx.emit('process.published', {'name': name, 'rev': rev})
    return {'name': name, 'rev': rev}


def routine_graph(steps, inputs, outputs, result):
    """Compile sequential, branching and looping steps into a process graph."""
    nodes = {'end': {'type': 'end', 'result': result}}

    def add(n):
        key = 'n' + str(len(nodes))
        nodes[key] = n
        return key

    def sequence(items, after, handler=None):
        for item in reversed(items):
            item = dict(item)
            if 'try' in item:
                recovery = sequence(item['catch'], after, handler)
                after = sequence(item['try'], after, recovery)
                continue
            if 'if' in item:
                yes = sequence(item.get('then', []), after, handler)
                no = sequence(item.get('else', []), after, handler)
                after = add({'type': 'choose', 'cases': [
                            {'when': item['if'], 'to': yes}], 'default': no})
            elif 'each' in item:
                key = add({'type': 'each', 'items': item['each'], 'as': item['as'], 'next': after})
                nodes[key]['body'] = sequence(item['do'], key, handler)
                after = key
            else:
                item['next'] = after
                after = add(item)
            if handler:
                nodes[after]['on_error'] = handler
        return after
    start = sequence(steps, 'end')
    if start != 'end' and not any('end' in targets(n) or n.get('on_error') == 'end' for n in nodes.values()):
        del nodes['end']  # A routine may explicitly terminate with failure on every path.
    return {'nodes': nodes, 'start': start, 'inputs': inputs, 'outputs': outputs}


@op('routine.publish', 'name:str steps:list inputs:obj outputs:obj result:obj')
def routine(tx, ctx, name, steps, inputs, outputs, result):
    g = routine_graph(steps, inputs, outputs, result)
    info = publish(tx, ctx, name, g)
    tx.put('recipes', info['rev'], {'steps': steps, 'result': result})
    return info


def token(node, variables, groups=None):
    return {'id': uid(), 'at': node, 'vars': variables, 'groups': groups or [], 'loops': {}}


def new_run(tx, name, inputs, task='', parent='', pin='', depth=0):
    if depth > 24:
        raise Fault('Call depth limit')
    rev = pin or tx.need('definitions', name)['rev']
    graph = tx.need('process_versions', rev)['graph']
    validate(schema(graph.get('inputs', {})), inputs)
    run = {'id': uid(), 'name': name, 'rev': rev, 'task': task, 'parent': parent, 'depth': depth,
           'state': 'running', 'tokens': [token(graph['start'], {'input': inputs})],
           'steps': 0, 'result': {}, 'trace': [], 'joins': {}, 'children': []}
    tx.put('runs', run['id'], run)
    return run


@op('process.start', 'name:str inputs:obj task?:str')
def start(tx, ctx, name, inputs, task=''):
    """Start a durable process; poll process.get or subscribe for completion."""
    if task:
        item = tx.need('work', task)
        if not ready(tx, item):
            raise Fault('Task is not ready', 409)
    r = new_run(tx, name, inputs, task)
    if task:
        item['attempts'].append(r['id'])
        item.update(state='running', revision=item['revision'] + 1)
        tx.put('work', task, item)
    tx.emit('process.started', {'run': r['id'], 'name': name})
    return r


@op('process.get', 'run:str', False)
def get(tx, ctx, run):
    from .retention import require_payload
    return require_payload(tx.need('runs', run))


@op('process.definition', 'name:str revision?:str', False)
def definition(tx, ctx, name, revision=''):
    """Read one exact workflow revision without starting or changing a run."""
    ident(name)
    if revision and (len(revision) != 64 or any(c not in '0123456789abcdef' for c in revision)):
        raise Fault('Invalid workflow revision')
    if not revision:
        registered = tx.get('definitions', name)
        if not registered:
            raise Fault('Workflow not found', 404)
        revision = registered['rev']
    version = tx.get('process_versions', revision)
    if not version or version.get('name') != name:
        raise Fault('The requested workflow revision is not available', 404)
    return version


@op('process.summaries', write=False)
def summaries(tx, ctx):
    """Read run and current-node metadata, excluding variables and results."""
    result, versions = {}, {}
    for run in tx.rows('runs'):
        summary = {k: run[k] for k in ('id', 'name', 'rev', 'state', 'steps', 'task',
                   'created_at', 'started_at', 'completed_at', 'finished_at', 'started') if k in run}
        revision = run.get('rev', '')
        if revision not in versions:
            version = tx.get('process_versions', revision) or {}
            versions[revision] = version.get('graph', {}).get('nodes', {})
        graph, current = versions[revision], []
        for item in run.get('tokens', []):
            node_id = item.get('node') or item.get('at') or item.get('node_id')
            node = graph.get(node_id, {})
            projection = {k: node[k] for k in
                          ('name', 'label', 'title', 'type', 'operation', 'contract', 'process') if k in node}
            projection.update(id=node_id, state=item.get('state') or item.get('phase', 'active'))
            current.append(projection)
        summary['current_nodes'] = current
        result[run['id']] = summary
    return {'runs': result}


@op('process.list', write=False)
def listing(tx, ctx):
    return {'definitions': tx.rows('definitions'), 'runs': [
        {k: r[k] for k in ('id', 'name', 'task', 'parent', 'state', 'steps', 'rev')} for r in tx.rows('runs')]}


def finish(tx, ctx, run, state, result):
    for token in run['tokens']:
        held = token.get('activity_lease') or token.get('queued_lease')
        if held:
            waiting = tx.get('leases', held)
            if waiting and waiting['state'] != 'released':
                providers.release(tx, waiting, cancel_held=True)
    run.update(state=state, result=result)
    if run['parent'].startswith('action:'):
        a = tx.need('actions', run['parent'][7:])
        a.update(state='succeeded' if state == 'completed' else 'failed', result=result)
        tx.put('actions', a['id'], a)
        from .authorization import observe
        observe(tx, a['id'], a['state'], result)
        providers.lifecycle.settled(tx, a)
        providers.finish_submission(tx, ctx, a['id'])
        if a.get('release_after_result'):
            providers.release(tx, tx.need('leases', a['lease']))
        tx.emit('operation.' + a['state'], {'id': a['id']})
    if not run['parent'] and run['task']:
        item = tx.need('work', run['task'])
        if item['state'] == 'running':
            item.update(state='review' if state == 'completed' else 'open',
                        revision=item['revision'] + 1)
            tx.put('work', item['id'], item)
    if not run['task']:
        providers.release_task(tx, run['id'])
    tx.emit('process.' + state, {'run': run['id'], 'process': run['name']})


def timer_deadline(start, seconds):
    if type(start) not in (int, float) or type(seconds) not in (int, float) or seconds < 0:
        raise Fault('Timer requires a timestamp and a nonnegative numeric duration')
    try:
        deadline = start + seconds
        if not math.isfinite(start) or not math.isfinite(seconds) or not math.isfinite(deadline):
            raise Fault('Timer duration and deadline must be finite')
    except OverflowError:
        raise Fault('Timer duration or deadline exceeds the supported numeric range') from None
    return deadline


def advance(tx, ctx, r, t, n, version):
    """Advance one token. Return False for an unchanged durable wait."""
    kind, variables = n['type'], t['vars']
    ctx.workflow = {'run_id': r['id'], 'name': r['name'], 'revision': r['rev'], 'node': t['at'], 'token_id': t['id']}
    ev = lambda value: val(value, variables)
    dest = n.get('next')
    result = None
    if kind == 'end':
        if t['groups']:
            raise Fault('Parallel branch exited without its join')
        result = ev(n.get('result', {}))
        validate(schema(version['graph'].get('outputs', {})), result)
        r['tokens'].remove(t)
        if not r['tokens']:
            finish(tx, ctx, r, 'completed', result)
        return True
    if kind == 'fail':
        raise Fault(str(ev(n.get('reason', 'Process failed'))))
    if kind == 'set':
        variables.update(ev(n['values']))
    elif kind == 'choose':
        dest = next((p['to'] for p in n['cases'] if ev(p['when'])), n['default'])
    elif kind == 'each':
        loop = t['loops'].get(t['at'])
        if loop is None:
            items = ev(n['items'])
            if not isinstance(items, list) or len(items) > 10000:
                raise Fault('Invalid iteration input')
            loop = {'items': items, 'index': 0}
            t['loops'][t['at']] = loop
        if loop['index'] < len(loop['items']):
            variables[n['as']] = loop['items'][loop['index']]
            loop['index'] += 1
            dest = n['body']
        else:
            del t['loops'][t['at']]
    elif kind == 'fork':
        group = uid()
        r['joins'][group] = {'expected': len(n['branches']), 'arrived': [
        ], 'base': copy.deepcopy(variables)}
        r['tokens'].remove(t)
        for branch in n['branches']:
            child = copy.deepcopy(t)
            child.update(id=uid(), at=branch, groups=t['groups'] + [group])
            r['tokens'].append(child)
        return True
    elif kind == 'join':
        if not t['groups']:
            raise Fault('No matching parallel split')
        group = t['groups'].pop()
        join = r['joins'][group]
        if join.setdefault('node', t['at']) != t['at']:
            raise Fault('Parallel branches reached different joins')
        join['arrived'].append(variables)
        if len(join['arrived']) < join['expected']:
            r['tokens'].remove(t)
            return True
        merged = {}
        for branch in join['arrived']:
            for k, v in branch.items():
                if k in join['base'] and v == join['base'][k]:
                    continue
                if k in merged and merged[k] != v:
                    raise Fault('Conflicting parallel outputs: ' + k)
                merged[k] = v
        variables = copy.deepcopy(join['base'])
        variables.update(merged)
        t['vars'] = variables
        del r['joins'][group]
    elif kind == 'select':
        candidates = [x for x in tx.rows('work') if x['kind'] == 'task' and ready(tx, x)]
        if not candidates:
            return False
        item = sorted(candidates, key=lambda x: (-x['priority'], x['sequence'], x['id']))[0]
        result = start(tx, ctx, n['process'], ev(n.get('args', {})), item['id'])['id']
    elif kind == 'call':
        if 'child' not in t:
            child = new_run(tx, n['process'], ev(n.get('args', {})), r['task'], r['id'],
                            version['calls'][n['process']], r['depth'] + 1)
            t['child'] = child['id']
            r['children'].append(child['id'])
            return True
        child = tx.need('runs', t['child'])
        if child['state'] == 'running':
            return False
        del t['child']
        if child['state'] != 'completed':
            raise Fault('Subroutine %s %s: %s' % (child['name'], child['state'], child['result'].get('error', 'no successful result')))
        result = child['result']
    elif kind in ('human', 'message', 'delegate'):
        if 'wait' not in t:
            wait_id = uid()
            w = {'id': wait_id, 'run': r['id'], 'kind': kind, 'name': n.get('name', t['at']),
                 'question': ev(n.get('question', '')), 'answer_schema': n.get('outputs', {}), 'state': 'open'}
            if kind == 'delegate':
                from datetime import datetime, timezone
                request = text(ev(n['request']), 'delegated request', 8000)
                context = ev(n.get('context', {}))
                if not isinstance(context, dict) or len(json.dumps(context).encode('utf-8')) > 32000:
                    raise Fault('Delegation context must be an object of at most 32 kB')
                w.update(to=n['to'], question=request, context=context, workflow=r['name'],
                         activity=t['at'], task=r['task'])
                if 'claim_route' in n:
                    w['claim_route'] = n['claim_route']
                    if n['claim_route'] == 'worker':
                        w['worker_actor'] = enrolled_worker(tx, ctx, n['to'], ev(n['worker_actor']))
                if r['parent'].startswith('action:'):
                    w['contact_deadline'] = time.time() + DELEGATION_CONTACT_SECONDS
                seq = tx.get('_meta', 'delegation_sequence', 0) + 1
                data = {'delegation_id': wait_id, 'run_id': r['id'], 'workflow': r['name'],
                        'activity': t['at'], 'realm': ctx.scope}
                data.update(claim_instructions(w.get('worker_actor')))
                tx.put('delegation_events', '%020d' % seq, {'seq': seq, 'target': n['to'], 'data': data,
                       'timestamp': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')})
                tx.put('_meta', 'delegation_sequence', seq)
                tx.emit('workflow.delegation.requested', dict(data, target=n['to']))
            t['wait'] = wait_id
            tx.put('waits', wait_id, w)
            tx.emit('wait.open', {'id': wait_id, 'run': r['id'], 'kind': kind})
            return True
        wait = tx.need('waits', t['wait'])
        if kind == 'delegate' and wait['state'] == 'open' and r['parent'].startswith('action:'):
            now = time.time()
            if 'contact_deadline' not in wait:
                # Legacy waits carry no last-contact evidence. Allow the receiver
                # a full renewal interval following migration.
                wait['contact_deadline'] = now + DELEGATION_CONTACT_SECONDS
                tx.put('waits', wait['id'], wait)
                return True
            if now >= wait['contact_deadline']:
                reason = ('Delegation worker contact expired; external effects are unknown'
                          if wait.get('claimant') else 'Delegation expired without a worker claim')
                wait.update(state='failed', error=reason)
                tx.put('waits', wait['id'], wait)
                return True
        if wait['state'] == 'failed':
            raise Fault(wait['error'])
        if wait['state'] != 'answered':
            return False
        result = wait['answer']
        del t['wait']
    elif kind == 'signal':
        from .retention import check_event_cursor
        wait = t.get('signal')
        latest = tx.get('_meta', 'events', 0)
        if wait is None:
            topics = ev(n['topics'])
            cursor = ev(n.get('after', latest))
            if (not isinstance(topics, list) or not 1 <= len(topics) <= 64 or
                    not all(isinstance(topic, str) and topic for topic in topics) or
                    type(cursor) != int or not 0 <= cursor <= latest):
                raise Fault('Signal requires event topics and a valid starting cursor')
            deadlines = []
            if 'seconds' in n:
                start = ev(n.get('from', time.time()))
                seconds = ev(n['seconds'])
                deadlines.append(timer_deadline(start, seconds))
            until = ev(n.get('until'))
            if until is not None:
                deadlines.append(timer_deadline(until, 0))
            t['signal'] = {'cursor': cursor, 'topics': topics, 'deadline': min(deadlines, default=None)}
            if n.get('due_timer_first') and 'seconds' in n:
                t['signal']['duration_deadline'] = start + seconds
            return True
        cursor = wait['cursor']
        try:
            check_event_cursor(tx, cursor)
        except Fault as exc:
            if exc.status != 410:
                raise
            # The consumer must re-read current state when older signals have expired.
            result = {'reason': 'history_expired'}
        if (n.get('due_timer_first') and wait['deadline'] is not None and time.time() >= wait['deadline']):
            # The following business activity rereads authoritative state, even if signals also arrived.
            result = {'reason': 'timer', 'timer_kind': 'duration' if wait.get('duration_deadline') == wait['deadline'] else 'date'}
        if result is None and cursor < latest:
            placeholders = ','.join('?' for _ in wait['topics'])
            event = tx.db.execute(
                "SELECT json_extract(value,'$.topic'),id FROM records WHERE kind='events' "
                "AND id>? AND json_extract(value,'$.topic') IN (" + placeholders + ") ORDER BY id LIMIT 1",
                ('%020d' % cursor, *wait['topics'])).fetchone()
            if event:
                result = {'reason': 'signal', 'topic': event[0], 'sequence': int(event[1])}
            else:
                # Advance the watermark without consuming the business process step budget.
                wait['cursor'] = latest
                tx.put('runs', r['id'], r)
        if result is None:
            if wait['deadline'] is None or time.time() < wait['deadline']:
                return False
            result = {'reason': 'timer'}
        del t['signal']
    elif kind == 'timer':
        if 'delay_id' not in t:
            seconds = ev(n['seconds'])
            t['deadline'] = timer_deadline(time.time(), seconds)
            t['delay_id'], t['seconds'] = uid(), seconds
            ctx.app.timer_anchors[t['delay_id']] = time.monotonic()
            return True
        if 'deadline' not in t:
            # Legacy waits retain the elapsed time observed by their running owner.
            anchor = ctx.app.timer_anchors.get(t['delay_id'], time.monotonic())
            t['deadline'] = time.time() + max(0, t['seconds'] - (time.monotonic() - anchor))
            return True
        if time.time() < t['deadline']:
            return False
        ctx.app.timer_anchors.pop(t.pop('delay_id'), None)
        del t['seconds']
        del t['deadline']
    elif kind == 'service':
        ctx.assistant_wait = t.get('assistant_wait') or {}
        inputs = ev(n.get('args', {}))
        if 'operation' in n:
            result = invoke(tx, ctx, n['operation'], inputs)
            if n['operation'].startswith('assistant.') and isinstance(result, dict) and 'frame' in result:
                from .assistant_workspaces import hold_unresolved
                result = hold_unresolved(result)
            workspace_return = n['operation'] in ('assistant.child', 'assistant.finish', 'assistant.fault') and result.get('frame', {}).get('workspace')
            if (n['operation'] in ('assistant.stage', 'assistant.before', 'assistant.wait', 'assistant.coding') or workspace_return) and result.get('disposition') == 'pending' and not result.get('result', {}).get('result_code', '').startswith('independent_'):
                # Keep the exact token/call stack. No inference lease is held by this wait.
                variables['frame'] = result['frame']
                t['assistant_wait'] = result['continuation']
                tx.put('runs', r['id'], r)
                return False
            t.pop('assistant_wait', None)
        else:
            contract = ev(n['contract'])
            resource = ev(n.get('resource', ''))
            placement = ev(n.get('placement', {}))
            scoped = n.get('lease_scope') == 'activity'
            if 'action' not in t:
                if scoped:
                    if not isinstance(contract, str) or not isinstance(resource, str):
                        raise Fault('Invalid capability address')
                    definition = tx.need('contracts', ident(contract))
                    validate(definition['inputs'], inputs)
                holder = digest([r['id'], t['id'], t['at']]) if scoped else (r['task'] or r['id'])
                try:
                    lease = providers.acquire(tx, ctx, holder, contract, resource, placement=placement)
                    if lease['state'] in ('queued', 'held'):
                        t['queued_lease'] = lease['id']
                        raise Fault('Waiting for queued lease ' + lease['id'], 409)
                except Fault as e:
                    if e.status in (404, 409):
                        from .extensions import prepare, demand
                        status = prepare(tx, ctx, contract, resource, placement=placement)
                        waiting = str(e)
                        if status['state'] == 'missing':
                            need = demand(tx, ctx, contract, resource, r['id'], t['at'])
                            waiting = 'Waiting for capability work ' + need['id']
                        if t.get('blocked') == waiting:
                            return False
                        t['blocked'] = waiting
                        return True
                    raise
                t.pop('queued_lease', None)
                if n.get('authorization'):
                    from .authorization import on_lease
                    auth = ev(n['authorization'])
                    a = on_lease(tx, ctx, lease, inputs, auth['operation'], auth['id'], auth['proposal'])
                else:
                    a = providers.dispatch(tx, ctx, lease['id'], inputs, uid())
                t['action'] = a['id']
                if scoped:
                    t['activity_lease'] = lease['id']
                t.pop('blocked', None)
                return True
            a = tx.need('actions', t['action'])
            if a['state'] in ('queued', 'claimed', 'uncertain', 'held'):
                return False
            if n.get('capture_outcome'):
                result = continuation.outcome(r, t, ctx.scope, contract, resource, a, ev(n.get('success_equals')))
            elif a['state'] == 'succeeded':
                result = a['result']
            else:
                raise Fault('Provider failed: ' + str(a.get('result')))
            if scoped:
                providers.release(tx, tx.need('leases', t.pop('activity_lease')))
            r['trace'].append({'activity': t['at'], 'contract': a['contract'], 'inputs': inputs,
                               'operation': a['id'], 'resource': a['resource'], 'result': result})
            del t['action']
    if 'save' in n:
        variables[n['save']] = result
    t['at'] = dest
    return True


def assistant_live_variables(nodes):
    """Conservative backwards liveness for compiler scratch variables."""
    def reads(value):
        if isinstance(value, dict):
            if set(value) == {'$'} and isinstance(value['$'], str):
                return {value['$'].split('.')[0]}
            return set().union(*(reads(v) for v in value.values()))
        if isinstance(value, list):
            return set().union(*(reads(v) for v in value))
        return set()
    live = {key: set() for key in nodes}
    changed = True
    while changed:
        changed = False
        for key, node in nodes.items():
            used = reads(node)
            successors = targets(node)
            killed = {node.get('save')} | (set(node.get('values', {})) if node['type'] == 'set' else set())
            for successor in successors:
                if successor != node.get('on_error'):
                    used |= live.get(successor, set()) - killed
            used |= live.get(node.get('on_error'), set())
            if not used <= live[key]:
                live[key] |= used
                changed = True
    return live


def compact_assistant_token(run, token, live):
    if not run['name'].startswith('assistant.'):
        return False
    removed = False
    for key in list(token['vars']):
        if key in token['vars'] and key not in live[token['at']]:
            del token['vars'][key]
            removed = True
    return removed


def _compact_assistant_temporaries(run, version):
    """Keep the recovery helper available for persisted-state maintenance."""
    if not run.get('name', '').startswith('assistant.'):
        return False
    live = assistant_live_variables(version['graph']['nodes'])
    removed = False
    for token in run['tokens']:
        removed = compact_assistant_token(run, token, live) or removed
    return removed


def tick(tx, ctx, budget=64):
    from . import delegated_stream_window
    delegated_stream_window.expire(tx, ctx)
    from .api import events_after
    budget = max(1, min(256, budget))
    providers.promote(tx, ctx)
    moves = 0
    for sub in tx.rows('subscriptions'):
        if sub['process']:
            # Starting and acknowledging are atomic. An event filter prevents accidental self-triggers.
            for e in events_after(tx, sub['cursor'], sub['topic'], min(8, budget - moves)):
                new_run(tx, sub['process'], {'event': e})
                sub['cursor'] = e['seq']
                tx.put('subscriptions', sub['id'], sub)
                moves += 1
                if moves == budget:
                    return moves
    from . import process_idle
    automatic = getattr(tx, 'ownership_execution', False)
    cursor = tx.get('_meta', 'last_run', '')
    if automatic:
        runs = process_idle.candidates(tx, cursor)
    else:
        runs = tx.matching('runs', 'state', ('running',))
        runs.sort(key=lambda r: (r['id'] <= cursor, r['id']))
    for r in runs:
        version = tx.need('process_versions', r['rev'])
        live = assistant_live_variables(version['graph']['nodes']) if r['name'].startswith('assistant.') else None
        for t in list(r['tokens']):
            if r['state'] != 'running' or moves >= budget:
                break
            n = version['graph']['nodes'][t['at']]
            compacted = live is not None and compact_assistant_token(r, t, live)
            if compacted:
                tx.put('runs', r['id'], r)
            # Roll back partial effects and token mutations on a business error.
            backup = copy.deepcopy(r)
            change_backup = dict(tx.changes)
            tx.db.execute('SAVEPOINT activity')
            try:
                if r['steps'] >= 100000:
                    raise Fault('Step budget exhausted')
                changed = advance(tx, ctx, r, t, n, version) or compacted
            except (Fault, ValueError, KeyError, IndexError, TypeError) as exc:
                tx.db.execute('ROLLBACK TO activity')
                tx.changes = change_backup
                r = backup
                failed = next(v for v in r['tokens'] if v['id'] == t['id'])
                if n.get('lease_scope') == 'activity':
                    held = failed.pop('activity_lease', None) or failed.pop('queued_lease', None)
                    if held:
                        providers.release(tx, tx.need('leases', held))
                if n.get('capture_outcome') and 'action' not in failed:
                    if 'save' in n:
                        failed['vars'][n['save']] = continuation.outcome(
                            r, failed, ctx.scope, failed_address(n['contract'], failed['vars']),
                            failed_address(n.get('resource', ''), failed['vars']), error=str(exc))
                    failed.pop('blocked', None)
                    failed['at'] = n['next']
                elif 'on_error' in n:
                    failed.update(at=n['on_error'])
                    for pending in ('action', 'child', 'wait', 'due', 'blocked'):
                        failed.pop(pending, None)
                    failed['vars']['error'] = str(exc)
                else:
                    finish(tx, ctx, r, 'failed', {'error': str(exc), 'activity': failed['at']})
                changed = True
                tx.db.execute('RELEASE activity')
                r['steps'] += 1
                tx.put('runs', r['id'], r)
                tx.put('_meta', 'last_run', r['id'])
                moves += 1
                break
            tx.db.execute('RELEASE activity')
            if live is not None and t in r['tokens'] and compact_assistant_token(r, t, live):
                tx.put('runs', r['id'], r)
            if automatic and not changed:
                process_idle.remember(tx.db, r, n, t)
            if changed:
                r['steps'] += 1
                tx.put('runs', r['id'], r)
                tx.put('_meta', 'last_run', r['id'])
                moves += 1
        if moves >= budget:
            break
    return moves


@op('process.tick', 'budget?:int')
def pump(tx, ctx, budget=64):
    return {'advanced': tick(tx, ctx, budget)}


@op('process.answer', 'wait:str answer:obj')
def answer(tx, ctx, wait, answer):
    w = tx.need('waits', wait)
    if w['kind'] == 'delegate':
        raise Fault('Use delegation.complete with the current claim', 409)
    if w['state'] == 'answered':
        if w['answer'] != answer:
            raise Fault('Wait already answered differently', 409)
        return w
    if tx.need('runs', w['run'])['state'] != 'running':
        raise Fault('Run already terminal', 409)
    validate(schema(w['answer_schema']), answer)
    w.update(state='answered', answer=answer, actor=ctx.actor)
    return tx.put('waits', wait, w)


@op('delegation.feed', 'after?:int limit?:int', False)
def delegation_feed(tx, ctx, after=0, limit=16):
    """Ordered immutable request references. A zero limit reads the current watermark."""
    if after < 0 or limit < 0:
        raise Fault('Invalid delegation cursor')
    rows = tx.db.execute("SELECT value FROM records WHERE kind='delegation_events' AND id>? ORDER BY id LIMIT ?",
                         ('%020d' % after, min(64, limit)))
    return {'events': [json.loads(row[0]) for row in rows], 'high': tx.get('_meta', 'delegation_sequence', 0)}


def delegation(tx, key):
    w = tx.need('waits', key)
    if w['kind'] != 'delegate':
        raise Fault('Not a workflow delegation', 409)
    return w


def claim_instructions(actor=None):
    prefix = 'delegation.worker.' if actor else 'delegation.'
    return {'claim_route': 'worker' if actor else 'operator', 'worker_actor': actor,
            'claim_operations': {verb: prefix + verb for verb in ('get', 'claim', 'complete')}}


def has_worker_grant(tx, ctx, peer, target):
    scopes = peer.get('scopes', [])
    targets = [scope for scope in scopes if scope.startswith('delegation.target:')]
    return (peer.get('enabled') and targets == ['delegation.target:' + target]
            and WORKER_OPERATIONS.issubset(scopes)
            and (ctx.scope != 'site' or peer['id'] not in ctx.app.controller_operator_actors)
            and tx.get('_provider_machine_keys', peer['id']) is None)


@op('delegation.target', 'target:str', False)
def delegation_target(tx, ctx, target):
    """List enabled, independently signed worker actors enrolled for this exact target."""
    ident(target)
    return {'target': target, 'worker_actors': [p['id'] for p in tx.rows('peers')
                                                if has_worker_grant(tx, ctx, p, target)]}


def enrolled_worker(tx, ctx, target, actor):
    if not isinstance(actor, str) or len(actor) != 64 or any(c not in '0123456789abcdef' for c in actor):
        raise Fault('worker_actor must be an enrolled peer fingerprint')
    if not has_worker_grant(tx, ctx, tx.get('peers', actor, {}), target):
        raise Fault('No enabled worker enrollment for this actor and target', 403)
    return actor


def worker_can_access(wait, target, ctx):
    return (wait.get('to', 'chatgpt') == target and wait.get('claim_route') != 'operator'
            and (not wait.get('worker_actor') or wait['worker_actor'] == ctx.actor)
            and (wait.get('claim_route') != 'worker' or WORKER_OPERATIONS.issubset(ctx.permissions)))


def worker_target(ctx):
    targets = [s[len('delegation.target:'):] for s in (ctx.permissions or ())
               if s.startswith('delegation.target:')]
    if len(targets) != 1:
        raise Fault('One enrolled delegation target required', 403)
    return targets[0]


def worker_wait(tx, ctx, id):
    target = worker_target(ctx)
    w = delegation(tx, id)
    if not worker_can_access(w, target, ctx):
        raise Fault('Delegation outside worker grant', 403)
    return w


@op('delegation.worker.feed', 'after?:int limit?:int', False)
def worker_feed(tx, ctx, after=0, limit=16):
    """Return this worker's durable event references and a cursor over the scanned page."""
    target = worker_target(ctx)
    page = delegation_feed(tx, ctx, after, limit)
    rows = page['events']
    pending = []
    for row in rows:
        # The original event format implied ChatGPT before named recipients existed.
        if row.get('target', 'chatgpt') == target:
            wait = tx.get('waits', row['data']['delegation_id'])
            if (wait and wait['state'] == 'open' and worker_can_access(wait, target, ctx)
                    and tx.get('runs', wait['run'], {}).get('state') == 'running'):
                pending.append(dict(row, data=dict(row['data'], **claim_instructions(ctx.actor))))
    return {'events': pending,
            'after': rows[-1]['seq'] if rows else after, 'high': page['high']}


@op('delegation.worker.get', 'id:str', False)
def worker_get(tx, ctx, id):
    w = worker_wait(tx, ctx, id)
    return dict(w, run_state=tx.need('runs', w['run'])['state'], **claim_instructions(ctx.actor))


@op('delegation.worker.claim', 'id:str claimant:str claim_proof?:str')
def worker_claim(tx, ctx, id, claimant, claim_proof=''):
    w = worker_wait(tx, ctx, id)
    if w.get('claimant') and w.get('worker_actor') != ctx.actor:
        raise Fault('Delegation claimed by another worker', 409)
    w['worker_actor'] = ctx.actor
    return claim_wait(tx, ctx, w, claimant, claim_proof)


@op('delegation.worker.complete', 'id:str claimant:str result?:obj error?:str claim_proof?:str claim_request_id?:str')
def worker_complete(tx, ctx, id, claimant, result=None, error=None, claim_proof='', claim_request_id=''):
    w = worker_wait(tx, ctx, id)
    if w.get('worker_actor') != ctx.actor:
        raise Fault('Worker does not hold this claim', 403)
    return complete_wait(tx, ctx, w, claimant, result, error, claim_proof, claim_request_id)


@op('delegation.get', 'id:str', False)
def delegation_get(tx, ctx, id):
    """Read the authoritative request, context, expected output and current state."""
    w = delegation(tx, id)
    return dict(w, run_state=tx.need('runs', w['run'])['state'], **claim_instructions(w.get('worker_actor')))


def operator_wait(tx, id):
    w = delegation(tx, id)
    if w.get('claim_route') == 'worker':
        raise Fault('This delegation requires its assigned worker credential', 403)
    return w


@op('delegation.claim', 'id:str claimant:str claim_proof?:str')
def delegation_claim(tx, ctx, id, claimant, claim_proof=''):
    """Acquire the right to work this request. Reuse the claimant after an interrupted call."""
    return claim_wait(tx, ctx, operator_wait(tx, id), claimant, claim_proof)


def claim_wait(tx, ctx, w, claimant, claim_proof):
    ident(claimant)
    if w['state'] != 'open' or tx.need('runs', w['run'])['state'] != 'running':
        raise Fault('Delegation is no longer open', 409)
    delegation_evidence.check_live_claim(tx, ctx, w, claim_proof)
    if w.get('claimant') and w['claimant'] != claimant:
        raise Fault('Delegation already claimed', 409)
    if 'contact_deadline' in w:
        if time.time() >= w['contact_deadline']:
            raise Fault('Delegation contact expired', 409)
        w['contact_deadline'] = time.time() + DELEGATION_CONTACT_SECONDS
    if not w.get('claimant'):
        delegation_evidence.bind_claim(tx, ctx, w, claim_proof)
    w['claimant'] = claimant
    return tx.put('waits', w['id'], w)


@op('delegation.release', 'id:str claimant:str claim_proof?:str')
def delegation_release(tx, ctx, id, claimant, claim_proof=''):
    """Release a claim after reconciling any external effects."""
    w = delegation(tx, id)
    if w.get('claim_route') == 'worker' and not worker_can_access(w, worker_target(ctx), ctx):
        raise Fault('This delegation requires its assigned worker credential', 403)
    if w['state'] != 'open' or w.get('claimant') != claimant:
        raise Fault('Not the active delegation claim', 409)
    delegation_evidence.check_live_claim(tx, ctx, w, claim_proof)
    w.pop('claim_actor', None)
    tx.drop('_delegation_claim_proofs', id)
    del w['claimant']
    if w.get('claim_route') != 'worker':
        w.pop('worker_actor', None)
    return tx.put('waits', id, w)


@op('delegation.complete', 'id:str claimant:str result?:obj error?:str claim_proof?:str claim_request_id?:str')
def delegation_complete(tx, ctx, id, claimant, result=None, error=None, claim_proof='', claim_request_id=''):
    """Return the claimed result or failure; a matched retry has no further effect."""
    return complete_wait(tx, ctx, operator_wait(tx, id), claimant, result, error, claim_proof, claim_request_id)


def complete_wait(tx, ctx, w, claimant, result, error, claim_proof, claim_request_id):
    id = w['id']
    delegation_evidence.check_live_claim(tx, ctx, w, claim_proof)
    if result is not None and tx.get('_delegated_stream_windows', id):
        raise Fault('The authorized stream observation is still active', 409)
    if w.get('claimant') != claimant or (result is None) == (error is None):
        raise Fault('Supply the current claimant and exactly one result or error', 409)
    run_state = tx.need('runs', w['run'])['state']
    if w['state'] != 'open':
        same_outcome = ((result is not None and w.get('answer') == result)
                        or (error is not None and w.get('error') == error))
        if not same_outcome:
            w = delegation_evidence.record_late(tx, ctx, w, claimant, result, error, claim_proof, claim_request_id)
    else:
        if run_state != 'running':
            raise Fault('Workflow no longer running', 409)
        if 'contact_deadline' in w and time.time() >= w['contact_deadline']:
            raise Fault('Delegation contact expired', 409)
        if result is not None:
            validate(schema(w['answer_schema']), result)
            w.update(state='answered', answer=result)
        else:
            w.update(state='failed', error=text(error, 'error', 4000))
        tx.put('waits', id, w)
    return dict(w, run_state=run_state, **claim_instructions(w.get('worker_actor')))


@op('process.waits', 'run?:str', False)
def waits(tx, ctx, run=''):
    return [w for w in tx.rows('waits') if w['state'] == 'open' and
            (not run or w['run'] == run) and tx.need('runs', w['run'])['state'] == 'running']


@op('process.cancel', 'run:str')
def cancel(tx, ctx, run):
    r = tx.need('runs', run)
    if r['state'] == 'running':
        for child in r['children']:
            cancel(tx, ctx, child)
        for t in r['tokens']:
            if 'action' in t:
                a = tx.need('actions', t['action'])
                if a['state'] == 'held':
                    from .redeployment import cancel_action
                    cancel_action(tx, ctx, a, 'Workflow cancelled during redeployment')
                elif a['state'] == 'queued':
                    a.update(state='failed', result={'cancelled': True})
                elif a['state'] == 'claimed':
                    if a['contract'] == 'human.decision:1' and a['provider'] == 'builtin':
                        a.update(state='failed', result={'cancelled': True})
                    else:
                        a.update(state='uncertain', result={'reason': 'cancelled after dispatch'})
                tx.put('actions', a['id'], a)
                if a.get('decision_id'):
                    from .decisions import close
                    row = tx.need('decisions', a['decision_id'])
                    if row['state'] == 'pending' and not any(
                            tx.need('actions', key)['state'] == 'claimed' for key in row['actions']):
                        close(tx, ctx, row, 'withdrawn')
                from .authorization import observe
                observe(tx, a['id'], a['state'], a.get('result'))
        finish(tx, ctx, r, 'cancelled', {})
        tx.put('runs', run, r)
    return r


@op('routine.learn', 'run:str name:str bindings?:obj')
def learn(tx, ctx, run, name, bindings=None):
    """Extract successful provider calls. Map activity/input names to new parameter names."""
    r = tx.need('runs', run)
    from .retention import require_payload
    require_payload(r)
    if r['state'] != 'completed' or not r['trace']:
        raise Fault('A completed run with observed provider calls is required')
    steps, inputs = [], {}
    for a in r['trace']:
        args = dict(a['inputs'])
        for field, param in (bindings or {}).get(a['activity'], {}).items():
            typ = tx.need('contracts', a['contract'])['inputs'][field]['type']
            inputs[ident(param)] = typ
            args[field] = {'$': 'input.' + param}
        steps.append({'type': 'service', 'contract': a['contract'], 'args': args, 'save': 'last'})
    return routine(tx, ctx, name, steps, inputs, {'last': 'obj'}, {'last': {'$': 'last'}})


@op('bpmn.import', 'name:str xml:str')
def import_bpmn(tx, ctx, name, xml):
    """Import one executable BPMN process. Biome extension attributes use urn:biomerte:v1."""
    from .xmlprofile import compile_xml
    return publish(tx, ctx, name, compile_xml(xml))
