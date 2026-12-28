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
