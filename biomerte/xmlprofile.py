"""A bounded, explicit BPMN 2.0 executable profile with JSON data bindings."""
import json
import re
import xml.etree.ElementTree as ET
from .store import Fault
from .process_config import lower_config

B = '{http://www.omg.org/spec/BPMN/20100524/MODEL}'
X = '{urn:biomerte:v1}'


def compile_xml(xml):
    if len(xml) > 512000 or '<!DOCTYPE' in xml.upper() or '<!ENTITY' in xml.upper():
        raise Fault('Unsupported XML declaration or size')
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise Fault('Malformed BPMN: ' + str(e))
    processes = [root] if root.tag == B + 'process' else root.findall(B + 'process')
    if len(processes) != 1:
        raise Fault('Supply exactly one process; import called processes first')
    p = processes[0]
    elems, outgoing, incoming = {}, {}, {}
    for e in p:
        if e.tag == B + 'documentation':
            continue
        key = e.get('id')
        if not key or key in elems:
            raise Fault('Missing or duplicate BPMN ID')
        elems[key] = e
        if e.tag == B + 'sequenceFlow':
            outgoing.setdefault(e.get('sourceRef'), []).append(e)
            incoming.setdefault(e.get('targetRef'), []).append(e)
    nodes = {}
    starts = []
    for key, e in elems.items():
        tag = e.tag[len(B):] if e.tag.startswith(B) else ''
        if tag == 'sequenceFlow':
            if e.get('sourceRef') not in elems or e.get('targetRef') not in elems:
                raise Fault('Dangling sequence flow')
            continue
        supported_children = {B + 'incoming', B + 'outgoing', B + 'documentation'}
        if tag == 'intermediateCatchEvent':
            supported_children.update([B + 'timerEventDefinition', B + 'messageEventDefinition', B + 'signalEventDefinition'])
        if any(child.tag not in supported_children for child in e):
            raise Fault('Unsupported nested BPMN behavior at ' + key)
        flows = outgoing.get(key, [])
        if tag != 'exclusiveGateway' and any(f.find(B + 'conditionExpression') is not None for f in flows):
            raise Fault('Conditions must be on an exclusive gateway')
        n = {}
        if tag == 'startEvent':
            starts.append(key)
            n['type'] = 'start'
        elif tag == 'endEvent':
            n.update(type='end', result=json.loads(e.get(X + 'result', '{}')))
        elif tag == 'serviceTask' and e.get(X + 'delegate'):
            n.update(type='delegate', to=e.get(X + 'delegate'), request=e.get(X + 'request', e.get('name', key)),
                     context=json.loads(e.get(X + 'context', '{}')), outputs=json.loads(e.get(X + 'outputs', '{}')))
            if X + 'claimRoute' in e.attrib:
                n['claim_route'] = e.get(X + 'claimRoute')
            if X + 'workerActor' in e.attrib:
                n['worker_actor'] = e.get(X + 'workerActor')
            if X + 'workerActorRef' in e.attrib:
                if 'worker_actor' in n:
                    raise Fault('Choose one worker actor binding at ' + key)
                n['worker_actor'] = {'$': e.get(X + 'workerActorRef')}
        elif tag == 'serviceTask':
            n.update(type='service', args=json.loads(e.get(X + 'args', '{}')))
            if e.get(X + 'authorization'):
                n['authorization'] = json.loads(e.get(X + 'authorization'))
            contract_ref = e.get(X + 'contractRef')
            if contract_ref:
                if e.get(X + 'operation') or e.get(X + 'contract'):
                    raise Fault('Choose one service binding at ' + key)
                n['contract'] = {'$': contract_ref}
            elif e.get(X + 'contract'):
                n['contract'] = e.get(X + 'contract')
            else:
                n['operation'] = e.get(X + 'operation')
            if e.get(X + 'resourceRef'):
                n['resource'] = {'$': e.get(X + 'resourceRef')}
            elif e.get(X + 'resource'):
                n['resource'] = e.get(X + 'resource')
            if e.get(X + 'placementRef'):
                n['placement'] = {'$': e.get(X + 'placementRef')}
            elif e.get(X + 'placement'):
                n['placement'] = json.loads(e.get(X + 'placement'))
            if e.get(X + 'leaseScope'):
                n['lease_scope'] = e.get(X + 'leaseScope')
            if e.get(X + 'captureOutcome') == 'true':
                n['capture_outcome'] = True
            if e.get(X + 'successEqualsRef'):
                n['success_equals'] = {'$': e.get(X + 'successEqualsRef')}
        elif tag in ('userTask', 'manualTask', 'receiveTask'):
            n.update(type='message' if tag == 'receiveTask' else 'human', name=e.get('name', key),
                     question=e.get(X + 'question', e.get('name', key)), outputs=json.loads(e.get(X + 'outputs', '{}')))
        elif tag == 'task' and e.get(X + 'set'):
            n.update(type='set', values=json.loads(e.get(X + 'set')))
        elif tag == 'callActivity':
            n.update(type='call', process=e.get('calledElement'),
                     args=json.loads(e.get(X + 'args', '{}')))
        elif tag == 'intermediateCatchEvent':
            timers = e.findall(B + 'timerEventDefinition')
            signals = e.findall(B + 'signalEventDefinition')
            if signals:
                if e.get(X + 'dueTimerFirst') == 'true':
                    n['due_timer_first'] = True
                # A BPMN multiple catch proceeds when any one declared event occurs.
                if (len(signals) != 1 or e.get('parallelMultiple') == 'true' or
                        e.find(B + 'messageEventDefinition') is not None or not signals[0].get(X + 'topics')):
                    raise Fault('Use one topic-bound signal and optional alternative timers')
                n.update(type='signal', topics=json.loads(signals[0].get(X + 'topics')))
                if e.get(X + 'after'):
                    n['after'] = json.loads(e.get(X + 'after'))
            for timer in timers:
                duration = timer.find(B + 'timeDuration')
                date = timer.find(B + 'timeDate')
                if len(timer) != 1:
                    raise Fault('A timer requires one duration or date')
                if duration is not None:
                    dynamic = duration.get(X + 'seconds')
                    if 'seconds' in n:
                        raise Fault('Use one timer duration')
                    if dynamic is not None:
                        if (duration.text or '').strip():
                            raise Fault('Choose a literal duration or a seconds expression')
                        try:
                            n['seconds'] = json.loads(dynamic)
                        except ValueError:
                            raise Fault('Invalid JSON timer duration expression') from None
                    else:
                        m = re.fullmatch(r'PT(\d+(?:\.\d+)?)([HMS])', duration.text or '')
                        if not m:
                            raise Fault('Use one duration of PTnH, PTnM or PTnS')
                        n['seconds'] = float(m.group(1)) * {'H': 3600, 'M': 60, 'S': 1}[m.group(2)]
                    if duration.get(X + 'from'):
                        n['from'] = json.loads(duration.get(X + 'from'))
                elif date is not None and signals and 'until' not in n:
                    n['until'] = json.loads(date.text or 'null')
                else:
                    raise Fault('Unsupported timer definition')
            if not signals and timers and 'seconds' in n:
                if len(timers) != 1 or 'from' in n or e.find(B + 'messageEventDefinition') is not None:
                    raise Fault('Unsupported timer combination')
                n['type'] = 'timer'
            elif e.find(B + 'messageEventDefinition') is not None:
                n.update(type='message', name=e.get('name', key),
                         outputs=json.loads(e.get(X + 'outputs', '{}')))
            elif not signals:
                raise Fault('Unsupported catch event')
        elif tag == 'exclusiveGateway':
            if len(flows) == 1:
                n['type'] = 'start'
            else:
                n.update(type='choose', cases=[])
                for f in flows:
                    if f.get('id') == e.get('default'):
                        n['default'] = f.get('targetRef')
                    else:
                        cond = f.find(B + 'conditionExpression')
                        if cond is None:
                            raise Fault('Exclusive branch needs JSON condition or explicit default')
                        n['cases'].append({'when': json.loads(cond.text), 'to': f.get('targetRef')})
                if 'default' not in n:
                    raise Fault('Exclusive gateway needs default flow')
        elif tag == 'parallelGateway':
            if len(flows) > 1 and len(incoming.get(key, [])) == 1:
                n.update(type='fork', branches=[f.get('targetRef') for f in flows])
            elif len(flows) == 1 and len(incoming.get(key, [])) > 1:
                n['type'] = 'join'
            else:
                raise Fault('Use separate paired parallel split and join gateways')
        else:
            raise Fault('Unsupported BPMN element: ' + tag)
        if tag not in ('intermediateCatchEvent',) and any(c.tag.endswith('EventDefinition') for c in e):
            raise Fault('Unsupported event definition on ' + key)
        if n['type'] not in ('end', 'choose', 'fork'):
            if len(flows) != 1:
                raise Fault('Expected one outgoing flow: ' + key)
            n['next'] = flows[0].get('targetRef')
        if e.get(X + 'save'):
            n['save'] = e.get(X + 'save')
        if e.get(X + 'onError'):
            n['on_error'] = e.get(X + 'onError')
        nodes[key] = n
    if len(starts) != 1:
        raise Fault('Exactly one start event is supported')
    graph = {'start': starts[0], 'nodes': nodes, 'inputs': json.loads(p.get(X + 'inputs', '{}')),
             'outputs': json.loads(p.get(X + 'outputs', '{}'))}
    if X + 'config' in p.attrib:
        try:
            graph['config'] = json.loads(p.get(X + 'config'))
        except ValueError:
            raise Fault('Invalid JSON configuration declaration') from None
    return lower_config(graph)
