"""Conservative mesh patches from registered, adjacent range zones.

This is a derived visualization of an existing room frame. It never estimates a
registration, fills missing zones, or changes RangeWorld. Large observed depth
discontinuities are rejected; sub-zone or small unobserved edges remain unknown.
"""
import math
import hashlib

import numpy as np


class ScanSurfaceMesh:
    def __init__(self, frame_id, epoch, *, weld_m=.02, max_edge_m=.8, max_faces=100000):
        if not frame_id or not epoch or min(weld_m,max_edge_m,max_faces) <= 0:
            raise ValueError("invalid_mesh_configuration")
        self.frame_id,self.epoch = frame_id,epoch
        self.weld_m,self.max_edge_m,self.max_faces = weld_m,max_edge_m,max_faces
        self.vertices,self.faces,self.sources = {},{},set()
        self.source_revisions,self.exposures = {},{}
        self.winding = {}

    def add(self, *, points, depths, valid, peer_mask, registration, exposure_id):
        if (registration.get("frame_id"),registration.get("epoch")) != (self.frame_id,self.epoch):
            raise ValueError("mesh_frame_or_epoch_mismatch")
        if (registration.get("status") != "qualified" or not registration.get("source_id") or
                not registration.get("revision") or not exposure_id):
            raise ValueError("mesh_requires_registered_source")
        p,z,v,m = np.asarray(points,float),np.asarray(depths,float),np.asarray(valid,bool),np.asarray(peer_mask,bool)
        side = math.isqrt(len(p))
        if (side not in (4,8) or p.shape != (side*side,3) or z.shape != (side*side,) or
                v.shape != z.shape or m.shape != v.shape or
                not np.isfinite(p[v]).all() or not np.isfinite(z[v]).all() or np.any(z[v]<=0)):
            raise ValueError("invalid_zone_mesh")
        accepted = v & ~m
        source = registration["source_id"]
        revision = registration["revision"]
        if source in self.source_revisions and self.source_revisions[source] != revision:
            raise ValueError("mesh_source_revision_changed_rebuild_required")
        identity = (source,str(exposure_id))
        fingerprint = hashlib.sha256(p.tobytes()+z.tobytes()+v.tobytes()+m.tobytes()).hexdigest()
        if identity in self.exposures:
            if self.exposures[identity] != fingerprint:
                raise ValueError("mesh_exposure_reconstruction_changed")
            return dict(new_faces=0,faces=len(self.faces),vertices=len(self.vertices),duplicate=True)
        # A mesh is a bounded derived snapshot. Rebuild from a newer native
        # revision rather than accumulating an unbounded acquisition history.
        if len(self.exposures) >= 4096:
            raise ValueError("mesh_snapshot_capacity_rebuild_required")
        self.source_revisions[source] = revision
        self.exposures[identity] = fingerprint
        count = 0
        for r in range(side-1):
            for c in range(side-1):
                a = r*side+c
                for tri in ((a,a+1,a+side),(a+1,a+side+1,a+side)):
                    ids = list(tri)
                    if not accepted[ids].all():
                        continue
                    pts,depth = p[ids],z[ids]
                    edges = np.linalg.norm(pts-np.roll(pts,1,axis=0),axis=1)
                    # Adjacent samples must belong to a locally continuous patch.
                    # This is deliberately open at door edges and missing pixels.
                    if (max(edges)>self.max_edge_m or np.ptp(depth)>.12+.18*min(depth) or
                            np.linalg.norm(np.cross(pts[1]-pts[0],pts[2]-pts[0]))<1e-8):
                        continue
                    keys = tuple(tuple(np.rint(pt/self.weld_m).astype(int)) for pt in pts)
                    if len(set(keys)) != 3:
                        continue
                    face = tuple(sorted(keys))
                    if face not in self.faces and len(self.faces) >= self.max_faces:
                        continue
                    if face not in self.faces:
                        self.faces[face] = set()
                        self.winding[face] = (keys[0],keys[2],keys[1])
                        count += 1
                    self.faces[face].add(source)
                    for key,point in zip(keys,pts):
                        self.vertices.setdefault(key,point.tolist())
        self.sources.add(source)
        return dict(new_faces=count,faces=len(self.faces),vertices=len(self.vertices))

    def export(self):
        keys = sorted(self.vertices)
        index = {key:i for i,key in enumerate(keys)}
        faces = sorted(self.faces)
        return dict(schema="rover.scan-surface-mesh/1",frame_id=self.frame_id,epoch=self.epoch,
                    vertices=[self.vertices[k] for k in keys],
                    faces=[[index[k] for k in self.winding[face]] for face in faces],
                    face_sources=[sorted(self.faces[f]) for f in faces],
                    sources=sorted(self.sources),source_revisions=self.source_revisions.copy(),watertight=False,
                    missing_data_policy="leave_open",changes_native_maps=False)
