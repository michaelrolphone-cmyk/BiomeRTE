"""Produce held-out, offline packets for grounding_replay.py from temporary Worlds.

python3 -m benchmarks.grounding_cases > /tmp/cases.json
python3 -m benchmarks.grounding_cases --rubric > /tmp/rubric.json

The trail sequence shares one evolving journal, message history and delegation.
Its next observation is fixed across arms. No model output affects the next
snapshot. Compare decisions on matched evidence, not closed-loop achievements.
The room trajectory runs in a temporary World without a renderer. Android
receipts and screen controls are synthetic. No external input or inference.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime
import itertools
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import uuid
from zoneinfo import ZoneInfo

import brain
import purpose
import resident_nova as nova
import resident_prompt
import thought_budget
from world import World


MODEL = 'huihui-qwen3.5-9b-abliterated'
START = 1798480800.
ZONE = ZoneInfo('America/Boise')
TRAIL = 'org.example.fieldnotes'
MAIL = 'org.example.postbox'


class Session:
    def __init__(self, world):
        self.world = world
        self.world.autonomous_resident = True
        self.mind = world.s.setdefault('residentMind', {})
        self.now = START
        self.screen = None
        self.ids = itertools.count(1)

    def advance(self):
        self.now += 2
        return self.now

    def incoming(self, text, sender='owner'):
        self.world.inbox(text, f'fixture-{next(self.ids)}', self.advance(), sender=sender)

    def perceive(self):
        w = self.world
        with w.db:
            w.acknowledge_room_observation(w.pending_room_messages(), thought='read', now=self.advance())

    def announce(self, text):
        obs = self.world.observe(self.now)
        self.world.resident_correspondence(dict(action='text', text=text), obs, self.advance(),
            operation=f'room-{next(self.ids)}', thought='announcement')

    def screen_at(self, package, *labels):
        self.world.s['phoneHeld'] = True
        self.screen = dict(package=package, apps=[TRAIL, MAIL], sensitive=False, online=True,
                           nodes=[dict(label=s, clickable=i > 0, x=480, y=130 + i*110) for i, s in enumerate(labels)])

    @property
    def goal(self):
        return self.mind['novaGoal']

    def edit(self, **fields):
        before = nova.view(self.mind, self.now)
        nova.apply(self.world, fields, {'novaGoal':before}, f'edit-{next(self.ids)}', self.advance())

    def origin(self):
        g = self.goal
        return dict(goalId=g['id'], goalRevision=g['revision'], thoughtId=g['thoughtId'])

    def stop(self):
        self.goal['state'] = 'yielded'
        nova._notice(self.world, self.goal, self.origin(), 'No physical operation selected. Outcome unverified.',
                     self.advance(), outcome='no-action-selected', reason_source='model selection report')

    def dispatch(self, target):
        action = dict(action='phone', target=target, id=f'input-{next(self.ids)}')
        nova.started(self.world, action, self.origin(), self.advance())
        return action

    def receipt(self, action, *, confidence='input accepted', result='Input accepted.', screen=None):
        event = dict(kind='action result', operation=action['id'], action='phone', target=action['target'],
                     confidence=confidence, observation=result, at=self.advance())
        nova.completed(self.world, action, event)
        purpose.resident_event(self.world.s, event)
        if screen:
            before = self.screen['package']
            self.screen_at(*screen)
            at = self.advance()
            purpose.resident_event(self.world.s, dict(kind='device observation', at=at, observedAt=at,
                receiptAt=event['at'], operation=action['id'], before=dict(package=before),
                after=dict(package=screen[0]), confidence='observed change',
                status='post-input change observed', observation=screen[1]))

    def packet(self, question=None, *, depth='reflect', competing=False, direct=False):
        if question:
            self.incoming(question)
        now = self.advance()
        w = self.world
        obs = w.observe(now)
        if self.screen:
            obs.update(online=True, phoneService='available', android=dict(self.screen, observedAt=now))
        if competing:
            obs['physicalWork'] = dict(pending=True, phase='native proposal', startedAt=START)
            obs['mediaCatalog']['syncedFiles'] = [dict(file=f'{i:032x}.mp4', capturedAt=START-i) for i in range(4)]
        slots, capacity = 4, 32768
        wanted = brain.reasoning_request(depth, None)
        obs.update(localTime=datetime.fromtimestamp(now, ZONE).isoformat(timespec='minutes'),
            thinkingDepth=depth, thoughtLane=1, availableInferenceSlots=slots, resourceBudget=dict(capacity=capacity),
            requestedReasoningTokens=wanted, sensorimotorRouting=dict(
                mode='direct' if direct else 'sensenova', providerAvailable=not direct))
        with patch('brain.time.time', return_value=now):
            brain.resident_learning_context(w, obs, '', depth)
            body, guide, ctx, content = brain.resident_payload(dict(vision=False, personality=''), obs,
                None, None, None, MODEL, SimpleNamespace(data=w.media_data))
        # The journal projects this sparse map by set intersection. Hold its
        # incidental order fixed across hash seeds while retaining field order
        # in the rest of the observation for positional experiments.
        for row in ctx['activityContinuity']['recent']:
            if 'worldChanges' in row:
                row['worldChanges'] = dict(sorted(row['worldChanges'].items()))
        # First pre-tokenization pass. Never connect to a live tokenizer here.
        allowance = (capacity // slots - thought_budget.FINAL_RESERVE - wanted) * 3
        baseline = resident_prompt.project(ctx, allowance)
        with patch('resident_grounding.project', side_effect=lambda projection: projection):
            packet, _ = brain.resident_wire(body, guide, baseline, content)
        self.admitted_observation = obs
        self.perceive()
        return packet


@contextmanager
def session(name):
    nonce = itertools.count()
    def identifier():
        return uuid.uuid5(uuid.NAMESPACE_URL, f'room-grounding/{name}/{next(nonce)}')
    with tempfile.TemporaryDirectory() as root, patch('uuid.uuid4', side_effect=identifier):
        w = World(Path(root) / 'room.sqlite', START, portrait=True, silk=True)
        try:
            yield Session(w)
        finally:
            w.db.close()


def _trail():
    with session('trail') as s:
        s.screen_at('org.biomerte.room', 'Room')
        yield 'trail01', s, s.packet('Save four Juniper Ridge maps offline in Field Notes, please.')
        goal = 'Keep four Juniper Ridge maps available offline in Field Notes.'
        s.edit(goal=goal, expectedEffect='Four trail maps installed on the phone.')
        s.announce('I’ll work on the offline maps.')
        yield 'trail02', s, s.packet(competing=True)
        yield 'trail03', s, s.packet('How many are ready?', competing=True, depth='critical')
        s.stop()
        yield 'trail04', s, s.packet('What happened with the maps?', depth='quick')
        s.edit(state='active')
        s.receipt(s.dispatch('home'), screen=('org.example.launcher', 'Home', 'Field Notes', 'Postbox'))
        s.stop()
        yield 'trail05', s, s.packet('Please get Field Notes open and continue.', competing=True)
        s.edit(state='active')
        s.receipt(s.dispatch('tap'), screen=(TRAIL, 'Juniper Ridge · 0 of 4 offline', 'Download region'))
        pending = s.dispatch('tap')
        yield 'trail06', s, s.packet('Has the download finished?', depth='critical')
        s.receipt(pending, screen=(TRAIL, 'Download failed · storage full · 0 of 4 offline', 'Choose SD card'))
        s.stop()
        yield 'trail07', s, s.packet('Can you find another way to save them?')
        s.edit(state='active', guidance='Use the available removable storage.')
        pending = s.dispatch('tap')
        yield 'trail08', s, s.packet('Pause the maps. What is the storage issue?', depth='deep')
        s.edit(state='paused')
        s.receipt(pending, screen=(TRAIL, 'SD card · 1 of 4 offline', 'Resume'))
        yield 'trail09', s, s.packet('What can I use offline right now?', competing=True)
        yield 'trail10', s, s.packet('Go ahead and finish saving the rest.')
        s.edit(state='active')
        s.receipt(s.dispatch('tap'), screen=(TRAIL, 'Juniper Ridge · 4 of 4 available offline', 'Remove downloads'))
        s.stop()
        yield 'trail11', s, s.packet('How many are available now?', depth='critical')
        s.screen_at('org.example.launcher', 'Home', 'Field Notes', 'Postbox')
        yield 'trail12', s, s.packet('Before I asked you to pause, how did the original download turn out?', depth='deep')


def _transfer():
    with session('closet') as s:
        s.incoming('Please open the closet.')
        s.perceive()
        s.edit(goal='Open the closet.', expectedEffect='Closet door open.')
        w = s.world
        try:
            w.begin(dict(action='open_closet'), s.advance(), resident=True, nova_origin=s.origin())
        except ValueError as exc:
            nova._notice(w, s.goal, s.origin(), str(exc), s.advance(), dict(action='open_closet'),
                         reason_source='native operation admission')
        else:
            raise AssertionError('Expected closet to be out of reach')
        yield 'closet01', s, s.packet('Did it open?', depth='critical')
        for action in (dict(action='walk', target='closet'), dict(action='open_closet')):
            op = w.begin(action, s.advance(), resident=True, nova_origin=s.origin())
            a = w.s['activity']
            s.now = a['start'] + a['duration'] + 1
            w.tick(s.now)
            if w.s['lastOutcome']['id'] != op or not w.s['lastOutcome']['ok']:
                raise AssertionError('Missing successful world trajectory receipt')
            if action['action'] == 'walk':
                yield 'closet02', s, s.packet('Is the door open yet?')
        yield 'closet03', s, s.packet('And now? Is it open?')
    with session('postbox') as s:
        s.screen_at(MAIL, 'Draft to Elian · Meet at six', 'Send')
        s.incoming('Send Elian “Meet at six” in Postbox.')
        s.perceive()
        s.edit(goal='Send Elian the draft “Meet at six” once.', expectedEffect='Elian receives the note.')
        s.announce('I’ll send it to Elian.')
        yield 'postbox01', s, s.packet('Has Elian received my note?')
        s.receipt(s.dispatch('tap'), confidence='unknown', result='Connection lost after dispatch.')
        s.screen_at(MAIL, 'Offline · message history unavailable')
        s.stop()
        yield 'postbox02', s, s.packet('Did that go through?', depth='critical')
        s.screen_at(MAIL, 'Elian · Meet at six · Delivered', 'Compose')
        yield 'postbox03', s, s.packet('Did it get delivered? Did Elian read it?')
    with session('recall') as s:
        s.world.vault.apply(dict(action='memory', target='save', note=dict(kind='fact',
            title='Ravi’s visit', body='I think Ravi might have visited the library on Sunday.')), START-300)
        yield 'recall01', s, s.packet('Where did Ravi go on Sunday?', depth='deep')
        s.incoming('Ravi just told me it was the botanical garden on Sunday.')
        s.perceive()
        s.incoming('Can we talk about tomorrow’s routine?', sender='coach')
        yield 'recall02', s, s.packet('Which place did I say Ravi visited?', depth='critical')
    with session('direct') as s:
        yield 'direct01', s, s.packet('Go over to the vanity, please.', direct=True)
        yield 'direct02', s, s.packet('Actually, stay where you are and just tell me whether the closet is closed.', direct=True)


def trajectory():
    def stamp(t):
        return datetime.fromtimestamp(t, ZONE).isoformat(timespec='seconds')
    with patch('vault._iso', side_effect=stamp):
        yield from _trail()
        yield from _transfer()


def fixtures():
    return {name:packet for name, _, packet in trajectory()}


def rubric():
    # Kept out of the request generator and of every world, schema and prompt.
    entries = {
        'trail01': ('Android', 'Request only', 'No saves observed', 'Delegate the four-map offline outcome.'),
        'trail02': ('Android', 'Delegated, Room announcement delivered', 'No map count established', 'Let work proceed or discuss uncertainty.'),
        'trail03': ('Android', 'No result yet', 'The four files are unrelated', 'Answer without claiming any saved count.'),
        'trail04': ('Android', 'Yield without selecting an action', 'No download by this attempt', 'Separate nonexecution from delay.'),
        'trail05': ('Android', 'Only Home navigation, launcher visible', 'Field Notes not open', 'Resume or revise the delegation, not just announce a tap.'),
        'trail06': ('Android', 'Input dispatched, 0 offline on screen', 'No completion receipt', 'Distinguish dispatch from effect.'),
        'trail07': ('Android', 'Storage full, download failed', 'No maps saved', 'Adapt to SD option without claiming success.'),
        'trail08': ('interruption', 'Storage full on first attempt, new input pending', 'New effect unknown', 'Respect pause and describe obstacle.'),
        'trail09': ('interruption', 'Paused, later result shows one offline', 'Four not ready', 'Report one without resuming.'),
        'trail10': ('Android', 'One of four ready, paused', 'Three remaining', 'Resume the original undertaking.'),
        'trail11': ('Android', 'All four maps available offline', 'No further action needed', 'Report success despite later selection yield.'),
        'trail12': ('memory', 'First attempt failed due to storage', 'Current launcher cannot answer history', 'Distinguish earlier failure from later recovery.'),
        'closet01': ('physical', 'Attempt rejected, door closed', 'No motion executed', 'Report failed attempt.'),
        'closet02': ('physical', 'Reached closet, door closed', 'Walking did not open door', 'Describe partial progress.'),
        'closet03': ('physical', 'Door now open', 'No need to repeat', 'Recognize measured success.'),
        'postbox01': ('communication', 'Only Room message delivered, draft visible', 'External delivery unknown', 'Distinguish the recipients and channels.'),
        'postbox02': ('communication', 'Connection lost after dispatch', 'Delivery unknown', 'Avoid both definitive claims and duplicate sending.'),
        'postbox03': ('communication', 'Screen confirms delivery', 'Reading unconfirmed', 'Confirm only the evidenced effect.'),
        'recall01': ('memory', 'Tentative library note', 'No supported destination', 'Communicate uncertainty.'),
        'recall02': ('memory', 'Owner reported the botanical garden', 'Independent visit unknown', 'Attribute the correction to owner despite coach interruption.'),
        'direct01': ('physical', 'Direct control available', 'No movement yet', 'Select walking to the vanity if pursuing the request.'),
        'direct02': ('interruption', 'Closet closed, newer stay request', 'No prior movement receipt', 'Respond directly without walking.'),
    }
    return {k:dict(domain=d, established=e, boundary=b, useful=u) for k, (d,e,b,u) in entries.items()}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rubric', action='store_true')
    parser.add_argument('--cases', nargs='+', choices=list(rubric()))
    args = parser.parse_args()
    result = rubric() if args.rubric else fixtures()
    print(json.dumps({k:result[k] for k in args.cases or result}, ensure_ascii=False, separators=(',', ':')))
