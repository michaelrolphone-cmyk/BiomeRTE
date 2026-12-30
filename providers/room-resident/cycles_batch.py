"""Invoked only by the local Blender process. No access to the resident API."""
from pathlib import Path
import hashlib
import json
import os
import sys
import time


def configure_metal_binary_archives(build_hash, platform, environ):
    """Known Blender 4.5.9 build compatibility, before native shader compilation.

    Blender issue #165111 (fixed upstream in ebacac0cd6b4) is a race in
    path_cache_get during concurrent Metal binary archive initialization.
    The installed affected build supports this native environment switch;
    disable only the optional binary archives, not Metal or ray quality.
    Future fixed builds and explicit environment preferences are unaffected.
    """
    if platform == 'darwin' and build_hash in (b'8bf95cbd38d1','8bf95cbd38d1'):
        name = 'CYCLES_METAL_DISABLE_BINARY_ARCHIVES'
        if name not in environ:
            environ[name] = '1'
            return True
    return False


def frame_extension(folder, frames=None):
    """The first completed frame fixes the format across interruption and upgrade."""
    if frames == 1 or (folder/'000000.jpg').is_file():
        return '.jpg'
    return '.png'


def portrait_finish(folder, plan):
    """Return lip pigment coverage, or None to preserve a previous movie's shader."""
    # The studio can be upgraded while a shot is queued. Pin the shading at
    # frame zero alongside the frames, even across a photo interruption.
    if plan['frames'] > 1:
        marker = folder/'portrait-finish-v3'
        if not plan.get('renderProfile'):
            return None
        if plan['resume']:
            if not marker.is_file():
                return None
        else:
            marker.touch(mode=0o600)
    state = plan.get('state', {})
    layer = (state.get('makeupLayers') or {}).get('lips')
    if layer is None:
        # Standalone studio jobs can predate the six individual cosmetics.
        return {'coral': .58, 'berry': .66}.get(state.get('makeup'), 0.)
    return min(1., max(0., float(layer.get('amount', 0.))))


def main(folder):
    setup = time.monotonic()
    from cycles_scene import Studio
    plan=json.loads((folder/'plan.json').read_bytes())
    frames=plan['frames']
    # Keep previously rendered frames and their continuation visually matched.
    legacy=bool(frames>1 and not plan.get('renderProfile'))
    kwargs={'quality':plan['cyclesQuality']} if 'cyclesQuality' in plan else {}
    if 'controlProjectionSize' in plan:kwargs['control_projection']=plan['controlProjectionSize']
    kwargs['subject_light_scale']=plan.get('subjectLightScale',1.)
    kwargs['hair_optics_profile']=plan.get('hairOpticsProfile')
    scene=Studio(plan['width'],plan['height'],plan['samples'],plan['device'],
                 video=frames>1,legacy=legacy,lip_amount=portrait_finish(folder,plan),**kwargs)
    ext='.png' if plan.get('forcePNG') else frame_extension(folder,frames)
    if ext=='.png':
        # AgX has already mapped the scene to display RGB. Keep those values
        # lossless through the one final chroma subsampling and H.264 encode.
        image=scene.scene.render.image_settings
        image.file_format='PNG'
        image.color_mode='RGB'
        image.color_depth='8'
        image.compression=20
    resume_until=max(plan['resume'],plan.get('skipFrames',0))
    if (folder/'ray-resume.json').is_file():
        import remote_cycles
        resume_until=max(resume_until,remote_cycles.verify_ray_resume(folder,plan))
    physical=set(plan.get('rayKeyframes',plan.get('capturePhysical',{}).get('indices',[0]))) if 'capturePhysical' in plan else set()
    setup_ms=(time.monotonic()-setup)*1000
    previous=None
    for i in range(frames):
        source=folder/f'{i}.bin'
        # The parent supervises producer failure, process exit and cancellation.
        # Elapsed time alone does not mean a valid geometry packet has failed.
        while not source.exists():
            time.sleep(.12)
        dest=folder/f'{i:06d}{ext}'
        frame=plan['rayKeyframes'][i] if 'rayKeyframes' in plan else i
        proof=None
        if frame in physical:
            proof=json.loads((folder/f'{i}.physical.json').read_bytes())
            capture=plan['capturePhysical']
            row=capture['frames'][frame]
            if (proof['frame']!=frame or proof['requestId']!=capture['requestId'] or
                    any(row[k]!=proof[k] for k in ('frame','sourceFrame','clock','capturedAt','digest'))):
                raise ValueError('Cycles shutter identity mismatch')
        if i < resume_until:
            scene.apply_frame(source,i,proof=proof)
        else:
            tmp=folder/('frame'+ext)
            started=time.monotonic()
            identity=held=None
            if proof and proof['status']=='resolved' and not plan.get('controlData'):
                identity=tuple(proof[k] for k in ('requestId','digest','sourceFrame','clock','capturedAt'))
                if previous and proof['reused'] and identity==previous[0]:
                    held=previous[1:]
            controls=folder/'controls' if plan.get('controlData') else None
            scene.render(source,tmp,i,controls=controls,proof=proof,held=held)
            previous=None
            if proof:
                # Time only the actual Cycles exposure, excluding queue, replay,
                # refinement, rendering of other frames, and video encoding.
                elapsed=(time.monotonic()-started)*1000
                measured=dict(geometrySha256=proof['geometrySha256'],renderMs=elapsed,
                              workerSetupMs=setup_ms if i==resume_until else 0.,
                              rayStages=scene.frame_stats,
                              sha256=hashlib.sha256(tmp.read_bytes()).hexdigest())
                if identity:
                    previous=(identity,dest,measured['sha256'])
                marker=folder/'render.tmp'
                marker.write_text(json.dumps(measured,allow_nan=False))
                marker.replace(folder/f'{i}.render.json')
            # RGB completion is recorded only after its control data exists.
            tmp.replace(dest)
        if not plan.get('retainPackets'):
            source.unlink()
        if (folder/'yield').exists() and i<frames-1:
            break
    if plan.get('retainPackets'):
        settings=scene.scene.cycles
        receipt=dict(device=scene.device,frames=frames,resolution=[plan['width'],plan['height']],
            samples=settings.samples,quality=plan.get('cyclesQuality','video'),
            maxBounces=settings.max_bounces,glossyBounces=settings.glossy_bounces,
            diffuseBounces=settings.diffuse_bounces,transmissionBounces=settings.transmission_bounces,
            adaptiveThreshold=settings.adaptive_threshold,adaptiveMinimum=settings.adaptive_min_samples,
            subjectLightScale=scene.subject_light_scale,hairOpticsProfile=scene.hair_optics_profile,hairOpticsReceivers=scene.hair_optics_receivers,hairPigmentReceivers=scene.hair_pigment_receivers,denoise=settings.use_denoising,
            denoisePrefilter=settings.denoising_prefilter if settings.use_denoising else None)
        tmp=folder/'cycles-receipt.tmp';tmp.write_text(json.dumps(receipt));tmp.replace(folder/'cycles-receipt.json')

if __name__=='__main__':
    os.umask(0o077)
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    if sys.platform == 'darwin':
        import bpy
        if configure_metal_binary_archives(bpy.app.build_hash, sys.platform, os.environ):
            print('Cycles Metal binary archives disabled for Blender 4.5.9 issue #165111; GPU rendering retained', flush=True)
    main(Path(sys.argv[-1]))
