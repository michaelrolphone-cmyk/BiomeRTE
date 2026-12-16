"""A hardware/service adapter with durable fences and a never-blind-replay ledger."""
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
import ssl
from urllib.parse import urlparse
from urllib.request import Request, build_opener, HTTPSHandler
from .store import Fault, encode, uid, mkdir, digest
from .identity import sign


RESULT_DEBUG_COUNT = 100
RESULT_DEBUG_BYTES = 1024 * 1024
RECONCILIATION_DEBUG_COUNT = 100
RECONCILIATION_DEBUG_BYTES = 1024 * 1024
HEALTH_HEARTBEAT_SECONDS = 5


def post(url, path, body, ca=None, token=None, timeout=30):
    parsed = urlparse(url)
    if parsed.scheme != 'https' and not (parsed.scheme == 'http' and parsed.hostname in ('127.0.0.1', 'localhost', '::1')):
        raise Fault('Remote connections require TLS or an SSH tunnel')
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    req = Request(url.rstrip('/') + path, encode(body).encode(), headers)
    # HTTPSHandler supports the Jessie Python 3.4.2 API as well as current Python.
    handlers = [HTTPSHandler(context=ssl.create_default_context(cafile=ca or None))] if parsed.scheme == 'https' else []
    with build_opener(*handlers).open(req, timeout=timeout) as r:
        return json.loads(r.read().decode())['result']


class Remote:
    def __init__(self, url, site, node, key, ca=None, token=None, realm='site', controller=None, actor=None):
        self.url, self.site, self.node, self.key = url, site, node, key
        self.ca, self.token, self.realm = ca, token, realm
        self.controller = controller
        self.actor = actor or node  # A scoped signing key may represent a stable provider identity.
        self.call_path = '/v1/call'
        endpoint = urlparse(url)
        if re.fullmatch(r'/api/controller-runtimes/[0-9a-f]{64}/call', endpoint.path):
            if endpoint.scheme != 'https' or token or realm != 'site' or endpoint.query or endpoint.fragment:
                raise Fault('Managed provider calls require a signed site envelope over HTTPS')
            self.call_path = ''

    def call(self, name, args, rid=None):
        payload = {'id': rid or uid(), 'operation': name, 'realm': self.realm,
                   'arguments': args, 'site': self.site}
        if self.controller is not None:
            payload['controller'] = self.controller
        if not self.token:
            payload['auth'] = {'actor': self.actor, 'signature': sign(self.key, payload)}
        return post(self.url, self.call_path, payload, self.ca, self.token)


READING = {"reason": "read-only adapter result is pending"}


def parallel_reads(offers, action):
    for offer in offers:
        if (offer.get('resource'), offer.get('contract')) == (action.get('resource'), action.get('contract')):
            config = offer.get('configuration') or {}
            if config.get('write') is False or config.get('effect_class') == 'read':
                limit = config.get('max_concurrent_reads', 4)
                if type(limit) is int and 1 <= limit <= 64:
                    return limit
    return 0


class Worker:
    def __init__(self, path, remote, offers, timeout=30):
        self.lease_binding = {}
        lease = os.environ.get('BIOME_CAPABILITY_LEASE_ID')
        generation = os.environ.get('BIOME_CAPABILITY_LEASE_GENERATION')
        if lease is not None or generation is not None:
            if (not lease or len(lease) != 64 or any(ch not in '0123456789abcdef' for ch in lease) or
                    not generation or not generation.isdigit() or int(generation) < 1):
                raise ValueError('Invalid worker lease binding')
            self.lease_binding = dict(lease=lease, generation=int(generation))
        mkdir(os.path.dirname(os.path.abspath(path)))
        self.path = path
        self.db = sqlite3.connect(path, isolation_level=None, timeout=30)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('CREATE TABLE IF NOT EXISTS controller_grants(resource TEXT PRIMARY KEY,service TEXT,epoch TEXT,generation INTEGER);'
                              'CREATE TABLE IF NOT EXISTS fences(resource TEXT PRIMARY KEY,gen INTEGER,holder TEXT);'
                              'CREATE TABLE IF NOT EXISTS actions(id TEXT PRIMARY KEY,signature TEXT,state TEXT,result TEXT,resource TEXT);')
        self.db.executescript('CREATE TABLE IF NOT EXISTS result_retention_eligible(id TEXT PRIMARY KEY,signature TEXT);'
                              'CREATE TABLE IF NOT EXISTS result_acknowledged(id TEXT PRIMARY KEY);'
                              'CREATE TABLE IF NOT EXISTS historical_result_enrolled(id TEXT PRIMARY KEY,row_order INTEGER);'
                              'CREATE TABLE IF NOT EXISTS result_debug(seq INTEGER PRIMARY KEY AUTOINCREMENT,'
                              'id TEXT UNIQUE,state TEXT,result TEXT,bytes INTEGER);'
                              'CREATE TABLE IF NOT EXISTS result_cleanup(id TEXT PRIMARY KEY,argv TEXT,payload TEXT);'
                              'CREATE TABLE IF NOT EXISTS result_retry(id TEXT,phase TEXT,delay INTEGER,due REAL,reason TEXT,PRIMARY KEY(id,phase));'
                              'CREATE TRIGGER IF NOT EXISTS forget_cleanup_retry AFTER DELETE ON result_cleanup BEGIN '
                              "DELETE FROM result_retry WHERE id=OLD.id AND phase='cleanup'; END;"
                              'CREATE TABLE IF NOT EXISTS reconciliations '
                              '(id TEXT PRIMARY KEY,previous_result TEXT,state TEXT,result TEXT,observed REAL);'
                              'CREATE TABLE IF NOT EXISTS reconciliation_retention_eligible '
                              '(id TEXT PRIMARY KEY,signature TEXT,source TEXT,result_digest TEXT,compacted REAL);'
                              'CREATE TABLE IF NOT EXISTS reconciliation_debug '
                              '(seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE,'
                              'previous_result TEXT,result TEXT,bytes INTEGER);')
        # Bound health inventory to uncertain rows; never scan completed history.
        self.db.execute("CREATE INDEX IF NOT EXISTS worker_uncertain_health ON actions(id,resource) WHERE state='uncertain'")
        self._initialize_result_recovery()
        self.db.execute("CREATE TRIGGER IF NOT EXISTS forget_recovery_retry AFTER DELETE ON result_recovery_pending "
                        "BEGIN DELETE FROM result_retry WHERE id=OLD.id AND phase='recovery'; END")
        self.remote, self.offers, self.timeout = remote, offers, timeout
        self.physical = {x['resource'] for x in offers}
        # Pair this durable enforcement store with one authority namespace.
        self.db.execute('CREATE TABLE IF NOT EXISTS authority(id INTEGER PRIMARY KEY,value TEXT)')
        authority = encode([remote.site, remote.realm, remote.node])
        row = self.db.execute('SELECT value FROM authority WHERE id=1').fetchone()
        if row and row[0] != authority:
            raise Fault('Worker ledger belongs to another authority')
        self.db.execute('INSERT OR IGNORE INTO authority VALUES(1,?)', (authority,))
        from .supervised_commands import initialize
        initialize(self)

    def _initialize_result_recovery(self):
        # Disposable pending projection: never scan acknowledged history on a poll.
        # DDL stays inside executescript BEGIN for Python 3.4 compatibility.
        present = self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                  "AND name='result_recovery_schema'").fetchone()
        if present and self.db.execute('SELECT 1 FROM result_recovery_schema WHERE version=1').fetchone():
            return
        self.db.executescript("""BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS result_recovery_pending(id TEXT PRIMARY KEY,signature TEXT);
            CREATE TABLE IF NOT EXISTS result_recovery_schema(version INTEGER PRIMARY KEY);
            CREATE TRIGGER IF NOT EXISTS result_recovery_action_update AFTER UPDATE ON actions BEGIN
                DELETE FROM result_recovery_pending WHERE id=OLD.id;
                INSERT OR REPLACE INTO result_recovery_pending
                    SELECT NEW.id,NEW.signature FROM result_retention_eligible e
                    WHERE e.id=NEW.id AND e.signature=NEW.signature
                      AND NEW.state IN ('succeeded','failed')
                      AND NOT EXISTS(SELECT 1 FROM result_acknowledged k WHERE k.id=NEW.id);
            END;
            CREATE TRIGGER IF NOT EXISTS result_recovery_action_delete AFTER DELETE ON actions BEGIN
                DELETE FROM result_recovery_pending WHERE id=OLD.id;
            END;
            CREATE TRIGGER IF NOT EXISTS result_recovery_eligible_insert AFTER INSERT ON result_retention_eligible BEGIN
                INSERT OR REPLACE INTO result_recovery_pending
                    SELECT a.id,a.signature FROM actions a WHERE a.id=NEW.id AND a.signature=NEW.signature
                      AND a.state IN ('succeeded','failed')
                      AND NOT EXISTS(SELECT 1 FROM result_acknowledged k WHERE k.id=a.id);
            END;
            CREATE TRIGGER IF NOT EXISTS result_recovery_eligible_delete AFTER DELETE ON result_retention_eligible BEGIN
                DELETE FROM result_recovery_pending WHERE id=OLD.id;
            END;
            CREATE TRIGGER IF NOT EXISTS result_recovery_ack_insert AFTER INSERT ON result_acknowledged BEGIN
                DELETE FROM result_recovery_pending WHERE id=NEW.id;
            END;
        """)
        try:
            if not self.db.execute('SELECT 1 FROM result_recovery_schema WHERE version=1').fetchone():
                self.db.execute("INSERT OR IGNORE INTO result_recovery_pending "
                                "SELECT a.id,a.signature FROM result_retention_eligible e "
                                "CROSS JOIN actions a ON a.id=e.id AND a.signature=e.signature "
                                "WHERE a.state IN ('succeeded','failed') AND NOT EXISTS "
                                "(SELECT 1 FROM result_acknowledged k WHERE k.id=a.id)")
                self.db.execute('INSERT INTO result_recovery_schema VALUES(1)')
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def advertise(self, offers=None, request_id=None):
        for o in (self.offers if offers is None else offers):
            args = {'provider': self.remote.node, 'contract': o['contract'], 'resource': o['resource'],
                    'service': o.get('service', ''), 'state': o.get('state', 'ready')}
            for field in ('capacity', 'usage', 'configuration', 'lease_class'):
                if field in o:
                    args[field] = o[field]
            if o['contract'] in ('host.terminal.run:1', 'docker.cli:1'):
                import socket
                args['configuration'] = dict(args.get('configuration', {}),
                                             execution_custody=True, execution_host=socket.gethostname())
            if request_id is None:
                self.remote.call('cap.offer', args)
            else:
                self.remote.call('cap.offer', args, request_id)


    def reconcile_guard(self, guard, exclude=None, concurrent_reads=False):
        """Adopt only exact, explicitly quiescent controller reconciliations."""
        rows = list(self.db.execute(
            "SELECT id,signature,result FROM actions WHERE state='uncertain' AND resource=? "
            "AND (?=0 OR result<>?)", (guard, concurrent_reads, encode(READING))))
        for operation, signature, old_result in rows:
            if operation == exclude:
                continue
            a = self.remote.call('cap.status', {'operation': operation, 'recovery': True})
            if (a.get('id') != operation or a.get('provider') != self.remote.node or
                    a.get('guard', a.get('resource')) != guard):
                raise Fault('Reconciliation binding mismatch', 409)
            identity = (a.get('identity_digest') if a.get('result_expired') is True else
                        digest([a['contract'], a['inputs'], a['resource'], a['generation'], a['lease']]))
            if signature != identity:
                raise Fault('Reconciliation identity mismatch', 409)
            result = a.get('recovery_result', {}) if a.get('result_expired') is True else a.get('result', {})
            if a.get('result_expired') is True and (not isinstance(result, dict) or
                    result.get('result_expired') is not True or
                    not isinstance(a.get('result_digest'), str) or
                    result.get('result_digest') != a['result_digest']):
                raise Fault('Invalid expired reconciliation summary', 409)
            if a.get('state') not in ('succeeded', 'failed') or not (
                    result.get('reconciliation', {}).get('quiescent') is True or
                    result.get('evidence', {}).get('quiescent') is True):
                continue
            self.db.execute('BEGIN IMMEDIATE')
            try:
                # The authority read happened outside this transaction. Do not
                # replace a receipt that another worker changed in the meantime.
                current = self.db.execute('SELECT signature,state,result FROM actions WHERE id=?',
                                          (operation,)).fetchone()
                if current != (signature, 'uncertain', old_result):
                    self.db.commit()
                    continue
                inserted = self.db.execute('INSERT OR IGNORE INTO reconciliations VALUES(?,?,?,?,?)',
                                           (operation, old_result, a['state'], encode(result), time.time()))
                if inserted.rowcount and self.db.execute(
                        'SELECT 1 FROM result_retention_eligible WHERE id=? AND signature=?',
                        (operation, signature)).fetchone():
                    # Never enroll pre-existing audit rows, even for an action
                    # born under the earlier action-result retention contract.
                    expired = a.get('result_expired') is True
                    self.db.execute('INSERT INTO reconciliation_retention_eligible VALUES(?,?,?,?,NULL)',
                                    (operation, signature,
                                     'controller_recovery' if expired else 'controller_result',
                                     a['result_digest'] if expired else digest(result)))
                self.db.execute("UPDATE actions SET state=?,result=? WHERE id=?",
                                (a['state'], encode(result), operation))
                if a.get('result_expired') is True:
                    # This is recovery evidence, not the original provider result.
                    self.db.execute('INSERT OR IGNORE INTO result_acknowledged VALUES(?)', (operation,))
                    self._compact_reconciliation(operation, signature)
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise
        return not self.db.execute(
            "SELECT 1 FROM actions WHERE state='uncertain' AND resource=? AND id!=? "
            "AND (?=0 OR result<>?) LIMIT 1", (guard, exclude or '', concurrent_reads, encode(READING))).fetchone()

    def historical_debt(self, active_guards=()):
        active=set(active_guards)
        # SQLite 3.8 may prefer the primary-key scan for ORDER BY; require
        # the bounded uncertainty index rather than scanning completed history.
        rows=list(self.db.execute("SELECT id,resource FROM actions INDEXED BY worker_uncertain_health WHERE state='uncertain' ORDER BY id LIMIT 65"))
        return {'operations':[{'id':op,'guard':guard} for op,guard in rows[:64] if guard not in active],
                'truncated':len(rows)>64}

    def write_health(self, errors, pending, historical_debt=None):
        """Report execution progress separately from transport connectivity."""
        self.last_health = {'observed_at': time.time(), 'provider': self.remote.node,
                            'state': 'degraded' if errors else 'ready',
                            'pending': pending, 'blocked': errors}
        if historical_debt is not None:
            self.last_health['historical_debt']=historical_debt
        # Compare a serialized snapshot: errors and debt contain mutable nested
        # values that callers may reuse on later polls.
        semantic = encode({key: value for key, value in self.last_health.items()
                           if key != 'observed_at'})
        observed_mono = time.monotonic()
        publication = getattr(self, '_health_publication', None)
        path = os.path.join(os.path.dirname(self.path), 'worker-health.json')
        # One reusable staging file bounds future crash leftovers. A separate
        # stable lock serializes writers across processes; locking the staging
        # inode itself would be unsafe after another writer renames that inode.
        import fcntl
        import stat

        def check_file(name, fd=None):
            current = os.lstat(name)
            if not stat.S_ISREG(current.st_mode) or current.st_nlink != 1:
                raise Fault('Unsafe worker health file', 409)
            if fd is not None:
                opened = os.fstat(fd)
                if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
                    raise Fault('Worker health file changed during write', 409)
            return current

        def safe_open(name):
            # NONBLOCK also prevents a planted FIFO from stalling the worker.
            fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                check_file(name, fd)
                return fd
            except BaseException:
                os.close(fd)
                raise

        def fingerprint(current):
            return (current.st_dev, current.st_ino, current.st_mode,
                    current.st_nlink, current.st_size,
                    current.st_mtime_ns, current.st_ctime_ns)

        lock_path = path + '.write-v1.lock'
        temporary = path + '.pending-v1'
        with os.fdopen(safe_open(lock_path), 'a') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            check_file(lock_path, lock.fileno())
            current = check_file(path) if os.path.lexists(path) else None
            if (publication is not None and semantic == publication[0] and
                    0 <= observed_mono - publication[1] < HEALTH_HEARTBEAT_SECONDS and
                    0 <= self.last_health['observed_at'] - publication[2] < HEALTH_HEARTBEAT_SECONDS and
                    current is not None and fingerprint(current) == publication[3]):
                return
            # A failed write or either failed fsync must be retried, even if a
            # replacement became visible before directory durability failed.
            self._health_publication = None
            with os.fdopen(safe_open(temporary), 'w') as out:
                os.ftruncate(out.fileno(), 0)
                out.write(encode(self.last_health))
                out.flush()
                os.fsync(out.fileno())
                check_file(temporary, out.fileno())
                os.replace(temporary, path)
                published = fingerprint(os.fstat(out.fileno()))
            directory = os.open(os.path.dirname(self.path) or '.', os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
            # The cache is only a publication optimization, never an ACK or
            # execution record. Keep it unset until both fsyncs have succeeded.
            self._health_publication = (semantic, observed_mono,
                                        self.last_health['observed_at'], published)

    def accept_controller_fence(self, guard, value):
        """Persist the highest authenticated authority grant before physical work."""
        query = 'SELECT service,epoch,generation FROM controller_grants WHERE resource=?'
        previous = self.db.execute(query, (guard,)).fetchone()
        if value is None and previous is None:
            return
        if (not isinstance(value, dict) or type(value.get('grant_generation')) is not int or
                value['grant_generation'] < 1 or not isinstance(value.get('boot_epoch'), str)
                or not value['boot_epoch'] or not isinstance(value.get('service_id'), str)
                or not value['service_id']):
            raise Fault('Missing managed controller fence', 409)
        service, epoch, generation = value['service_id'], value['boot_epoch'], value['grant_generation']
        if previous == (service, epoch, generation):
            return
        self.db.execute('BEGIN IMMEDIATE')
        try:
            # A concurrent slot can advance the grant after the first read.
            previous = self.db.execute(query, (guard,)).fetchone()
            if previous:
                old_service, old_epoch, old_generation = previous
                if service != old_service:
                    raise Fault('Controller service changed for physical resource', 409)
                if epoch == old_epoch:
                    if generation < old_generation:
                        raise Fault('Superseded controller grant', 409)
                else:
                    # Durable-witness boot epochs append their monotonic D1
                    # epoch. Opaque UUIDs alone give no cross-boot ordering.
                    older = old_epoch.rpartition('-')[2]
                    newer = epoch.rpartition('-')[2]
                    if not (older.isdigit() and newer.isdigit() and int(newer) > int(older)):
                        raise Fault('Unordered or superseded controller epoch', 409)
            if previous != (service, epoch, generation):
                self.db.execute('INSERT OR REPLACE INTO controller_grants VALUES(?,?,?,?)',
                                (guard, service, epoch, generation))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def fence(self, l):
        resource, gen, holder = l['resource'], l['generation'], l['id']
        guard = l.get('guard', resource)
        self.accept_controller_fence(guard, l.get('controller_fence'))
        if resource not in self.physical:
            raise Fault('Unconfigured physical resource')
        self.reconcile_guard(guard)
        with self.db:
            row = self.db.execute(
                'SELECT gen,holder FROM fences WHERE resource=?', (guard,)).fetchone()
            if row and (row[0] > gen or (row[0] == gen and row[1] != holder)):
                raise Fault('Stale fence', 409)
            if self.db.execute("SELECT 1 FROM actions WHERE state='uncertain' AND resource=? LIMIT 1", (guard,)).fetchone():
                raise Fault('Reconcile uncertain hardware effect before a new fence', 409)
            self.db.execute('INSERT OR REPLACE INTO fences VALUES(?,?,?)', (guard, gen, holder))
        self.remote.call('cap.fenced', {'provider': self.remote.node,
                         'lease': holder, 'generation': gen})

    def configure(self, a, argv):
        if not isinstance(argv, list) or not argv or not os.path.isabs(argv[0]):
            raise Fault('Invalid setup argv')
        self.accept_controller_fence(a['resource'], a.get('controller_fence'))
        # Reconfiguration adapters must support repeated desired-state application.
        try:
            ret = subprocess.call(argv, timeout=self.timeout)
            info = {'exit': ret}
        except (OSError, subprocess.TimeoutExpired) as e:
            ret = -1
            info = {'error': str(e)}
        self.remote.call('cap.configured', {'provider': self.remote.node,
                         'activation': a['id'], 'success': ret == 0, 'evidence': info})

    def perform(self, a):
        from . import supervised_commands
        if supervised_commands.resume(self, a):
            return
        self.accept_controller_fence(a.get('guard', a['resource']), a.get('controller_fence'))
        args = {'provider': self.remote.node, 'operation': a['id'], 'generation': a['generation']}
        guard = a.get('guard', a['resource'])
        reading = bool(parallel_reads(self.offers, a))
        if not self.reconcile_guard(guard, exclude=a['id'], concurrent_reads=reading):
            raise Fault('Reconcile uncertain operation in this slot before new work', 409)
        binding = self.db.execute(
            'SELECT gen,holder FROM fences WHERE resource=?', (guard,)).fetchone()
        if binding != (a['generation'], a['lease']):
            # Repair an old caller-acknowledged fence before claiming work.
            self.fence(dict(a, id=a['lease'], guard=guard))
        claimed = self.remote.call('provider.claim', args)
        if claimed['state'] != 'claimed':
            return
        if claimed.get('require_read_only'):
            from .providers import read_only_offer
            if not any((o['resource'], o['contract']) == (a['resource'], a['contract']) and read_only_offer(o)
                       for o in self.offers):
                raise Fault('Local sensor implementation is not read-only', 409)
        self.accept_controller_fence(guard, claimed.get('controller_fence'))
        sig = digest([a['contract'], a['inputs'], a['resource'], a['generation'], a['lease']])
        row = self.db.execute(
            'SELECT signature,state,result FROM actions WHERE id=?', (a['id'],)).fetchone()
        if row:
            if row[0] != sig:
                raise Fault('Operation identity conflict', 409)
            if self.db.execute('SELECT 1 FROM result_acknowledged WHERE id=?', (a['id'],)).fetchone():
                # The retained identity fence outlives its disposable response.
                return
            state, out = row[1], json.loads(row[2])
        else:
            adapter = next(
                (o for o in self.offers if o['contract'] == a['contract'] and o['resource'] == a['resource']), None)
            if not adapter:
                raise Fault('No local implementation')
            if claimed.get('lease_policy'):
                adapter = dict(adapter)
                adapter['configuration'] = dict(adapter.get('configuration') or {})
                adapter['configuration'].update(claimed['lease_policy'])
                adapter['lease_class'] = claimed['lease_policy']['lease_class']
            argv = adapter['argv']
            if not isinstance(argv, list) or not argv or not os.path.isabs(argv[0]):
                raise Fault('Expected absolute executable argv')
            out = READING if reading else {'reason': 'effect may have occurred; inspect resource before retry'}
            # Only actions born under this retention contract may lose payloads.
            # Both records must be durable before the adapter can cause effects.
            self.db.execute('BEGIN IMMEDIATE')
            try:
                self.db.execute('INSERT INTO actions VALUES(?,?,?,?,?)',
                                (a['id'], sig, 'uncertain', encode(out), guard))
                self.db.execute('INSERT INTO result_retention_eligible VALUES(?,?)', (a['id'], sig))
                if supervised_commands.supported(a):
                    self.db.execute('INSERT INTO supervised_pending VALUES(?,?,?,?,?)',
                                    (a['id'], sig, encode(a), encode(adapter), encode(claimed['output_schema'])))
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise
            if supervised_commands.supported(a):
                supervised_commands.finish(self, a, adapter, claimed['output_schema'], sig)
                return
            state = 'uncertain'
            request = {'operation': a['id'], 'inputs': a['inputs']}
            proc = None
            try:
                proc = subprocess.Popen(argv, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        start_new_session=adapter.get('configuration', {}).get('lease_class') == 'long_command')
                try:
                    request = {'operation': a['id'], 'inputs': a['inputs']}
                    if a['contract'] == 'robot.camera.light.set:1':
                        request.update(lease=a['lease'], request_actor=claimed.get('request_actor'))
                    if a['contract'] == 'robot.motion.command:1' and claimed.get('controller_fence') is not None:
                        request['controller_fence'] = claimed['controller_fence']
                    if a['contract'] == 'robot.session.control:1':
                        request['session_fence'] = {key: claimed[key] for key in ('lease', 'generation', 'created_at')}
                        request['session_fence']['operation_id'] = a['id']
                        if claimed.get('controller_fence') is not None:
                            request['session_fence']['controller_fence'] = claimed['controller_fence']
                    if adapter.get('configuration', {}).get('lease_class') == 'long_command' or adapter.get('lease_class') == 'long_command':
                        from .command_watch import communicate
                        request['progress_path'] = os.path.join(os.path.dirname(self.path), 'progress-' + digest(a['id']) + '.json')
                        stdout, stderr = communicate(self, proc, request, a, adapter)
                    else:
                        stdout, stderr = proc.communicate(encode(request).encode(), timeout=self.timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
                    raise Fault('Adapter timed out; effect is uncertain')
                if proc.returncode:
                    out = {'error': 'adapter exit ' + \
                           str(proc.returncode), 'detail': stderr.decode('utf-8', 'replace')[-1024:]}
                    if request.get('progress_path') and os.path.exists(request['progress_path'] + '.stop'):
                        state = 'failed'
                        out['evidence'] = {'executed': True, 'quiescent': True, 'reason': 'stop_requested'}
                else:
                    out = json.loads(stdout.decode())
                    from .api import validate
                    validate(claimed['output_schema'], out)
                    state = 'failed' if out.get('evidence', {}).get('reason') == 'stop_requested' else 'succeeded'
            except (OSError, ValueError, Fault) as exc:
                out = {'reason': str(exc)}
                if proc is None and isinstance(exc, OSError):
                    state = 'failed'
                    out['evidence'] = {'executed': False, 'quiescent': True, 'reason': 'adapter_launch_failed'}
            for path in (request.get('progress_path', ''), request.get('progress_path', '') + '.stop'):
                if path and os.path.exists(path):
                    os.unlink(path)
            self.db.execute('UPDATE actions SET state=?,result=? WHERE id=?',
                            (state, encode(out), a['id']))
        args.update(state=state, result=out)
        if claimed.get('compact_result_ack') == 1 and state in ('succeeded', 'failed'):
            # All retries for this original execution share the same signed request.
            # An old claim without the capability continues to use the original wire form.
            request_id = 'provider-result-v1-' + digest([self.remote.node, a['id'], sig])
            try:
                acknowledged = self.remote.call('provider.result', dict(args, ack_identity=sig), request_id)
            except Exception as error:
                # A rolled-back authority may reject a newly negotiated argument
                # before dispatch. Never convert an ambiguous outcome to a fresh ID.
                if getattr(error, 'status', None) != 400 or 'Unknown argument: ack_identity' not in str(error):
                    raise
                acknowledged = self.remote.call('provider.result', args, request_id + '-legacy')
        else:
            acknowledged = self.remote.call('provider.result', args)
        if (state in ('succeeded', 'failed') and isinstance(acknowledged, dict) and
                all(acknowledged.get(k) == v for k, v in (
                    ('id', a['id']), ('provider', self.remote.node),
                    ('generation', a['generation']), ('state', state))) and
                (acknowledged.get('result') == out or
                 ((acknowledged.get('result_expired') is True or acknowledged.get('compact_result_ack') == 1)
                  and acknowledged.get('identity_digest') == sig and
                  acknowledged.get('result_digest') == digest(out)))):
            adapter = next((o for o in self.offers if o['contract'] == a['contract']
                            and o['resource'] == a['resource']), {})
            if self.retire_result(a['id'], sig, state, out, adapter.get('acknowledge_argv')):
                self.cleanup_results(a['id'])

    def _prune_debug(self, table, keep, budget):
        # Callers supply fixed internal table names. These tables contain only
        # new disposable copies, never legacy or pending-recovery payloads.
        count, used = 0, 0
        for seq, amount in self.db.execute('SELECT seq,bytes FROM ' + table + ' ORDER BY seq DESC').fetchall():
            count += 1
            used += amount
            if count > keep or used > budget:
                self.db.execute('DELETE FROM ' + table + ' WHERE seq=?', (seq,))

    def _compact_reconciliation(self, operation, signature, debug_seq=None):
        """Inside the ACK transaction, retire only a newly enrolled audit copy."""
        row = self.db.execute(
            "SELECT r.previous_result,r.result FROM reconciliation_retention_eligible e "
            "CROSS JOIN reconciliations r ON r.id=e.id "
            "CROSS JOIN actions a ON a.id=e.id AND a.signature=e.signature "
            "CROSS JOIN result_retention_eligible t ON t.id=a.id AND t.signature=a.signature "
            "CROSS JOIN result_acknowledged k ON k.id=a.id "
            "WHERE e.id=? AND e.signature=? AND e.compacted IS NULL "
            "AND a.state IN ('succeeded','failed') AND a.state=r.state AND a.result=r.result",
            (operation, signature)).fetchone()
        if not row:
            return
        sizes = [len(body.encode('utf-8')) for body in row]
        if sum(sizes) <= RECONCILIATION_DEBUG_BYTES:
            self.db.execute('INSERT INTO reconciliation_debug(seq,id,previous_result,result,bytes) VALUES(?,?,?,?,?)',
                            (debug_seq, operation, row[0], row[1], sum(sizes)))
        summaries = [encode({'payload_expired': True, 'payload_bytes': size,
                             'payload_sha256': hashlib.sha256(body.encode('utf-8')).hexdigest()})
                     for body, size in zip(row, sizes)]
        self.db.execute('UPDATE reconciliations SET previous_result=?,result=? WHERE id=?',
                        (summaries[0], summaries[1], operation))
        self.db.execute('UPDATE reconciliation_retention_eligible SET compacted=? WHERE id=?',
                        (time.time(), operation))
        self._prune_debug('reconciliation_debug', RECONCILIATION_DEBUG_COUNT, RECONCILIATION_DEBUG_BYTES)

    def retire_result(self, operation, signature, state, result, acknowledge_argv=None, legacy=None):
        """Roll off only terminal results acknowledged by their authority."""
        body = encode(result)
        size = len(body.encode('utf-8'))
        self.db.execute('BEGIN IMMEDIATE')
        try:
            if legacy is not None:
                from .worker_history import enroll
                enroll(self, operation, signature, state, body, legacy)
            if not self.db.execute('SELECT 1 FROM result_retention_eligible WHERE id=? AND signature=?',
                                   (operation, signature)).fetchone():
                # A successful re-delivery does not authorize purging old data.
                self.db.commit()
                return False
            row = self.db.execute('SELECT signature,state,result FROM actions WHERE id=?',
                                  (operation,)).fetchone()
            if not row or row[0] != signature or state not in ('succeeded', 'failed'):
                raise Fault('Acknowledgement identity mismatch', 409)
            if self.db.execute('SELECT 1 FROM result_acknowledged WHERE id=?', (operation,)).fetchone():
                # A concurrent maintenance worker already retired this result.
                self.db.commit()
                return False
            if row != (signature, state, body):
                # A newer local result must get its own exact authority proof.
                # Its pending index entry was maintained by the update trigger.
                self.db.commit()
                return False
            if size <= RESULT_DEBUG_BYTES:
                self.db.execute('INSERT OR REPLACE INTO result_debug(seq,id,state,result,bytes) VALUES(?,?,?,?,?)',
                                (legacy['debug_seq'] if legacy else None, operation, state, body, size))
            if acknowledge_argv is not None:
                if (not isinstance(acknowledge_argv, list) or not acknowledge_argv or
                        not all(isinstance(arg, str) for arg in acknowledge_argv) or
                        not os.path.isabs(acknowledge_argv[0])):
                    raise Fault('Expected absolute acknowledgement executable argv')
                self.db.execute('INSERT OR IGNORE INTO result_cleanup VALUES(?,?,?)',
                                (operation, encode(acknowledge_argv),
                                 encode({'operation': operation, 'result_digest': digest(result)})))
            self.db.execute('INSERT OR IGNORE INTO result_acknowledged VALUES(?)', (operation,))
            self._compact_reconciliation(operation, signature, legacy['debug_seq'] if legacy else None)
            self.db.execute("UPDATE actions SET result='{}' WHERE id=?", (operation,))
            self._prune_debug('result_debug', RESULT_DEBUG_COUNT, RESULT_DEBUG_BYTES)
            self.db.commit()
            return True
        except BaseException:
            self.db.rollback()
            raise

    def defer_result_retry(self, operation, phase, error):
        """Back off a single receipt without blocking unrelated operations."""
        import logging
        table = 'result_cleanup' if phase == 'cleanup' else 'result_recovery_pending'
        reason = (type(error).__name__, getattr(error, 'status', None))
        reason = encode(reason)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            if not self.db.execute('SELECT 1 FROM ' + table + ' WHERE id=?', (operation,)).fetchone():
                self.db.commit()
                return
            old = self.db.execute('SELECT delay,reason FROM result_retry WHERE id=? AND phase=?',
                                  (operation, phase)).fetchone()
            delay = min(900, old[0] * 2) if old else 15
            self.db.execute('INSERT OR REPLACE INTO result_retry VALUES(?,?,?,?,?)',
                            (operation, phase, delay, time.time() + delay, reason))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        if not old or old[1] != reason:
            logging.warning('Result %s deferred for %s (%s)', phase, operation, reason)

    def cleanup_results(self, operation=None, stopping=None):
        """Retry acknowledged, idempotent adapter cleanup without replaying effects."""
        query = ('SELECT c.id,c.argv,c.payload FROM result_cleanup c '
                 'CROSS JOIN result_retention_eligible e ON e.id=c.id '
                 'CROSS JOIN actions a ON a.id=e.id AND a.signature=e.signature '
                 "WHERE NOT EXISTS (SELECT 1 FROM result_retry r WHERE r.id=c.id AND r.phase='cleanup' AND r.due>?)")
        now = time.time()
        if operation:
            rows = self.db.execute(query + ' AND c.id=?', (now, operation)).fetchall()
        else:
            page = query + ' AND c.id>? ORDER BY c.id LIMIT 8'
            after = getattr(self, '_result_cleanup_after', '')
            rows = self.db.execute(page, (now, after)).fetchall()
            if not rows and after:
                rows = self.db.execute(page, (now, '')).fetchall()
        for identifier, argv, payload in rows:
            if stopping is not None and stopping.is_set():
                return
            if not operation:
                self._result_cleanup_after = identifier
            try:
                proc = subprocess.Popen(json.loads(argv), stdin=subprocess.PIPE,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    proc.communicate(payload.encode('utf-8'),
                                     timeout=30 if self.timeout is None else min(self.timeout, 30))
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
                    raise Fault('Acknowledged result cleanup timed out; cleanup remains pending', 503)
                if proc.returncode:
                    raise Fault('Acknowledged result cleanup failed; cleanup remains pending', 503)
                self.db.execute('DELETE FROM result_cleanup WHERE id=? AND argv=? AND payload=?',
                                (identifier, argv, payload))
            except (Fault, OSError, ValueError) as error:
                self.defer_result_retry(identifier, 'cleanup', error)

    def recover_result_acknowledgements(self, limit=8, *, cleanup=True, stopping=None):
        """Confirm bounded new terminal receipts whose delivery ACK was lost."""
        after = getattr(self, '_result_recovery_after', '')
        query = ("SELECT a.id,a.signature,a.state,a.result FROM result_recovery_pending p "
                 "CROSS JOIN actions a ON a.id=p.id AND a.signature=p.signature "
                 "WHERE p.id>? AND NOT EXISTS (SELECT 1 FROM supervised_pending s WHERE s.id=p.id) "
                 "AND NOT EXISTS (SELECT 1 FROM result_retry r WHERE r.id=p.id AND r.phase='recovery' AND r.due>?) "
                 "ORDER BY p.id LIMIT ?")
        limit = max(0, min(8, limit))
        now = time.time()
        rows = self.db.execute(query, (after, now, limit)).fetchall()
        if not rows and after:
            rows = self.db.execute(query, ('', now, limit)).fetchall()
        for operation, signature, state, body in rows:
            if stopping is not None and stopping.is_set():
                return
            self._result_recovery_after = operation
            try:
                action = self.remote.call('cap.status', {'operation': operation, 'recovery': True})
                if stopping is not None and stopping.is_set():
                    return
                if (action.get('id') != operation or action.get('provider') != self.remote.node or
                        action.get('state') != state):
                    raise Fault('Authority has no matching terminal acknowledgement', 409)
                expired = action.get('result_expired') is True
                identity = (action.get('identity_digest') if expired else
                            digest([action[k] for k in ('contract', 'inputs', 'resource', 'generation', 'lease')]))
                result = json.loads(body)
                confirmed = action.get('result_digest') if expired else digest(action.get('result'))
                if identity != signature or confirmed != digest(result):
                    raise Fault('Authority acknowledgement differs from retained result', 409)
                adapter = next((o for o in self.offers if o['contract'] == action.get('contract')
                                and o['resource'] == action.get('resource')), {})
                retired = self.retire_result(operation, signature, state, result,
                                             adapter.get('acknowledge_argv'))
                if retired and cleanup:
                    self.cleanup_results(operation)
            except Exception as error:
                # A failing receipt must not starve other receipts or execution.
                self.defer_result_retry(operation, 'recovery', error)

    def once(self, pool=None, *, reconcile_receipts=True, receipt_maintenance=None):
        import logging
        if receipt_maintenance is not None:
            receipt_maintenance.start()
        else:
            try:
                self.cleanup_results()
            except Exception as error:
                logging.warning('Acknowledged result cleanup pending: %s', type(error).__name__)
        from .supervised_commands import cleanup_expired
        try:
            cleanup_expired(self)
        except Exception as error:
            logging.warning('Runner receipt expiry pending: %s', type(error).__name__)
        if reconcile_receipts and receipt_maintenance is None:
            self.recover_result_acknowledgements()
        queue = self.remote.call('provider.poll', dict(self.lease_binding, provider=self.remote.node))
        if callable(getattr(self, 'fresh_sample_handler', None)):
            self.fresh_sample_handler(queue)
        from .supervised_commands import pending
        previous_wait = self.db.execute('PRAGMA busy_timeout').fetchone()[0]
        if previous_wait > 250:
            self.db.execute('PRAGMA busy_timeout=250')
        try:
            for name in ('fences', 'actions', 'activations', 'streams'):
                for item in queue.get(name, []):
                    guard = item.get('guard', item.get('resource'))
                    if guard:
                        self.accept_controller_fence(guard, queue.get('controller_fence'))
                        if 'controller_fence' in queue:
                            item['controller_fence'] = queue['controller_fence']
            recovering = pending(self)
        except sqlite3.OperationalError as error:
            # These reads and grant writes precede dispatch. Return to the
            # normal poll/backoff with custody unchanged and no adapter launch.
            code = getattr(error, 'sqlite_errorcode', None)
            busy = ((code & 255) in (5, 6) if code is not None else
                    str(error).split(':', 1)[0] in ('database is locked', 'database table is locked',
                                                   'database schema is locked'))
            if not busy:
                raise
            raise Fault('Worker ledger busy before admission', 503) from error
        finally:
            if previous_wait > 250:
                self.db.execute('PRAGMA busy_timeout=%d' % previous_wait)
        try:
            from .worker_expiry import expire
            page=expire(self,after=getattr(self,'_whole_expiry_after',''),
                        inventory=None if self.lease_binding else queue)
            self._whole_expiry_after=page['after'] if page['more'] else ''
        except Exception as error:
            logging.warning('Completed record expiry pending: %s',type(error).__name__)
        errors, blocked = [], set()
        def failure(kind, item, error):
            guard = item.get('guard', item.get('resource', ''))
            if guard:
                blocked.add(guard)
            errors.append({'kind': kind, 'id': item['id'], 'guard': guard,
                           'error': type(error).__name__, 'reason': str(error)})
            logging.warning('Provider %s %s paused: %s', kind, item['id'], error)
        for a in queue.get('activations', []):
            try:
                found = next((o for o in self.offers if digest(
                    [self.remote.node, o['contract'], o['resource']]) == a['offer']), None)
                if found and found.get('configure_argv'):
                    self.configure(a, found['configure_argv'])
            except Exception as error:
                failure('activation', a, error)
        if callable(getattr(self, 'stream_handler', None)):
            self.stream_handler(queue.get('streams', []))
        if self.lease_binding:
            recovering = [a for a in recovering if all(a.get(k) == v for k, v in self.lease_binding.items())]
        recovery_ids = {a['id'] for a in recovering}
        recovery_guards = {a.get('guard', a['resource']) for a in recovering}
        # Resolve old custody before admitting a newer fence on the same slot.
        queue['fences'] = [l for l in queue['fences'] if l.get('guard', l['resource']) not in recovery_guards]
        queue['actions'] = recovering + [a for a in queue['actions'] if a['id'] not in recovery_ids
                                        and a.get('guard', a['resource']) not in recovery_guards]
        actions = [a for a in queue['actions']
                   if a.get('guard', a['resource']) not in blocked]
        if pool is not None:
            # Admission may need slow remote reconciliation. Isolate it by the
            # same fenced slot as execution rather than blocking the poller and
            # every unrelated slot while one uncertain effect is inspected.
            count = pool.dispatch(actions, fences=queue['fences'])
            errors.extend(getattr(pool, 'failures', {}).values())
        else:
            count = 0
            for lease in queue['fences']:
                try:
                    self.fence(lease)
                    count += 1
                except Exception as error:
                    failure('fence', lease, error)
            for a in actions:
                if a.get('guard', a['resource']) in blocked:
                    continue
                try:
                    self.perform(a)
                    count += 1
                except Exception as error:
                    failure('action', a, error)
        active_guards={item.get('guard',item.get('resource','')) for item in queue['actions']+queue['fences']}
        if pool is not None:active_guards.update(getattr(pool,'base_guards',{}).values())
        self.write_health(errors, len(queue['actions']), self.historical_debt(active_guards))
        return count


class ActionPool:
    """Serialize physical effects and admit declared read-only adapters per lease."""
    def __init__(self, worker, limit):
        from concurrent.futures import ThreadPoolExecutor
        self.worker = worker
        self.limit = limit
        self.executor = ThreadPoolExecutor(max_workers=limit)
        self.running = {}
        self.base_guards = {}
        self.items = {}
        self.failures = {}
        self.fence_completed = threading.Event()

    def wake_after_fence(self, future):
        if not future.cancelled() and future.exception() is None:
            self.fence_completed.set()

    def perform(self, action, fence=False):
        w = self.worker
        child = Worker(w.path, w.remote, w.offers, w.timeout)
        try:
            if fence:
                child.fence(action)
            else:
                child.perform(action)
        finally:
            child.db.close()

    def dispatch(self, actions, fences=()):
        import logging
        for slot, future in list(self.running.items()):
            if future.done():
                del self.running[slot]
                guard = self.base_guards.pop(slot)
                kind, identifier, generation = self.items.pop(slot)
                if future.exception():
                    self.failures[slot] = {'kind': kind, 'id': identifier, 'generation': generation, 'guard': guard,
                                            'error': type(future.exception()).__name__, 'reason': str(future.exception())}
                    logging.warning('Provider %s %s paused: %s', kind, identifier, future.exception())
                else:
                    self.failures.pop(slot, None)
        started = 0
        candidates = [('fence', lease) for lease in fences] + [('action', action) for action in actions]
        pending_fences = {lease.get('guard', lease['resource']) for lease in fences}
        outstanding = {(item.get('guard', item['resource']), kind, item['id'], item.get('generation'))
                       for kind, item in candidates}
        for slot, failure in list(self.failures.items()):
            identity = (failure['guard'], failure['kind'], failure['id'], failure.get('generation'))
            if identity not in outstanding and slot not in self.running:
                del self.failures[slot]
        for kind, action in candidates:
            if len(self.running) >= self.limit:
                break
            guard = action.get('guard', action['resource'])
            reads = parallel_reads(self.worker.offers, action) if kind == 'action' else 0
            slot = (guard, action['id']) if reads else guard
            if slot in self.running or (kind == 'action' and guard in pending_fences):
                continue
            active = sum(current == guard for current in self.base_guards.values())
            if active and (not reads or guard in self.running or active >= reads):
                continue
            self.base_guards[slot] = guard
            item = (kind, action['id'], action.get('generation'))
            self.items[slot] = item
            self.running[slot] = self.executor.submit(self.perform, action, kind == 'fence')
            if kind == 'fence':
                self.running[slot].add_done_callback(self.wake_after_fence)
            previous = self.failures.get(slot)
            if previous is None or (previous['kind'], previous['id'], previous.get('generation')) != item:
                started += 1
        return started


def unavailable_transport(error):
    # Older MCP adapters raise plain RuntimeError with the gateway's message.
    return (getattr(error, 'status', None) in (408, 429, 502, 503, 504)
            or str(error).strip().lower() in ('managed controller is busy',
                'the shared controller runtime is temporarily unavailable'))


class ReceiptMaintenance:
    """Reconcile and clean historical results independently of the live inbox."""
    def __init__(self, worker, interval):
        self.worker = worker
        self.interval = interval
        self.stopping = threading.Event()
        self.thread = None

    def start(self):
        import logging
        if self.stopping.is_set() or (self.thread and self.thread.is_alive()):
            return
        thread = threading.Thread(target=self.run, name='biome-receipt-recovery', daemon=True)
        try:
            thread.start()
        except RuntimeError as error:
            logging.warning('Result recovery thread could not start (%s)', type(error).__name__)
            return  # Retry on a later poll without delaying work admission.
        self.thread = thread

    def run(self):
        import logging
        worker = self.worker
        if self.stopping.is_set():
            return
        try:
            recovery = Worker(worker.path, worker.remote, worker.offers, worker.timeout)
            try:
                while not self.stopping.is_set():
                    recovery.recover_result_acknowledgements(cleanup=False, stopping=self.stopping)
                    recovery.cleanup_results(stopping=self.stopping)
                    self.stopping.wait(self.interval)
            finally:
                recovery.db.close()
        except Exception as error:
            logging.warning('Result recovery paused (%s)', type(error).__name__)

    def close(self):
        # An outstanding status read cannot delay shutdown or start more work.
        self.stopping.set()


def run_worker(directory, remote, cfg, once):
    import fcntl
    import inspect
    import logging
    from collections import deque
    with open(os.path.join(directory, 'worker.lock'), 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Fault('Another adapter is already enforcing this node’s resources', 409)
        w = Worker(os.path.join(directory, 'worker.sqlite'),
                   remote, cfg['offers'], cfg.get('timeout', 30))
        parallelism = cfg.get('parallelism', 1)
        pool = ActionPool(w, parallelism) if parallelism > 1 else None
        poll_seconds = cfg.get('poll_seconds', 2)
        maintenance = ReceiptMaintenance(w, poll_seconds) if not once else None
        try:
            if once:
                w.advertise()
                w.once(pool)
                return 0
            try:
                inspect.signature(remote.call).bind('cap.offer', {}, 'request-id')
                identified = True
            except (TypeError, ValueError):
                identified = False
            pending = deque((offer, uid() if identified else None, 0) for offer in w.offers)
            retry = cfg.get('retry_seconds', 5)
            while True:
                if pending and pending[0][2] <= time.monotonic():
                    offer, request_id, unused = pending.popleft()
                    try:
                        w.advertise([offer], request_id)
                    except (OSError, ValueError, Fault, RuntimeError) as err:
                        if isinstance(err, RuntimeError) and not unavailable_transport(err):
                            raise
                        pending.append((offer, request_id, time.monotonic() + retry))
                        logging.warning('Provider registration paused for %s: %s', offer['contract'], err)
                # The provider still owns its existing grants when registration
                # is partially acknowledged or a new offer is waiting to retry.
                try:
                    count = w.once(pool, receipt_maintenance=maintenance)
                except (OSError, ValueError, Fault, RuntimeError) as err:
                    if isinstance(err, RuntimeError) and not unavailable_transport(err):
                        raise
                    logging.warning('Provider paused: %s', err)
                    time.sleep(retry)
                else:
                    registering = pending and pending[0][2] <= time.monotonic()
                    time.sleep(.1 if count or registering else poll_seconds)
        finally:
            if maintenance is not None:
                maintenance.close()
            if pool is not None:
                pool.executor.shutdown(wait=True)
            w.db.close()


def reconcile_receipt(directory, remote, operation, state, outcome):
    """Operator reconciliation after inspecting a physical effect, preserving the original identity."""
    if state not in ('succeeded', 'failed') or not isinstance(outcome, dict):
        raise Fault('Invalid outcome')
    a = remote.call('cap.status', {'operation': operation, 'recovery': True})
    if a.get('id') != operation or a.get('provider') != remote.node:
        raise Fault('Foreign operation', 403)
    db = sqlite3.connect(os.path.join(directory, 'worker.sqlite'), isolation_level=None, timeout=30)
    try:
        # Python 3.4 DDL may commit implicitly. Initialize before any DML.
        db.execute('CREATE TABLE IF NOT EXISTS result_acknowledged(id TEXT PRIMARY KEY)')
        row = db.execute('SELECT signature,state,result FROM actions WHERE id=?',
                         (operation,)).fetchone()
        identity = (a.get('identity_digest') if a.get('result_expired') is True else
                    digest([a['contract'], a['inputs'], a['resource'], a['generation'], a['lease']]))
        if not row or row[0] != identity:
            raise Fault('No matching local operation')

        def confirms(record):
            return (isinstance(record, dict) and all(record.get(k) == v for k, v in (
                    ('id', operation), ('provider', remote.node),
                    ('generation', a['generation']), ('state', state))) and
                    ((record.get('result_expired') is not True and record.get('result') == outcome) or
                     (record.get('result_expired') is True and
                      record.get('identity_digest') == identity and
                      record.get('result_digest') == digest(outcome))))

        acknowledged = db.execute('SELECT 1 FROM result_acknowledged WHERE id=?', (operation,)).fetchone()
        if acknowledged:
            # An exact operator retry must neither submit a cleared result nor
            # rehydrate an already acknowledged payload outside recovery polling.
            if row[1] != state or not confirms(a):
                raise Fault('Conflicting acknowledged result', 409)
            return a
        if row[1] != 'uncertain' and (row[1] != state or json.loads(row[2]) != outcome):
            raise Fault('Conflicting result', 409)
        if a.get('result_expired') is True:
            if not confirms(a):
                raise Fault('Conflicting expired result', 409)
            # Never submit a recovery summary as original provider output.
            result = a
        elif confirms(a):
            # The previous write committed before the transport lost its reply.
            result = a
        else:
            result = remote.call('provider.result', {'provider': remote.node, 'operation': operation,
                                                     'generation': a['generation'], 'state': state, 'result': outcome})
        db.execute('BEGIN IMMEDIATE')
        current = db.execute('SELECT signature,state,result FROM actions WHERE id=?', (operation,)).fetchone()
        if current != row:
            if (current and current[:2] == (identity, state) and confirms(result) and
                    db.execute('SELECT 1 FROM result_acknowledged WHERE id=?', (operation,)).fetchone()):
                db.commit()
                return result
            raise Fault('Local result changed during reconciliation', 409)
        db.execute('UPDATE actions SET state=?,result=? WHERE id=?',
                   (state, encode(outcome), operation))
        if a.get('result_expired') is True:
            marked = (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                 "AND name='result_retention_eligible'").fetchone() and
                      db.execute('SELECT 1 FROM result_retention_eligible WHERE id=? AND signature=?',
                                 (operation, identity)).fetchone())
            if not marked:
                db.execute('INSERT OR IGNORE INTO result_acknowledged VALUES(?)', (operation,))
            # Marked full outcomes remain pending until the worker can atomically
            # retire them with its configured adapter cleanup hook. Inserting an
            # ACK here would bypass that recovery projection and strand outputs.
        db.commit()
        return result
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
