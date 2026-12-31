"""Subpixel drift in 2D guides must not veto an otherwise identical exposure."""
import base64
from copy import deepcopy
import io
import json
import struct
import unittest

from PIL import Image
import camera_roll as roll
import capture_proof as proof
import capture_refinement as scenes
import test_owner_capture_queue as queue
import view_capture as views


class ProjectionAlignment(unittest.TestCase):
    def setUp(self):
        owner=queue.DurableOwnerQueue()
        self.addCleanup(owner.doCleanups)
        owner.setUp()
        self.data,self.w=owner.data,owner.w
        self.size=(1080,1920)
        req=owner.req(1)
        req.update(width=self.size[0],height=self.size[1])
        req['view']['aspect']=self.size[0]/self.size[1]
        key=self.key=req['id']
        with self.w.db:
            views.request(self.w.db,req,retained_required=True)
        record,doc=scenes.bind_retained(self.w,self.data,req,owner.source,return_document=True)
        stamp=dict(version=1,requestId=key,status='resolved',frame=0,sourceFrame=0,
                   clock=record['clock'],capturedAt=record['capturedAt'],digest=record['digest'],
                   contact=dict(status='resolved'),material=dict(status='resolved'),refinementMs=1)
        self.plan=dict(kind='photo',frames=1,lens=req['lens'],state=doc['state'],
                       captureCamera=doc['camera'],portraitDigest=record['portraitDigest'])
        self.plan['capturePhysical']=scenes.manifest(self.w.db,key,views.status(self.w.db,key)['admittedAt'],self.plan)
        self.ray=dict(index=0,meshes=[dict(id=0)],camera=doc['camera'],refinement=stamp,
                      pose={'Head':dict(world=[.2,0,-2],pixel=[540.,960.],inFrame=True,distanceMetres=2.)})
        self.raster=dict(camera=deepcopy(doc['camera']),clock=record['clock'],pose=deepcopy(self.ray['pose']))
        self.raster['pose']['Head']['pixel']=[539.5,960.125]
        self.work=roll.gallery(self.data)/'.frames'/key
        self.work.mkdir(parents=True)
        self.path=self.work/'0.bin'

    def packet(self):
        head=json.dumps(self.ray,allow_nan=False).encode()
        return struct.pack('<I',len(head))+head+b'fixture-mesh'

    def admit(self):
        self.path.write_bytes(self.packet())
        proof.admit(self.plan,proof.schedule(self.plan),self.path,0,0,self.raster)

    def encoded(self,fmt,color):
        stream=io.BytesIO()
        Image.new('RGB',self.size,color).save(stream,fmt)
        return base64.b64encode(stream.getvalue()).decode()

    def test_full_size_accepted_still_keeps_original_ray_packet_and_queues_render(self):
        self.admit()
        receipt=views.accept(self.w,self.data,dict(id=self.key,physical=True,
            portraitDigest=self.plan['portraitDigest'],geometry=self.raster,
            jpeg=self.encoded('JPEG','teal'),depth=self.encoded('PNG',(7,208,0))),
            retained_preparation=dict(retainedPreparation=dict(resolved=True)))
        self.assertEqual(receipt['status'],'ready')
        self.assertTrue(receipt['renderQueued'])
        self.assertEqual(self.path.read_bytes(),self.packet())
        self.assertEqual(roll.items(self.w.db,self.key)['status'],'queued')

    def test_legacy_pair_accepts_only_the_same_projection_within_half_a_pixel(self):
        key='b'*32
        req=dict(id=key,lens='room',width=self.size[0],height=self.size[1],
                 view=dict(yaw=0,pitch=0,zoom=1,aspect=self.size[0]/self.size[1]))
        with self.w.db:views.request(self.w.db,req)
        del self.ray['refinement']
        views.save_packet(self.w,self.data,key,self.packet())
        spec=dict(id=key,geometry=self.raster,jpeg=self.encoded('JPEG','teal'),
                  depth=self.encoded('PNG',(7,208,0)))
        self.raster['pose']['Head']['pixel']=[545,960]
        with self.assertRaisesRegex(ValueError,'geometry do not match'):
            views.accept(self.w,self.data,spec)
        self.raster['pose']['Head']['pixel']=[540.25,960]
        self.assertTrue(views.accept(self.w,self.data,spec)['renderQueued'])

    def test_rejects_changed_3d_or_out_of_tolerance_projection(self):
        original=deepcopy(self.raster)
        for field,value in [('pixel',[540.50001,960]),('pixel',[541,960]),
                            ('pixel',[float('nan'),960]),('pixel',[540]),
                            ('world',[.2,0,-2.000001]),('distanceMetres',2.000001),('inFrame',False)]:
            with self.subTest(field=field,value=value),self.assertRaisesRegex(ValueError,'pose'):
                self.raster=deepcopy(original)
                self.raster['pose']['Head'][field]=value
                self.admit()
        self.raster=deepcopy(original)
        self.raster['pose']['Extra']=self.raster['pose']['Head']
        with self.assertRaisesRegex(ValueError,'pose'):self.admit()
        del self.raster['pose']['Extra']
        del self.raster['pose']['Head']['world']
        del self.ray['pose']['Head']['world']
        with self.assertRaisesRegex(ValueError,'pose'):self.admit()

    def test_camera_identity_material_and_geometry_remain_strict(self):
        self.raster['camera']['matrix'][12]+=.000001
        with self.assertRaisesRegex(ValueError,'camera'):self.admit()
        self.raster['camera']=deepcopy(self.ray['camera'])
        valid=deepcopy(self.ray['refinement'])
        for field,value in [('requestId','f'*32),('clock',11.99999),('digest','a'*64),
                            ('material',dict(status='unresolved')),('contact',dict(status='unresolved'))]:
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,'physical'):
                self.ray['refinement']={**valid,field:value}
                self.admit()
        self.ray['refinement']=valid
        self.admit()
        self.path.write_bytes(self.packet()+b'changed')
        with self.assertRaisesRegex(ValueError,'geometry changed'):
            proof.admit(self.plan,proof.schedule(self.plan),self.path,0,0,self.raster)
