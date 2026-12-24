import io,json,tempfile,unittest,zipfile
from pathlib import Path
import numpy as np
from PIL import Image
import capture_control as controls

class ControlData(unittest.TestCase):
    def test_png_roundtrip_metric_and_rgb(self):
        data=np.array([[0,1523],[23544,35000]],np.uint16)
        with Image.open(io.BytesIO(controls.png_bytes(data))) as im:
            self.assertTrue(np.array_equal(np.asarray(im),data))
        rgb=np.arange(48,dtype=np.uint8).reshape(4,4,3)
        with Image.open(io.BytesIO(controls.png_bytes(rgb))) as im:
            self.assertTrue(np.array_equal(np.asarray(im),rgb))

    def test_aligned_archive_photo_and_video(self):
        for count in (1,2):
            with self.subTest(count=count),tempfile.TemporaryDirectory() as td:
                root=Path(td);width,height=64,48
                pose={'UpperArmR':{'world':[1,2,3],'pixel':[20,12],'inFrame':True},
                      'UpperArmL':{'world':[1,2,3],'pixel':[44,12],'inFrame':True},
                      'ForearmR':{'world':[1,2,3],'pixel':[4,28],'inFrame':True},
                      'HandR':{'world':[1,2,3],'pixel':[0,50],'inFrame':False}}
                for i in range(count):
                    depth=np.full((height,width),3+i,np.float32)
                    depth[0,0]=1
                    depth[0,1]=np.inf
                    controls.write_frame(root/'frames',i,{'index':i,'camera':{'far':35},'pose':pose},depth,width,height)
                archive=controls.bundle(root/'frames',dict(width=width,height=height,frames=count,fps=24),root/'controls.zip')
                with zipfile.ZipFile(archive) as z:
                    manifest=json.loads(z.read('manifest.json'))
                    self.assertEqual(manifest['frames'],count)
                    self.assertEqual(manifest['depth']['rangeMm'],[1000,(2+count)*1000])
                    self.assertEqual(len(z.namelist()),1+4*count)
                    for i in range(count):
                        name=f'{i:06d}'
                        with Image.open(io.BytesIO(z.read(f'depth-mm/{name}.png'))) as im:
                            self.assertEqual(im.getpixel((0,0)),1000)
                            self.assertEqual(im.getpixel((1,0)),0)
                        with Image.open(io.BytesIO(z.read(f'depth/{name}.png'))) as im:
                            self.assertEqual(im.size,(width,height));self.assertEqual(im.mode,'RGB')
                            self.assertEqual(im.getpixel((0,0)),(255,255,255))
                            self.assertEqual(im.getpixel((1,0)),(0,0,0))
                        with Image.open(io.BytesIO(z.read(f'pose/{name}.png'))) as im:
                            self.assertNotEqual(im.getpixel((20,12)),(0,0,0))
                        data=json.loads(z.read(f'pose/{name}.json'))
                        self.assertEqual(data['frame'],i)
                        points=data['people'][0]['pose_keypoints_2d']
                        self.assertEqual(len(points),54)
                        self.assertEqual(points[0:3],[0,0,0])
                        self.assertEqual(points[4*3:5*3],[0,0,0])
                (root/'frames'/'000000.pose.json').unlink()
                with self.assertRaises(ValueError):controls.bundle(root/'frames',dict(width=width,height=height,frames=count,fps=24),root/'invalid.zip')
