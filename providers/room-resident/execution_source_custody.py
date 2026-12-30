"""Transfer exact immutable retained capture source from an authenticated host.

The transport caller fences the epoch and actual published source identity.
No current-body fallback, no new source IDs, no copy of user media queues.
"""
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import capture_refinement as captures
import wardrobe_checkpoint as wc
from execution_custody import _base

FORMAT='room-source-custody/1'
def _b64(x):return base64.b64encode(x).decode('ascii')
def _raw(x):return base64.b64decode(x,validate=True)


def _receipt(doc, raw):
    key,_,state=captures._validate(doc,allow_reference=True)
    bases=doc['cameraBases']
    if doc['frame']!=0 or not isinstance(bases,dict) or not all(k in bases for k in ('eyes','phone','follow','room','eyePosition')):
        raise ValueError('Not a retained accepted camera source')
    rec=dict(id=key,digest=hashlib.sha256(raw).hexdigest(),bytes=len(raw),clock=state['clock'],
        capturedAt=doc['capturedAt'],portraitDigest=state.get('portraitDigest'),roomRevision=state['roomRevision'],
        cameraBases=bases,quiltSeq=(state.get('quiltSurface') or {}).get('seq'),shopSeq=(state.get('textiles') or {}).get('seq'))
    ref=doc['physical'].get('wardrobeReference') if doc['physical']['format']=='room-physical-reference/1' else None
    if ref:rec['wardrobeReference']=ref
    if 'physicalEpoch' in state:rec['physicalEpoch']=state['physicalEpoch']
    if 'eyeBoundary' in doc:
        b=doc['eyeBoundary']
        if (not isinstance(b,dict) or type(b.get('recovered')) is not bool or type(b.get('materialPending')) is not bool
                or not captures._number(b.get('poseAt')) or not 0<b['poseAt']<=doc['capturedAt']):
            raise ValueError('Invalid accepted eye boundary')
        rec.update({k:b[k] for k in ('poseAt','materialPending','recovered')})
    if ref:captures._reservation_proof(rec)
    return rec


def export_source(world,data,source):
    """Caller holds authority lock. Return original compressed bytes plus pinned dependencies."""
    receipt=captures.retained(world.db,source)
    if not receipt:raise ValueError('Retained source unavailable')
    compressed=captures._path(data,receipt['digest']).read_bytes()
    raw=captures._decode(compressed)
    if _receipt(json.loads(raw),raw)!=receipt:raise ValueError('Changed retained source receipt')
    result=dict(format=FORMAT,receipt=receipt,archive=_b64(compressed))
    ref=receipt.get('wardrobeReference')
    if ref:
        ad,pd=ref['anchorDigest'],ref['patchDigest']
        # Read using the existing exact historical pin gate before exporting.
        a,b=wc.read_interactive_source(world.db,source,ref)
        if a['signature']!=ref['patternSignature'] or b['pattern']['signature']!=ref['patternSignature']:
            raise ValueError('Changed retained signature')
        anchor=world.db.execute('SELECT payload FROM wardrobe_interactive_anchor WHERE digest=?',(ad,)).fetchone()[0]
        payload=world.db.execute('SELECT payload FROM wardrobe_interactive_patch WHERE digest=?',(pd,)).fetchone()[0]
        result['anchor']=_b64(anchor)
        if payload:
            result['encoding']='gzip/1';result['patch']=_b64(payload)
        else:
            patch=wc._binary_file(wc._db_data(world.db),pd).read_bytes()
            result['encoding']='binary/1';result['patch']=_b64(patch)
            base=wc.read_delta_base(world.db,patch,pd)
            if base:result['base']=_b64(base)
    return result


def _install_file(dest, raw, verify):
    dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if dest.exists():
        if not verify(dest.read_bytes()):raise ValueError('Changed immutable retained file')
        return
    fd,tmp=tempfile.mkstemp(prefix='.host-source-',dir=dest.parent)
    try:
        with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(tmp,dest)
        fd=os.open(dest.parent,os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:Path(tmp).unlink(missing_ok=True)


def adopt_source(world,data,package,*,authorized,viewer):
    """Existing authenticated grant and source identity must remain current.

    This is historical immutable-source adoption, not a new accepted body
    update. The current wardrobe marker is untouched. Viewer delivery is
    durably pinned at import before a coordinator forwards that view.
    """
    if package.get('format')!=FORMAT:raise ValueError('Unknown retained source transfer')
    receipt=package['receipt'];compressed=_raw(package['archive']);raw=captures._decode(compressed)
    if _receipt(json.loads(raw),raw)!=receipt or not authorized(receipt):
        raise ValueError('Unattested retained source')
    source=receipt['id'];ref=receipt.get('wardrobeReference')
    prepared=None
    with world.lock,world.db:
        if not authorized(receipt):raise ValueError('Retired source authority')
        captures.init_retained(world.db)
        old=captures.retained(world.db,source)
        if old and old!=receipt:raise ValueError('Conflicting historical source')
        world.db.execute('SAVEPOINT hosted_retained_source')
        try:
            if ref:
                ad,pd=ref['anchorDigest'],ref['patchDigest'];patch=_raw(package['patch']);anchor=_raw(package['anchor'])
                row=dict(blob=None,sha256=ref['sha256'],interactive=dict(anchorDigest=ad,patchDigest=pd,anchorPacked=_b64(anchor)))
                binary=package.get('encoding')=='binary/1'
                if binary:
                    row['interactive']['patchEncoding']='binary/1'
                    base_digest=wc.delta_identity(patch)
                    if base_digest:
                        _base(world.db,_raw(package['base']),base_digest)
                        row['interactive']['baseDigest']=base_digest
                    elif 'base' in package:raise ValueError('Unexpected historical base')
                    meta=json.dumps({'wardrobeState':row},separators=(',',':')).encode()
                    _,prepared=wc.prepare_binary_request(struct.pack('<I',len(meta))+meta+patch,wc._db_data(world.db))
                elif package.get('encoding')=='gzip/1':
                    if 'base' in package:raise ValueError('Unexpected legacy base')
                    row['interactive']['patchPacked']=_b64(patch);prepared=wc.prepare(row)
                else:raise ValueError('Unknown retained patch encoding')
                if not prepared or prepared[7]!=ref['patternSignature'] or prepared[4:6]!=(ad,pd) or prepared[6] is None:
                    raise ValueError('Invalid historical wardrobe dependency')
                wc.init_interactive_patches(world.db)
                world.db.execute('CREATE TABLE IF NOT EXISTS wardrobe_interactive_anchor (digest TEXT PRIMARY KEY, bytes INTEGER NOT NULL, payload BLOB NOT NULL)')
                world.db.execute('CREATE TABLE IF NOT EXISTS wardrobe_anchor_identity (digest TEXT PRIMARY KEY, signature TEXT NOT NULL)')
                world.db.execute('INSERT OR IGNORE INTO wardrobe_interactive_anchor VALUES(?,?,?)',(ad,prepared[6][1],prepared[6][0]))
                world.db.execute('INSERT OR IGNORE INTO wardrobe_anchor_identity VALUES(?,?)',(ad,ref['patternSignature']))
                if binary:
                    path=wc._binary_file(wc._db_data(world.db),pd)
                    _install_file(path,patch,lambda v:wc._sha(v)==pd)
                world.db.execute('INSERT OR IGNORE INTO wardrobe_interactive_patch VALUES(?,?,?)',(pd,prepared[2],prepared[3]))
                if binary and base_digest:
                    world.db.execute('INSERT OR IGNORE INTO wardrobe_interactive_delta VALUES(?,?)',(pd,base_digest))
                world.db.execute('INSERT OR IGNORE INTO owner_capture_source_wardrobe VALUES(?,?,?)',(source,ad,pd))
                # Existing historical pin reader validates full exact members,
                # original base identity, signature and digest; no current marker.
                a,b=wc.read_interactive_source(world.db,source,ref)
                if a['signature']!=ref['patternSignature'] or b['pattern']['signature']!=ref['patternSignature']:
                    raise ValueError('Historical source does not match native pattern')
            elif any(k in package for k in ('anchor','patch','base','encoding')):
                raise ValueError('Unexpected wardrobe dependencies')
            if not authorized(receipt):raise ValueError('Retired source authority')
            _install_file(captures._path(data,receipt['digest']),compressed,
                          lambda v:hashlib.sha256(captures._decode(v)).hexdigest()==receipt['digest'])
            world.db.execute('INSERT OR IGNORE INTO owner_capture_sources VALUES(?,?)',(source,json.dumps(receipt,separators=(',',':'))))
            captures.capture_delivered(world.db,viewer,source)
            world.db.execute('RELEASE hosted_retained_source')
        except BaseException:
            world.db.execute('ROLLBACK TO hosted_retained_source')
            world.db.execute('RELEASE hosted_retained_source')
            raise
        finally:wc.discard_prepared(prepared)
    return receipt
