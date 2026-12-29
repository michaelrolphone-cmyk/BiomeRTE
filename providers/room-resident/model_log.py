"""Owner-only flight log of Room model HTTP bodies. Never record headers."""
import base64
import json
from contextlib import closing
from contextvars import ContextVar
import sqlite3
import time
from urllib.error import HTTPError

context = ContextVar('room_model_call', default=(None, 'decision'))
LIMIT = 250
BUDGET = 128 * 1024 * 1024
CHUNK = 96 * 1024


def connect(data):
    return sqlite3.connect(data / 'room.sqlite', timeout=2)


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS model_calls(
        id INTEGER PRIMARY KEY AUTOINCREMENT, started REAL, kind TEXT, model TEXT,
        status INTEGER, elapsed INTEGER, error TEXT, request BLOB, response BLOB)""")


    db.execute('CREATE TABLE IF NOT EXISTS resident_call_metrics(call_id INTEGER PRIMARY KEY, metrics TEXT)')


def trim(db):
    total = 0
    for n, (i, size) in enumerate(db.execute(
            'SELECT id,length(request)+ifnull(length(response),0) FROM model_calls ORDER BY id DESC')):
        total += size
        if n and (n >= LIMIT or total > BUDGET):
            db.execute('DELETE FROM resident_call_metrics WHERE call_id<=?', (i,))
            db.execute('DELETE FROM model_calls WHERE id<=?', (i,))
            break


def write(data, statement, args):
    if data is None:
        return None
    try:
        with closing(connect(data)) as db, db:
            init(db)
            result = db.execute(statement, args)
            trim(db)
            return result.lastrowid
    except Exception as exc:
        # Full disk or contention must not interrupt the resident.
        print('Room log write failed', type(exc).__name__, flush=True)


def complete(client, req, model, decode, *, transport=None):
    data, kind = context.get()
    started = time.monotonic()
    ident = write(data, 'INSERT INTO model_calls(started,kind,model,request) VALUES(?,?,?,?)',
                  (time.time(), kind, model, req.data))
    status = raw = error = None
    try:
        # A local inference is not a timed task. Wait for the actual response
        # or a real transport failure; process termination closes the socket
        # on explicit resident shutdown. Elapsed time is telemetry only.
        from resident_priority import current,request
        ticket=current.get()
        if transport is not None:
            status,raw=transport(req,ticket)
        elif ticket is not None:
            status,raw=request(req,ticket)
        else:
            with client.open(req, timeout=None) as response:
                status = getattr(response, 'status', 200)
                raw = response.read()
        return decode(raw)
    except HTTPError as exc:
        status, error = exc.code, 'HTTPError'
        try:
            raw = exc.read()
            exc.context_overflow=(status==400 and (b'exceed_context_size_error' in raw
                                  or b'exceeds the available context size' in raw))
            # The OpenAI-compatible endpoint has its own accepted effort
            # labels; distinguish a rejected reasoning setting from a
            # real model/runtime failure. Never retry arbitrary HTTP errors.
            exc.reasoning_rejected=(status==400 and b'reasoning' in raw.lower()
                    and any(v in raw.lower() for v in (b'invalid_value',b'unsupported',b'not support',b'supported values')))
        except OSError:
            pass
        raise
    except Exception as exc:
        error = type(exc).__name__
        raise
    finally:
        if ident is not None:
            elapsed = round((time.monotonic()-started)*1000)
            write(data, 'UPDATE model_calls SET status=?,elapsed=?,error=?,response=? WHERE id=?',
                  (status, elapsed, error, raw, ident))
            metrics = accounting.get()
            if metrics is not None:
                try:
                    metrics.update(usage(raw,model),executionMs=elapsed,status=status)
                    write(data,'INSERT OR REPLACE INTO resident_call_metrics VALUES(?,?)',
                          (ident,json.dumps(metrics,separators=(',',':'))))
                except Exception as exc:
                    print('Resident metric unavailable',type(exc).__name__,flush=True)


def review(data, query):
    with closing(connect(data)) as db, db:
        init(db)
        db.row_factory = sqlite3.Row
        if query == {'operation':'model-log'}:
            rows = db.execute("""SELECT id,started,kind,model,status,elapsed,error,metrics,
                length(request) AS inputBytes,length(response) AS outputBytes
                FROM model_calls LEFT JOIN resident_call_metrics ON call_id=id ORDER BY id DESC LIMIT ?""", (LIMIT,))
            return {'calls':[dict(row,metrics=json.loads(row['metrics'] or 'null')) for row in rows]}
        field = query.get('field')
        ident, offset = query.get('id'), query.get('offset')
        if (field not in ('request','response') or type(ident) != int or
                type(offset) != int or not 0 <= offset < 2**40 or not 0 < ident < 2**63):
            raise ValueError('Invalid log selection')
        row = db.execute('SELECT substr('+field+',?,?) FROM model_calls WHERE id=?',
                         (offset+1, CHUNK, ident)).fetchone()
        if not row or row[0] is None:
            return {'missing':True}
        return {'bytes':base64.b64encode(row[0]).decode('ascii')}

# Counts are correlated with the exact HTTP request, including failed calls.
accounting = ContextVar('room_admission', default=None)


def usage(raw, model):
    data = json.loads(raw or b'{}')
    counts = data.get('usage') or {}
    reasoning = (counts.get('completion_tokens_details') or {}).get('reasoning_tokens')
    if reasoning is None:
        reasoning = counts.get('reasoning_tokens')
    source = 'provider' if reasoning is not None else None
    native=data.get('nativePrediction') or {}
    if native.get('reasoningSource')=='tokenized returned field':
        # The native SDK exposes exact prompt/total counts, but reasoning
        # count is the same loaded tokenizer applied to its returned field.
        reasoning=native.get('reasoningTokens')
        source='tokenized returned field' if reasoning is not None else None
    if reasoning is None and data.get('choices'):
        msg = data['choices'][0].get('message',{})
        field = msg.get('reasoning_content',msg.get('reasoning'))
        if isinstance(field,str):
            import thought_budget
            reasoning = thought_budget.count_generated(model,field) if field else 0
            if reasoning is not None:
                source = 'tokenized returned field'
    result=dict(inputTokens=counts.get('prompt_tokens'),completionTokens=counts.get('completion_tokens'),
                reasoningTokens=reasoning,reasoningSource=source)
    if native:
        result.update(nativeTransport=native.get('transport'),nativeStopReason=native.get('stopReason'),
                      appliedReasoningBudget=native.get('appliedReasoningBudget'),
                      appliedOutputLimit=native.get('appliedOutputLimit'))
    return result
