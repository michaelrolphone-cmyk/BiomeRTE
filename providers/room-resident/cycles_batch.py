"""Invoked only by the local Blender process. No access to the resident API."""
from pathlib import Path
import json
import os
import sys
import time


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
    from cycles_scene import Studio
    plan=json.loads((folder/'plan.json').read_bytes())
    frames=plan['frames']
    # Keep previously rendered frames and their continuation visually matched.
    legacy=bool(frames>1 and not plan.get('renderProfile'))
    kwargs={'quality':plan['cyclesQuality']} if 'cyclesQuality' in plan else {}
    if 'controlProjectionSize' in plan:kwargs['control_projection']=plan['controlProjectionSize']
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
    for i in range(frames):
        source=folder/f'{i}.bin'
        # The parent supervises producer failure, process exit and cancellation.
        # Elapsed time alone does not mean a valid geometry packet has failed.
        while not source.exists():
            time.sleep(.12)
        dest=folder/f'{i:06d}{ext}'
        if i < resume_until:
            scene.apply_frame(source,i)
        else:
            tmp=folder/('frame'+ext)
            if plan.get('controlData'):
                scene.render(source,tmp,i,controls=folder/'controls')
            else:
                scene.render(source,tmp,i)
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
            denoise=settings.use_denoising,
            denoisePrefilter=settings.denoising_prefilter if settings.use_denoising else None)
        tmp=folder/'cycles-receipt.tmp';tmp.write_text(json.dumps(receipt));tmp.replace(folder/'cycles-receipt.json')

if __name__=='__main__':
    os.umask(0o077)
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    main(Path(sys.argv[-1]))
