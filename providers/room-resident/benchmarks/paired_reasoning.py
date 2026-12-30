"""Generate matched Quinn text trials without contacting any model or resident.

PYTHONPATH=. python -B benchmarks/paired_reasoning.py | python -B benchmarks/run_cognition_probes.py

Each pair shares one observation, all effects, actual schema alternatives and
native message roles. Compare the prior property and turn order with the new
layout. Both get the same provenance, even the empty-retrieval warning. This
isolates layout, not the separate capacity and motor telemetry changes.
"""
import argparse
from copy import deepcopy
import json
from benchmarks import cognition_probes, quinn_recall

# Order of optional fields in the e5a1d17 decoder.
_BOOKKEEPING = ('continuityUpdates', 'inputInterpretations', 'requestNotes',
                'continuityNote', 'expectedEffect', 'intention', 'retireIntentions',
                'attention', 'turnUpdates', 'currentRequest')


def previous_layout(body):
    prior = deepcopy(body)
    messages = prior['messages']
    if messages[-1]['content'].startswith('Room message #'):
        messages[-1], messages[-2] = messages[-2], messages[-1]
    schema = prior['response_format']['json_schema']['schema']
    for variant in schema.get('oneOf', [schema]):
        fields = variant['properties']
        order = [k for k in _BOOKKEEPING if k in fields]
        order.extend(k for k in fields if k not in _BOOKKEEPING and k != 'novaGoal')
        if 'novaGoal' in fields:
            order.append('novaGoal')
        variant['properties'] = {k: fields[k] for k in order}
    return prior


def scenarios(depth):
    if depth == 'quick':
        for support in ('tray', 'vanity', None):
            yield support or 'absent', quinn_recall.trial(support)
    for key, message, goal in cognition_probes.cases():
        if key == 'new':
            # Same request, online and offline possession conditions.
            message = 'View the archive in large type in the offline reader on the phone.'
            yield 'reader', cognition_probes.probe(key, message, goal, connected=True, depth=depth)
            yield 'disconnected', cognition_probes.probe(key, message, goal, depth=depth)
        else:
            yield key, cognition_probes.probe(key, message, goal, depth=depth)
    for name, message in (
        ('spatial', 'A card is west of a box. A key is north of the card. Where is the key relative to the box?'),
        ('physical', 'Make the vanity area dark and take a seat there to rest.'),
        ('dialogue', 'I need to reschedule our walk. Tell me which you prefer, dawn or dusk, and why.'),
        ('rest', 'Turn the vanity lamp off, then sit on the bed to rest.')):
        yield name, cognition_probes.probe(name, message, None, depth=depth)


def pairs(depth='quick', seed=701):
    for i, (name, current) in enumerate(scenarios(depth)):
        current.update(seed=seed, temperature=0)
        pair = [('prior', previous_layout(current)), ('candidate', current)]
        for variant, body in (reversed(pair) if i % 2 else pair):
            yield f'{name}-{variant}', body


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--depth', choices=['quick', 'reflect'], default='quick')
    parser.add_argument('--seed', type=int, default=701)
    args = parser.parse_args()
    print(json.dumps(dict(pairs(args.depth, args.seed)), ensure_ascii=False, separators=(',', ':')))
