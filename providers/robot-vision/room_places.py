"""Shared ENU places. Local place records remain in their contributing archive."""
import json
import sqlite3
from contextlib import closing


def _open(room):
    db = sqlite3.connect(room.index_path, timeout=5)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS room_named_places("
                   "world_id TEXT NOT NULL, place_id TEXT NOT NULL, data TEXT NOT NULL, "
                   "PRIMARY KEY(world_id,place_id))")
    except Exception:
        db.close()
        raise
    return db


def save_room_place(room, place):
    with closing(_open(room)) as db, db:
        db.execute("INSERT INTO room_named_places VALUES(?,?,?) "
                   "ON CONFLICT(world_id,place_id) DO UPDATE SET data=excluded.data",
                   (room.world_id, place["id"], json.dumps(place, allow_nan=False)))
    return place


def room_places(room):
    with closing(_open(room)) as db:
        saved = [json.loads(row[0]) for row in db.execute(
            "SELECT data FROM room_named_places WHERE world_id=? ORDER BY place_id", (room.world_id,))]
    # Explicit room-wide edits override earlier source-local records of that name.
    edited = {place["id"] for place in saved}
    return saved + [place for place in room.source_places() if place["id"] not in edited]
