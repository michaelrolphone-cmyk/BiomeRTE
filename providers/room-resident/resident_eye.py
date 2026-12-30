"""Local first-person exposures. All access under World.lock.

An immutable shutter source is the authority for a display's camera. A child
can supply pixels, never an action, a progress pulse or a contact measurement.
"""
import hashlib
import json
import math


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def latest(world, portrait):
    row = world.db.execute("""SELECT receipt FROM owner_capture_sources
        WHERE json_extract(receipt,'$.roomRevision')=? AND json_extract(receipt,'$.portraitDigest') IS ?
        ORDER BY rowid DESC LIMIT 1""", (world.s['roomRevision'], portrait)).fetchone()
    if row:
        return json.loads(row[0])


def legacy_receipt(data, receipt):
    """Recover epoch from the immutable archive, never assign a fresh pose time."""
    if not receipt or 'physicalEpoch' in receipt:
        return receipt
    import capture_refinement
    raw=capture_refinement.read_snapshot(data,receipt['digest'])
    if hashlib.sha256(raw).hexdigest()!=receipt['digest'] or len(raw)!=receipt['bytes']:
        raise ValueError('Retained eye archive changed')
    doc=json.loads(raw);state=doc['state']
    if (doc['requestId']!=receipt['id'] or state['clock']!=receipt['clock']
          or state['roomRevision']!=receipt['roomRevision'] or state.get('portraitDigest')!=receipt['portraitDigest']
          or doc['capturedAt']!=receipt['capturedAt'] or not state.get('physicalEpoch')):
        raise ValueError('Retained eye authority unavailable')
    return dict(receipt,physicalEpoch=state['physicalEpoch'],recovered=True,materialPending=True)


def accept(service, frame, receipt, marker, now):
    """Compare and install atomically, including cold restores and late encodes."""
    world = service.world
    if not isinstance(marker, dict) or not receipt:
        raise ValueError('Missing eye source')
    camera = receipt['cameraBases'].get('eyes')
    rendered = marker.get('renderedAt')
    captured = receipt['capturedAt']
    if not (isinstance(camera, dict) and marker.get('camera') == camera
            and len(camera.get('matrix', [])) == 16 and all(map(_number, camera['matrix']))
            and all(_number(camera.get(k)) for k in ('fov','near','far'))
            and 0 < camera['near'] < camera['far'] and 0 < camera['fov'] < 180
            and marker.get('id') == receipt['id'] and marker.get('clock') == receipt['clock']
            and marker.get('revision') == receipt['roomRevision'] == world.s['roomRevision']
            and receipt['portraitDigest'] == service.portrait
            and receipt.get('physicalEpoch') == world.s.get('physicalEpoch')
            and _number(rendered) and 0 < captured <= rendered <= now
            and type(marker.get('pending')) is bool
            and marker.get('outfit') == service.fitting()):
        raise ValueError('Mismatched resident eye exposure')
    view = marker.get('screenView','')
    if not isinstance(view,str) or not service.observer_safe(receipt['roomRevision'],view):
        raise ValueError('Expired eye display')
    previous = getattr(service, 'eye_material', None) or {}
    # Once Android withdraws a previously textured view only a dark-glass
    # redraw may replace those pixels at the same physical boundary.
    revoked = previous.get('screenView') and not service.observer_safe(
        previous.get('roomRevision'), previous['screenView'])
    if previous.get('sourceId') == receipt['id'] and not (revoked and not view):
        # Idempotent retries never re-date, repaint or count another exposure.
        return False
    same_epoch = (previous.get('roomRevision') == receipt['roomRevision']
                  and previous.get('physicalEpoch') == receipt.get('physicalEpoch'))
    if same_epoch and previous.get('bodyClock',-math.inf) > receipt['clock']:
        raise ValueError('Older eye pose')
    if same_epoch:
        for old,new in ((previous.get('quiltSequence'),receipt.get('quiltSeq')),(previous.get('shopSequence'),receipt.get('shopSeq'))):
            if type(old) is int and type(new) is int and new<old:raise ValueError('Older eye material boundary')
    same_pose = same_epoch and previous.get('bodyClock') == receipt['clock']
    recovered = receipt.get('recovered',False)
    accepted = receipt.get('poseAt',captured) if not recovered else None
    if same_pose:
        accepted = previous.get('acceptedAt')
    pending = marker['pending'] or recovered or bool(receipt.get('materialPending'))
    service.eye_revision = receipt['roomRevision']
    service.eye = frame
    service.eye_at = accepted if accepted is not None else 0.
    service.eye_material = dict(
        source='resident-eyes', sourceId=receipt['id'], sourceDigest=receipt['digest'],
        roomRevision=service.eye_revision, physicalEpoch=receipt.get('physicalEpoch'),
        bodyClock=receipt['clock'], quiltSequence=receipt.get('quiltSeq'),
        shopSequence=receipt.get('shopSeq'), acceptedAt=accepted,
        capturedAt=captured, renderedAt=rendered, receivedAt=now,
        pending=pending, recovered=recovered, sameBodyPose=same_pose,
        screenView=view, camera=camera, pixelSha256=hashlib.sha256(frame).hexdigest())
    return True


def describe(service, now):
    """Derive freshness at consumption, independently of delivery or polling."""
    meta = getattr(service,'eye_material',None)
    if not meta or not meta.get('sourceId'):
        return meta
    world = service.world
    work = world.physical_work()
    stamp = meta['acceptedAt']
    age = now-stamp if stamp is not None else None
    latest_id = getattr(service,'latest_eye_source',meta['sourceId'])
    current = (meta['roomRevision'] == world.s['roomRevision']
               and meta.get('physicalEpoch',world.s.get('physicalEpoch')) == world.s.get('physicalEpoch')
               and service.observer_safe(meta['roomRevision'],meta['screenView']))
    progress = getattr(service,'renderer_progress',None)
    pending = bool(meta['pending'] or work.get('pending') or (progress and progress.snapshot().get('outstandingRequests')))
    # Same window as the existing local inference admission. A pending pose
    # remains last measured evidence, even immediately after its redraw.
    retained = (pending or not current or latest_id != meta['sourceId'] or meta['sameBodyPose'] or meta['recovered']
                or age is None or not 0 <= age < 8)
    return dict(meta, ageSeconds=age, materialPending=pending, retained=retained,
                physicalWork={k:work[k] for k in ('pending','phase','startedAt','operation','action') if k in work},
                sourceCurrent=current, latestSource=latest_id==meta['sourceId'], freshness='retained' if retained else 'current')
