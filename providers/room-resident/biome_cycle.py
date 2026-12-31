"""Private BiomeRTE BPMN controller for the embodied resident.

World commits an accepted action first. The next idle check can therefore repair
a crash between the world commit and the workflow commit without replaying an
action, a message, or a model call. Only IDs, action names and status cross over.
"""
import hashlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if (ROOT / 'biomerte' / 'app.py').is_file() and str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

NAME = 'room.resident'
RENEW_STEPS = 20000  # Engine limit is 100000. Renew only after effect settlement.
HISTORY = 128


class Cycle:
    def __init__(self, data: Path):
        from biomerte.app import Application, initialize
        from biomerte.api import Context, invoke

        home = Path(data) / 'controller'
        home.mkdir(mode=0o700, exist_ok=True, parents=True)
        initialize(str(home))
        self.app = Application(str(home))
        self._ctx = Context(self.app, scope='local')
        self._invoke = invoke
        self._store = self.app.stores['local']
        self.xml = Path(__file__).with_name('resident.bpmn').read_text(encoding='utf-8')
        self.version = hashlib.sha256(self.xml.encode()).hexdigest()
        self._advance()

    def ready(self, world):
        """Gate inference. An unfinished action must never release the next turn."""
        with world.lock:
            s = world.s
            if s['activity'] or s['paused']:
                return False
            last = s.get('lastStarted')
            outcome=s.get('lastOutcome')
            if last and outcome is None:
                # Reconcile an earlier installation exactly once. A successful
                # general handset gesture had a human-readable Android label.
                label=s['last']
                if (last['action']=='phone' and label.startswith('Android ')
                        and world.db.execute('SELECT 1 FROM receipts WHERE id=?',(last['id'],)).fetchone()):
                    ok=True
                elif label.split(' ',1)[0]==last['action']:
                    ok=not label.startswith(last['action']+' failed')
                else:
                    raise RuntimeError('No matching legacy world outcome')
                outcome=dict(last,ok=ok)
                with world.db:
                    s['lastOutcome']=outcome
                    world.persist()
            if last and (not outcome or type(outcome.get('ok')) is not bool or
                         last!={k:outcome.get(k) for k in ('id','action')}):
                raise RuntimeError('No matching world outcome')
            self._advance(last, outcome)
            return self.phase == 'choose'

    def record(self, action):
        """Called under the world lock immediately after a successful begin."""
        self._advance(action)
        return self.phase == 'effect'

    def _advance(self, action=None, result=None):
        # Use the controller's transaction-bound native dispatcher. Answering a
        # wait, pumping the engine and advancing our cursor commit together.
        def transaction(tx):
            def call(op, **args):
                return self._invoke(tx, self._ctx, op, args)

            cursor = tx.get('_room', NAME, {})
            if cursor.get('version') != self.version:
                definition = call('bpmn.import', name=NAME, xml=self.xml)
                cursor.update(version=self.version, revision=definition['rev'])

            def pump():
                for _ in range(12):
                    if not cursor.get('run'):
                        cursor['run'] = call('process.start', name=NAME, inputs={})['id']
                    run = call('process.get', run=cursor['run'])
                    if run['state'] == 'completed':
                        if cursor.get('previous'):
                            tx.drop('runs', cursor['previous'])
                        cursor.update(previous=run['id'], run=None)
                        continue
                    if run['state'] != 'running' or len(run['tokens']) != 1:
                        raise RuntimeError('Resident process could not advance')
                    token = run['tokens'][0]
                    if token.get('wait'):
                        wait = tx.need('waits', token['wait'])
                        if wait['state'] == 'open':
                            if token['at'] not in ('choose', 'effect') or wait['run'] != run['id']:
                                raise RuntimeError('Unexpected resident process wait')
                            return run, token
                    call('process.tick', budget=1)
                raise RuntimeError('Resident process did not yield a wait')

            def answer(token, data):
                call('process.answer', wait=token['wait'], answer=data)
                run, new = pump()
                # Retain only answered, consumed waits. Never trim the live one.
                history = cursor.setdefault('history', [])
                history.append(token['wait'])
                if len(history) > HISTORY:
                    tx.drop('waits', history.pop(0))
                return run, new

            run, token = pump()
            if action:
                choice = {k: action[k] for k in ('id', 'action')}
                previous = cursor.get('settled')
                if previous and previous['id'] == choice['id']:
                    if previous != choice or token['at'] != 'choose':
                        raise RuntimeError('Resident receipt identity mismatch')
                else:
                    if token['at'] == 'choose':
                        run, token = answer(token, choice)
                    if token['at'] != 'effect' or token['vars']['choice'] != choice:
                        raise RuntimeError('Resident effect does not match the pending action')
                    if result is not None:
                        renew = run['steps'] >= RENEW_STEPS or run['rev'] != cursor['revision']
                        run, token = answer(token, dict(id=choice['id'], renew=renew,
                            ok=result['ok']))
                        cursor['settled'] = choice
            elif token['at'] == 'effect' and result is not None:
                raise RuntimeError('Missing world action identity')
            if cursor != tx.get('_room', NAME, {}):
                tx.put('_room', NAME, cursor)
            # This dedicated in-process realm has one process and no subscribers.
            # Keep a bounded event tail and the native cursor-expiration marker.
            meta = tx.get('_meta', 'operational_retention', {})
            floor = meta.get('event_floor', 0)
            cutoff = tx.get('_meta', 'events', 0) - 2 * HISTORY
            if cutoff > floor:
                for n in range(floor + 1, cutoff + 1):
                    tx.drop('events', '%020d' % n)
                meta['event_floor'] = cutoff
                tx.put('_meta', 'operational_retention', meta)
            return run['id'], token['at']

        self.run, self.phase = self._store.execute(transaction)
