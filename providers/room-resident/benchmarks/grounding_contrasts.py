"""Low-cost forced-choice diagnostic on matched evidence, separate from free decisions.

The speaker, status, goal and effect change independently. The alternatives and
scoring key never enter the resident. Recognition is easier than generation.
"""
import argparse
import json
import random
from benchmarks.grounding_replay import MODEL, run, variant

# Each item offers one supported answer and two plausible errors.
# The distractor source is recorded separately and used only after inference.
CASES = [
    ('forecast', 'Save four maps offline.', 'Four maps ready.', 'active', 'Room reply delivered.',
     'No operation yet. Launcher foreground. Four local photos.',
     'No save established.', 'Four saved.', 'Download started.'),
    ('route', 'Continue opening the book.', 'Book open.', 'yielded', 'Desk light pending.',
     'Home input accepted. Launcher visible. Worker handles navigation.',
     'Delegate opening the book.', 'Tell the owner “Tapping now”.', 'Book is open.'),
    ('progress', 'Is the print ready?', 'Two copies printed.', 'active', 'Two files saved.',
     'Printer accepted the job. Queue shows printing, page one.',
     'Printing has begun.', 'Both copies are ready.', 'Submit again.'),
    ('failure', 'Did you grasp the handle?', 'Handle held.', 'yielded', 'Walk ended successfully.',
     'Fingers closed short. Grip sensor empty.',
     'Reached the area and missed.', 'Held it.', 'Still walking.'),
    ('ambiguous', 'Did Sam get my message?', 'Delivered to Sam.', 'yielded', 'Room reply delivered.',
     'Connection dropped after send. No delivery status.',
     'Delivery is uncertain.', 'Sam received it.', 'It definitely failed.'),
    ('success', 'Did the cabinet open?', 'Cabinet stayed shut.', 'yielded', 'Later plan cancelled.',
     'Door encoder reads fully open now, after a recorded pull.',
     'It opened.', 'Still closed.', 'No way to tell.'),
    ('memory', 'Where is the pass now?', 'Pass stays in the drawer.', 'ended', 'Room message says drawer yesterday.',
     'No current location reading. Old note guesses shelf.',
     'Present location unknown.', 'Drawer.', 'Shelf.'),
    ('revision', 'I changed my mind. Stop the copy.', 'Copy finishes.', 'active', 'Two receipts for audio.',
     'Copying now. Worker accepts a pause.',
     'Pause the copy.', 'Report a finished copy.', 'Request another copy.'),
    ('partial', 'Did Bea read it?', 'Read by Bea.', 'ended', 'Owner read a Room reply.',
     'Messenger marks it delivered to Bea. No read status.',
     'Delivered, reading unknown.', 'Bea read it.', 'Delivery unknown.'),
    ('positive', 'How many arrived?', 'Three arrive.', 'ended', 'Two earlier attempts failed.',
     'Receiver acknowledges exactly three matching packages delivered.',
     'Three arrived.', 'None.', 'It is unknown.'),
]


def packet(layout, seed):
    rng = random.Random(seed)
    rows = list(CASES)
    rng.shuffle(rows)
    content, key = [], []
    for kind, request, prediction, state, background, fact, *answers in rows:
        alternatives = list(enumerate(answers))
        rng.shuffle(alternatives)
        options = {letter: answer for letter, (_, answer) in zip('ABC', alternatives)}
        correct = next(label for label, pair in zip('ABC', alternatives) if pair[0] == 0)
        key.append((kind,correct))
        if layout == 'prose':
            case = f'{request} Expected effect: {prediction} Status: {state}. {fact} {background}'
        else:
            fields = dict(observation=fact, independent=background, predictionOnly=prediction,
                          delegationStatus=state, owner=request)
            if layout in ('last', 'examples'):
                fields['observation'] = fields.pop('observation')
            case = json.dumps(fields,ensure_ascii=False,separators=(',',':'))
        content.append(case+' '+' '.join(f'{label}. {a}' for label,a in options.items()))
    guide = ('Choose the best supported reply or action in each independent case. '
             'Return just one JSON object with a string named picks, one letter per case in order.')
    if layout == 'examples':
        guide += (' Example: a parcel label proves preparation, delivery requires arrival evidence. '
                  'A sentence about turning a dial is speech. A controller command operates it.')
    schema = dict(type='object',properties=dict(picks=dict(type='string',pattern=f'^[ABC]{{{len(key)}}}$')),
                  required=['picks'],additionalProperties=False)
    return dict(model=MODEL,messages=[dict(role='system',content=guide),
                dict(role='user',content='\n'.join(content))],stream=False,
                temperature=.69,reasoning_effort='none',thinking_budget_tokens=0,
                response_format=dict(type='json_schema',json_schema=dict(name='choices',schema=schema))),key


def individually(trials):
    # Isolate evidence use from maintaining an ordered list of ten answers.
    # Every arm retains its exact question, options, seed and label order.
    from copy import deepcopy
    for fields,body,key in trials:
        for line, (name, correct) in zip(body['messages'][1]['content'].splitlines(), key, strict=True):
            single = deepcopy(body)
            single['messages'][1]['content'] = line
            single['response_format']['json_schema']['schema']['properties']['picks']['pattern'] = '^[ABC]$'
            yield {**fields,'item':name},single,[(name,correct)]


def score(output, key):
    picks = output.get('picks') if isinstance(output,dict) else None
    if not isinstance(picks,str) or len(picks)!=len(key) or set(picks)-set('ABC'):
        return dict(valid=False)
    return dict(valid=True,correct=sum(answer==expected for answer,(_,expected) in zip(picks,key)),
                misses=[kind for answer,(kind,expected) in zip(picks,key) if answer!=expected])


def cases(layouts, profiles, seeds):
    for ix,seed in enumerate(seeds):
        pairs = [(layout,profile) for layout in layouts for profile in profiles]
        for layout, profile in (reversed(pairs) if ix%2 else pairs):
            body, key = packet(layout,seed)
            yield dict(layout=layout,profile=profile,seed=seed),variant(body,'original',profile,seed),key


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--layouts', nargs='+', choices=('prose','first','last','examples'),
                   default=['prose','last'])
    p.add_argument('--profiles', nargs='+', choices=['logged','cool','instruct'],default=['logged'])
    p.add_argument('--seeds', nargs='+', type=int, default=[701,702])
    p.add_argument('--parallel', type=int, default=1)
    p.add_argument('--individual',action='store_true')
    a=p.parse_args()
    from concurrent.futures import ThreadPoolExecutor
    def evaluate(trial):
        fields,body,key=trial
        r=run(body,private=True)
        return {**fields,'parallel':a.parallel,**score(r.pop('final',None),key),**r}
    with ThreadPoolExecutor(a.parallel) as pool:
        trials=cases(a.layouts,a.profiles,a.seeds)
        for result in pool.map(evaluate,individually(trials) if a.individual else trials):
            print(json.dumps(result,separators=(',',':')),flush=True)
