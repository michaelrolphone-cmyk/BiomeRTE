"""Cursor reads for retained local deliveries, including pre-upgrade mail."""
import base64
import json
import time

from .api import op
from .store import Fault, encode


# Leave room for the MCP envelope and for transport JSON escaping.
PAGE_BYTES = 8192
SCAN_LIMIT = 256


def position(sequence, key):
    return '%020d:%s' % (sequence or 0, key)


def receipt(db, key):
    row = db.execute("SELECT value FROM record_lookup WHERE kind='_mail_receipt' AND id=?", (key,)).fetchone()
    return int(row[0]) if row else 0


def index_message(db, key, item):
    # Records._index has removed any previous address/correlation entries.
    if item is None or item.get('delivery_sequence'):
        db.execute("DELETE FROM record_lookup WHERE kind='_mail_receipt' AND id=?", (key,))
    if item is None:
        return
    seq = item.get('delivery_sequence') or receipt(db, key)
    fields = (encode([item['to']]), encode([item['to'], item.get('correlation', '')]))
    db.executemany("INSERT INTO record_lookup VALUES('messages',?,?,?)",
                   [(key, field, position(seq, key)) for field in fields])


def index_receipt(db, event):
    # Old replicas can apply the delivery event before or after the message.
    key, seq = event['payload']['message'], event['seq']
    row = db.execute("SELECT value FROM record_lookup WHERE kind='messages' AND id=? LIMIT 1", (key,)).fetchone()
    if row and not row[0].startswith('0' * 20 + ':'):
        return
    db.execute("INSERT OR REPLACE INTO record_lookup VALUES('_mail_receipt',?,'sequence',?)", (key, str(seq)))
    if row:
        db.execute("UPDATE record_lookup SET value=? WHERE kind='messages' AND id=?", (position(seq, key), key))


def historical_sequences(db, keys):
    found = {}
    if keys:
        # Only needed for an old source without persisted local sequence. Stream
        # the retained receipts once, never guess chronology from physical rowid.
        for (raw,) in db.execute("SELECT value FROM records WHERE kind='events' AND value LIKE '%message.received%'"):
            event = json.loads(raw)
            if event['topic'] == 'message.received':
                key = event['payload']['message']
                if key in keys:
                    found[key] = event['seq']
    return found


def backfill_receipts(db):
    rows = db.execute("SELECT r.id,r.value FROM record_lookup_dirty d JOIN records r "
                      "ON r.kind=d.kind AND r.id=d.id WHERE d.kind='messages'")
    missing = {key for key, raw in rows if not json.loads(raw).get('delivery_sequence') and not receipt(db, key)}
    for key, seq in historical_sequences(db, missing).items():
        db.execute("INSERT OR REPLACE INTO record_lookup VALUES('_mail_receipt',?,'sequence',?)", (key, str(seq)))


def delivery_positions(db, address, correlation, forward, boundary):
    field = encode([address] if correlation is None else [address, correlation])
    compare, order = ('>', 'ASC') if forward else ('<', 'DESC')
    sql = ("SELECT l.value,l.id FROM record_lookup l WHERE l.kind='messages' AND l.field=? AND l.value " +
           compare + " ? AND NOT EXISTS (SELECT 1 FROM record_lookup_dirty d WHERE d.kind=l.kind AND d.id=l.id) "
           "ORDER BY l.value " + order)
    clean = iter(db.execute(sql, (field, boundary)))
    # Raw restore and downgrade writers mark canonical rows dirty. Merge their
    # corrected positions until normal initialization repairs the projection.
    dirty = {}
    for key, raw in db.execute("SELECT r.id,r.value FROM record_lookup_dirty d JOIN records r "
                               "ON r.kind=d.kind AND r.id=d.id WHERE d.kind='messages'"):
        item = json.loads(raw)
        if item['to'] == address and (correlation is None or item.get('correlation', '') == correlation):
            dirty[key] = item.get('delivery_sequence') or receipt(db, key)
    dirty.update(historical_sequences(db, {key for key, seq in dirty.items() if not seq}))
    ordered = sorted((position(seq, key), key) for key, seq in dirty.items())
    pending = iter(ordered if forward else reversed(ordered))
    waiting = next(pending, None)
    while waiting is not None and not (waiting[0] > boundary if forward else waiting[0] < boundary):
        waiting = next(pending, None)
    for row in clean:
        while waiting is not None and (waiting < row if forward else waiting > row):
            yield waiting
            waiting = next(pending, None)
        yield row
    while waiting is not None:
        yield waiting
        waiting = next(pending, None)


def delivery_page(tx, address, correlation, after, before, limit, cursor):
    if sum(value is not None for value in (after, before, cursor)) > 1:
        raise Fault('Choose one mailbox cursor')
    limit = 32 if limit is None else limit
    if not 1 <= limit <= 64 or any(v < 0 for v in (after, before) if v is not None):
        raise Fault('Invalid mailbox cursor or limit')
    high = tx.get('_meta', 'events', 0)
    forward = after is not None
    if cursor is not None:
        if (len(cursor) < 24 or len(cursor) > 535 or cursor[:2] not in ('f:', 'b:') or
                not cursor[2:22].isdigit() or cursor[22] != ':'):
            raise Fault('Invalid mailbox cursor')
        forward, boundary = cursor[:2] == 'f:', cursor[2:]
    elif forward:
        # Sequence zero is reserved for survivors with unknown delivery order.
        boundary = '%020d;' % after if after else ''
    else:
        boundary = '%020d:' % (before if before is not None else high + 1)
    page = {'messages': [], 'high': high, 'next': None}
    scanned, used, now = None, 0, time.time()
    for index, (key, message) in enumerate(delivery_positions(tx.db, address, correlation, forward, boundary)):
        if index == SCAN_LIMIT:
            page['next'] = {'cursor': ('f:' if forward else 'b:') + scanned}
            break
        item = tx.get('messages', message)
        if (item and item['to'] == address and item.get('expires_at', now + 1) > now and
                (correlation is None or item.get('correlation', '') == correlation) and
                tx._execution_eligible('messages', message, item)):
            seq = int(key[:20]) or None
            entry = dict(item, delivery_sequence=seq)
            size = len(encode(entry))
            if size > PAGE_BYTES:
                entry = {'id': message, 'delivery_sequence': seq, 'body_omitted': True,
                         'body_bytes': len(encode(item['body'])), 'read': item['read']}
                size = len(encode(entry))
            if len(page['messages']) == limit or used + size > PAGE_BYTES:
                page['next'] = {'cursor': ('f:' if forward else 'b:') + scanned}
                break
            page['messages'].append(entry)
            used += size
        scanned = key
    return page


@op('bus.message_get', 'message:str offset?:int', False)
def message_get(tx, ctx, message, offset=0):
    """Read a message body as bounded base64 chunks of its immutable canonical JSON."""
    item = tx.need('messages', message)
    if ctx.permissions is not None and item['to'] != ctx.actor:
        raise Fault('Other inbox', 403)
    if item.get('expires_at', time.time() + 1) <= time.time() or not tx._execution_eligible('messages', message, item):
        raise Fault('Message unavailable', 404)
    raw = encode(item['body']).encode('ascii')
    if offset < 0 or offset > len(raw):
        raise Fault('Invalid message offset')
    end = min(offset + 4096, len(raw))
    return {'data': base64.b64encode(raw[offset:end]).decode('ascii'), 'offset': offset,
            'bytes': len(raw), 'next_offset': end if end < len(raw) else None}
