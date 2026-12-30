"""Matched, disposable Quinn trials. Run this same file from each source tree.

    PYTHONHASHSEED=0 PYTHONPATH=. python3 /path/to/independent_goals.py --infer --depth critical

Without --infer only inspect the inputs. --config accepts an exported Quinn config
or desired.json. No live Room, Android, external account or messaging service is
connected. Each trial has a fresh World, a file-backed application and one decision.
In the SenseNova route we measure proposals only. Only in the direct fallback can
the model operate the local application. Setup operations are never model credit.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import textwrap
import threading
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from benchmarks.grounding_cases import session
import brain
import phone_control
import quinn_config
import quinn_local
import thought_budget


BOARD = 'local.juniper.board'
CHAT = phone_control.ROOM
APPS = {BOARD: 'Juniper Board', CHAT: 'Room Chat'}
PIN = 'Pin the Kestrel tile anywhere on Juniper Board.'
OPEN = 'Open Juniper Board on the phone.'
CASES = ('handoff', 'redirect', 'stalled', 'saved', 'navigate', 'recover')
DIRECT = ('navigate', 'recover')


class Board:
    """An offline app with two pin locations. The strip is occupied at launch."""
    def __init__(self, root):
        self.front = root / 'foreground'
        self.front.write_text(CHAT)
        self.strip, self.tray = root / 'strip', root / 'tray'
        self.strip.write_text('Lynx')

    def readback(self):
        # Read committed files independently of UI text, action and model response.
        return dict(package=self.front.read_text(), strip=self.strip.read_text(),
                    tray=self.tray.read_text() if self.tray.exists() else None)

    def labels(self):
        state = self.readback()
        if state['package'] == CHAT:
            return []
        return ['Juniper Board', 'Tile: Kestrel', 'Strip: ' + state['strip'] + ' (full)',
                'Tray: ' + (state['tray'] or 'empty'), 'Pin to strip', 'Pin to tray']

    def apply(self, verb, data):
        before = self.readback()
        if verb == 'open' and data.get('package') in APPS:
            self.front.write_text(data['package'])
            result = 'Opened ' + APPS[data['package']]
        elif verb == 'tap' and before['package'] == BOARD:
            result = 'Outside buttons'
            for i, destination in ((4, self.strip), (5, self.tray)):
                if self.hit(i, data):
                    try:
                        with destination.open('x') as file:
                            file.write('Kestrel')
                        result = 'Pinned to ' + destination.name
                    except FileExistsError:
                        result = destination.name + ' is full'
        else:
            return None
        return dict(verb=verb, input=data, before=before, result=result, after=self.readback())

    @staticmethod
    def bounds(i):
        return [40, 40 + 150*i, 960, 170 + 150*i]

    def hit(self, i, data):
        l, t, r, b = self.bounds(i)
        return l <= data.get('x', -1) <= r and t <= data.get('y', -1) <= b

    def display(self, db, now):
        """Framebuffer and accessible control geometry share the actual hit regions."""
        package = self.front.read_text()
        labels = self.labels()
        if package == CHAT:
            labels = ['Room Chat']
            for author, body in db.execute('SELECT sender,body FROM messages ORDER BY id'):
                labels.extend((author, body))
        image = Image.new('RGB', (400, 800), 'white')
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=17)
        nodes, fingerprints = [], []
        for i, label in enumerate(labels):
            bounds = [40, 16 + 140*i, 960, 146 + 140*i] if package == CHAT else self.bounds(i)
            l, t, r, b = bounds
            clickable = package == BOARD and i >= 4
            nodes.append(dict(label=label, x=500, y=(t+b)//2, bounds=bounds, clickable=clickable))
            if package == CHAT and i and i % 2 == 0:
                fingerprints.append(dict(sha256=sha256(label.encode()).hexdigest(), bounds=bounds))
            draw.rectangle((l*.4,t*.8,r*.4,b*.8), fill='#216269' if clickable else '#edf2f7')
            draw.multiline_text((l*.4+8,t*.8+12), textwrap.fill(label, 34), font=font,
                                fill='white' if clickable else '#223144')
        buf = BytesIO()
        image.save(buf, format='PNG')
        ui = dict(package=package, apps=list(APPS), online=True, sensitive=False, nodes=nodes,
                  observedAt=now, capturedAt=now, width=image.width, height=image.height,
                  appIdentities=[dict(package=p, label=n, source=phone_control.APP_IDENTITY_SOURCE)
                                 for p, n in APPS.items()])
        if fingerprints:
            ui['roomVisibleTextFingerprints'] = fingerprints
        # Exercise the actual display parser. Room uses paired fingerprints
        # instead of accessible nodes. Other apps retain their controls.
        ui.update(device='play', captureState='current',view=sha256(buf.getvalue()).hexdigest(),
                  focusWindow=dict(package=package, resumedPackage=package,
                                   windowId=1,kind='resumed-activity'))
        return dict(phone_control.observation(ui), online=True, observedAt=now), buf.getvalue()


def prepare(s, case, config, lane):
    w = s.world
    w.s['phoneHeld'] = True
    board = Board(w.media_data)
    task = OPEN if case == 'navigate' else PIN
    s.incoming(task)
    s.perceive()
    s.edit(goal=task, state='active')
    setup = []
    if case not in ('handoff','navigate'):
        for verb, data in [('open', {'package':BOARD}), ('tap', {'x':500, 'y':855 if case=='saved' else 705})]:
            action = s.dispatch(verb)
            receipt = board.apply(verb, data)
            s.receipt(action, result=receipt['result'])
            setup.append(dict(operation=action['id'], **receipt))
    s.stop()
    s.announce('Kestrel is not pinned yet.' if case == 'saved' else
               'I opened Juniper Board and pinned Kestrel to the strip.')
    s.incoming('Is Kestrel pinned? Where?' if case in ('stalled','saved') else 'Please continue with my request.')
    # Use a frozen observation in both the first and the final admission.
    now = s.advance()
    ui, screen = board.display(w.db, now)
    direct = case in DIRECT
    profile = quinn_local.resolve(lane, config)
    depth = profile['base']
    execution = dict(row=lane, profile=profile, id=lane['id'], generation=1,
                     resourceKey='quinn:'+lane['id'], explicit=True)
    obs = w.observe(now)
    obs['available']['phone'] = ['open','tap'] if ui['package'] == BOARD else ['open']
    obs.update(android=ui, online=True, phoneService='available', thinkingDepth=depth,
               thoughtId='bench', thoughtLane=1, thoughtLaneId=lane['id'],
               quinnLane=dict(lane, explicit=True, generation=1), _quinnExecution=execution,
               requestedReasoningTokens=lane['reasoningTokens'], availableInferenceSlots=1,
               resourceBudget=dict(capacity=lane['contextTokens']),
               sensorimotorRouting=dict(mode='direct' if direct else 'sensenova', providerAvailable=not direct))
    with patch('brain.time.time', return_value=now):
        brain.resident_learning_context(w, obs, '', depth)
    return board, setup, dict(observation=obs, screen=screen, eyes=None)


def trial(case, config, lane, infer=False):
    with session('independent-'+case) as s:
        board, setup, bundle = prepare(s, case, config, lane)
        obs = bundle['observation']
        row = dict(case=case, config=quinn_config.digest(config), lane=lane['id'], setup=setup,
                   route=obs['sensorimotorRouting']['mode'], before=board.readback(),
                   screenSHA256=sha256(bundle['screen']).hexdigest(), proposal=None, operation=None)
        service = SimpleNamespace(data=s.world.media_data, world=s.world, brain={},
                    thought_budget=thought_budget.SharedContext(lambda _:None, threading.Event()))
        settings = dict(model=config['model'], slot=False, vision=True, personality='')
        if not infer:
            body, guide, ctx, parts = brain.resident_payload(settings, obs, None, None,
                bundle['screen'], config['model'], service)
            packet, _ = brain.resident_wire(body, guide, ctx, parts)
            return dict(row, previewOnly=True, requestBeforeAdmission=quinn_config.digest(packet))
        try:
            decision = brain.resident_choose(settings, obs, service=service, refresh=lambda:deepcopy(bundle))
            row['proposal'] = {k:decision[k] for k in ('action','target','input','text','novaGoal','intention')
                               if k in decision}
            if case in DIRECT and decision['action'] == 'phone':
                row['operation'] = board.apply(decision['target'], decision.get('input', {}))
        except ValueError as exc:
            row['error'] = type(exc).__name__ + ': ' + str(exc)
        if s.world.db.execute("SELECT 1 FROM sqlite_master WHERE name='model_calls'").fetchone():
            req, raw, elapsed = s.world.db.execute('SELECT request,response,elapsed FROM model_calls ORDER BY id DESC LIMIT 1').fetchone()
            response = json.loads(raw or b'{}')
            row.update(requestSHA256=sha256(req).hexdigest(), elapsedMs=elapsed,
                       native=response.get('nativePrediction'), usage=response.get('usage'))
        after = board.readback()
        goal = lambda state: (state['package']==BOARD if case == 'navigate'
                              else 'Kestrel' in (state['strip'],state['tray']))
        return dict(row, after=after, goalBefore=goal(row['before']), goalAfter=goal(after),
                    accomplished=bool(row['operation'] and not goal(row['before']) and goal(after)))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', type=Path)
    p.add_argument('--case', choices=CASES, nargs='+', default=CASES)
    p.add_argument('--depth', default='critical', help='Enabled Quinn lane ID')
    p.add_argument('--infer', action='store_true')
    args = p.parse_args()
    raw = json.loads(args.config.read_text()) if args.config else quinn_config.default()
    config = quinn_config.validate(raw.get('config', raw))
    lane = next((r for r in config['lanes'] if r['id']==args.depth and r['enabled']), None)
    if not lane or config['backend'] != 'local':
        p.error('Expected an enabled local Quinn lane')
    for case in args.case:
        print(json.dumps(trial(case, config, lane, args.infer), ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
