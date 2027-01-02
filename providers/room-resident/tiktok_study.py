"""Nightly TikTok study. Only the Android adapter can issue a handset command.

World.lock protects the authoritative SQLite connection. Android waits, model
admission and inference must all take place outside that lock. Video pixels and
screen text live only until interpreted. Owner-requested Following profile
metadata is a separate durable source, independent of generated memories.
"""
from contextlib import contextmanager
import hashlib
import json
import re
import queue
import threading
import time

import resident_sleep
import resident_priority
import tiktok_study_notes as notes

SECTIONS = ("posts", "following", "likes", "reposts")
HANDLE = re.compile(r"@[\w.]+",re.UNICODE)
TABLES = ("tiktok_study_follow_requests", "tiktok_study_requests", "tiktok_study_items", "tiktok_study_item_identity", "tiktok_study_scans", "tiktok_study_profiles", "tiktok_study_cache", "tiktok_study_profile_sources", "tiktok_study_coverage_evidence")


class Interrupted(Exception):
    """Sleep, owner control or model priority changed."""


def initialize(db):
    for sql in (
        """CREATE TABLE IF NOT EXISTS tiktok_study_requests(
            handle TEXT PRIMARY KEY, added REAL NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS tiktok_study_follow_requests(
            handle TEXT, added REAL, operation TEXT UNIQUE, status TEXT NOT NULL,
            used INTEGER NOT NULL DEFAULT 0,
            account TEXT, observed REAL, frame INTEGER, bridge TEXT,
            PRIMARY KEY(handle,added))""",
        """CREATE TABLE IF NOT EXISTS tiktok_study_items(
            handle TEXT, section TEXT, item TEXT, note INTEGER UNIQUE, analysis TEXT,
            PRIMARY KEY(handle,section,item))""",
        """CREATE TABLE IF NOT EXISTS tiktok_study_coverage_evidence(
            handle TEXT, section TEXT, evidence TEXT NOT NULL,
            PRIMARY KEY(handle,section))""",
        """CREATE TABLE IF NOT EXISTS tiktok_study_profile_sources(
            handle TEXT, item TEXT, captured REAL, source TEXT NOT NULL,
            PRIMARY KEY(handle,item))""",
        """CREATE TABLE IF NOT EXISTS tiktok_study_item_identity(
            handle TEXT, section TEXT, item TEXT, cover BLOB, variation REAL,
            PRIMARY KEY(handle,section,item))""",
        """CREATE TRIGGER IF NOT EXISTS tiktok_study_identity_delete
            AFTER DELETE ON tiktok_study_items BEGIN
              DELETE FROM tiktok_study_item_identity WHERE handle=OLD.handle AND section=OLD.section AND item=OLD.item;
            END""",
        """CREATE TABLE IF NOT EXISTS tiktok_study_scans(
            handle TEXT, section TEXT, status TEXT, attempted REAL, finished REAL,
            PRIMARY KEY(handle,section))""",
        """CREATE TABLE IF NOT EXISTS tiktok_study_profiles(
            handle TEXT PRIMARY KEY, overview INTEGER, revision TEXT)""",
        """CREATE TABLE IF NOT EXISTS tiktok_study_cache(
            digest TEXT PRIMARY KEY, result TEXT)""",
    ):
        db.execute(sql)


def retain_profile_source(db,handle,item):
    """Retain the exact captured profile-header input, never a model summary.

    The source has its own lifetime, separate from the prepared queue and
    semantic note. Only metadata and the already cropped profile header are
    retained; no followed account's video, full screen, or audio enters it.
    """
    source={k:item[k] for k in ("key","followed","text","metadataOCR","capturedAt","studyScope") if k in item}
    if item.get("studyScope")=="profile":
        source["frames"]=item.get("frames",[])
    else:
        source["frames"]=[]
    db.execute("INSERT OR IGNORE INTO tiktok_study_profile_sources VALUES(?,?,?,?)",
               (handle,item["key"],item.get("capturedAt"),json.dumps(source,ensure_ascii=False,allow_nan=False)))


def profile_source(db,handle,key):
    row=db.execute("SELECT source FROM tiktok_study_profile_sources WHERE handle=? AND item=?",(handle,key)).fetchone()
    return json.loads(row[0]) if row else None


def follow_request(db, handle, added):
    """A newly accepted owner Add, not a discovered profile or scan flag."""
    return db.execute("""SELECT f.operation,f.status,f.used FROM tiktok_study_follow_requests f
                         JOIN tiktok_study_requests r ON r.handle=f.handle AND r.added=f.added
                         WHERE f.handle=? AND f.added=?""",(handle,added)).fetchone()


def profile_revision(coverage, note_ids):
    payload = json.dumps([coverage, list(note_ids)], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def pending_owner_requests(db,*,handle=None):
    """Active owner nominations retain study priority until verified coverage."""
    outstanding=set()
    query="SELECT handle,added FROM tiktok_study_requests"
    rows=db.execute(query+" WHERE handle=?",(handle,)) if handle is not None else db.execute(query)
    for handle,added in rows:
        scans={section:(status,finished) for section,status,finished in db.execute(
            "SELECT section,status,finished FROM tiktok_study_scans WHERE handle=?",(handle,))}
        if any(scans.get(section,(None,None))[0] not in ("complete","private","unavailable") or
               not isinstance(scans.get(section,(None,None))[1],(int,float)) or
               scans[section][1]<added for section in SECTIONS):
            outstanding.add(handle)
            continue
        # A finished browse with retained facts still needs its matching
        # durable compact overview. No facts is valid for observed empty/private.
        ids=[row[0] for row in db.execute("""SELECT i.note FROM tiktok_study_items i
                 JOIN vault_notes n ON n.id=i.note JOIN vault_provenance p ON p.note_id=i.note
                 WHERE i.handle=? AND n.archived=0 AND n.kind='fact' AND p.writer=? ORDER BY i.note""",
                 (handle,notes.WRITER))]
        if ids:
            expected=profile_revision({section:scans[section][0] for section in SECTIONS},ids)
            overview=db.execute("SELECT revision FROM tiktok_study_profiles WHERE handle=?",(handle,)).fetchone()
            if not overview or overview[0]!=expected:outstanding.add(handle)
    return outstanding


class Study:
    def __init__(self, service, night, clock=time.time):
        self.service, self.world, self.night, self.clock = service, service.world, night, clock
        self.pause_time = self.world.s.get("pauseTime")
        self.generation = self.world.sleep_generation
        self.phone_revision = getattr(self.world, "dm_navigation", 0)
        self.session = self.world.device.session
        self.manual = None
        self.queue_revision = getattr(service, "tiktok_queue_revision", 0)
        self.added = 0
        self.friends = None
        self.private = self.failures = 0
        self.last_error = None
        self.relationship_error = None
        self.section_errors={}
        self.pipeline=None

    def check_phone(self):
        # An owner inbox check changes the visible TikTok page. Reopen from
        # committed study progress on the next navigation. Ongoing inference
        # over captured material and its checkpoint can finish independently.
        with self.world.lock:
            self.check()
            if self.phone_revision != getattr(self.world, "dm_navigation", 0):
                raise Interrupted()

    def check_analysis(self):
        # A completed observation is independent of phone ownership, session,
        # and owner pause. Do not cancel a valid admitted model result merely
        # because the phone is taken over. Still respect reset/wake/priority,
        # and a genuinely removed nomination.
        w=self.world
        with w.lock:
            now=self.clock()
            if (self.service.stop.is_set() or self.generation!=w.sleep_generation
                    or self.service.model_priority.active or self.service.brain.get("imagePriority")
                    or self.service.brain.get("captionPriority")
                    or not resident_sleep.same_sleep_interval(w,self.night,now)):
                raise Interrupted()
            if self.manual and not w.db.execute(
                    "SELECT 1 FROM tiktok_study_requests WHERE handle=?",(self.manual,)).fetchone():
                raise Interrupted()

    def check(self):
        # Phone/navigation and new-work admission require current custody.
        w = self.world
        with w.lock:
            now = self.clock()
            if (self.service.stop.is_set() or w.s["paused"] or self.pause_time != w.s.get("pauseTime")
                    or self.generation != w.sleep_generation or w.device.manual
                    or self.session != w.device.session or self.service.model_priority.active
                    or self.service.brain.get("imagePriority") or self.service.brain.get("captionPriority")
                    or not resident_sleep.same_sleep_interval(w,self.night,now)):
                raise Interrupted()
            # A removed explicit request must not authorize another tap. Leave
            # independent mutual-friend discovery and owner Q&A unaffected.
            if getattr(self, "manual", None) and not w.db.execute(
                    "SELECT 1 FROM tiktok_study_requests WHERE handle=?", (self.manual,)).fetchone():
                raise Interrupted()

    def replan_if_changed(self):
        # New work may arrive during a long collection. Finish the current
        # observation, then use its checkpoint when rebuilding the queue.
        if self.queue_revision != getattr(self.service, "tiktok_queue_revision", 0):
            raise Interrupted()

    @contextmanager
    def transaction(self, *, analysis=False):
        check=self.check_analysis if analysis else self.check
        with self.world.lock, self.world.db:
            check()
            yield self.world.db
            check()

    def status(self, phase, **info):
        with self.world.lock:
            self.service.tiktok_study_status = dict(
                phase=phase, night=self.night["id"], added=self.added, failures=self.failures,
                friends=self.friends, requested=bool(self.manual), private=self.private, lastError=self.last_error, relationshipError=self.relationship_error, sectionErrors=dict(self.section_errors), **info)
            if self.pipeline is not None:
                self.service.tiktok_study_status["pipeline"]=dict(self.pipeline)

    def failed(self, exc):
        self.check()
        self.failures += 1
        # No captions, account names, model output or screenshots in errors.
        from tiktok_study_android import StudyUnavailable
        self.last_error = str(exc) if isinstance(exc, StudyUnavailable) else type(exc).__name__

    # Content-addressed Qwen reductions survive wake even mid-profile.
    def get(self, digest):
        with self.transaction() as db:
            row = db.execute("SELECT result FROM tiktok_study_cache WHERE digest=?", (digest,)).fetchone()
        return json.loads(row[0]) if row else None

    def __setitem__(self, digest, result):
        with self.transaction() as db:
            db.execute("INSERT OR REPLACE INTO tiktok_study_cache VALUES(?,?)",
                       (digest, json.dumps(result, allow_nan=False)))

    def _analysis_stage(self,stage):
        with self.world.lock:
            if self.pipeline is not None:
                self.pipeline["analysisStage"]=stage
                status=getattr(self.service,"tiktok_study_status",None)
                if isinstance(status,dict):status["pipeline"]=dict(self.pipeline)

    def retain(self, handle, section, item, identity=None):
        self.check_analysis()
        if section=="following":
            with self.transaction(analysis=True) as db:
                retain_profile_source(db,handle,item)
        captured=item.pop("_audioCapture",None)
        if captured is not None:
            self._analysis_stage("local speech")
            import tiktok_study_audio as audio
            from pathlib import Path
            item["audio"]=audio.transcribe(captured,Path.home()/".local/share/biome-room/auxiliary-speech/v1.9.6",self.check_analysis)
        self._analysis_stage("Quinn")
        analysis = notes.analyze(self.service, handle, section, item, self.check_analysis)
        self._analysis_stage("durable commit")
        with self.transaction(analysis=True) as db:
            ident = notes.write_fact(self.world.vault, handle, section, item, analysis, self.clock())
            db.execute("INSERT INTO tiktok_study_items VALUES(?,?,?,?,?)",
                       (handle, section, item["key"], ident, json.dumps(analysis, allow_nan=False)))
            if identity:
                db.execute("INSERT OR REPLACE INTO tiktok_study_item_identity VALUES(?,?,?,?,?)", (handle,section,item["key"],identity[0],identity[1]))
        self.added += 1

    def _capture_retry_source(self,browser,handle,section,exc,seen):
        """Yield a repeated failure, then resume on actual fresh custody.

        Reopen only from a positively identified native grid. There is no
        lifetime retry limit: a new matched observation/transport recovery
        or owner return is new evidence. An unchanged proof is never
        blindly dispatched again.
        """
        import tiktok_study_android as android
        if not isinstance(browser,android.Browser) or not isinstance(exc,android.StudyUnavailable):
            return False
        # A measured stale-navigation rejection is retryable only if the
        # actual native receipt proves input never started. Recover through
        # the exact profile/section route, never replay a stale coordinate.
        stale_navigation=getattr(exc,"navigation_reobserve",False)
        observed_route=getattr(exc,"route_reobserve",False)
        # A transport interruption can follow actual dispatch. Never replay
        # that operation; wait for a checked paired surface, then reopen the
        # exact requested profile via the normal navigation route.
        transport_route=str(exc)=="Android input transport interrupted"
        if stale_navigation and not getattr(exc,"before_dispatch",False):return False
        def observe():
            self.check_phone()
            try:ui,frame=browser._read(newer=True)
            except android.StudyUnavailable:return None
            if not android._eligible(ui):return None
            launchable=(transport_route and ui.get("package") not in android.PACKAGES
                        and len([p for p in ui.get("apps",()) if p in android.PACKAGES])==1)
            if ui.get("package") not in android.PACKAGES and not launchable:return None
            header=android._header(ui)
            if header not in (None,handle) and not (stale_navigation or transport_route):return None
            # A real returned mid-scroll grid does not display the full
            # account statistics that _header uses at the upper endpoint.
            # The retry only reopens the requested profile through its
            # existing exact-identity route, never accepts this grid as
            # another account or as completed coverage.
            bound=(section in android.TABS and browser._section_top(ui,section,handle) is not None)
            grid=android._active(ui,section) or (section=="posts" and android._observed_selected_grid(ui,frame))
            pending=any(k[:2]==(handle,section) for k in getattr(self.service,"tiktok_study_pending_capture",{}))
            if not (header==handle and (grid or observed_route) or bound or pending and (grid or android._movie(ui) or browser._comments_panel(ui)) or stale_navigation or transport_route):return None
            region=android._study_list_region(ui) or {}
            focus=ui.get("focusWindow") or {}
            signature=(str(exc),ui.get("package"),ui.get("view"),ui.get("surface"),
                       focus.get("windowId"),region.get("id"),section)
            return signature,ui.get("frameSequence"),ui.get("capturedAt"),ui.get("bridgeInstance")
        first=observe()
        while first is None and transport_route and self.pipeline is not None and (self.pipeline.get("analysisActive") or self.pipeline.get("queued")):
            self.check_phone()
            ready=getattr(self.service,"phone_ready",None)
            if ready is not None:ready.wait(.25)
            else:return False
            first=observe()
        if first is None:return False
        signature,sequence,stamp,bridge=first
        if signature not in seen:
            seen.add(signature);return True
        # This exact semantic failure already happened. Relinquish phone
        # custody while waiting for genuinely newer paired evidence instead
        # of either a busy retry or a permanent once-only suppression.
        with self.world.lock:
            self.service.tiktok_study_phone_owned=False
            if self.pipeline is not None:
                self.pipeline["captureStatus"]="waiting for refreshed native observation"
                status=getattr(self.service,"tiktok_study_status",None)
                if isinstance(status,dict):status["pipeline"]=dict(self.pipeline)
        if type(sequence) is not int or type(stamp) not in (int,float):return False
        while self.pipeline is not None and (self.pipeline.get("analysisActive") or self.pipeline.get("queued")):
            self.check_phone()
            # Browser._read itself waits for another paired frame and has
            # its documented transport timeout; no synthetic frame or
            # arbitrary retry count is used.
            fresh=observe()
            if fresh is None:
                ready=getattr(self.service,"phone_ready",None)
                if ready is not None:ready.wait(.25)
                else:return False
                continue
            current,new_sequence,new_stamp,new_bridge=fresh
            # New pixels alone do not prove a changed navigation state.
            # Wait for an actual new view/bridge while Quinn consumes items.
            if new_bridge!=bridge or current!=signature:
                seen.add(current)
                return True
            ready=getattr(self.service,"phone_ready",None)
            if ready is not None:ready.wait(.25)
            else:return False
        # No Quinn remains to overlap. The normal scheduler can re-admit
        # the unfinished section from its durable prepared checkpoint.
        return False

    def scan(self,browser,handle,section,position):
        return self._pipeline_profile(browser,handle,(section,),position).get(section,"incomplete")

    def _pipeline_profile(self,browser,handle,sections,position):
        """Capture the ordered profile independently of the Quinn backlog.

        The queue contains only durable private spool metadata. Native
        producer ownership is separate from model-consumer ownership.
        """
        import errno
        import tiktok_study_android as android
        import quinn_study_burst as burst
        from tiktok_study_prepared import PreparedStore
        service=self.service
        store=PreparedStore(service.data);store.cleanup()
        # Migrate exact ready source observations before either worker can
        # consume or remove their old queue payloads. Already committed
        # semantic notes are not original source and cannot be reconstructed.
        for meta in store.records(handle,"following"):
            try:captured,_=store.load(meta)
            except (OSError,ValueError):continue
            with self.transaction(analysis=True) as db:
                retain_profile_source(db,handle,captured)
        burst.clear_producer_complete(service.data)
        terminal={"complete","private","unavailable"}
        intended=tuple(sections)
        full_suffix=intended==SECTIONS[SECTIONS.index(intended[0]):]
        producer_coverage={}
        with self.world.lock:
            nomination=self.world.db.execute("SELECT added FROM tiktok_study_requests WHERE handle=?",(handle,)).fetchone()
            nomination_added=nomination[0] if nomination else None
            if full_suffix:
                prior=self.world.db.execute("SELECT section,status,finished FROM tiktok_study_scans WHERE handle=?",(handle,)).fetchall()
                producer_coverage.update({section:status for section,status,finished in prior
                    if section in SECTIONS[:SECTIONS.index(intended[0])] and status in terminal
                    and (nomination_added is None or isinstance(finished,(int,float)) and finished>=nomination_added)})
        out=queue.Queue()
        stop=threading.Event();done=threading.Event();errors=[]
        with self.world.lock:
            service.tiktok_study_pipeline_active=True
            service.tiktok_study_phone_owned=True
        self.pipeline=dict(captureActive=False,captureStatus="starting",captureError=None,captureDone=False,
                           analysisActive=False,queued=0,preparedBytes=0,
                           captureStartedAt=None,analysisStartedAt=None,overlapObserved=False)
        def update(**fields):
            with self.world.lock:
                self.pipeline.update(fields)
                self.pipeline["overlapObserved"] |= bool(self.pipeline["captureActive"] and self.pipeline["analysisActive"])
                status=getattr(service,"tiktok_study_status",None)
                if isinstance(status,dict):status["pipeline"]=dict(self.pipeline)
        def refresh_queue():
            rows=store.records(handle)
            update(queued=len(rows),preparedBytes=sum(x["bytes"] for x in rows))
        def phone_check():
            if stop.is_set():raise Interrupted()
            self.check_phone()
        def yield_phone():
            phone_check()
            with self.world.lock:
                if getattr(service,"dm_requested",False) or getattr(service,"dm_baselines",None):
                    service.dm_yield_profile=False
                    raise Interrupted()
        def prepare(item):
            from tiktok_study_prepared import prepare_media_item
            return prepare_media_item(service,item,self.check_analysis)
        def cleanup_saved(item):
            # A native creator-enabled Save is private acquisition custody,
            # not semantic memory. Only invoke after durable cache or fact
            # commit. A failed cleanup retains the exact journal and row.
            receipt=item.get("_nativeSavedReceipt")
            if receipt is None:return
            import tiktok_study_audio as audio
            try:audio.cleanup_native_saved_receipt(service,receipt,self.check_analysis)
            except Exception as exc:
                print("Room study native save cleanup deferred:",type(exc).__name__,flush=True)
        def begin(section):
            with self.transaction() as db:
                db.execute("""INSERT INTO tiktok_study_scans VALUES(?,?,'pending',?,NULL)
                          ON CONFLICT(handle,section) DO UPDATE SET status='pending',attempted=excluded.attempted""",
                           (handle,section,self.clock()))
                known={r[0] for r in db.execute("SELECT item FROM tiktok_study_items WHERE handle=? AND section=?",(handle,section))}
                identities=db.execute("""SELECT x.item,x.cover,x.variation FROM tiktok_study_item_identity x
                        JOIN tiktok_study_items i ON i.handle=x.handle AND i.section=x.section AND i.item=x.item
                        WHERE x.handle=? AND x.section=?""",(handle,section)).fetchall()
            return known,identities
        original=getattr(browser,"check",None)
        def producer():
            items=None
            try:
                if original is not None:browser.check=phone_check
                browser.defer_audio=True
                browser.capture_check=self.check_analysis
                browser.pipeline_operation=lambda operation:update(captureOperation=operation)
                for section in sections:
                    yield_phone()
                    with self.world.lock:
                        service.tiktok_active_subject=(handle,section,bool(self.manual))
                    update(captureSection=section,captureOperation="opening section")
                    known,identities=begin(section)
                    cached=store.records(handle,section)
                    for meta in cached:
                        if meta["key"] in known:
                            # An earlier durable fact already owns this item.
                            # Recover cleanup after interruption before dropping
                            # the redundant private prepared cache.
                            try:old_item,_=store.load(meta)
                            except (OSError,ValueError):pass
                            else:cleanup_saved(old_item)
                            store.remove(meta)
                    cached=store.records(handle,section)
                    if section=="following":
                        # A process interruption after source commit but
                        # before queue publication must not require another
                        # visit to the actual account.
                        queued={m["key"] for m in cached}
                        with self.transaction(analysis=True) as db:
                            archived=db.execute("SELECT item,source FROM tiktok_study_profile_sources WHERE handle=? ORDER BY captured,item",(handle,)).fetchall()
                        for key,raw in archived:
                            if key not in known and key not in queued:
                                item=json.loads(raw)
                                if item["key"]!=key:raise ValueError("Followed profile source identity mismatch")
                                store.put(handle,section,item,None)
                        cached=store.records(handle,section)
                    with self.world.lock:
                        fallback=getattr(service,"tiktok_study_ready_capture",{}).get((self.night["id"],handle,section),{})
                        fallback_rows=list(fallback.values())
                    import base64
                    identities+= [(m["key"],base64.b64decode(m["cover"],validate=True),m["variation"]) for m in cached if "cover" in m]
                    browser.cover_identities=android._CoverIdentities(identities)
                    browser.thumbnail_slots=(android._ThumbnailSlots(service.data,(self.night['id'],handle,section,nomination_added),browser.cover_identities.variation) if section in ('likes','reposts') else None)
                    phone_known=set(known)|{x["key"] for x in cached}
                    for meta in cached:out.put(("item",meta))
                    for key,item,identity in fallback_rows:
                        if key in phone_known:continue
                        ack=threading.Event()
                        out.put(("memory",(section,item,identity,ack)))
                        phone_known.add(key)
                        while not ack.wait(.2):phone_check()
                    refresh_queue()
                    coverage=store.coverage(handle,section)
                    if (coverage and coverage.get("status") in ("complete","private","unavailable")
                            and set(coverage.get("keys",()))<=phone_known):
                        producer_coverage[section]=coverage["status"]
                        out.put(("coverage",(section,coverage["status"],None)))
                        continue
                    status="complete";failure=None;seen_failures=set()
                    while True:
                        try:
                            items=(browser.items(handle,section,phone_known,requested=True) if self.manual
                                   else browser.items(handle,section,phone_known))
                            while True:
                                yield_phone()
                                with self.world.lock:service.tiktok_study_phone_owned=True
                                update(captureActive=True,captureStatus="capturing",captureStartedAt=time.time(),captureOperation="opening next observation")
                                try:item=next(items)
                                except StopIteration:break
                                finally:
                                    update(captureActive=False)
                                    with self.world.lock:service.tiktok_study_phone_owned=False
                                key=item["key"]
                                if not isinstance(key,str) or not key.strip():raise ValueError("Missing stable item key")
                                if section=="following":
                                    # The actual header metadata is complete
                                    # now, even if Quinn/queue preparation
                                    # later fails or this canonical key is known.
                                    with self.transaction(analysis=True) as db:
                                        retain_profile_source(db,handle,item)
                                if key in phone_known:continue
                                ident=(browser.thumbnail_slots or browser.cover_identities).record(key)
                                update(captureStatus="preparing",captureOperation="local preparation")
                                item=prepare(item)
                                with self.world.lock:self.check_analysis()
                                try:
                                    meta=store.put(handle,section,item,ident)
                                except OSError as exc:
                                    if exc.errno not in (errno.ENOSPC,errno.EDQUOT):raise
                                    # Real storage exhaustion, not an arbitrary queue
                                    # count. Finish this item in memory while the
                                    # consumer frees actual prepared storage.
                                    ack=threading.Event()
                                    with self.world.lock:
                                        fallback=getattr(service,"tiktok_study_ready_capture",None)
                                        if fallback is None:fallback={};service.tiktok_study_ready_capture=fallback
                                        fallback[(self.night["id"],handle,section)]={key:(key,item,ident)}
                                    update(storagePressure=True)
                                    out.put(("memory",(section,item,ident,ack)))
                                    while not ack.wait(.2):phone_check()
                                    update(storagePressure=False)
                                else:
                                    # An owner removal may race private disk
                                    # preparation; it must never recreate a removed
                                    # nomination's cache or issue another operation.
                                    try:self.check_analysis()
                                    except Interrupted:
                                        if self.manual:
                                            with self.world.lock:
                                                present=self.world.db.execute("SELECT 1 FROM tiktok_study_requests WHERE handle=?",(handle,)).fetchone()
                                            if not present:store.remove(meta)
                                        raise
                                    cleanup_saved(item)
                                    out.put(("item",meta))
                                phone_known.add(key)
                                refresh_queue()
                                self.replan_if_changed()
                                yield_phone()
                        except android.Hidden:status="private"
                        except android.Unavailable:status="unavailable"
                        except Interrupted:raise
                        except resident_priority.Yielded:
                            # Navigation's own ticket can yield during a
                            # transient priority handoff. It is not a section
                            # failure: close only that iterator, retain its
                            # durable known keys, and retry independently of
                            # the prepared consumer once actual custody permits.
                            if items is not None:items.close();items=None
                            update(captureStatus="retrying",captureError="Yielded",
                                   captureOperation="reopening after navigation yield")
                            yield_phone()
                            continue
                        except Exception as exc:
                            reason=str(exc) if isinstance(exc,android.StudyUnavailable) else type(exc).__name__
                            update(captureStatus="retrying",captureError=reason)
                            # Close the failed iterator before reobserving.
                            if items is not None:items.close();items=None
                            if self._capture_retry_source(browser,handle,section,exc,seen_failures):
                                update(captureStatus="retrying",captureOperation="reopening verified profile grid")
                                continue
                            status="incomplete";failure=exc
                            update(captureStatus="incomplete",captureError=reason)
                        finally:
                            if items is not None:items.close();items=None
                        break
                    if status in terminal:
                        evidence=getattr(browser,"section_coverage_evidence",None)
                        if evidence:
                            # Operational coverage proof survives queue drain;
                            # it is not a semantic profile memory.
                            evidence=dict(evidence,night=self.night["id"],nominationAdded=nomination_added)
                            with self.transaction(analysis=True) as db:
                                db.execute("INSERT OR REPLACE INTO tiktok_study_coverage_evidence VALUES(?,?,?)",
                                           (handle,section,json.dumps(evidence,allow_nan=False)))
                        store.set_coverage(handle,section,status,phone_known,evidence=evidence)
                        producer_coverage[section]=status
                    out.put(("coverage",(section,status,failure)))
                    if status=="incomplete":break
                else:
                    # This branch is reached only after normal completion of
                    # every intended section. A finally/captureDone signal
                    # also occurs on owner yield and is not terminal evidence.
                    if full_suffix and set(producer_coverage)==set(SECTIONS):
                        burst.publish_producer_complete(service.data,handle,self.night["id"],
                                                        nomination_added,producer_coverage)
                    update(captureStatus="complete",captureError=None)
            except Interrupted as exc:
                errors.append(exc);update(captureStatus="yielded")
            except BaseException as exc:
                errors.append(exc);update(captureStatus="failed",captureError=(str(exc) if isinstance(exc,android.StudyUnavailable) else type(exc).__name__))
            finally:
                try:
                    if items is not None:items.close()
                except BaseException as exc:errors.append(exc)
                if original is not None:browser.check=original
                browser.defer_audio=False;browser.capture_check=None;browser.pipeline_operation=None
                update(captureActive=False,captureOperation=None,captureDone=True)
                with self.world.lock:service.tiktok_study_phone_owned=False
                done.set()
        with self.world.lock:
            first_retained=self.world.db.execute("SELECT count(*) FROM tiktok_study_items WHERE handle=? AND section=?",(handle,sections[0])).fetchone()[0]
        self.status("browsing",friend=position,section=sections[0],retained=first_retained)
        worker=threading.Thread(target=producer,name="tiktok-study-capture",daemon=True);worker.start()
        outcomes={};analysis_failed=False
        try:
            while True:
                self.check()
                try:kind,record=out.get(timeout=.1)
                except queue.Empty:
                    if done.is_set():break
                    continue
                if kind=="coverage":
                    section,status,failure=record
                    if failure:
                        self.failed(failure);self.section_errors.setdefault(handle,{})[section]=self.last_error
                    if analysis_failed:continue
                    if status=="private":self.private+=1
                    with self.transaction() as db:
                        db.execute("UPDATE tiktok_study_scans SET status=?,finished=? WHERE handle=? AND section=?",
                                   (status,self.clock(),handle,section))
                    store.clear_coverage(handle,section)
                    outcomes[section]=status
                    continue
                if kind=="memory":
                    section,item,identity,ack=record;meta=None
                else:
                    meta=record;section=meta["section"];ack=None
                    if analysis_failed:continue
                    try:item,identity=store.load(meta)
                    except (OSError,ValueError) as exc:
                        self.failed(exc);self.section_errors.setdefault(handle,{})[section]=self.last_error
                        # Corrupt private prepared bytes cannot be semantic
                        # evidence; remove only that item, reobserve next sweep.
                        store.remove(meta);store.clear_coverage(handle,section)
                        analysis_failed=True;continue
                if analysis_failed:
                    if ack:
                        stop.set()
                        break
                    continue
                with self.world.lock:
                    retained=self.world.db.execute("SELECT count(*) FROM tiktok_study_items WHERE handle=? AND section=?",(handle,section)).fetchone()[0]
                import quinn_study_burst
                while True:
                    if meta is not None:
                        update(analysisStage="waiting for approved burst")
                        # A not-yet-admitted analysis owns no model runtime.
                        # Phone/owner pause may yield it with the durable
                        # prepared bytes intact.
                        def admission_check():
                            self.check()
                            self.replan_if_changed()
                            # The consumer has not acquired a model. If its
                            # independent producer has yielded or stopped at
                            # an incomplete section while the retained lease
                            # is waiting for capture coverage, release this
                            # old pipeline and reenter from durable records.
                            # Do not hold the producer behind its own queue.
                            if done.is_set() and self.pipeline.get("captureStatus") in ("yielded","failed","incomplete"):
                                mode=quinn_study_burst.owner_status(service.data)
                                if mode.get("enabled") and not mode.get("remoteReady"):
                                    if errors:raise errors[0]
                                    raise Interrupted()
                        quinn_study_burst.wait_for_ready(service.data,admission_check,True)
                    update(analysisActive=True,analysisStartedAt=time.time(),analysisSection=section)
                    self.status("analyzing",friend=position,section=section,retained=retained)
                    try:
                        with quinn_study_burst.prepared_item(service.data,handle,section,item['key'],meta is not None):
                            self.retain(handle,section,item,identity)
                    except Interrupted:raise
                    except quinn_study_burst.BurstRequalifying:
                        # No semantic commit occurred. Keep the exact durable
                        # prepared item and release this admission so the
                        # watcher can recover the approved retained lease.
                        # Producer capture and already-admitted work stay independent.
                        if meta is None:raise
                        continue
                    except Exception as exc:
                        self.failed(exc);self.section_errors.setdefault(handle,{})[section]=self.last_error
                        analysis_failed=True
                        if meta is None:
                            # Actual disk pressure and no durable record: do not
                            # keep capturing more raw material after a failed model.
                            stop.set();raise
                    else:
                        # Includes memory-only fallback: retain() returned
                        # only after the exact semantic fact committed.
                        cleanup_saved(item)
                        if meta:store.remove(meta)
                        if ack:
                            with self.world.lock:
                                fallback=getattr(service,"tiktok_study_ready_capture",{})
                                scope=(self.night["id"],handle,section)
                                rows=fallback.get(scope,{})
                                rows.pop(item["key"],None)
                                if not rows:fallback.pop(scope,None)
                            ack.set()
                    finally:update(analysisActive=False,analysisStage=None)
                    break
                refresh_queue()
                self.replan_if_changed()
                self.status("browsing",friend=position,section=section,retained=retained+(not analysis_failed))
                with self.world.lock:
                    if getattr(service,"dm_requested",False) or getattr(service,"dm_baselines",None):
                        service.dm_yield_profile=False;raise Interrupted()
            if errors:raise errors[0]
        finally:
            stop.set();worker.join()
            with self.world.lock:
                service.tiktok_study_pipeline_active=False
                service.tiktok_study_phone_owned=False
            self.pipeline=None
        return outcomes

    @staticmethod
    def snapshot(db, handle):
        # An owner revision/archive supersedes the original model analysis.
        coverage = dict(db.execute("SELECT section,status FROM tiktok_study_scans WHERE handle=?", (handle,)))
        rows = db.execute("""SELECT i.note,i.section,i.item,i.analysis FROM tiktok_study_items i
                            JOIN vault_notes n ON n.id=i.note JOIN vault_provenance p ON p.note_id=i.note
                            WHERE i.handle=? AND n.archived=0 AND n.kind='fact' AND p.writer=? ORDER BY i.note""",
                          (handle, notes.WRITER)).fetchall()
        return coverage, rows

    def compact(self, handle, position):
        with self.transaction() as db:
            coverage, rows = self.snapshot(db, handle)
            previous = db.execute("SELECT overview,revision FROM tiktok_study_profiles WHERE handle=?",
                                  (handle,)).fetchone()
        import quinn_study_burst as burst
        complete=all(coverage.get(s) in ("complete","private","unavailable") for s in SECTIONS)
        # A provisional overview must not delay recovering an incomplete
        # producer. Only compact the final, genuinely covered profile.
        if not complete or not rows:
            if not rows and complete:
                burst.producer_compaction(self.service.data,handle,self.night["id"],"complete")
            return
        revision = profile_revision(coverage, (r[0] for r in rows))
        if previous and previous[1] == revision:
            if complete:burst.producer_compaction(self.service.data,handle,self.night["id"],"complete")
            return
        if complete:burst.producer_compaction(self.service.data,handle,self.night["id"],"active")
        self.status("compacting", friend=position, retained=len(rows))
        facts = [dict(id=i, section=s, key=k, analysis=json.loads(a)) for i, s, k, a in rows]
        summary = notes.summarize(self.service, handle, facts, coverage, self.check, cache=self)
        stored=False
        with self.transaction() as db:
            if self.snapshot(db, handle) == (coverage, rows):
                ident = notes.write_overview(self.world.vault, handle, summary, facts, coverage,
                                             self.clock(), previous[0] if previous else None)
                db.execute("INSERT OR REPLACE INTO tiktok_study_profiles VALUES(?,?,?)", (handle, ident, revision))
                import tiktok_dm_memory
                tiktok_dm_memory.link_profile(db, self.world.vault, handle)
                stored=True
        if complete:burst.producer_compaction(self.service.data,handle,self.night["id"],
                                             "complete" if stored else "retry")

    def sweep(self, browser):
        """One verified roster. Finish interrupted sections before refreshes.

        Reopen from the visible top and skip committed identities, since ordinal
        offsets change after pinning, inserting, unliking or removing posts.
        """
        self.status("finding mutuals")
        with self.transaction() as db:
            initialize(db)
        handles = {}
        # An explicit, owner-selected debugging nomination is serviced
        # before optional roster traversal; ordinary mutual discovery
        # resumes automatically after verified nomination coverage and compaction.
        with self.transaction() as db:
            test_priority=bool(pending_owner_requests(db))
        if not test_priority:
            try:
                for handle in browser.friends():
                    self.check()
                    if not isinstance(handle, str) or not HANDLE.fullmatch(handle.lower()):
                        raise ValueError("Missing friend identity")
                    handles.setdefault(handle.lower(), len(handles) + 1)
            except Interrupted:
                raise
            except Exception as exc:
                self.failed(exc)
        self.friends = len(handles)
        # A requested account stays eligible even if the Friends tab is
        # empty or unavailable. Reuse a verified mutual route when possible.
        mutuals = set(handles)
        with self.transaction() as db:
            requested = [r[0] for r in db.execute(
                "SELECT handle FROM tiktok_study_requests ORDER BY added,handle")]
        for handle in requested:
            handles.setdefault(handle, len(handles) + 1)
        # Exact owner Add rows only; a scan's non-mutual 'manual' flag
        # never authorizes a relationship-changing operation.
        with self.transaction() as db:
            follow_rows=db.execute("""SELECT f.handle,f.added FROM tiktok_study_follow_requests f
                                      JOIN tiktok_study_requests r ON r.handle=f.handle AND r.added=f.added
                                      WHERE f.status NOT IN ('following','mutual') ORDER BY f.added,f.handle""").fetchall()
        explicit = set(requested)
        with self.transaction() as db:
            outstanding=pending_owner_requests(db)
        requested_order={handle:i for i,handle in enumerate(requested)}
        queue = []
        terminal = {"complete", "private", "unavailable"}
        for handle, position in handles.items():
            # A newer owner nomination queues behind the oldest unfinished
            # explicit profile. Completed profiles and optional mutual
            # refresh do not take priority over unfinished owner work.
            if outstanding and handle not in outstanding:continue
            with self.transaction() as db:
                progress = {s: (status, at) for s, status, at in db.execute(
                    "SELECT section,status,attempted FROM tiktok_study_scans WHERE handle=?", (handle,))}
            # Resume the first unresolved section; previous verified coverage
            # remains usable. Refresh a fully covered profile in the same
            # Posts, Following, Likes, Reposts order.
            first = next((i for i,s in enumerate(SECTIONS)
                          if progress.get(s,("new",0))[0] not in terminal),None)
            if first is None:
                first=0
                self.try_compact(handle, position)
            status,last=progress.get(SECTIONS[first],("new",0))
            priority={"pending":0,"new":1,"incomplete":2}.get(status,3)
            ordering=(0,requested_order[handle],position) if handle in outstanding else (1,priority,last)
            queue.append((ordering,position,handle,first))
        for _,position,handle,first in sorted(queue):
            for nominee, added in follow_rows:
                if nominee!=handle:continue
                self.replan_if_changed()
                with self.world.lock:
                    self.manual=handle
                    self.service.tiktok_active_subject=(handle,"relationship",True)
                try:
                    self.status("checking nominated relationship")
                    browser.ensure_follow(handle, added)
                except Interrupted:
                    raise
                except Exception as exc:
                    self.failed(exc)
                    self.relationship_error=self.last_error
                    with self.transaction() as db:
                        db.execute("""UPDATE tiktok_study_follow_requests
                                      SET status=CASE WHEN operation IS NULL THEN 'unavailable' ELSE 'uncertain' END
                                      WHERE handle=? AND added=?""",(handle,added))
                finally:
                    with self.world.lock:
                        self.manual=None
                        self.service.tiktok_active_subject=None
            self.replan_if_changed()
            with self.world.lock:
                self.manual = None if handle in mutuals else handle
                self.service.tiktok_active_subject = (handle, SECTIONS[first], bool(self.manual))
            try:
                self.check()
                self._pipeline_profile(browser,handle,SECTIONS[first:],position)
            finally:
                with self.world.lock:
                    self.service.tiktok_active_subject = None
                    self.manual = None
            self.try_compact(handle, position)
            # Do not move to another owner nomination until this one has
            # actual full section coverage and its compact overview.
            if handle in outstanding:
                with self.transaction() as db:
                    if handle in pending_owner_requests(db):break
        self.status("retry pending" if self.failures else "refresh scheduled")
        return len(handles)

    def try_compact(self, handle, position):
        try:
            self.compact(handle, position)
        except Interrupted:
            import quinn_study_burst as burst
            burst.producer_compaction(self.service.data,handle,self.night["id"],"retry")
            raise
        except Exception as exc:
            import quinn_study_burst as burst
            burst.producer_compaction(self.service.data,handle,self.night["id"],"retry")
            self.failed(exc)


def refresh_creator_synthesis(service, handle, check):
    """An explicit owner refresh of existing reply synthesis, not a new study.

    The normal cached reducer and overview writer own the result. Existing
    section summaries and evidence are reused without model calls, and only
    the requested creator-reply reduction is newly generated.
    """
    world=service.world
    class Cache:
        def get(self,digest):
            check()
            with world.lock:
                row=world.db.execute("SELECT result FROM tiktok_study_cache WHERE digest=?",(digest,)).fetchone()
            return json.loads(row[0]) if row else None
        def __setitem__(self,digest,result):
            check()
            with world.lock,world.db:
                world.db.execute("INSERT OR REPLACE INTO tiktok_study_cache VALUES(?,?)",(digest,json.dumps(result,allow_nan=False)))
    def without_reply(body):
        heading="\n\n"+notes.HEADINGS["responsePatterns"]+"\n"
        sections=list(notes.SECTIONS)
        next_heading="\n\n"+sections[sections.index("posts")+1].title()+" · "
        # Match only the assembled response block, including any natural
        # paragraph breaks in its new model prose.
        prefix,sep,remainder=body.partition(heading)
        if not sep:return body
        _,sep,suffix=remainder.partition(next_heading)
        if not sep:return body
        return prefix+heading+next_heading+suffix
    check()
    with world.lock:
        coverage,rows=Study.snapshot(world.db,handle)
        prior=world.db.execute("SELECT overview,revision FROM tiktok_study_profiles WHERE handle=?",(handle,)).fetchone()
        if not prior or not rows or any(coverage.get(s) not in ("complete","private","unavailable") for s in SECTIONS):
            raise ValueError("A completed profile overview is required")
        revision=profile_revision(coverage,(r[0] for r in rows))
        if prior[1]!=revision:raise ValueError("Profile observations changed; the existing overview is not current")
        before=world.db.execute("""SELECT n.body FROM vault_notes n JOIN vault_provenance p ON p.note_id=n.id
                                  WHERE n.id=? AND n.archived=0 AND n.kind='person' AND p.writer=?""",(prior[0],notes.WRITER)).fetchone()
        if not before:raise ValueError("The existing generated overview is unavailable")
        links={x[0] for x in world.db.execute("SELECT dst FROM vault_links WHERE src=?",(prior[0],))}
    facts=[dict(id=i,section=s,key=k,analysis=json.loads(a)) for i,s,k,a in rows]
    if not any(f["section"]=="posts" and notes._reply_evidence(f["analysis"]) for f in facts):
        raise ValueError("There are no retained creator replies to synthesize")
    summary=notes.summarize(service,handle,facts,coverage,check,cache=Cache(),reuse_other=True,lane="tiktok-question")
    check()
    with world.lock,world.db:
        if Study.snapshot(world.db,handle)!=(coverage,rows) or world.db.execute("SELECT overview,revision FROM tiktok_study_profiles WHERE handle=?",(handle,)).fetchone()!=prior:
            raise ValueError("Profile changed while synthesis was running")
        if world.db.execute("SELECT body FROM vault_notes WHERE id=?",(prior[0],)).fetchone()!=before:
            raise ValueError("Overview edited while synthesis was running")
        ident=notes.write_overview(world.vault,handle,summary,facts,coverage,time.time(),prior[0])
        result=world.db.execute("SELECT body FROM vault_notes WHERE id=?",(ident,)).fetchone()[0]
        after_links={x[0] for x in world.db.execute("SELECT dst FROM vault_links WHERE src=?",(ident,))}
        if ident!=prior[0] or without_reply(result)!=without_reply(before[0]) or after_links!=links:
            raise ValueError("Scoped synthesis would change an unrelated overview section or evidence links")
        world.db.execute("INSERT OR REPLACE INTO tiktok_study_profiles VALUES(?,?,?)",(handle,ident,revision))
    return dict(overview=ident,revision=revision,creatorReplySources=summary.get("posts",{}).get("responsePatterns",{}).get("sources",[]))


def admit(service, night, now, busy):
    """Called by brain.loop under the world lock, after owner priority checks."""
    w = service.world
    worker = getattr(service, "tiktok_study_worker", None)
    if worker and worker.is_alive():
        return True
    dm_queued=(getattr(service,"dm_requested",False) or getattr(service,"dm_baselines",None)) and not getattr(service,"dm_yield_profile",False)
    if (busy or getattr(w, "dm_active", False) or dm_queued or now < night["start"] or now >= night["end"] or w.s["paused"] or not w.device.live_observation() or w.device.manual or
            ((w.device.ui or {}).get("device"),(w.device.ui or {}).get("physical")) not in (("play",False),("physical",True))):
        return False
    next_run = getattr(service, "tiktok_study_next", None)
    if next_run and next_run[0] == night["start"] and now < next_run[1]:
        return False

    study = Study(service, night)

    def run():
        delay = 0
        try:
            from tiktok_study_android import Browser
            count = study.sweep(Browser(service, study.check_phone))
            # Work continuously while finding new material. On small or empty
            # rosters leave an interval for regular sleep review between polls.
            delay = 0
        except Interrupted:
            study.status("interrupted")
        except Exception as exc:
            study.last_error = type(exc).__name__
            study.status("retry pending")
            delay = 0
        finally:
            with w.lock:
                if study.queue_revision == getattr(service, "tiktok_queue_revision", 0):
                    service.tiktok_study_next = (night["start"], time.time() + delay)

    service.tiktok_study_worker = threading.Thread(target=run, name="tiktok-study", daemon=True)
    service.tiktok_study_worker.start()
    return True
