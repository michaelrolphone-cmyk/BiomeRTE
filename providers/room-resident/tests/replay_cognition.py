"""Offline, no inference. Compare projected inputs with an alternate checkout.

Run with PYTHONPATH pointing at the resident source to evaluate. Output
contains only generated fixture data. Feed the JSON lines to a tokenizer
for message-content counts. Template and image tokens are runtime-specific.
"""
import json
from pathlib import Path
import tempfile

import brain
import thought_budget
from resident_wire_compact import size
from world import World


def observation(world, depth):
    o=world.observe(60)
    o.update(thinkingDepth=depth,thoughtLane=1+list(thought_budget.STARTING).index(depth),
             availableInferenceSlots=4,requestedReasoningTokens=thought_budget.STARTING[depth])
    # These distractors and identifiers are artificial and have no external effects.
    o['mediaCatalog']['syncedFiles']=[dict(file=f'{n:032x}.mp4',capturedAt=n) for n in range(360)]
    o.setdefault('residentMind',{})['observations']=[dict(kind='action result',action='walk',target=f'position{n}',
         observation='Observed previous endpoint',confidence='observed',at=n) for n in range(120)]
    o['residentMind']['observations'].append(dict(kind='action result',action='phone',target='open',
        confidence='not executed',observation='Package unavailable',operation='last'))
    o['faceChannels']={f'channel{n}':n/1000 for n in range(320)}
    brain.resident_learning_context(world,o,'',depth)
    return o


def run():
    with tempfile.TemporaryDirectory() as folder:
        world=World(Path(folder)/'room.sqlite',1,portrait=True,silk=True)
        try:
            world.autonomous_resident=True
            for n in range(100):
                world.vault.apply(dict(action='memory',target='save',
                    note=dict(kind='fact',body=f'Try shade number {n} when decorating.')),10+n/100)
            world.vault.apply(dict(action='memory',target='save',
                note=dict(kind='fact',body='The atlas might already be installed.')),15)
            world.inbox('Could you install the atlas and find an island?', 'test-atlas',20)
            for depth in thought_budget.STARTING:
                o=observation(world,depth)
                body,guide,c,content=brain.resident_payload({},o,None,None,None,'fixture',None)
                if hasattr(brain,'reasoning_request'):
                    import resident_prompt
                    # First projection only. No simulated native grants or model output.
                    budget=32768//4-thought_budget.FINAL_RESERVE-thought_budget.STARTING[depth]
                    c=resident_prompt.project(c,budget*3)
                body,c=brain.resident_wire(body,guide,c,content)
                print(json.dumps(dict(depth=depth,messages=[m['content'] for m in body['messages']],
                                 schemaBytes=size(body['response_format']),notes=len(c['memories']),
                                 retained=c['actionFeedback'][-1]['operation'],
                                 abilities=sorted(c['available']))))
        finally:
            world.db.close()


if __name__ == '__main__':
    run()
