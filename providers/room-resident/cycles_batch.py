"""Invoked only by the local Blender process. No access to the resident API."""
from pathlib import Path
import json
import os
import sys
import time

def main(folder):
    from cycles_scene import Studio
    plan=json.loads((folder/'plan.json').read_bytes())
    frames=plan['frames']
    scene=Studio(plan['width'],plan['height'],plan['samples'],plan['device'],video=frames>1)
    for i in range(frames):
        source=folder/f'{i}.bin'
        deadline=time.monotonic()+150
        while not source.exists():
            if time.monotonic()>deadline:
                raise TimeoutError('Scene export timed out')
            time.sleep(.12)
        dest=folder/f'{i:06d}.jpg'
        if i < plan['resume']:
            scene.apply_frame(source,i)
        else:
            tmp=folder/'frame.jpg'
            scene.render(source,tmp,i)
            tmp.replace(dest)
        source.unlink()
        if (folder/'yield').exists() and i<frames-1:
            break

if __name__=='__main__':
    os.umask(0o077)
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    main(Path(sys.argv[-1]))

