"""Exact current wardrobe boundary transfer for the existing execution host.

Only the authenticated execution owner may use these helpers. They do not
select a host, operate a renderer, migrate media or change cognition.
The caller holds World.lock and coordinates the enclosing state transaction.
"""
import base64
from copy import deepcopy
import io
import json
import os
import sqlite3
import struct
import tempfile
from pathlib import Path
import wardrobe_checkpoint as wc

FORMAT = 'room-wardrobe-custody/1'


def export_current(world, portrait):
    """Take an immutable copy of the actual joint boundary, not a new sample."""
    item = wc.load_current(world, portrait)
    if not item:
        raise ValueError('Missing exact accepted wardrobe custody')
    marker = item[0]
    if marker['frameClock'] != world.s['clock'] or marker['physicalEpoch'] != world.s.get('physicalEpoch'):
        raise ValueError('Wardrobe is not the accepted body clock')
    return dict(format=FORMAT, marker=marker,
                payload=base64.b64encode(item[1]).decode('ascii'),
                anchor=base64.b64encode(item[2]).decode('ascii') if len(item)>2 else None,
                base=base64.b64encode(item[3]).decode('ascii') if len(item)>3 else None)


def _member(value):
    return base64.b64decode(value, validate=True) if isinstance(value,str) else None


def _base(db, raw, digest):
    """Reinstate an immutable non-chained BRP1 base using its original identity."""
    if not raw or wc._sha(raw)!=digest or raw[:4]!=b'BRP1':
        raise ValueError('Changed retained delta base')
    wc.binary_parts(raw, validate_only=True)
    dest=wc._binary_file(wc._db_data(db),digest)
    dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if dest.exists():
        if wc._sha(dest.read_bytes())!=digest:
            raise ValueError('Conflicting immutable base file')
    else:
        fd,tmp=tempfile.mkstemp(prefix='.host-base-',dir=dest.parent)
        try:
            with os.fdopen(fd,'wb') as stream:
                stream.write(raw);stream.flush();os.fsync(stream.fileno())
            os.replace(tmp,dest)
            dfd=os.open(dest.parent,os.O_RDONLY)
            try:os.fsync(dfd)
            finally:os.close(dfd)
        finally:Path(tmp).unlink(missing_ok=True)
    wc.init_interactive_patches(db)
    db.execute('INSERT OR IGNORE INTO wardrobe_interactive_patch VALUES(?,?,?)',(digest,len(raw),b''))
    row=db.execute('SELECT bytes,length(payload) FROM wardrobe_interactive_patch WHERE digest=?',(digest,)).fetchone()
    if tuple(row)!=(len(raw),0) or db.execute('SELECT 1 FROM wardrobe_interactive_delta WHERE digest=?',(digest,)).fetchone():
        raise ValueError('Conflicting retained delta base row')


def adopt_current(world, portrait, custody):
    """Adopt exact supplied marker/bytes via the existing wardrobe validator.

    Caller has already installed the matched physical state in a fenced
    destination. Preserve any existing unrelated source pins. A rejected
    packet does not replace the previous active marker.
    """
    if not isinstance(custody,dict) or custody.get('format')!=FORMAT:
        raise ValueError('Unknown wardrobe custody contract')
    m=custody['marker'];s=world.s;a=s.get('activity') or {}
    if m['frameClock']!=s['clock'] or m['physicalEpoch']!=s.get('physicalEpoch'):
        raise ValueError('Mismatched custody clock')
    frame=dict(id=m['identity']['actionId'],epoch=m['physicalEpoch'],
               clock=m['frameClock'],elapsed=m['frameElapsed'],pose=deepcopy(m['pose']))
    if m['identity']!=wc._room_identity(s,portrait,frame):
        raise ValueError('Mismatched custody boundary')
    row=dict(identity=m['identity'],frame=frame,blob=None,sha256=m['sha256'])
    part=m.get('interactive');payload=_member(custody.get('payload'));anchor=_member(custody.get('anchor'));base=_member(custody.get('base'))
    if payload is None or bool(part)!=bool(anchor) or bool((part or {}).get('baseDigest'))!=bool(base):
        raise ValueError('Incomplete wardrobe dependency closure')
    prior_state=deepcopy(s.get('_wardrobeCheckpoint'));had_state='_wardrobeCheckpoint' in s
    prior_frame=deepcopy(a.get('physicalFrame'));had_frame='physicalFrame' in a
    prepared=None
    world.db.execute('SAVEPOINT hosted_wardrobe_adopt')
    try:
        if part:
            row['interactive']=dict(anchorDigest=part['anchorDigest'],patchDigest=part['patchDigest'],
                anchorPacked=base64.b64encode(anchor).decode('ascii'))
            if part.get('patchEncoding')=='binary/1':
                row['interactive']['patchEncoding']='binary/1'
                if base:
                    digest=part['baseDigest'];_base(world.db,base,digest)
                    row['interactive']['baseDigest']=digest
                meta=json.dumps({'wardrobeState':row},allow_nan=False,separators=(',',':')).encode()
                packet,prepared=wc.prepare_binary_request(struct.pack('<I',len(meta))+meta+payload,wc._db_data(world.db))
                if not prepared:raise ValueError('Invalid exact binary custody')
                row=packet['wardrobeState']
            else:
                row['interactive']['patchPacked']=base64.b64encode(payload).decode('ascii')
                prepared=wc.prepare(row)
        else:
            row['packed']=base64.b64encode(payload).decode('ascii')
            prepared=wc.prepare(row)
        if not prepared or not wc.store(world,row,portrait,prepared=prepared):
            raise ValueError('Wardrobe custody rejected')
        if wc.current_marker(world,portrait)!=m:
            raise ValueError('Wardrobe custody changed during adoption')
        world.db.execute('RELEASE hosted_wardrobe_adopt')
        return m
    except BaseException:
        world.db.execute('ROLLBACK TO hosted_wardrobe_adopt')
        world.db.execute('RELEASE hosted_wardrobe_adopt')
        if had_state:s['_wardrobeCheckpoint']=prior_state
        else:s.pop('_wardrobeCheckpoint',None)
        if had_frame:a['physicalFrame']=prior_frame
        else:a.pop('physicalFrame',None)
        raise
    finally:
        wc.discard_prepared(prepared)
