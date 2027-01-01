"""Nightly TikTok study. Only the Android adapter can issue a handset command.

World.lock protects the authoritative SQLite connection. Android waits, model
admission and inference must all take place outside that lock. Raw pixels and
screen text live only until an item has been interpreted.
"""
from contextlib import contextmanager
import hashlib
import json
import re
import queue
import threading
import time

import resident_sleep
import tiktok_study_notes as notes

SECTIONS = ("posts", "likes", "reposts", "following")
HANDLE = re.compile(r"@[\w.]+",re.UNICODE)
TABLES = ("tiktok_study_follow_requests", "tiktok_study_requests", "tiktok_study_items", "tiktok_study_item_identity", "tiktok_study_scans", "tiktok_study_profiles", "tiktok_study_cache")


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


def follow_request(db, handle, added):
    """A newly accepted owner Add, not a discovered profile or scan flag."""
    return db.execute("""SELECT f.operation,f.status,f.used FROM tiktok_study_follow_requests f
                         JOIN tiktok_study_requests r ON r.handle=f.handle AND r.added=f.added
                         WHERE f.handle=? AND f.added=?""",(handle,added)).fetchone()


def profile_revision(coverage, note_ids):
    payload = json.dumps([coverage, list(note_ids)], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def pending_owner_requests(db):
    """Active owner nominations retain study priority until verified coverage."""
    outstanding=set()
    for handle,added in db.execute("SELECT handle,added FROM tiktok_study_requests"):
        scans={section:(status,finished) for section,status,finished in db.execute(
            "SELECT section,status,finished FROM tiktok_study_scans WHERE handle=?",(handle,))}
        if any(scans.get(section,(None,None))[0] not in ("complete","private") or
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
                    or self.service.brain.get("captionPriority") or not self.night["start"]<=now<self.night["end"]
                    or not resident_sleep.asleep(w,now) or resident_sleep.window(w,now)!=self.night):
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
                    or not self.night["start"] <= now < self.night["end"]
                    or not resident_sleep.asleep(w, now) or resident_sleep.window(w, now) != self.night):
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

    def scan(self, browser, handle, section, position):
        import tiktok_study_android as android
        with self.transaction() as db:
            db.execute("""INSERT INTO tiktok_study_scans VALUES(?,?,'pending',?,NULL)
                          ON CONFLICT(handle,section) DO UPDATE SET
                          status='pending',attempted=excluded.attempted""", (handle, section, self.clock()))
            known = {r[0] for r in db.execute(
                "SELECT item FROM tiktok_study_items WHERE handle=? AND section=?", (handle, section))}
            identities=db.execute("""SELECT x.item,x.cover,x.variation FROM tiktok_study_item_identity x
                                      JOIN tiktok_study_items i ON i.handle=x.handle AND i.section=x.section AND i.item=x.item
                                      WHERE x.handle=? AND x.section=?""",(handle,section)).fetchall()
        browser.cover_identities=android._CoverIdentities(identities)
        before = self.failures
        status = "complete"
        self.section_errors.setdefault(handle,{}).pop(section,None)
        try:
            self._pipeline_scan(browser,handle,section,position,known)

        except android.Hidden:
            status = "private"
            self.private += 1
        except Interrupted:
            raise
        except Exception as exc:
            self.failed(exc)
            self.section_errors.setdefault(handle,{})[section]=self.last_error
        with self.world.lock:
            if getattr(self.service,"dm_requested",False) or getattr(self.service,"dm_baselines",None):
                self.service.dm_yield_profile=False
        if before != self.failures:
            status = "incomplete"
        with self.transaction() as db:
            db.execute("""UPDATE tiktok_study_scans SET status=?,finished=?
                          WHERE handle=? AND section=?""", (status, self.clock(), handle, section))
        return status

    def _pipeline_scan(self,browser,handle,section,position,known):
        """One Android producer and one ordered analysis consumer.

        The only lookahead is the next clip requested by the owner. Raw
        observations are process-local; a process restart reopens from the
        durable committed identities, never fabricates an observation.
        """
        service=self.service
        scope=(self.night["id"],handle,section)
        with self.world.lock:
            ready=getattr(service,"tiktok_study_ready_capture",None)
            if ready is None:
                ready={};service.tiktok_study_ready_capture=ready
            for old in list(ready):
                if old[0]!=self.night["id"]:ready.pop(old,None)
            saved=ready.setdefault(scope,{})
            for key in known:saved.pop(key,None)
            resume=list(saved.values())
        phone_known=set(known)|set(saved)
        out=queue.Queue()
        permission=threading.Semaphore(1)
        stop=threading.Event();done=threading.Event();errors=[]
        with self.world.lock:
            service.tiktok_study_pipeline_active=True
            service.tiktok_study_phone_owned=True
        self.pipeline=dict(captureActive=False,analysisActive=False,queued=0,
                           captureStartedAt=None,analysisStartedAt=None,overlapObserved=False)
        def update(**fields):
            with self.world.lock:
                self.pipeline.update(fields)
                self.pipeline["overlapObserved"] |= bool(self.pipeline["captureActive"] and self.pipeline["analysisActive"])
                status=getattr(service,"tiktok_study_status",None)
                if isinstance(status,dict):status["pipeline"]=dict(self.pipeline)
        def phone_check():
            if stop.is_set():raise Interrupted()
            self.check_phone()
        original=getattr(browser,"check",None)
        def yield_phone():
            phone_check()
            with self.world.lock:
                if getattr(service,"dm_requested",False) or getattr(service,"dm_baselines",None):
                    service.dm_yield_profile=False
                    raise Interrupted()
        def slot():
            while not permission.acquire(timeout=.1):yield_phone()
            yield_phone()
        def enqueue(record):
            out.put(record)
            update(queued=out.qsize())
        def producer():
            items=None
            try:
                if original is not None:browser.check=phone_check
                browser.defer_audio=True
                browser.capture_check=self.check_analysis
                browser.pipeline_operation=lambda operation:update(captureOperation=operation)
                # A completed queued capture is valid even if the phone was
                # temporarily in owner custody. Resume its exact item first.
                for record in resume:
                    slot();enqueue(record)
                items=(browser.items(handle,section,phone_known,requested=True) if self.manual
                       else browser.items(handle,section,phone_known))
                while True:
                    slot()
                    update(captureActive=True,captureStartedAt=time.time(),captureOperation="opening next observation")
                    try:item=next(items)
                    except StopIteration:
                        permission.release();break
                    finally:update(captureActive=False)
                    key=item["key"]
                    if not isinstance(key,str) or not key.strip():raise ValueError("Missing stable item key")
                    if key in phone_known:
                        permission.release();continue
                    record=(key,item,browser.cover_identities.record(key))
                    # Publish completed evidence before checking further
                    # navigation. Only this producer accesses Browser.
                    with self.world.lock:
                        self.check_analysis()
                        saved[key]=record
                    phone_known.add(key)
                    enqueue(record)
                    self.replan_if_changed()
                    with self.world.lock:
                        if getattr(service,"dm_requested",False) or getattr(service,"dm_baselines",None):
                            service.dm_yield_profile=False
                            raise Interrupted()
            except BaseException as exc:errors.append(exc)
            finally:
                try:
                    if items is not None:items.close()
                except BaseException as exc:errors.append(exc)
                if original is not None:browser.check=original
                browser.defer_audio=False
                browser.capture_check=None
                browser.pipeline_operation=None
                update(captureActive=False)
                with self.world.lock:service.tiktok_study_phone_owned=False
                done.set()
        self.status("browsing",friend=position,section=section,retained=len(known))
        worker=threading.Thread(target=producer,name="tiktok-study-capture",daemon=True)
        worker.start()
        try:
            while True:
                # No new model work after a takeover; an already admitted
                # analysis below has its own independent validity check.
                self.check()
                try:record=out.get(timeout=.1)
                except queue.Empty:
                    if done.is_set():break
                    continue
                permission.release()
                key,item,identity=record
                update(queued=out.qsize(),analysisActive=True,analysisStartedAt=time.time())
                self.status("analyzing",friend=position,section=section,retained=len(known))
                try:
                    self.retain(handle,section,item,identity)
                except Interrupted:raise
                except Exception as exc:
                    # Keep this capture and the single lookahead for an
                    # exact retry; never pile up unbounded raw observations.
                    self.failed(exc)
                    self.section_errors.setdefault(handle,{})[section]=self.last_error
                    return
                else:
                    known.add(key)
                    with self.world.lock:saved.pop(key,None)
                finally:update(analysisActive=False,analysisStage=None)
                self.replan_if_changed()
                self.status("browsing",friend=position,section=section,retained=len(known))
                with self.world.lock:
                    if getattr(service,"dm_requested",False) or getattr(service,"dm_baselines",None):
                        service.dm_yield_profile=False;raise Interrupted()
            if errors:raise errors[0]
        finally:
            stop.set()
            # A producer may be waiting for permission, a matched observation
            # or a native receipt. Its cancellation check owns that exit.
            worker.join()
            with self.world.lock:
                if not saved:ready.pop(scope,None)
                service.tiktok_study_pipeline_active=False
                service.tiktok_study_phone_owned=False
            self.pipeline=None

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
        if not rows or any(coverage.get(s) in (None, "pending") for s in SECTIONS):
            return
        revision = profile_revision(coverage, (r[0] for r in rows))
        if previous and previous[1] == revision:
            return
        self.status("compacting", friend=position, retained=len(rows))
        facts = [dict(id=i, section=s, key=k, analysis=json.loads(a)) for i, s, k, a in rows]
        summary = notes.summarize(self.service, handle, facts, coverage, self.check, cache=self)
        with self.transaction() as db:
            if self.snapshot(db, handle) != (coverage, rows):
                return  # Owner edited a source during inference.
            ident = notes.write_overview(self.world.vault, handle, summary, facts, coverage,
                                         self.clock(), previous[0] if previous else None)
            db.execute("INSERT OR REPLACE INTO tiktok_study_profiles VALUES(?,?,?)", (handle, ident, revision))
            import tiktok_dm_memory
            tiktok_dm_memory.link_profile(db, self.world.vault, handle)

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
        terminal = {"complete", "private"}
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
            # Posts, Likes, Reposts, Following order.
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
            for section in SECTIONS[first:]:
                self.replan_if_changed()
                with self.world.lock:
                    self.manual = None if handle in mutuals else handle
                    self.service.tiktok_active_subject = (handle, section, bool(self.manual))
                try:
                    self.check()
                    outcome=self.scan(browser, handle, section, position)
                finally:
                    with self.world.lock:
                        self.service.tiktok_active_subject = None
                        self.manual = None
                # A failed navigation or incomplete list is not coverage.
                # Keep existing later notes, but never bypass this section.
                if outcome not in terminal:
                    break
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
            raise
        except Exception as exc:
            self.failed(exc)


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
