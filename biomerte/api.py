"""Runtime service directory and transaction-bound command dispatch."""
import json
import re
import time
from .store import Fault, digest, encode, text, uid

OPERATIONS = {}
RECEIPT_POLICIES = {}
TYPES = {'str': str, 'obj': dict, 'list': list, 'int': int, 'bool': bool,
         'num': (int, float), 'any': object}


def op(name, fields='', write=True, receipt='replay'):
    if receipt not in ('replay', 'refresh') or (receipt == 'refresh' and not write):
        raise ValueError('Invalid operation receipt policy')
    def register(fn):
        schema = {}
        for field in fields.split():
            key, typ = field.split(':')
            schema[key.rstrip('?')] = {'type': typ, 'required': not key.endswith('?')}
        OPERATIONS[name] = (fn, schema, write)
        RECEIPT_POLICIES[name] = receipt
        return fn
    return register


def read_operation(name, args):
    entry = OPERATIONS.get(name) if isinstance(name, str) else None
    return bool(entry and (not entry[2] or
                (name == 'cap.lease' and isinstance(args, dict) and args.get('refresh') is False)))


def match(value, typ):
    return isinstance(value, TYPES[typ]) and not (typ in ('int', 'num') and isinstance(value, bool))


def validate(schema, args):
    if not isinstance(args, dict):
        raise Fault('Arguments must be an object')
    extra = set(args) - set(schema)
    if extra:
        raise Fault('Unknown argument: ' + sorted(extra)[0])
    for k, v in schema.items():
        if k not in args:
            if v.get('required'):
                raise Fault('Missing argument: ' + k)
        elif not match(args[k], v['type']):
            raise Fault('Wrong type for ' + k)


def schema(spec):
    if not isinstance(spec, dict):
        raise Fault('Schema must be an object')
    result = {}
    for name, typ in spec.items():
        if not isinstance(typ, str) or typ.rstrip('?') not in TYPES:
            raise Fault('Unknown field type')
        result[text(name)] = {'type': typ.rstrip('?'), 'required': not typ.endswith('?')}
    return result


def ident(value):
    if not re.match(r'^[A-Za-z0-9_.:-]{1,128}$', value) or '\n' in value:
        raise Fault('Invalid identifier')
    return value


class Context:
    def __init__(self, app, actor='admin', scope='site', permissions=None):
        self.app = app
        self.actor = actor
        self.scope = scope
        self.permissions = permissions

    def allowed(self, name):
        return (self.permissions is None or name in self.permissions or
                (name in ('cap.withdraw', 'cap.registrations', 'cap.publish') and 'cap.offer' in self.permissions))


def invoke(tx, ctx, name, args):
    if name not in OPERATIONS:
        raise Fault('Unknown operation: ' + name, 404)
    fn, fields, unused = OPERATIONS[name]
    if not ctx.allowed(name):
        raise Fault('Permission denied', 403)
    validate(fields, args)
    return fn(tx, ctx, **args)


def command(tx, ctx, name, args, request_id):
    if name not in OPERATIONS:
        raise Fault('Unknown operation', 404)
    if not ctx.allowed(name):
        raise Fault('Permission denied', 403)
    if read_operation(name, args):
        return invoke(tx, ctx, name, args)
    if isinstance(request_id, dict):
        return stream_command(tx, ctx, name, args, request_id)
    ident(text(request_id, 'request_id'))
    key = digest([ctx.actor, request_id])
    if tx.get('_controller_receipt_conflicts', key):
        raise Fault('Conflicting original controller receipt histories are preserved; replay_allowed=false', 409)
    signature = digest([name, args])
    old = tx.get('_receipt', key)
    if old:
        if old['signature'] != signature:
            raise Fault('Request ID reused with different arguments', 409)
        if old.get('ownership_owner'):
            raise Fault('Request responsibility moved to controller ' + old['ownership_owner'], 409)
        if old.get('result_expired') is True:
            raise Fault('Receipt result retired; request will not execute again', 410)
        if old.get('external_pending'):
            raise Fault('Session request outcome requires explicit reconciliation', 409)
        if old.get('external_error'):
            raise Fault(old['external_error']['message'], old['external_error']['status'])
        return old['result']
    if RECEIPT_POLICIES.get(name) == 'refresh':
        # Refresh operations promise current state, not historical responses.
        # Keep the normal transaction: refreshing may update liveness state.
        return invoke(tx, ctx, name, args)
    result = invoke(tx, ctx, name, args)
    receipt = {'signature': signature, 'result': result,
               'format': 2, 'operation': name, 'created_at': time.time()}
    if hasattr(ctx, 'authenticated_actor'):
        receipt['authenticated_actor'] = ctx.authenticated_actor
    if name == 'agent.progress' or (name == 'artifact.put' and args.get('ttl_seconds')) or name.startswith(('cap.', 'provider.', 'destination.', 'inbox.', 'stream.')):
        receipt['expires_at'] = time.time() + 900
    tx.put('_receipt', key, receipt)
    return result


# Fixed slots avoid unbounded client-created stream identities. The floor and
# current receipt commit atomically with domain changes, including remote CAS.
RECEIPT_STREAM_SLOTS = 16
RECEIPT_RESULT_BYTES = 65536
RECEIPT_SEQUENCE_MAX = 9223372036854775807


def stream_command(tx, ctx, name, args, request_id):
    """Opt-in ordered requests: advancing a slot acknowledges its prior result."""
    if set(request_id) != {'stream', 'sequence'}:
        raise Fault('Stream request ID requires exactly stream and sequence')
    slot, sequence = request_id['stream'], request_id['sequence']
    if type(slot) is not int or not 0 <= slot < RECEIPT_STREAM_SLOTS:
        raise Fault('Invalid receipt stream slot')
    if type(sequence) is not int or not 1 <= sequence <= RECEIPT_SEQUENCE_MAX:
        raise Fault('Invalid receipt stream sequence')
    key = digest([ctx.actor, slot])
    conflict = tx.get('_controller_receipt_stream_conflicts', key)
    if conflict and sequence <= conflict['floor']:
        raise Fault('Conflicting original controller stream histories are preserved; replay_allowed=false', 409)
    old = tx.get('_receipt_stream', key)
    if old and old.get('ownership_owner'):
        raise Fault('Receipt stream moved to controller ' + old['ownership_owner'], 409)
    previous = old['sequence'] if old else 0
    signature = digest([name, args])
    if sequence < previous:
        raise Fault('Receipt retired; request will not execute again', 410)
    if sequence == previous:
        if old['signature'] != signature:
            raise Fault('Request ID reused with different arguments', 409)
        if 'result' not in old:
            raise Fault('Request committed; result exceeds replay byte limit', 410)
        return old['result']
    if sequence != previous + 1:
        raise Fault('Receipt stream requires the next consecutive sequence', 409)
    result = invoke(tx, ctx, name, args)
    receipt = {'sequence': sequence, 'signature': signature}
    if hasattr(ctx, 'authenticated_actor'):
        receipt['authenticated_actor'] = ctx.authenticated_actor
    # The original caller still receives the complete result. Oversized results
    # retain only their deduplication state, never an unbounded response copy.
    if len(encode(result).encode('utf-8')) <= RECEIPT_RESULT_BYTES:
        receipt['result'] = result
    tx.put('_receipt_stream', key, receipt)
    return result


@op('bus.discover', write=False)
def discover(tx, ctx):
    """List operations and their argument contracts for this caller."""
    return [{'name': name, 'description': fn.__doc__ or '', 'inputs': fields, 'write': write,
             'receipt': RECEIPT_POLICIES.get(name, 'replay') if write else 'none'}
            for name, (fn, fields, write) in sorted(OPERATIONS.items()) if ctx.allowed(name)]


@op('bus.publish', 'topic:str payload:obj')
def publish(tx, ctx, topic, payload):
    """Publish a named application event. System topics are reserved for domain handlers."""
    if not topic.startswith('user.'):
        raise Fault('External events use user.* topics')
    event = tx.emit(text(topic), payload)
    from .knowledge import put
    put(tx, ctx, 'event.' + event['id'], event, type='bus_event')
    return event


@op('bus.send', 'to:str body:obj correlation?:str')
def send(tx, ctx, to, body, correlation=''):
    """Deliver an addressable message, preserving sender and work correlation."""
    msg = {'id': uid(), 'from': ctx.actor, 'to': text(to), 'body': body,
           'correlation': correlation, 'read': False}
    from .delegation_evidence import WINDOW, window_body
    if to == WINDOW:
        msg['body'], msg['verified_lease_window'] = window_body(tx, ctx, body, correlation)
        if body.get('event')=='qualification_complete':
            from .delegated_stream_window import record_marker
            record_marker(tx,ctx,msg)
    from .knowledge import put
    put(tx, ctx, 'message.' + msg['id'], msg, type='mail')
    return deliver_message(tx, msg)


def send_operational(tx, ctx, to, body, correlation='', ttl_seconds=900):
    # Capability notifications are operational inbox entries, not user knowledge.
    from time import time
    msg = {'id': uid(), 'from': ctx.actor, 'to': text(to), 'body': body,
           'correlation': correlation, 'read': False, 'expires_at': time() + ttl_seconds}
    return deliver_message(tx, msg)


def deliver_message(tx, msg):
    event = tx.emit('message.received', {'message': msg['id'], 'to': msg['to']})
    return tx.put('messages', msg['id'], dict(msg, delivery_sequence=event['seq']))


@op('bus.inbox', 'address?:str correlation?:str after?:int before?:int limit?:int cursor?:str', False)
def inbox(tx, ctx, address='', correlation=None, after=None, before=None, limit=None, cursor=None):
    """Read a mailbox. Supply a limit or filter for a bounded delivery-sequence page."""
    address = address or ctx.actor
    if ctx.permissions is not None and address != ctx.actor:
        raise Fault('Other inbox', 403)
    if any(value is not None for value in (correlation, after, before, limit, cursor)):
        from .mailbox import delivery_page
        return delivery_page(tx, address, correlation, after, before, limit, cursor)
    from time import time
    now = time()
    return [r for r in tx.rows('messages') if r['to'] == address and r.get('expires_at', now + 1) > now]


@op('bus.ack_message', 'message:str')
def ack_message(tx, ctx, message):
    msg = tx.need('messages', message)
    if ctx.permissions is not None and msg['to'] != ctx.actor:
        raise Fault('Other inbox', 403)
    msg['read'] = True
    return tx.put('messages', message, msg)


@op('bus.event_page', 'topic:str after?:int limit?:int', False)
def event_page(tx, ctx, topic, after=0, limit=32):
    """Page a specific controller topic. scanned is the last inspected sequence."""
    ident(topic)
    if after < 0 or limit < 0:
        raise Fault('Invalid event cursor')
    from .retention import check_event_cursor
    check_event_cursor(tx, after)
    high = tx.get('_meta', 'events', 0)
    page = {'high': high, 'scanned': after, 'events': []}
    for row in tx.db.execute("SELECT value FROM records WHERE kind='events' AND id>? ORDER BY id LIMIT ?",
                             ('%020d' % after, min(limit, 64))):
        event = json.loads(row[0])
        page['scanned'] = event['seq']
        if event['topic'] != topic:
            continue
        item = {'seq': event['seq'], 'id': event['id'], 'topic': topic}
        if len(row[0].encode('utf-8')) <= 8192:
            item['data'] = event['payload']
        else:
            item['data'] = {'payload_omitted': True}
        page['events'].append(item)
    return page


@op('bus.event_get', 'sequence:int', False)
def event_get(tx, ctx, sequence):
    """Read the original controller event by its sequence in this realm."""
    value = tx.get('events', '%020d' % sequence)
    if value is None:
        from .retention import check_event_cursor
        check_event_cursor(tx, sequence - 1)
    return tx.need('events', '%020d' % sequence)


@op('bus.subscribe', 'name:str topic:str process?:str from_seq?:int')
def subscribe(tx, ctx, name, topic, process='', from_seq=0):
    """Subscribe to one exact topic or *; an optional process starts for each event."""
    from .retention import check_event_cursor
    check_event_cursor(tx, from_seq)
    if process:
        tx.need('definitions', process)
    if process and topic == '*':
        raise Fault('A process trigger needs an exact topic')
    if process:
        validate(schema(tx.need('definitions', process)['inputs']), {'event': {}})
    key = ident(name)
    if tx.get('subscriptions', key):
        raise Fault('Subscription exists', 409)
    return tx.put('subscriptions', key, {'id': key, 'topic': topic, 'cursor': from_seq,
                                         'process': process, 'owner': ctx.actor})


def events_after(tx, cursor, topic, limit=100):
    import json
    from .retention import check_event_cursor
    check_event_cursor(tx, cursor)
    sql = "SELECT value FROM records WHERE kind='events' AND id>? ORDER BY id"
    result = []
    for row in tx.db.execute(sql, ('%020d' % cursor,)):
        e = json.loads(row[0])
        if topic in ('*', e['topic']):
            result.append(e)
            if len(result) >= limit:
                break
    return result


@op('bus.poll', 'name:str limit?:int', False)
def poll(tx, ctx, name, limit=100):
    sub = tx.need('subscriptions', name)
    if ctx.permissions is not None and sub['owner'] != ctx.actor:
        raise Fault('Other subscription', 403)
    return events_after(tx, sub['cursor'], sub['topic'], max(1, min(limit, 200)))


@op('bus.ack', 'name:str seq:int')
def ack(tx, ctx, name, seq):
    sub = tx.need('subscriptions', name)
    if ctx.permissions is not None and sub['owner'] != ctx.actor:
        raise Fault('Other subscription', 403)
    if seq < sub['cursor'] or seq > tx.get('_meta', 'events', 0):
        raise Fault('Invalid subscription cursor')
    sub['cursor'] = seq
    return tx.put('subscriptions', name, sub)
