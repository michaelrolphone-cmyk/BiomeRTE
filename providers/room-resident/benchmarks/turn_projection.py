"""Measure Room conversation projection inside the observation critical section.

Run with python3 benchmarks/turn_projection.py [path/to/providers/room-resident].
Uses an isolated, in-memory transcript and returns only counts and timings.
The projection digest compares receipt identities, order and visible context.
"""
from hashlib import sha256
import json
from pathlib import Path
import platform
import sqlite3
import statistics
import sys
from time import perf_counter


def measure(size):
    import resident_room_receipts as receipts
    import resident_turns as turns
    import resident_context_data as context
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY,sender,body,stamp,photo)")
        receipts.init(db)
        receipts.establish_legacy_watermark(db, 0)
        mind = {}
        def message(sender, body):
            return db.execute("INSERT INTO messages(sender,body,stamp) VALUES(?,?,1)",(sender, body)).lastrowid
        incoming = [message("owner", "Earlier question")]
        replies = 0
        for i in range(size):
            mid = message("owner", "Question")
            incoming.append(mid)
            if i % 8:
                reply = message("resident", "Reply")
                turns.delivered(mind, [mid], reply)
                receipts.record_reply(db, reply, [mid])
                replies += 1
        receipts.perceived(db, incoming, thought="fixture", at=1)
        db.commit()
        timings, sql = [], []
        for attempt in range(6):
            state, messages = context.room_turns(db,0)
            observation = dict(roomTurns=state,roomTurnMessages=messages)
            if not attempt:
                db.set_trace_callback(sql.append)
            start = perf_counter()
            turns.project(db,mind,observation)
            elapsed = 1000 * (perf_counter()-start)
            db.set_trace_callback(None)
            if attempt:
                timings.append(round(elapsed,3))
        assert len(state["replyReceipts"]) == replies
        assert len(state["unlinkedIncomingIds"]) == len(incoming) - replies
        digest = sha256(json.dumps(observation,sort_keys=True).encode()).hexdigest()
        return dict(incoming=len(incoming),linked=replies,statements=len(sql),
                    projectionSHA256=digest,latencyMs=timings,medianMs=statistics.median(timings))
    finally:
        db.close()


if __name__ == "__main__":
    source = Path(sys.argv[1]).resolve() if sys.argv[1:] else Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(source))
    print(json.dumps(dict(platform=platform.system(),python=platform.python_version(),sqlite=sqlite3.sqlite_version,
                          results=[measure(n) for n in (100,500,2000)]),indent=2))
