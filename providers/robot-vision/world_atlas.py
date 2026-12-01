"""One persistent environment with independently tracked, geometrically joined submaps.

No camera images or checkpoint copies are stored here. Checkpoints remain owned
by VisionStore. An unaligned submap never contributes invented world coordinates.
"""
import base64
import copy
from contextlib import contextmanager
import hashlib
import hmac
import secrets
import json
import logging
import sqlite3
import threading
import time
import uuid
import zlib
from pathlib import Path

import numpy as np

LOG = logging.getLogger("robot-vision.world")


def similarity(source, target):
    """Least-squares positive Sim(3); reject collinear/degenerate evidence."""
    a, b = np.asarray(source, float), np.asarray(target, float)
    if a.shape != b.shape or a.ndim != 2 or a.shape[1] != 3 or len(a) < 3:
        raise ValueError("invalid_similarity_evidence")
    if not np.isfinite(a).all() or not np.isfinite(b).all():
        raise ValueError("nonfinite_similarity_evidence")
    x, y = a - a.mean(0), b - b.mean(0)
    if np.linalg.matrix_rank(x, tol=1e-8) < 2 or np.linalg.matrix_rank(y, tol=1e-8) < 2:
        raise ValueError("degenerate_similarity_evidence")
    u, singular, vt = np.linalg.svd(y.T @ x / len(a))
    signs = np.ones(3)
    signs[-1] = np.sign(np.linalg.det(u @ vt))
    rotation = (u * signs) @ vt
    scale = float(singular @ signs / np.mean(np.sum(x*x, axis=1)))
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("invalid_similarity_scale")
    transform = np.eye(4)
    transform[:3, :3] = scale * rotation
    transform[:3, 3] = b.mean(0) - scale * rotation @ a.mean(0)
    return transform


def transform_points(transform, points):
    t = np.asarray(transform, float)
    p = np.asarray(points, float)
    return p @ t[:3, :3].T + t[:3, 3]


def fit_submap(source, target, min_inliers=20):
    """Mutual distinctive ORB matches plus robust 3D similarity verification."""
    import cv2
    if len(source) < min_inliers or len(target) < min_inliers:
        return None
    sd = np.asarray([p["des"] for p in source], np.uint8)
    td = np.asarray([p["des"] for p in target], np.uint8)
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    forward, backward = matcher.knnMatch(sd, td, k=2), matcher.knnMatch(td, sd, k=2)
    def distinctive(rows):
        return {pair[0].queryIdx: pair[0].trainIdx for pair in rows
                if len(pair) == 2 and pair[0].distance < 0.65 * pair[1].distance
                and pair[0].distance <= 48}
    f, b = distinctive(forward), distinctive(backward)
    pairs = [(i,j) for i,j in f.items() if b.get(j) == i]
    if len(pairs) < min_inliers:
        return None
    a = np.asarray([source[i]["xyz"] for i,j in pairs], float)
    z = np.asarray([target[j]["xyz"] for i,j in pairs], float)
    extent = float(np.linalg.norm(np.percentile(z,95,axis=0)-np.percentile(z,5,axis=0)))
    if extent < 1e-8:
        return None
    tolerance = extent * 0.02
    rng = np.random.default_rng(731)
    best = None
    for _ in range(512):
        try:
            ix = rng.choice(len(pairs),3,replace=False)
            t = similarity(a[ix], z[ix])
        except ValueError:
            continue
        mask = np.linalg.norm(transform_points(t,a)-z,axis=1) <= tolerance
        if best is None or mask.sum() > best.sum():
            best = mask
    if best is None or best.sum() < min_inliers or best.mean() < 0.7:
        return None
    try:
        t = similarity(a[best],z[best])
    except ValueError:
        return None
    errors = np.linalg.norm(transform_points(t,a)-z,axis=1)
    mask = errors <= tolerance
    if mask.sum() < min_inliers or mask.mean() < 0.7:
        return None
    # Do not accept a match supported by a single coincidental image.
    source_kfs, target_kfs = set(), set()
    for accepted,(i,j) in zip(mask,pairs):
        if accepted:
            source_kfs.update(source[i].get("keyframes",[]))
            target_kfs.update(target[j].get("keyframes",[]))
    if len(source_kfs) < 3 or len(target_kfs) < 3:
        return None
    return {"T_target_source":t.tolist(), "inliers":int(mask.sum()),
            "matches":len(pairs), "inlier_fraction":float(mask.mean()),
            "rms":float(np.sqrt(np.mean(errors[mask]**2))), "tolerance":tolerance,
            "source_keyframes":len(source_kfs), "target_keyframes":len(target_kfs),
            "method":"mutual_ORB_ratio_and_3D_Sim3_RANSAC"}


def checkpoint_landmarks(checkpoint):
    artifact = checkpoint.get("backend_artifact", {})
    if artifact.get("availability") != "available" or not artifact.get("path"):
        return []
    document = json.loads((Path(artifact["path"])/"map.json").read_text())
    result = []
    live_keyframes={str(k["id"]) for k in document["map"].get("keyframes",[]) if not k.get("_is_bad")}
    for p in document["map"].get("points",[]):
        des = p.get("des",{})
        if not isinstance(des,dict):
            continue
        if p.get("_is_bad") or des.get("type") != "npRaw" or des.get("dtype") != "uint8":
            continue
        values = np.asarray(des.get("data",[]),np.uint8).reshape(-1)
        xyz = np.asarray(p.get("pt",[]),float)
        if values.size != 32 or xyz.shape != (3,) or not np.isfinite(xyz).all():
            continue
        result.append({"id":str(p["id"]), "xyz":xyz.tolist(), "des":values.tolist(),
                       "keyframes":[str(o[0]) for o in p.get("_observations",[]) if str(o[0]) in live_keyframes]})
    return result


class WorldAtlas:
    def __init__(self, path, store):
        self.store = store
        from world_import import WorldImportQueue
        self.imports = WorldImportQueue(Path(path).parent)
        self.lock = threading.RLock()
        self._snapshot_local = threading.local()
        self.db = sqlite3.connect(str(path),check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS world(id TEXT PRIMARY KEY, root TEXT, revision INTEGER);
          CREATE TABLE IF NOT EXISTS atlas_meta(key TEXT PRIMARY KEY, value TEXT);
          CREATE TABLE IF NOT EXISTS submaps(id TEXT PRIMARY KEY, world_id TEXT, revision INTEGER,
            transform TEXT, evidence TEXT, checkpoint_id TEXT);
        """)
        row = self.db.execute("SELECT id FROM world").fetchone()
        if row is None:
            self.db.execute("INSERT INTO world VALUES(?,NULL,0)",(str(uuid.uuid4()),))
            self.db.commit()
        self.world_id = self.db.execute("SELECT id FROM world").fetchone()[0]
        self.db.execute("INSERT OR IGNORE INTO atlas_meta VALUES(\'cursor_key\',?)",(secrets.token_hex(32),))
        self.db.commit()
        self.cursor_key = self.db.execute("SELECT value FROM atlas_meta WHERE key=\'cursor_key\'").fetchone()[0].encode()
        self._landmarks = {}
        self._pair_fits = {}
        self._stop = threading.Event()
        self.thread = None
        self.error = None
        self.service = None
        self.registration_status = None

    def register(self, map_id):
        with self.lock:
            inserted=self.db.execute("INSERT OR IGNORE INTO submaps VALUES(?,?,NULL,NULL,NULL,NULL)",
                            (map_id,self.world_id)).rowcount
            if inserted:
                self.db.execute("UPDATE world SET revision=revision+1")
            self.db.commit()

    def update(self, checkpoint, *, align=True):
        mid, revision = checkpoint["map_id"],checkpoint["map_revision"]
        self.register(mid)
        with self.lock:
            row = self.db.execute("SELECT revision,checkpoint_id FROM submaps WHERE id=?",(mid,)).fetchone()
            if row[0] == revision and row[1] == checkpoint["checkpoint_id"] and mid in self._landmarks:
                return
        landmarks = checkpoint_landmarks(checkpoint)
        with self.lock:
            self._landmarks[mid] = landmarks
            self._pair_fits = {pair: fit for pair, fit in self._pair_fits.items() if mid not in pair}
            root = self.db.execute("SELECT root FROM world").fetchone()[0]
            if root is None and len(landmarks)>=3:
                self.db.execute("UPDATE world SET root=?",(mid,))
                self.db.execute("UPDATE submaps SET transform=?,evidence=? WHERE id=?",
                    (json.dumps(np.eye(4).tolist()),json.dumps({"method":"world_origin"}),mid))
            # A new local checkpoint can affect its descendants. Links on independent
            # branches remain readable and do not need to be fitted again.
            dirty = {mid}
            links = [(m, json.loads(e)) for m,e in self.db.execute(
                "SELECT id,evidence FROM submaps WHERE evidence IS NOT NULL")]
            while True:
                descendants = {m for m,e in links if e.get("reference_map_id") in dirty}
                if descendants <= dirty:
                    break
                dirty.update(descendants)
            self.db.executemany("UPDATE submaps SET transform=NULL,evidence=NULL WHERE id=? AND id != (SELECT root FROM world)",
                                [(m,) for m in dirty])
            self.db.execute("UPDATE submaps SET revision=?,checkpoint_id=? WHERE id=?",
                            (revision,checkpoint["checkpoint_id"],mid))
            self.db.execute("UPDATE world SET revision=revision+1")
            self.db.commit()
        if align:
            self.align_pending(preserve_links=True)

    def align_pending(self, preserve_links=False):
        # Native optimization can revise local coordinates after a link was fitted.
        # Refit non-root links from the current checkpoints before exposing them.
        with self.lock:
            root = self.db.execute("SELECT root FROM world").fetchone()[0]
            if root is None:
                return
            registrations = {}
            def registration(mid):
                if mid not in registrations:
                    registrations[mid] = self.registration_status(mid, self._revision(mid))
                return registrations[mid]

            connected = {root:np.eye(4)}
            evidence = {}
            if preserve_links:
                for mid, transform, saved in self.db.execute(
                        "SELECT id,transform,evidence FROM submaps WHERE transform IS NOT NULL AND id != ?",(root,)):
                    if mid in self._landmarks:
                        connected[mid] = np.asarray(json.loads(transform))
                        evidence[mid] = json.loads(saved)
            pending = set(self._landmarks)-set(connected)
            while pending:
                progress = False
                for mid in sorted(pending):
                    candidates = []
                    for reference,world_reference in connected.items():
                        source_registration = registration(mid) if self.registration_status else None
                        reference_registration = registration(reference) if self.registration_status else None
                        if (source_registration and reference_registration and
                                source_registration.get("valid") and reference_registration.get("valid") and
                                source_registration.get("frame_id") == reference_registration.get("frame_id") and
                                source_registration.get("baseline_epoch") == reference_registration.get("baseline_epoch") and
                                source_registration.get("baseline_revision") == reference_registration.get("baseline_revision")):
                            native_transform = (np.linalg.inv(np.asarray(reference_registration["T_anchor_map"])) @
                                                np.asarray(source_registration["T_anchor_map"]))
                            t = world_reference @ native_transform
                            candidates.append((source_registration.get("training_count", 30), t, reference,
                                {"method": "motion_compensated_FTM_registration",
                                 "inliers": source_registration.get("training_count", 30),
                                 "tolerance": source_registration.get("acceptance_m", 1.),
                                 "frame_id": source_registration["frame_id"],
                                 "baseline_epoch": source_registration["baseline_epoch"]}))
                        pair = (mid, reference)
                        if pair not in self._pair_fits:
                            self._pair_fits[pair] = fit_submap(self._landmarks[mid], self._landmarks[reference])
                        fit = self._pair_fits[pair]
                        if fit:
                            t = world_reference @ np.asarray(fit["T_target_source"])
                            candidates.append((fit["inliers"],t,reference,fit))
                    if not candidates:
                        continue
                    candidates.sort(key=lambda x:x[0],reverse=True)
                    _,t,reference,fit = candidates[0]
                    # Multiple world references must agree, not vote over a contradiction.
                    if any(not np.allclose(t,other[1],rtol=.05,atol=fit["tolerance"]*3)
                           for other in candidates[1:]):
                        continue
                    connected[mid] = t
                    evidence[mid] = dict(fit,reference_map_id=reference)
                    pending.remove(mid)
                    progress=True
                    break
                if not progress:
                    break
            self.db.execute("UPDATE world SET revision=revision+1")
            for mid in self._landmarks:
                t = connected.get(mid)
                self.db.execute("UPDATE submaps SET transform=?,evidence=? WHERE id=?",
                    (None if t is None else json.dumps(t.tolist()),
                     json.dumps(evidence.get(mid,{"method":"world_origin"})) if t is not None else None,mid))
            self.db.commit()

    def _revision(self, map_id):
        row = self.db.execute("SELECT revision FROM submaps WHERE id=?", (map_id,)).fetchone()
        return None if row is None else row[0]

    def _world_registration(self, root, rows):
        if self.registration_status is None:
            return {"valid": False, "status": "awaiting_motion_registration"}
        survey = None
        baseline_identity = {}
        ordered = sorted(rows, key=lambda row: row[0] != root)
        for mid, revision, raw, _, _ in ordered:
            if raw is None or revision is None:
                continue
            registration = self.registration_status(mid, revision)
            if survey is None:
                survey = registration.get("surveyed_world")
                baseline_identity = {key:registration.get(key) for key in
                                     ("frame_id", "baseline_epoch", "baseline_revision")}
            if not registration.get("valid"):
                continue
            try:
                t = np.asarray(registration["T_anchor_map"]) @ np.linalg.inv(np.asarray(json.loads(raw)))
            except (ValueError, KeyError, np.linalg.LinAlgError):
                continue
            return dict(registration, T_anchor_map=t.tolist(), map_id=self.world_id,
                        reference_map_id=mid, reference_map_revision=revision)
        result = dict(baseline_identity, valid=False, status="awaiting_world_reference_registration")
        if survey is None and getattr(self, "survey_status", None):
            survey = self.survey_status()
        if survey:
            result.update(surveyed_world=survey, floor=survey["ground_plane"])
        return result

    def status(self):
        with self.lock:
            root, revision = self.db.execute("SELECT root,revision FROM world").fetchone()
            rows = list(self.db.execute("SELECT id,revision,transform,evidence,checkpoint_id FROM submaps ORDER BY rowid"))
        registration = self._world_registration(root, rows)
        registration["map_revision"] = revision
        return {"world_id":self.world_id,"revision":revision,"root_map_id":root,
                "tof_registration":registration,
                "units":"arbitrary","scale_status":"unobserved",
                "floor_alignment":("surveyed_enu_registered" if registration.get("valid") else "surveyed_enu_unregistered")
                    if registration.get("surveyed_world") else "unmeasured",
                "surveyed_world":registration.get("surveyed_world"),
                "submaps":[{"map_id":m,"revision":r,"alignment":"unlocalized" if t is None else "aligned",
                            "T_world_map":None if t is None else json.loads(t),
                            "evidence":None if e is None else json.loads(e),"checkpoint_id":c}
                           for m,r,t,e,c in rows],
                "error":self.error,"storage":"membership_and_transforms_only",
                "unlocalized_rule":"Local geometry is retained but not placed in world coordinates."}

    @contextmanager
    def snapshot_reads(self):
        """Reuse sonar reconstruction across pages of one synchronous snapshot.

        Each thread owns its scope. Keep only the current submap's result, and
        release it on success or failure; a later snapshot always reads afresh.
        """
        previous = getattr(self._snapshot_local, "sonar", None)
        self._snapshot_local.sonar = {}
        try:
            yield
        finally:
            self._snapshot_local.sonar = previous

    def _sonar_entities_for_page(self, map_id, revision):
        cache = getattr(getattr(self, "_snapshot_local", None), "sonar", None)
        if cache is None:
            return self.sonar_entities(map_id, revision)
        key = (map_id, revision)
        if cache.get("key") != key:
            rows = self.sonar_entities(map_id, revision)
            cache.clear()
            cache.update(key=key, rows=rows)
        return cache["rows"]

    def read(self, cursor=None, limit=500):
        limit = max(1,min(500,int(limit)))
        if cursor:
            encoded, signature = cursor.rsplit(".",1)
            if not hmac.compare_digest(signature,hmac.new(self.cursor_key,encoded.encode(),hashlib.sha256).hexdigest()):
                raise ValueError("invalid_world_cursor")
            if encoded.startswith("z1."):
                payload = zlib.decompress(base64.urlsafe_b64decode(encoded[3:]))
            else:
                payload = base64.urlsafe_b64decode(encoded)
            state = json.loads(payload)
            if state["world_id"] != self.world_id:
                raise ValueError("wrong_world_cursor")
        else:
            status=self.status()
            state={"world_id":self.world_id,"revision":status["revision"],"submaps":status["submaps"],
                   "root_map_id":status["root_map_id"],"index":0,"local_cursor":None,"sonar_offset":0,"survey_after":"",
                   "tof_registration":status.get("tof_registration")}
        entities=[]
        seed=getattr(self,'survey_lidar',None)
        if seed is None:state['survey_after']=None
        if seed is not None and 'survey_after' in state and state['survey_after'] is not None:
            entities,more=seed.page(state['revision'],state['survey_after'],limit)
            state['survey_after']=entities[-1]['entity_id'] if more else None
        while state["index"] < len(state["submaps"]) and len(entities)<limit:
            item=state["submaps"][state["index"]]
            if item["T_world_map"] is None or item["revision"] is None:
                state["index"]+=1
                continue
            page = ({"entities": [], "next_cursor": None} if state["local_cursor"] == "sonar_only" else
                self.store.read_map(item["map_id"],revision=item["revision"],
                kinds=["keyframe","sparse_point","landmark"],cursor=state["local_cursor"],limit=limit-len(entities)))
            t=np.asarray(item["T_world_map"])
            local_entities = list(page["entities"])
            if not page.get("next_cursor") and getattr(self, "sonar_entities", None):
                sonar = self._sonar_entities_for_page(item["map_id"], item["revision"])
                offset = state.get("sonar_offset", 0)
                room = limit-len(entities)-len(local_entities)
                local_entities.extend(sonar[offset:offset+room])
                state["sonar_offset"] = offset+max(0,room)
                if offset+room < len(sonar):
                    page["next_cursor"] = "sonar_only"
            for entity in local_entities:
                entity=copy.deepcopy(entity)
                entity["entity_id"]=item["map_id"]+":"+entity["entity_id"]
                data=entity["data"]
                data["source_map_id"]=item["map_id"]
                if entity["kind"]=="sparse_point":
                    data["xyz"]=transform_points(t,[data["xyz"]])[0].tolist()
                elif entity["kind"] == "landmark":
                    for name in ("xyz", "position"):
                        if data.get(name) is not None:
                            data[name] = transform_points(t,[data[name]])[0].tolist()
                elif "T_map_camera" in data:
                    pose=np.asarray(data["T_map_camera"])
                    world_pose=np.eye(4)
                    scale=np.cbrt(np.linalg.det(t[:3,:3]))
                    world_pose[:3,:3]=(t[:3,:3]/scale)@pose[:3,:3]
                    world_pose[:3,3]=transform_points(t,[pose[:3,3]])[0]
                    data["T_map_camera"]=world_pose.tolist()
                    data["position"]=world_pose[:3,3].tolist()
                data["coordinate_frame"]="world_visual"
                entity.pop("bounds",None)
                entities.append(entity)
            state["local_cursor"]=page.get("next_cursor")
            if not state["local_cursor"]:
                state["index"]+=1
                state["sonar_offset"] = 0
        next_cursor=None
        if state["index"]<len(state["submaps"]) or state.get("survey_after") is not None:
            payload = json.dumps(state, separators=(",", ":")).encode()
            encoded = "z1." + base64.urlsafe_b64encode(zlib.compress(payload)).decode()
            next_cursor=encoded+"."+hmac.new(self.cursor_key,encoded.encode(),hashlib.sha256).hexdigest()
        return {"map":{"map_id":self.world_id,"revision":state["revision"],
                       "metadata":{"kind":"continuous_world_atlas","units":"arbitrary",
                                   "scale_status":"unobserved","root_map_id":state["root_map_id"],
                                   "tof_registration":state.get("tof_registration"),
                                   "surveyed_world":(state.get("tof_registration") or {}).get("surveyed_world")}},
                "entities":entities,"next_cursor":next_cursor,"submaps":state["submaps"],
                "unlocalized_submaps":[x for x in state["submaps"] if x["T_world_map"] is None]}

    def start(self, service):
        if self.thread is not None:
            return
        self.service=service
        def run():
            try:
                maps=self.store.list_maps()
                for info in sorted(maps,key=lambda m:m["created_at"]):
                    self.register(info["map_id"])
                    try:
                        cp=self.store.latest_backend_checkpoint(info["map_id"])
                        if cp.get("availability")=="available":
                            self.update(cp, align=False)
                    except Exception:
                        LOG.exception("World import unavailable for %s; preserving its stored map",info["map_id"])
                self.align_pending()
                while not self._stop.wait(1):
                    try:
                        cp=self.store.latest_backend_checkpoint(service.map_id)
                        if cp.get("availability")=="available":
                            self.update(cp)
                        self.imports.drain_one(self.store, self, service.map_id)
                        # Registration can qualify between backend checkpoints.
                        signature = None
                        if self.registration_status:
                            r = self.registration_status(service.map_id, service.revision)
                            signature = (r.get("valid"), r.get("frame_id"), r.get("baseline_epoch"),
                                         r.get("baseline_revision"), json.dumps(r.get("T_anchor_map")),
                                         json.dumps(r.get("floor", {}).get("T_floor_anchor")), r.get("status"))
                        if signature != getattr(self, "_registration_signature", None):
                            self._registration_signature = signature
                            self.align_pending()
                        service._recover_world_submap()
                        self.error=None
                    except Exception as exc:
                        self.error=type(exc).__name__+":"+str(exc)[:240]
                        LOG.exception("World recovery deferred; native map and prior checkpoints preserved")
            except Exception as exc:
                self.error=type(exc).__name__+":"+str(exc)[:240]
                LOG.exception("World bootstrap failed; native mapping preserved")
        self.thread=threading.Thread(target=run,name="world-atlas",daemon=True)
        self.thread.start()

    def close(self):
        self._stop.set()
        if self.thread:
            self.thread.join()
        with self.lock:
            self.db.close()
