"""Durable, disposable SQLite indexes for canonical controller checkpoint shards."""
import hashlib
import json

from .service_checkpoint import canonical


TABLES = {
    'controller_checkpoint_rows': 'kind TEXT,id TEXT,prefix TEXT,PRIMARY KEY(kind,id)',
    'controller_checkpoint_dirty': 'kind TEXT,id TEXT,PRIMARY KEY(kind,id)',
    # Keep the four-column layout used by older authority binaries.
    'controller_checkpoint_payloads': 'kind TEXT,prefix TEXT,digest TEXT,payload BLOB,PRIMARY KEY(kind,prefix)',
    'controller_checkpoint_descriptors': 'kind TEXT,prefix TEXT,digest TEXT,body BLOB,checksum BLOB,PRIMARY KEY(kind,prefix)',
}

DIRTY_TRIGGERS = {
    'controller_checkpoint_insert': ('INSERT', ('NEW',)),
    'controller_checkpoint_update_old': ('UPDATE', ('OLD', 'NEW')),
    'controller_checkpoint_delete': ('DELETE', ('OLD',)),
}


def initialize(tx):
    db = tx.db
    existing = dict(db.execute("SELECT name,sql FROM sqlite_schema WHERE name GLOB 'controller_checkpoint_*'"))
    before = set(existing)

    def normalized_sql(value):
        # These owned triggers contain only fixed identifiers and keywords.
        return ''.join(value.lower().split()).rstrip(';')

    def ensure_trigger(name, definition):
        sql = f'CREATE TRIGGER {name} {definition}'
        if name in before and normalized_sql(existing[name]) == normalized_sql(sql):
            return
        if name in before:
            db.execute(f'DROP TRIGGER {name}')
            before.remove(name)
        db.execute(sql)
    tracking = set(DIRTY_TRIGGERS) | {'controller_checkpoint_rows','controller_checkpoint_dirty','controller_checkpoint_payloads'}
    for name, columns in TABLES.items():
        db.execute(f'CREATE TABLE IF NOT EXISTS {name}({columns})')
    db.execute('CREATE INDEX IF NOT EXISTS controller_checkpoint_prefix ON controller_checkpoint_rows(kind,prefix,id)')
    db.execute('CREATE INDEX IF NOT EXISTS controller_checkpoint_payload_digest ON controller_checkpoint_payloads(digest)')
    for name, (event, images) in DIRTY_TRIGGERS.items():
        commands = ''.join(f'INSERT OR REPLACE INTO controller_checkpoint_dirty VALUES({r}.kind,{r}.id);'
                           for r in images)
        ensure_trigger(name, f'AFTER {event} ON records BEGIN {commands} END')

    # Old writers may replace a payload without maintaining newer descriptors.
    # Mark a surviving row for a removed bucket so snapshot can reconstruct it.
    # SQLite REPLACE fires INSERT even when recursive DELETE triggers are off.
    coherence = set()
    for event, images in (('INSERT', ('NEW',)), ('DELETE', ('OLD',)), ('UPDATE', ('OLD','NEW'))):
        name = 'controller_checkpoint_payload_' + event.lower()
        coherence.add(name)
        commands = ''.join(f'DELETE FROM controller_checkpoint_descriptors WHERE kind={r}.kind AND prefix={r}.prefix;'
                           for r in images)
        if 'OLD' in images:
            commands += ('INSERT OR IGNORE INTO controller_checkpoint_dirty '
                         'SELECT kind,id FROM controller_checkpoint_rows WHERE kind=OLD.kind AND prefix=OLD.prefix LIMIT 1;')
        ensure_trigger(name, f'AFTER {event} ON controller_checkpoint_payloads BEGIN {commands} END')

    # A pre-existing or interrupted index rebuild can remove row mappings.
    # Keep the associated canonical record eligible for the next snapshot.
    for event, images in (('DELETE', ('OLD',)), ('UPDATE', ('OLD','NEW'))):
        name = 'controller_checkpoint_mapping_' + event.lower()
        coherence.add(name)
        commands = ''.join(f'INSERT OR IGNORE INTO controller_checkpoint_dirty VALUES({r}.kind,{r}.id);'
                           for r in images)
        ensure_trigger(name, f'AFTER {event} ON controller_checkpoint_rows BEGIN {commands} END')

    if not tracking <= before:
        # New database or canonical changes could have escaped a missing trigger.
        db.execute('DELETE FROM controller_checkpoint_payloads')
        db.execute('DELETE FROM controller_checkpoint_descriptors')
        db.execute('DELETE FROM controller_checkpoint_rows')
        db.execute('INSERT OR REPLACE INTO controller_checkpoint_dirty SELECT kind,id FROM records')
    elif not (coherence | {'controller_checkpoint_descriptors'}) <= before:
        # An old database has no trustworthy per-bucket descriptors. Reconcile
        # the key-only index and rebuild missing shards at the next snapshot.
        db.execute('DELETE FROM controller_checkpoint_descriptors')
        db.execute('INSERT OR IGNORE INTO controller_checkpoint_dirty SELECT kind,id FROM records '
                   'EXCEPT SELECT kind,id FROM controller_checkpoint_rows')
        db.execute('INSERT OR IGNORE INTO controller_checkpoint_dirty SELECT kind,id FROM controller_checkpoint_rows '
                   'EXCEPT SELECT kind,id FROM records')
        db.execute('INSERT OR IGNORE INTO controller_checkpoint_dirty SELECT i.kind,i.id FROM controller_checkpoint_rows i '
                   'WHERE NOT EXISTS (SELECT 1 FROM controller_checkpoint_payloads p WHERE p.kind=i.kind AND p.prefix=i.prefix)')


def retained(db, affected):
    """Load verified descriptor metadata, never the canonical records or payload bytes."""
    shards = {}
    rows = db.execute('SELECT p.kind,p.prefix,p.digest,length(p.payload),d.body,d.checksum '
                      'FROM controller_checkpoint_payloads p LEFT JOIN controller_checkpoint_descriptors d '
                      'ON p.kind=d.kind AND p.prefix=d.prefix AND p.digest=d.digest')
    for kind, prefix, digest, size, body, checksum in rows:
        key = kind, prefix
        if key in affected:
            continue
        if isinstance(body, bytes) and hashlib.sha256(body).digest() == checksum:
            try:
                entry = json.loads(body)
                if (entry['kind'],entry['prefix'],entry['digest'],entry['bytes']) == (kind,prefix,digest,size):
                    shards[key] = entry
                    continue
            except (KeyError, TypeError, ValueError):
                pass
        affected.add(key)
    return shards


def save(db, entry, payload):
    """Persist exact payload and its manifest in the canonical snapshot transaction."""
    key = entry['kind'], entry['prefix'], entry['digest']
    body = canonical(entry)
    db.execute('INSERT OR REPLACE INTO controller_checkpoint_payloads VALUES(?,?,?,?)', (*key, payload))
    db.execute('INSERT OR REPLACE INTO controller_checkpoint_descriptors VALUES(?,?,?,?,?)',
               (*key, body, hashlib.sha256(body).digest()))
