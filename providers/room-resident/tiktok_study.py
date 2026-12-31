"""Nightly TikTok study. Only the Android adapter can issue a handset command.

World.lock protects the authoritative SQLite connection. Android waits, model
admission and inference must all take place outside that lock. Raw pixels and
screen text live only until an item has been interpreted.
"""
from contextlib import contextmanager
import hashlib
import json
import re
import threading
import time

import resident_sleep
import tiktok_study_notes as notes

SECTIONS = ("posts", "likes", "reposts", "following")
HANDLE = re.compile(r"@[a-z0-9_][a-z0-9_.]{0,23}")
TABLES = ("tiktok_study_items", "tiktok_study_scans", "tiktok_study_profiles", "tiktok_study_cache")


class Interrupted(Exception):
    """Sleep, owner control or model priority changed."""


def initialize(db):
    for sql in (
        """CREATE TABLE IF NOT EXISTS tiktok_study_items(
            handle TEXT, section TEXT, item TEXT, note INTEGER UNIQUE, analysis TEXT,
            PRIMARY KEY(handle,section,item))""",
        """CREATE TABLE IF NOT EXISTS tiktok_study_scans(
            handle TEXT, section TEXT, status TEXT, attempted REAL, finished REAL,
            PRIMARY KEY(handle,section))""",
        """CREATE TABLE IF NOT EXISTS tiktok_study_profiles(
            handle TEXT PRIMARY KEY, overview INTEGER, revision TEXT)""",
        """CREATE TABLE IF NOT EXISTS tiktok_study_cache(
            digest TEXT PRIMARY KEY, result TEXT)""",
    ):
        db.execute(sql)


class Study:
    def __init__(self, service, night, clock=time.time):
        self.service, self.world, self.night, self.clock = service, service.world, night, clock
        self.pause_time = self.world.s.get("pauseTime")
        self.generation = self.world.sleep_generation
        self.session = self.world.device.session
        self.added = 0
        self.friends = None
        self.private = self.failures = 0
        self.last_error = None

    def check(self):
        # Also called from the inference cancellation monitor.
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

    @contextmanager
    def transaction(self):
        with self.world.lock, self.world.db:
            self.check()
            yield self.world.db
            self.check()

    def status(self, phase, **info):
        with self.world.lock:
            self.service.tiktok_study_status = dict(
                phase=phase, night=self.night["id"], added=self.added, failures=self.failures,
                friends=self.friends, private=self.private, lastError=self.last_error, **info)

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

    def retain(self, handle, section, item):
        self.check()
        analysis = notes.analyze(self.service, handle, section, item, self.check)
        with self.transaction() as db:
            ident = notes.write_fact(self.world.vault, handle, section, item, analysis, self.clock())
            db.execute("INSERT INTO tiktok_study_items VALUES(?,?,?,?,?)",
                       (handle, section, item["key"], ident, json.dumps(analysis, allow_nan=False)))
        self.added += 1

    def scan(self, browser, handle, section, position):
        import tiktok_study_android as android
        with self.transaction() as db:
            db.execute("""INSERT INTO tiktok_study_scans VALUES(?,?,'pending',?,NULL)
                          ON CONFLICT(handle,section) DO UPDATE SET
                          status='pending',attempted=excluded.attempted""", (handle, section, self.clock()))
            known = {r[0] for r in db.execute(
                "SELECT item FROM tiktok_study_items WHERE handle=? AND section=?", (handle, section))}
        before = self.failures
        status = "complete"
        try:
            self.status("browsing", friend=position, section=section, retained=len(known))
            for item in browser.items(handle, section, known):
                self.check()
                key = item["key"]
                if not isinstance(key, str) or not key.strip():
                    raise ValueError("Missing stable item key")
                if key in known:
                    continue
                self.status("analyzing", friend=position, section=section, retained=len(known))
                try:
                    self.retain(handle, section, item)
                except Interrupted:
                    raise
                except Exception as exc:
                    # A rejected model response must not hide the next item.
                    self.failed(exc)
                else:
                    known.add(key)
                self.status("browsing", friend=position, section=section, retained=len(known))
        except android.Hidden:
            status = "private"
            self.private += 1
        except Interrupted:
            raise
        except Exception as exc:
            self.failed(exc)
        if before != self.failures:
            status = "incomplete"
        with self.transaction() as db:
            db.execute("""UPDATE tiktok_study_scans SET status=?,finished=?
                          WHERE handle=? AND section=?""", (status, self.clock(), handle, section))

    @staticmethod
    def snapshot(db, handle):
        # An owner revision/archive supersedes the original model analysis.
        coverage = dict(db.execute("SELECT section,status FROM tiktok_study_scans WHERE handle=?", (handle,)))
        rows = db.execute("""SELECT i.note,i.section,i.item,i.analysis FROM tiktok_study_items i
                            JOIN vault_notes n ON n.id=i.note JOIN vault_provenance p ON p.note_id=i.note
                            WHERE i.handle=? AND n.archived=0 AND p.writer=? ORDER BY i.note""",
                          (handle, notes.WRITER)).fetchall()
        return coverage, rows

    def compact(self, handle, position):
        with self.transaction() as db:
            coverage, rows = self.snapshot(db, handle)
            previous = db.execute("SELECT overview,revision FROM tiktok_study_profiles WHERE handle=?",
                                  (handle,)).fetchone()
        if not rows or any(coverage.get(s) in (None, "pending") for s in SECTIONS):
            return
        revision = hashlib.sha256(json.dumps([coverage, [r[0] for r in rows]], sort_keys=True).encode()).hexdigest()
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

    def sweep(self, browser):
        """One verified roster. Finish interrupted sections before refreshes.

        Reopen from the visible top and skip committed identities, since ordinal
        offsets change after pinning, inserting, unliking or removing posts.
        """
        self.status("finding mutuals")
        with self.transaction() as db:
            initialize(db)
        handles = {}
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
        queue = []
        for handle, position in handles.items():
            with self.transaction() as db:
                progress = {s: (status, at) for s, status, at in db.execute(
                    "SELECT section,status,attempted FROM tiktok_study_scans WHERE handle=?", (handle,))}
            # Resume a reduction interrupted after its last observation.
            if len(progress) == len(SECTIONS) and all(st != 'pending' for st, _ in progress.values()):
                self.try_compact(handle, position)
            for index, section in enumerate(SECTIONS):
                status, last = progress.get(section, ("new", 0))
                priority = {"pending": 0, "new": 1, "incomplete": 2}.get(status, 3)
                queue.append((priority, last, position, index, handle))
        remaining = dict.fromkeys(handles, len(SECTIONS))
        for _, _, position, index, handle in sorted(queue):
            self.check()
            self.scan(browser, handle, SECTIONS[index], position)
            remaining[handle] -= 1
            if not remaining[handle]:
                self.try_compact(handle, position)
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
    if (busy or now < night["start"] or now >= night["end"] or w.s["paused"] or not w.device.live_observation() or w.device.manual or
            (w.device.ui or {}).get("device") != "play" or (w.device.ui or {}).get("physical") is not False):
        return False
    next_run = getattr(service, "tiktok_study_next", None)
    if next_run and next_run[0] == night["start"] and now < next_run[1]:
        return False

    study = Study(service, night)

    def run():
        delay = 0
        try:
            from tiktok_study_android import Browser
            count = study.sweep(Browser(service, study.check))
            # Work continuously while finding new material. On small or empty
            # rosters leave an interval for regular sleep review between polls.
            delay = 0 if study.added else (30 if count else 90)
        except Interrupted:
            study.status("interrupted")
        except Exception as exc:
            study.last_error = type(exc).__name__
            study.status("retry pending")
            delay = 30
        finally:
            with w.lock:
                service.tiktok_study_next = (night["start"], time.time() + delay)

    service.tiktok_study_worker = threading.Thread(target=run, name="tiktok-study", daemon=True)
    service.tiktok_study_worker.start()
    return True
