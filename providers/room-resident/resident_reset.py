"""Owner reset runs before opening the new resident, after the old process exits."""
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
import time
import traceback

TABLES = ('messages', 'journal', 'memories', 'vault_links', 'vault_files',
          'vault_retired', 'vault_fts', 'vault_notes', 'receipts')


def clear_history(data):
    folder = data / 'Memory'
    controller = data / 'controller'
    if folder.is_symlink() or controller.is_symlink():
        raise ValueError('Unexpected storage link')
    db = sqlite3.connect((data / 'room.sqlite').as_uri() + '?mode=rw', uri=True)
    try:
        db.execute('PRAGMA secure_delete=ON')
        db.execute('BEGIN IMMEDIATE')
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='model_calls'").fetchone():
            db.execute('DELETE FROM model_calls')
        state = json.loads(db.execute('SELECT data FROM state WHERE id=1').fetchone()[0])
        for name in TABLES:
            if name == 'vault_fts' and not db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='vault_fts'").fetchone():
                continue
            db.execute('DELETE FROM ' + name)
            if db.execute('SELECT 1 FROM ' + name + ' LIMIT 1').fetchone():
                raise RuntimeError('Reset verification failed')
        for key in ('lastStarted', 'lastOutcome', 'phoneTask', 'photoSource', 'pendingReview', 'residentMind', 'residentSubmissionHistory'):
            state.pop(key, None)
        state.update(activity=None, readThrough=0, intent='', last='', turns=0,
                     photoId=None, graspSkills={}, repertoire={}, time=time.time())
        if state.get('paused'):
            state['pauseTime'] = state['time']
        db.execute('UPDATE state SET data=? WHERE id=1', (json.dumps(state),))
        db.execute('INSERT INTO vault_files(id,dirty) VALUES(0,1)')
        db.commit()
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    finally:
        db.close()
    for path in [folder / 'Home.md', *folder.glob('Note-*.md')]:
        if path.name == 'Home.md' or re.fullmatch(r'Note-[0-9]{6,}\.md', path.name):
            path.unlink(missing_ok=True)
    # The embedded resident cycle has its own private local workflow store.
    # A pending effect cannot be reconciled once its action has been cleared.
    for suffix in ('-wal', '-shm', '-journal', ''):
        (controller / ('local.sqlite' + suffix)).unlink(missing_ok=True)


def cold_start(data):
    import brain
    sys.path.insert(0, str(brain.SHARE / 'biome-model-runtime'))
    from model_runtime import ModelRuntime
    key = brain.read_config(data)['model']
    runtime = ModelRuntime()
    with runtime.slot('llm', key) as instance:
        models = runtime.models
        models.lm('/api/v1/models/unload', {'instance_id': instance})
        if any(i['id'] == instance for m in models.models() for i in m.get('loaded_instances', [])):
            raise RuntimeError('Model still loaded')
        if not models.select(key):
            raise RuntimeError('Model reload failed')


def record(data, ticket, status):
    tmp = data / '.reset.tmp'
    tmp.write_text(json.dumps(dict(ticket=ticket, status=status)))
    os.replace(tmp, data / 'reset.json')


def read(data):
    path = data / 'reset.json'
    return json.loads(path.read_text()) if path.exists() else {}


def resume(data):
    """Finish local cleanup once, before opening the new world. Never wait on LM Studio here."""
    job = read(data)
    if job.get('status') == 'pending':
        try:
            clear_history(data)
        except Exception:
            traceback.print_exc()
            record(data, job['ticket'], 'failed')
        else:
            record(data, job['ticket'], 'model')


def start_workers(app, run, brain):
    """Keep HTTP and the renderer available while the model queue drains."""
    job = read(app.data)
    import threading
    gate = threading.Event()
    def shortcuts():
        while not app.stop.is_set():
            if gate.wait(.25):
                return brain.shortcuts(app)
    def ready():
        if job.get('status') == 'model':
            delay = 5
            while not app.stop.is_set():
                try:
                    cold_start(app.data)
                    record(app.data, job['ticket'], 'complete')
                    break
                except Exception:
                    traceback.print_exc()
                    if app.stop.wait(delay):
                        return
                    delay = min(60, delay * 2)
        if not app.stop.is_set():
            app.world.autonomous_resident=True
            gate.set()
            brain.loop(app)
    return run(shortcuts), run(ready)


def handle(service, request):
    # Called only inside the owner-authenticated memory POST route.
    with service.world.lock:
        job = read(service.data)
        if request == {'operation': 'reset-status'}:
            if not hasattr(service, 'reset_ticket'):
                service.reset_ticket = secrets.token_hex(16)
            return dict(job, challenge=service.reset_ticket)
        ticket = getattr(service, 'reset_ticket', None)
        if not ticket or request != {'operation': 'reset-resident', 'confirm': ticket}:
            return {'status': 'invalid'}
        if service.stop.is_set() or job.get('status') in ('pending', 'model'):
            return {'status': 'busy'}
        record(service.data, ticket, 'pending')
        service.epoch += 1
        service.stop.set()
        return {'status': 'pending', 'ticket': ticket}
