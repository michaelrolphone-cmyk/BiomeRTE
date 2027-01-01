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

# Reset saved knowledge, not trained skills or the physical world.
CATEGORIES = ('notes', 'conversation', 'thoughts', 'logs', 'context')
NOTE_TABLES = ('app_guides', 'memories', 'vault_links', 'vault_files',
               'vault_retired', 'vault_fts', 'vault_unresolved_refs', 'vault_provenance', 'vault_notes')
TABLES = NOTE_TABLES + ('messages', 'journal', 'receipts')
THOUGHT_KEYS = ('lastStarted', 'lastOutcome', 'lastRoomOutcome', 'phoneTask', 'photoSource',
                'pendingReview', 'residentMind', 'residentSubmissionHistory', 'residentPendingAndroid',
                'purpose', 'parkedPhoneTasks', 'itineraryArchives', 'itineraryResults',
                'reviewedClips', 'reviewedOffers', 'attemptedEffects', 'recentComments')


def selection(value):
    if (not isinstance(value,list) or not value or
            any(not isinstance(v,str) or v not in CATEGORIES for v in value) or
            len(value)!=len(set(value))):
        raise ValueError('Select reset categories')
    return [v for v in CATEGORIES if v in value]


def clear_history(data, selected=None):
    chosen=set(selection(list(CATEGORIES) if selected is None else selected))
    folder = data / 'Memory'
    controller = data / 'controller'
    if ('notes' in chosen and (folder.is_symlink() or (data / 'tiktok-study-prepared').is_symlink())) or ('thoughts' in chosen and controller.is_symlink()):
        raise ValueError('Unexpected storage link')
    db = sqlite3.connect((data / 'room.sqlite').as_uri() + '?mode=rw', uri=True)
    try:
        db.execute('PRAGMA secure_delete=ON')
        db.execute('BEGIN IMMEDIATE')
        tables=[]
        if 'notes' in chosen:
            from tiktok_study import TABLES as study_tables
            from tiktok_dm_memory import TABLES as dm_tables
            tables.extend(dm_tables)
            tables.extend(study_tables)
            tables.extend(NOTE_TABLES)
        if 'conversation' in chosen: tables.extend(('messages','room_reply_links','room_message_provenance','room_perception','room_perception_legacy','room_operation_receipts'))
        if 'thoughts' in chosen: tables.append('receipts')
        if chosen & {'thoughts','conversation','logs'}: tables.append('resident_field_payloads')
        if 'notes' in chosen or 'thoughts' in chosen: tables.extend(('resident_experience_skill_links','resident_experience_events'))
        if 'thoughts' in chosen and 'notes' not in chosen:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='vault_provenance'").fetchone():
                db.execute("UPDATE vault_provenance SET refs='[]'")
                db.execute('UPDATE vault_files SET dirty=1')
        if 'logs' in chosen: tables.extend(('journal','model_calls','resident_call_metrics'))
        for name in tables:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(name,)).fetchone():
                continue
            db.execute('DELETE FROM ' + name)
            if db.execute('SELECT 1 FROM ' + name + ' LIMIT 1').fetchone():
                raise RuntimeError('Reset verification failed')
        state = json.loads(db.execute('SELECT data FROM state WHERE id=1').fetchone()[0])
        if chosen & {'notes','conversation','thoughts','context'}:
            import resident_spatial
            resident_spatial.reset(db,state.get('residentMind') or {})
        if 'notes' in chosen or 'thoughts' in chosen:
            mind=state.get('residentMind') or {}
            mind.pop('experienceCursor',None);mind.pop('experiencePending',None)
            mind.pop('sleepReview',None)
        if 'conversation' in chosen:
            state['readThrough']=0
            state.pop('lastRoomOutcome',None)
            # SQLite can reuse message IDs after a selective transcript reset.
            # Preserve independent intentions without rebinding old sources.
            mind=state.get('residentMind') or {}
            for key in ('ownerInputs','roomThreads','roomRecallAfter'):
                mind.pop(key,None)
            wm=mind.get('workingMemory') or {}
            for key in ('inputs','requestReports','requestNotes','requestHistory','interpretationHistory'):
                wm.pop(key,None)
            if wm:wm['inputs']={}
            for item in wm.get('intentions',{}).values():item.pop('sources',None)
            # Prevent old message IDs from rebinding after a transcript reset.
            continuity=mind.get('continuity') or {}
            for item in continuity.get('items',{}).values():item.pop('sourceMessageIds',None)
            for record in continuity.get('history',[]):
                if isinstance(record.get('record'),dict):record['record'].pop('sourceMessageIds',None)
                if isinstance(record.get('proposal'),dict):record['proposal'].pop('sourceMessageIds',None)
            for entries in continuity.get('alternatives',{}).values():
                for record in entries:
                    if isinstance(record.get('proposal'),dict):record['proposal'].pop('sourceMessageIds',None)
        if 'thoughts' in chosen:
            for key in THOUGHT_KEYS: state.pop(key,None)
            state.update(activity=None, intent='', last='', turns=0, photoId=None, time=time.time())
            if state.get('paused'): state['pauseTime']=state['time']
        db.execute('UPDATE state SET data=? WHERE id=1', (json.dumps(state),))
        if 'notes' in chosen: db.execute('INSERT INTO vault_files(id,dirty) VALUES(0,1)')
        db.commit()
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    finally:
        db.close()
    if 'notes' in chosen:
        from tiktok_study_prepared import PreparedStore
        PreparedStore(data).clear()
        for path in [folder / 'Home.md', *folder.glob('Note-*.md')]:
            if path.name == 'Home.md' or re.fullmatch(r'Note-[0-9]{6,}\.md', path.name):
                path.unlink(missing_ok=True)
    if 'thoughts' in chosen:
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


def record(data, ticket, status, selected=None):
    tmp = data / '.reset.tmp'
    tmp.write_text(json.dumps(dict(ticket=ticket, status=status, selected=selected or list(CATEGORIES))))
    os.replace(tmp, data / 'reset.json')


def read(data):
    path = data / 'reset.json'
    return json.loads(path.read_text()) if path.exists() else {}


def resume(data):
    """Finish local cleanup once, before opening the new world. Never wait on LM Studio here."""
    job = read(data)
    if job.get('status') == 'pending':
        try:
            chosen=selection(job.get('selected',list(CATEGORIES)))
            clear_history(data,chosen)
        except Exception:
            traceback.print_exc()
            record(data, job['ticket'], 'failed', job.get('selected'))
        else:
            record(data, job['ticket'], 'model' if 'context' in chosen else 'complete', chosen)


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
                    record(app.data, job['ticket'], 'complete',job.get('selected'))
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
        if not ticket or set(request)!={'operation','confirm','selected'} or request.get('operation')!='reset-resident' or request.get('confirm')!=ticket:
            return {'status': 'invalid'}
        try: chosen=selection(request['selected'])
        except ValueError: return {'status':'invalid'}
        if service.stop.is_set() or job.get('status') in ('pending', 'model'):
            return {'status': 'busy'}
        record(service.data, ticket, 'pending', chosen)
        service.reset_ticket=None
        service.epoch += 1
        service.stop.set()
        return {'status': 'pending', 'ticket': ticket}
