"""Physical-only cold origin and audited deployment bundle shared with replay."""
import contextlib
from pathlib import Path
import shutil
import tempfile
import server
import execution_host as host
import execution_placement as placement
from world import World

ROOT = Path(__file__).resolve().parent
PHYSICAL = set('''x z yaw distance posture phoneHeld closetOpen outfit makeup lamp energy room
roomRevision clock portrait silk lipRig hair objects ringLight hairSet faceChannels expression
expressionStrength makeupStrokes makeupLayers outfitPatternVersion wardrobeFitScales quiltSurface
textiles physicalEpoch physicalStop nativeBodyPose nativeBodyPosture jointAngles jointOffsets joints
phoneLocation phoneAccess paused pauseTime pose releasedObjects fabricHold platform heldObject heldObjects objectHolds grip directArticulation
directExpression toolContact fabricOperation textileOperation'''.split())


def physical_seed(view,source,tmp):
    # A static comparison origin, never a replacement for a live handoff.
    # Do not send model logs, credentials, conversation, media or app state.
    w = World(tmp/'origin.sqlite',portrait=bool(view),silk=bool(view),
              lip_rig=bool(view.get('lipRig')),native_contact=True)
    try:
        s = dict(w.s)
        s.update({k:view[k] for k in PHYSICAL if k in view})
        if view:
            s['motionRig'] = view['portraitDigest']
        return host.seed(s,view.get('portraitDigest'),source)
    finally:
        w.db.close()


def production_origin(world, sample, physical, portrait, source, tmp):
    """Export one full accepted live boundary while the renderer is fenced.

    The trusted owner coordinator validates current renderer session/ownership
    and holds World.lock. This function takes no action and does not pause
    Android or the cognition service. A capture archive is NOT a production
    origin; its native render-only exclusions are inappropriate here.
    """
    from copy import deepcopy
    import execution_custody
    from wardrobe_checkpoint import current_marker
    s=world.s
    marker=current_marker(world,portrait)
    if (not marker or not s.get('silk') or not portrait or
            s.get('activity') or s.get('executionPending') or sample.get('actionId') or sample.get('moving')
            or sample.get('physicalRecoveryPending') or sample.get('physicalRecoveryReconstructed')
            or any(s.get(k) for k in ('fabricHold','fabricOperation','textileOperation','residentRecording'))
            or world.fit.motion or (s.get('quiltSurface') or {}).get('viewerHolding')):
        # An admitted action/contact belongs to its current host. Export
        # only at its next genuine quiescent joint boundary.
        raise ValueError('No exact quiescent enrolled physical boundary')
    if (not isinstance(physical,dict) or physical.get('format')!='room-physical/1'
            or not isinstance(physical.get('identity'),dict)
            or 'wardrobeReference' in physical):
        raise ValueError('Full native authoritative physical snapshot required')
    if (marker['frameClock']!=s['clock'] or sample.get('clock')!=s['clock']
            or marker['physicalEpoch']!=s.get('physicalEpoch')
            or sample.get('portraitDigest')!=portrait
            or marker['identity']['quiltSeq']!=(s.get('quiltSurface') or {}).get('seq')
            or marker['identity']['shopSeq']!=(s.get('textiles') or {}).get('seq')):
        raise ValueError('Accepted joint marker no longer owns the sample')
    identity=physical['identity'];payload=physical.get('payload')
    required=('clock','roomRevision','physicalEpoch','portraitDigest','outfit','wardrobeFitScales','silk','actionId')
    if (not all(k in identity for k in required)
            or any(sample.get(k)!=v for k,v in identity.items())
            or any(identity.get(k)!=s.get(k) for k in ('clock','roomRevision','physicalEpoch','outfit','wardrobeFitScales','silk'))
            or identity['portraitDigest']!=portrait or identity['actionId']!=''
            or not isinstance(payload,dict) or not all(k in payload for k in ('body','quilt','textiles'))
            or not payload['body'].get('native') or not payload['body'].get('pose')):
        raise ValueError('Physical snapshot is not the same accepted native boundary')
    if ((sample.get('quiltSurface') or {}).get('seq')!=marker['identity']['quiltSeq']
            or (sample.get('textiles') or {}).get('seq')!=marker['identity']['shopSeq']):
        raise ValueError('Changed room material source')
    # A World instance establishes neutral private scheduler defaults. Copy
    # only physical state and measured fit/control state; leave conversation,
    # residentMind, goals, app accounts, model calls and credentials home.
    origin=World(Path(tmp)/'origin.sqlite',now=s['time'],portrait=True,silk=True,
                 lip_rig=bool(s.get('lipRig')),motion_rig=portrait,native_contact=True)
    try:
        state=deepcopy(origin.s)
        state.update({k:deepcopy(s[k]) for k in PHYSICAL if k in s})
        state.update(time=s['time'],activity=None,clock=s['clock'],energy=s['energy'],
                     _wardrobeCheckpoint=deepcopy(s['_wardrobeCheckpoint']),motionRig=portrait)
        # The full restore identity is preserved, but this is not a copy of
        # the renderer's rich owner/brain/device projection.
        clean_sample={k:deepcopy(v) for k,v in sample.items() if k in PHYSICAL or k in identity
                      or k in ('rig','portraitDigest','physicalElapsed','progress','moving','actionId','action','physicalLOD')}
        clean_sample.update(screen=False,brain={},models=[],portraitDigest=portrait)
        custody=execution_custody.export_current(world,portrait)
        return host.pack(dict(format=host.FORMAT,state=state,sample=clean_sample,physical=deepcopy(physical),
            wardrobeCustody=custody,controls=host.controls(world),portrait=portrait,source=source,
            sequence=0,lastOrder=0,outcomes={},productionOrigin=True))
    finally:origin.db.close()


def retained_fixture_seed(data, source, tmp):
    """Private continuation fixture from an actual retained accepted scene.

    A capture archive has precise physical history, but is not a live
    control-plane checkpoint. Match its quilt/workshop to the actual
    durable journal, resolve the original pinned BRP1 reference, and
    mark this origin explicitly so a remote or live owner cannot adopt it.
    """
    import json, sqlite3
    import capture_refinement
    data=Path(data)
    with sqlite3.connect('file:'+str(data/'room.sqlite')+'?mode=ro',uri=True) as db:
        saved=json.loads(db.execute('SELECT data FROM state WHERE id=1').fetchone()[0])
        q=saved.get('quiltSurface') or {}; workshop=saved.get('textiles')
        if saved.get('activity') or not q.get('dynamics') or saved.get('paused'):
            raise ValueError('Retained fixture requires an actual idle awake Float64 room boundary')
        rows=[json.loads(z[0]) for z in db.execute('SELECT receipt FROM owner_capture_sources ORDER BY rowid DESC')]
    source_row=next((r for r in rows if r.get('wardrobeReference') and not r.get('materialPending') and not r.get('recovered')
        and r.get('quiltSeq')==q.get('seq') and r.get('shopSeq')==(workshop or {}).get('seq')
        and r.get('roomRevision')==saved.get('roomRevision') and r.get('physicalEpoch')==saved.get('physicalEpoch')),None)
    if not source_row:raise ValueError('No matching retained accepted archive and durable actual room history')
    doc=capture_refinement._source_body(data,source_row)
    scene=doc['state'];physical=doc['physical']
    if (scene.get('actionId') or scene.get('moving') or physical.get('format')!='room-physical/1'
        or scene.get('clock')!=source_row['clock'] or scene.get('portraitDigest')!=source_row['portraitDigest']
        or (scene.get('quiltSurface') or {}).get('materialClock')!=q.get('materialClock')):
        raise ValueError('Retained archive is not the matched complete idle material boundary')
    # Entire actual Float64 room checkpoint is the source. No presentation
    # raster is substituted for the solver state.
    w=World(Path(tmp)/'origin.sqlite',now=doc['capturedAt'],portrait=True,silk=True,
        lip_rig=bool(scene.get('lipRig')),motion_rig=source_row['portraitDigest'],native_contact=True)
    try:
        w.s.update({k:scene[k] for k in PHYSICAL if k in scene})
        w.s.update(time=doc['capturedAt'],clock=scene['clock'],activity=None,paused=False,
            energy=saved.get('energy',w.s['energy']),quiltSurface=q)
        if workshop is not None:w.s['textiles']=workshop
        sample=w.snapshot(w.s['time'])
        sample.update(scene)
        sample.update(quiltSurface=q,portraitDigest=source_row['portraitDigest'],screen=False,brain={},models=[],rig='Silk')
        if workshop is not None:sample['textiles']=workshop
        origin=host.pack(dict(format=host.FORMAT,state=w.s,sample=sample,physical=physical,
            controls=host.controls(w),portrait=source_row['portraitDigest'],source=source,
            sequence=0,lastOrder=0,outcomes={},retainedFixture=True))
        return origin,source_row
    finally:w.db.close()


@contextlib.contextmanager
def stage():
    # Package only shipped sources and the exact prebuilt page. No node
    # downloader or host-specific esbuild executable on the destination.
    with tempfile.TemporaryDirectory(prefix='room-sources-') as tmp:
        root = Path(tmp)
        for path in [*ROOT.glob('*.py'),*ROOT.glob('*.cc'),ROOT/'movement.json',
                     ROOT/'quinn-default.json',ROOT/'android/text_input.py',ROOT/'android/interaction_proof.py',*ROOT.glob('web/*.json'),ROOT/'web/host_view.html']:
            dest = root/path.relative_to(ROOT)
            dest.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(path,dest)
        (root/'host_bundle.html').write_bytes(server.owner_page())
        files = sorted(str(p.relative_to(root)) for p in root.rglob('*') if p.is_file())
        yield root,files,placement.source_digest(root,files)
