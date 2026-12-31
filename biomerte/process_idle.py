"""Writer-local index of single-token process waits with no time dependency.

The first idle tick observes actual outcomes in advance(). Subsequent ticks
can skip a parent until its token, process version or dependency changes.
No cache state is durable, replicated or shared with another writer.
"""
from .store import encode


def prepare(db):
    # Called inside the writer transaction. TEMP triggers cover our own
    # writes (including savepoint rollback), data_version covers other connections.
    db.execute("CREATE TEMP TABLE IF NOT EXISTS sleeping_runs("
               "run TEXT PRIMARY KEY, revision TEXT, dependency TEXT)")
    db.execute("CREATE INDEX IF NOT EXISTS temp.sleep_dependency ON sleeping_runs(dependency)")
    db.execute("CREATE INDEX IF NOT EXISTS temp.sleep_revision ON sleeping_runs(revision)")
    db.execute("CREATE TEMP TABLE IF NOT EXISTS sleep_version(version INTEGER)")
    version = db.execute("PRAGMA main.data_version").fetchone()[0]
    if db.execute("SELECT version FROM sleep_version").fetchone() != (version,):
        db.execute("DELETE FROM sleeping_runs")
        db.execute("DELETE FROM sleep_version")
        db.execute("INSERT INTO sleep_version VALUES(?)", (version,))
    for event, row in (("INSERT", "NEW"), ("DELETE", "OLD"), ("UPDATE", "OLD"), ("UPDATE", "NEW")):
        db.execute(f"""CREATE TEMP TRIGGER IF NOT EXISTS wake_{event}_{row}
            AFTER {event} ON main.records
            WHEN {row}.kind IN ('runs','waits','process_versions')
            BEGIN
              DELETE FROM sleeping_runs WHERE run={row}.id OR dependency={row}.id
                OR revision={row}.id;
            END""")


def remember(db, run, node, token):
    if len(run['tokens']) != 1:
        return
    kind = node['type']
    if kind == 'call':
        key = token.get('child')
    elif kind in ('human', 'message', 'delegate'):
        # Action-backed delegates have a contact deadline even without writes.
        if kind == 'delegate' and run['parent'].startswith('action:'):
            return
        key = token.get('wait')
    else:
        return
    if key:
        db.execute("INSERT OR REPLACE INTO sleeping_runs VALUES(?,?,?)",
                   (run['id'], run['rev'], key))


def candidates(tx, cursor):
    db = tx.db
    prepare(db)
    # Include dirty keys from older writers, then recheck canonical state.
    keys = [row[0] for row in db.execute(
        "SELECT id FROM record_lookup WHERE kind='runs' AND field='state' AND value=? "
        "UNION SELECT id FROM record_lookup_dirty WHERE kind='runs'", (encode('running'),))]
    for key in sorted(keys, key=lambda k: (k <= cursor, k)):
        # A child earlier in this very tick may have just woken the parent.
        if db.execute("SELECT 1 FROM sleeping_runs WHERE run=?", (key,)).fetchone():
            continue
        run = tx.get('runs', key)
        if run and run.get('state') == 'running' and tx._execution_eligible('runs', key, run):
            yield run
