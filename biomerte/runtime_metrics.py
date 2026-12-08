"""Process-local counters for the managed authority and checkpoint helper."""
from asyncio import CancelledError
from bisect import bisect_left
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import monotonic


# Noncumulative histogram buckets. Memory depends on the fixed admission bands,
# never on the number of requests, resources, peers or message identifiers.
WAIT_MS = (1, 5, 10, 25, 50, 100, 200, 300, 600, 1000, 2000, 5000, 10000, 20000, 30000)
# Keep publication deadlines visible without retaining individual observations.
# Buckets are noncumulative, with inclusive upper bounds and one overflow bin.
CHECKPOINT_MS = (1, 5, 10, 25, 50, 100, 250, 500, 1000, 1500, 2000, 4000,
                 5000, 10000, 15000, 16000, 17000, 20000, 30000, 60000)
CHECKPOINT_OUTCOMES = ('success', 'error', 'timeout', 'cancelled')
CHECKPOINT_STAGES = frozenset((
    'local_checkpoint', 'publish_controller', 'ensure_remote_custody',
    'replicate_chunks', 'replicate_request', 'publication_membership',
    'membership_refresh', 'archive_seal', 'replicate_attempt',
    'witness_validation', 'other'))
_dispatch = ContextVar('managed_dispatch', default=('background', False))


class RuntimeMetrics:
    def __init__(self):
        self.lock = Lock()
        self.inflight = Counter()
        self.wait = {}
        self.writer_wait = {}
        self.http = Counter()
        self.archive = {}
        self.checkpoint_stages = {}
        self.durability_operations = {}
        self.archive_warning_at = {}
        self.publications = self.read_publications = self.blocks = 0
        self.first_dirty = self.next_dirty = None
        self.latest_seq = self.attempt_seq = 0

    @contextmanager
    def dispatch(self, band, received_at, read_only=False):
        token = _dispatch.set((band, read_only))
        wait_ms = max(0, (monotonic() - received_at) * 1000)
        with self.lock:
            self.inflight[band] += 1
            self.wait.setdefault(band, [0] * (1 + len(WAIT_MS)))[bisect_left(WAIT_MS, wait_ms)] += 1
        try:
            yield
        finally:
            with self.lock:
                self.inflight[band] -= 1
            _dispatch.reset(token)

    @staticmethod
    def current_band():
        return _dispatch.get()[0]

    def writer_started(self, band, queued_at):
        wait_ms = max(0, (monotonic() - queued_at) * 1000)
        with self.lock:
            self.writer_wait.setdefault(band, [0] * (1 + len(WAIT_MS)))[bisect_left(WAIT_MS, wait_ms)] += 1

    def request(self, path):
        # Caller passes fixed coordinator route templates, never full URLs.
        with self.lock:
            self.http[path.partition('?')[0]] += 1

    def replicated(self, count):
        with self.lock:
            self.blocks += count

    @contextmanager
    def checkpoint_stage(self, name):
        # Never retain peer IDs, digests, URLs or exception text as dimensions.
        name = name if name in CHECKPOINT_STAGES else 'other'
        started = monotonic()
        outcome = 'success'
        try:
            yield
        except CancelledError:
            outcome = 'cancelled'
            raise
        except TimeoutError:
            outcome = 'timeout'
            raise
        except BaseException:
            outcome = 'error'
            raise
        finally:
            elapsed_ms = max(0, 1000 * (monotonic() - started))
            elapsed = round(elapsed_ms, 2)
            with self.lock:
                row = self.checkpoint_stages.get(name)
                if row is None:
                    row = self.checkpoint_stages[name] = dict(
                        count=0, max_ms=0,
                        outcomes={key: dict(count=0, last_ms=0, max_ms=0,
                                            latency_ms=[0] * (len(CHECKPOINT_MS) + 1))
                                  for key in CHECKPOINT_OUTCOMES})
                # The legacy fields continue to describe every finished attempt.
                row.update(count=row['count'] + 1, last_ms=elapsed, max_ms=max(row['max_ms'], elapsed))
                result = row['outcomes'][outcome]
                result.update(count=result['count'] + 1, last_ms=elapsed,
                              max_ms=max(result['max_ms'], elapsed))
                result['latency_ms'][bisect_left(CHECKPOINT_MS, elapsed_ms)] += 1

    def archive_request(self, operation, outcome, started_at):
        # Operation and outcome are protocol labels; never accept an object digest,
        # credential, exception message or worker URL as a metric dimension.
        now = monotonic()
        elapsed_ms = round(max(0, now - started_at) * 1000, 2)
        with self.lock:
            row = self.archive.setdefault(operation, {'count': 0, 'errors': {}, 'max_ms': 0})
            row['count'] += 1
            row['last_ms'] = elapsed_ms
            row['max_ms'] = max(row['max_ms'], elapsed_ms)
            if outcome == 'ok':
                return False
            row['errors'][outcome] = row['errors'].get(outcome, 0) + 1
            row['last_error'] = outcome
            if now < self.archive_warning_at.get(operation, 0):
                return False
            self.archive_warning_at[operation] = now + 30
            return True

    def durability_operation(self, band, elapsed):
        if band not in ('fence', 'reservation', 'provider_progress'):
            return
        ms = round(elapsed * 1000, 2)
        with self.lock:
            row = self.durability_operations.setdefault(band, dict(count=0, max_ms=0, at_least_one_second=0))
            row.update(count=row['count'] + 1, last_ms=ms, max_ms=max(row['max_ms'], ms),
                       at_least_one_second=row['at_least_one_second'] + int(elapsed >= 1))

    def dirty(self, seq):
        now = monotonic()
        with self.lock:
            self.latest_seq = max(self.latest_seq, seq)
            if self.first_dirty is None:
                self.first_dirty = now
            if seq > self.attempt_seq and self.next_dirty is None:
                self.next_dirty = now

    def publish_attempt(self):
        with self.lock:
            self.publications += 1
            self.read_publications += int(_dispatch.get()[1])
            self.attempt_seq = self.latest_seq
            self.next_dirty = None

    def published(self, seq):
        with self.lock:
            if seq >= self.latest_seq:
                self.first_dirty = self.next_dirty = None
            elif seq >= self.attempt_seq and self.next_dirty is not None:
                self.first_dirty = self.next_dirty

    def snapshot(self):
        with self.lock:
            return dict(dispatch_inflight=dict(self.inflight),
                        queue_wait_ms=dict(upper_bounds=[*WAIT_MS, None],
                                           counts={key: list(v) for key, v in self.wait.items()}),
                        writer_queue_wait_ms=dict(upper_bounds=[*WAIT_MS, None],
                                                  counts={k: list(v) for k, v in self.writer_wait.items()}),
                        publishes_total=self.publications,
                        publishes_on_read_total=self.read_publications,
                        heroku_requests_total=dict(self.http),
                        checkpoint_stages={stage: dict(row, outcomes={
                            outcome: dict(result, latency_ms=dict(
                                upper_bounds=[*CHECKPOINT_MS, None],
                                counts=list(result['latency_ms'])))
                            for outcome, result in row['outcomes'].items()})
                            for stage, row in self.checkpoint_stages.items()},
                        durability_operations={band: dict(row) for band, row in self.durability_operations.items()},
                        checkpoint_archive_requests={op: dict(row, errors=dict(row['errors']))
                                                     for op, row in self.archive.items()},
                        blocks_replicated_total=self.blocks,
                        replication_lag_s=monotonic() - self.first_dirty if self.first_dirty is not None else 0)


metrics = RuntimeMetrics()
