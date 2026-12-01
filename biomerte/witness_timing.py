"""Bounded process-local witness traces for the protected metrics endpoint."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic, time_ns

from .store import digest

TRACE_LIMIT = 64
_current_window = ContextVar('controller_witness_window', default=None)


def epoch_ms():
    return time_ns() // 1_000_000


def receipt_key(envelope, aliases):
    actor = (envelope.get('auth') or {}).get('actor')
    request = envelope.get('id')
    # String request IDs use this exact key in api.command. Fixed stream slots
    # use a different identity; never retain their envelope or auth material.
    if isinstance(actor, str) and isinstance(request, str):
        return digest([aliases.get(actor, actor), request])
    return None


def mark(stage):
    window = _current_window.get()
    if window:
        row, started = window
        # Cumulative offsets keep failure/fallback stages ordered. A repeated
        # label represents the most recent completion of that fixed stage.
        row['stages_ms'][stage] = round((monotonic() - started) * 1000, 2)


class WitnessTiming:
    """Accessed on the owning event loop; samples contain only hashes and scalars."""
    def __init__(self):
        self.windows = deque(maxlen=TRACE_LIMIT)
        self.waits = deque(maxlen=TRACE_LIMIT)

    @contextmanager
    def window(self, **sequences):
        row = dict(started_ms=epoch_ms(), stages_ms={}, outcome='in_flight', **sequences)
        self.windows.append(row)
        token = _current_window.set((row, monotonic()))
        try:
            yield row
        except BaseException:
            row['outcome'] = 'unfinished'
            raise
        else:
            row['outcome'] = 'confirmed'
        finally:
            row['ended_ms'] = epoch_ms()
            _current_window.reset(token)

    def snapshot(self):
        return dict(capacity=TRACE_LIMIT, windows=[dict(item, stages_ms=dict(item['stages_ms'])) for item in self.windows],
                    waits=[dict(item) for item in self.waits])
