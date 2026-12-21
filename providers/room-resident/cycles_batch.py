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


def main(folder):
    from cycles_scene import Studio
    plan=json.loads((folder/'plan.json').read_bytes())
    frames=plan['frames']
    # Keep previously rendered frames and their continuation visually matched.
    legacy=bool(frames>1 and not plan.get('renderProfile'))
    scene=Studio(plan['width'],plan['height'],plan['samples'],plan['device'],video=frames>1,legacy=legacy)
    ext=frame_extension(folder,frames)
    if ext=='.png':
        # AgX has already mapped the scene to display RGB. Keep those values
        # lossless through the one final chroma subsampling and H.264 encode.
        image=scene.scene.render.image_settings
        image.file_format='PNG'
        image.color_mode='RGB'
        image.color_depth='8'
        image.compression=20
    for i in range(frames):
        source=folder/f'{i}.bin'
        deadline=time.monotonic()+150
        while not source.exists():
            if time.monotonic()>deadline:
                raise TimeoutError('Scene export timed out')
            time.sleep(.12)
        dest=folder/f'{i:06d}{ext}'
        if i < plan['resume']:
            scene.apply_frame(source,i)
        else:
            tmp=folder/('frame'+ext)
            scene.render(source,tmp,i)
            tmp.replace(dest)
        source.unlink()
        if (folder/'yield').exists() and i<frames-1:
            break

if __name__=='__main__':
    os.umask(0o077)
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    main(Path(sys.argv[-1]))
