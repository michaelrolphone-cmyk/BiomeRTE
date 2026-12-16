"""Lower process-level public configuration references to durable capability reads."""
import math
import re

from .store import Fault

VALIDATOR = 'bpmn.config.validate.v1'
TYPES = ('bool', 'int', 'list', 'num', 'obj', 'str')
SEGMENT = r'[A-Za-z0-9][A-Za-z0-9_-]*'
KEY = re.compile(SEGMENT + r'(?:\.' + SEGMENT + ')*')
NAMESPACE = re.compile(KEY.pattern + r'(?::[0-9]+)?')
VARIABLE = re.compile(r'[A-Za-z_][A-Za-z0-9_-]*')


def validation_graph():
    # Call inputs use the runtime's ordinary strict type checks, including bool vs int.
    return {'inputs': {kind: kind + '?' for kind in TYPES}, 'outputs': {},
            'start': 'checked', 'nodes': {'checked': {'type': 'end', 'result': {}}}}


def valid_name(value, pattern):
    return isinstance(value, str) and len(value) <= 192 and pattern.fullmatch(value)


def validate_rule(rule):
    if not isinstance(rule, dict) or rule.keys() - {'type', 'min', 'max'} or rule.get('type') not in TYPES:
        raise Fault('Configuration constraint requires an explicit supported type')
    for bound in ('min', 'max'):
        if bound in rule:
            value = rule[bound]
            if (rule['type'] not in ('int', 'num') or type(value) not in (int, float)
                    or type(value) == float and not math.isfinite(value)
                    or rule['type'] == 'int' and type(value) != int):
                raise Fault('Invalid numeric configuration bound')
    if 'min' in rule and 'max' in rule and rule['min'] > rule['max']:
        raise Fault('Invalid configuration range')


def parse_bindings(bindings):
    if not isinstance(bindings, dict) or not 1 <= len(bindings) <= 32:
        raise Fault('Declare 1–32 configuration references')
    result = []
    for alias in sorted(bindings):
        ref = bindings[alias]
        if (not valid_name(alias, VARIABLE) or not isinstance(ref, dict)
                or ref.keys() - {'namespace', 'key', 'type', 'min', 'max', 'fields'}
                or not valid_name(ref.get('namespace'), NAMESPACE) or not valid_name(ref.get('key'), KEY)):
            raise Fault('Invalid public configuration reference')
        rules = {}
        fields = ref.get('fields', {})
        if not isinstance(fields, dict) or len(fields) > 32 or fields and ref.get('type', 'obj') != 'obj':
            raise Fault('Configuration fields require an object')
        rule = {k: ref[k] for k in ('type', 'min', 'max') if k in ref}
        if fields:
            rule.setdefault('type', 'obj')
        if rule:
            validate_rule(rule)
            rules[''] = rule
        for field in sorted(fields):
            if not isinstance(field, str) or len(field) > 192 or not all(VARIABLE.fullmatch(k) for k in field.split('.')):
                raise Fault('Invalid configuration field path')
            validate_rule(fields[field])
            rules['.' + field] = fields[field]
        result.append((alias, (ref['namespace'], ref['key']), rules))
    return result


def where(conditions):
    expr = conditions[0]
    for other in conditions[1:]:
        expr = {'op': 'and', 'args': [expr, other]}
    return expr


def lower_config(graph):
    """Return a replayable native graph; a loop to its original start keeps its snapshot."""
    if 'config' not in graph:
        return graph
    refs = parse_bindings(graph['config'])
    nodes = dict(graph['nodes'])
    prefix = '_config_'
    names = set(nodes)
    for node in nodes.values():
        writes = set(node.get('values', {})) if node.get('type') == 'set' else set()
        writes.update(x for x in (node.get('save'), node.get('as')) if isinstance(x, str))
        if 'config' in writes:
            raise Fault('The config variable is reserved by the configuration declaration')
        names.update(writes)
    while any(name.startswith(prefix) for name in names):
        prefix = '_' + prefix

    # Collapse repeated coordinates. Related fields of one object always come from the same read.
    receipts = {}
    for _, address, _ in refs:
        receipts.setdefault(address, prefix + 'receipt_' + str(len(receipts)))
    values = {alias: {'$': receipts[address]} for alias, address, _ in refs}
    assign = prefix + 'snapshot'
    nodes[assign] = {'type': 'set', 'values': {'config': values, **dict.fromkeys(receipts.values())},
                     'next': graph['start']}
    next_node = assign
    # Build backwards so execution is in canonical alias/field order.
    for i in reversed(range(len(refs))):
        alias, address, rules = refs[i]
        source = receipts[address]
        for j, (suffix, rule) in reversed(list(enumerate(rules.items()))):
            stem = prefix + 'constraint_' + str(i) + '_' + str(j)
            failure = stem + '_invalid'
            nodes[failure] = {'type': 'fail', 'reason': (
                'Invalid public configuration ' + '/'.join(address) + suffix + ' for ' + alias
                + ': expected ' + rule['type']
                + (', minimum ' + str(rule['min']) if 'min' in rule else '')
                + (', maximum ' + str(rule['max']) if 'max' in rule else ''))}
            value = {'$': source + suffix}
            tests = [{'op': op, 'args': [value, rule[key]]} for key, op in (('min', 'ge'), ('max', 'le'))
                     if key in rule]
            if tests:
                check = stem + '_range'
                nodes[check] = {'type': 'choose', 'cases': [{'when': where(tests), 'to': next_node}],
                                'default': failure, 'on_error': failure}
                next_node = check
            nodes[stem] = {'type': 'call', 'process': VALIDATOR, 'args': {rule['type']: value},
                           'next': next_node, 'on_error': failure}
            next_node = stem
    for i, (address, receipt) in reversed(list(enumerate(receipts.items()))):
        namespace, key = address
        stem = prefix + 'get_' + str(i)
        check, failure = stem + '_record', stem + '_unavailable'
        project, outcome, retry = stem + '_value', stem + '_outcome', stem + '_retry'
        nodes[failure] = {'type': 'fail', 'reason': 'Public configuration unavailable: ' + namespace + '/' + key}
        fields = {'visibility': 'public', 'namespace': namespace, 'key': key}
        checks = [{'op': 'eq', 'args': [{'$': receipt + '.result.' + k}, v]} for k, v in fields.items()]
        nodes[project] = {'type': 'set', 'values': {receipt: {'$': receipt + '.result.value'}},
                          'next': next_node, 'on_error': failure}
        nodes[check] = {'type': 'choose', 'cases': [{'when': where(checks), 'to': project}],
                        'default': failure, 'on_error': outcome}
        # Error responses have no visibility property. Unavailable transports retry
        # on a durable timer; missing/protected records stop before any model work.
        error = {'$': receipt + '.result.error'}
        nodes[outcome] = {'type': 'choose', 'cases': [
            {'when': {'op': 'eq', 'args': [error, 'service_unavailable']}, 'to': retry}],
            'default': failure, 'on_error': failure}
        nodes[retry] = {'type': 'timer', 'seconds': 30, 'next': stem}
        nodes[stem] = {'type': 'service', 'contract': 'config.get:1', 'resource': 'configuration.site',
                       'args': {'namespace': namespace, 'key': key}, 'save': receipt,
                       'lease_scope': 'activity', 'next': check, 'on_error': retry}
        next_node = stem
    expanded = dict(graph, nodes=nodes, start=next_node)
    del expanded['config']
    return expanded
