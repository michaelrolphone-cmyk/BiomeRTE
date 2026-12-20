"""Immutable shutter records. The Android receipt and its render request commit together."""
from copy import deepcopy
import json
import re
from pathlib import Path

CAPTURES = ('photo', 'video')
FPS = 24
# Nothing from the conversation, screen, task or inference needs to leave the room.
FIELDS = ('x','z','yaw','distance','posture','phoneHeld','closetOpen','outfit','hair',
          'makeup','room','roomRevision','lamp','hour','clock','portrait','silk',
          'expression','expressionStrength','faceChannels','makeupLayers','makeupStrokes')


def exposure(frame, action, digest, models):
    kind = action['action']
    video = kind == 'video'
    state = {k:deepcopy(frame[k]) for k in FIELDS if k in frame}
    if video:
        # The shutter receipt is for the final recorded frame. Replay the
        # interval at the simulation's clock, independent of viewfinder FPS.
        state['clock'] -= action['seconds'] - 1/FPS
    return dict(lens=action.get('target') or 'rear',kind=kind,
                frames=action['seconds']*FPS if video else 1, fps=FPS,
                width=1080 if video else 2160,height=1920 if video else 3840,
                samples=32 if video else 96,state=state,portraitDigest=digest,
                models=models)


def init(db):
    # One pending Android command per world. Persist its exact JPEG with
    # issue so retries after a service restart see the same scene.
    db.execute("CREATE TABLE IF NOT EXISTS shutter(id TEXT PRIMARY KEY, image BLOB NOT NULL)")
    db.execute("""CREATE TABLE IF NOT EXISTS renders(
        id TEXT PRIMARY KEY REFERENCES photos(id), created REAL, recipe TEXT NOT NULL,
        status TEXT NOT NULL, completed INTEGER DEFAULT 0, attempt INTEGER DEFAULT 0,
        error TEXT DEFAULT '', phone INTEGER DEFAULT 0, next_copy REAL DEFAULT 0)""")


def enqueue(db, uid, when, recipe):
    db.execute("INSERT INTO renders(id,created,recipe,status) VALUES(?,?,?,'queued')",
               (uid,when,json.dumps(recipe,allow_nan=False,separators=(',',':'))))


def describe(row):
    plan=json.loads(row['recipe'])
    return dict(id=row['id'],created=row['created'],status=row['status'],
                completed=row['completed'],error=row['error'],phone=bool(row['phone']),
                **{key:plan[key] for key in ('kind','lens','frames','fps','width','height')})


def items(db,uid=None):
    if uid is not None:
        row=db.execute('SELECT * FROM renders WHERE id=?',(uid,)).fetchone()
        return describe(row) if row else None
    return [describe(row) for row in db.execute('SELECT * FROM renders ORDER BY created DESC,rowid DESC LIMIT 24')]


def retry(db,uid):
    if not db.execute("""UPDATE renders SET status='queued',error='',attempt=attempt+1
                          WHERE id=? AND status='failed'""",(uid,)).rowcount:
        raise ValueError('No failed render')


def gallery(data):
    return Path(data)/'Gallery'


def path(data,item,preview=False):
    uid=item['id']
    if not re.fullmatch('[a-f0-9]{32}',uid): raise ValueError('Invalid camera identity')
    ext='.poster.jpg' if preview else '.mp4' if item['kind']=='video' else '.jpg'
    return gallery(data)/(uid+ext)


def thread(db,rows):
    # Stable capture IDs allow a bubble opened before completion to acquire
    # its own master even after another shutter release.
    for msg in rows:
        if not msg['photo']: continue
        row=db.execute("""SELECT renders.* FROM renders JOIN messages ON messages.photo=renders.id
                          WHERE messages.id=?""",(msg['id'],)).fetchone()
        if row:
            item=describe(row)
            msg.update(mediaId=item['id'],kind=item['kind'],quality=item['status'])
    return rows

