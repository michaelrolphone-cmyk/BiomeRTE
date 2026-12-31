"""Owner-selected, awake-only TikTok conversations, driven by the paired handset.

The regular shortcuts thread watches the current UI even when Quinn has only one
inference slot. Android and inference waits never hold the world lock. The
dispatch callback alone consumes a reply, immediately before native handoff.
"""
import threading
import time

import resident_sleep
import tiktok_dm_memory as memory


# The phone does not always show a badge (e.g. when another app is in front).
# A badge or an explicit refresh bypasses this background polling interval.
INBOX_INTERVAL = 60.0


class Interrupted(Exception):
    pass


def _initialize(service):
    if not hasattr(service, "dm_enabled"):
        db = service.world.db
        memory.initialize(db)
        service.dm_enabled = any(row["enabled"] for row in memory.conversations(db))
        service.dm_requested = False
        service.dm_revision = 0
        service.dm_due = 0
        service.dm_status = {"phase": "Ready"}
        service.dm_alert = False


def handle(service, data):
    """Called from the existing authenticated owner memory route only."""
    w = service.world
    with w.lock, w.db:
        _initialize(service)
        action = data.get("action")
        ident = data.get("id")
        if action in ("history", "set") and type(ident) is not int:
            return {"error": "Choose a conversation."}
        if action == "history":
            row = memory.get(w.db, ident)
            if not row:
                return {"error": "Conversation no longer listed."}
            return dict(conversation=row, messages=memory.history(w.db, ident))
        if action == "set":
            try:
                memory.set_enabled(w.db, ident, data.get("enabled"))
            except ValueError as exc:
                return {"error": str(exc)}
            service.dm_revision += 1
            service.dm_watched = None
            service.dm_enabled = any(r["enabled"] for r in memory.conversations(w.db))
            service.dm_due = 0
        elif action == "scan":
            service.dm_requested = True
        elif action != "list":
            return {"error": "Unknown conversation action."}
        status = dict(service.dm_status)
        if resident_sleep.asleep(w):
            status["phase"] = "Asleep · checks resume on waking"
        elif w.s.get("paused") or w.device.manual:
            status["phase"] = "Paused · waiting for the resident to regain control"
        elif not w.device.live_observation():
            status["phase"] = "Waiting for the paired Android phone"
        elif service.dm_requested:
            status["phase"] = "Inbox check queued"
        elif (not service.dm_enabled and not getattr(w, "dm_active", False)
              and status["phase"] in ("Ready", "Monitoring", "Inbox checked", "Interrupted")):
            status["phase"] = "Automatic replies off"
        return dict(status=status, conversations=memory.conversations(w.db),
                    checkedAt=getattr(service, "dm_checked", None),
                    active=bool(getattr(w, "dm_active", False) or service.dm_requested))


def _available(service):
    w = service.world
    return not (service.stop.is_set() or w.s.get("paused") or w.device.manual
                or service.model_priority.active or service.brain.get("imagePriority")
                or service.brain.get("captionPriority") or resident_sleep.asleep(w))


class Sweep:
    def __init__(self, service):
        self.service = service
        self.world = w = service.world
        self.session = w.device.session
        self.sleep = w.sleep_generation
        self.paused = w.s.get("pauseTime")
        self.revision = service.dm_revision

    def check(self):
        w = self.world
        with w.lock:
            if (not w.dm_active or self.revision != self.service.dm_revision
                    or self.sleep != w.sleep_generation or self.paused != w.s.get("pauseTime")
                    or self.session != w.device.session or not _available(self.service)):
                raise Interrupted()

    def status(self, phase, **more):
        with self.world.lock:
            self.service.dm_status = dict(phase=phase, **more)

    def _observe(self, ident, messages):
        w = self.world
        with w.lock, w.db:
            self.check()
            row = memory.observe(w.db, ident, messages, vault=w.vault)
            history = memory.history(w.db, ident)
            # TikTok may append a bubble without raising a badge while this
            # thread remains in front. Use the same confirmed tail for alerts.
            self.service.dm_watched = (self.session, row["name"], row["handle"], history)
            return row, history

    def converse(self, browser, row):
        """Read a verified thread, then respond only to its unanswered latest turn."""
        import tiktok_dm_qwen
        w, service = self.world, self.service
        self.check()
        self.status("Reading conversation", id=row["id"])
        peer = browser.open_thread(row)
        with w.lock, w.db:
            self.check()
            row = memory.resolve(w.db, row["id"], peer)
            ident = row["id"]
            previous = memory.history(w.db, ident)
        messages = browser.messages(previous=previous)
        row, expected = self._observe(ident, messages)
        with w.lock:
            self.check()
            context = memory.context(w.db, ident)
            if not context:
                return
            context["package"] = (w.device.ui or {}).get("package")
            # Only stale resident thoughts yield. Owner jobs and receipts are
            # independent. Keep the interrupted resident objective in place.
            service.epoch += 1
            for ticket in tuple(getattr(service, "dm_yieldable", ())):
                ticket.cancel()
        self.status("Qwen is replying", id=ident)
        replies = tiktok_dm_qwen.replies(service, context, self.check)
        turn = context["turn"]
        for reply in replies:
            self.check()
            with w.lock:
                current = memory.context(w.db, ident, turn=turn)
                if not current or current["version"] != row["version"]:
                    break

            def reserve(operation):
                # World.handset commits this transaction before returning the
                # command to the bridge. An unknown outcome is never replayed.
                with w.lock, w.db:
                    self.check()
                    return memory.reserve(w.db, ident, current["version"], operation, reply)

            observed = browser.send(reply, expected, reserve)
            row, expected = self._observe(ident, observed)
            if row["turn"] != turn or row["uncertain"]:
                # A newly observed turn supersedes all remaining drafts.
                if row["pending"]:
                    service.dm_due = 0
                break

    def run(self, browser):
        from tiktok_study_android import StudyUnavailable
        self.status("Checking TikTok inbox")
        w = self.world
        account, rows = browser.inbox()
        with w.lock, w.db:
            self.check()
            previous = {r["id"]: r for r in memory.conversations(w.db, account)}
            visible = memory.discover(w.db, account, rows)
            self.service.dm_checked = time.time()
            self.service.dm_status = dict(phase="Inbox checked")
        selected = [r for r in visible if r["enabled"] and not r["ambiguous"]]
        def urgent(r):
            old = previous.get(r["id"], {})
            return r["pending"] or r["unread"] or r["preview"] != old.get("preview")
        errors = {}
        for row in sorted(selected, key=lambda r: not urgent(r)):
            try:
                self.converse(browser, row)
            except Interrupted:
                raise
            except Exception as exc:
                self.check()
                # A failure in one thread must not starve the others. Do not
                # put private message text or provider errors into public logs.
                errors[row["id"]] = str(exc) if isinstance(exc, (StudyUnavailable, memory.Gap)) else type(exc).__name__
        self.status("Monitoring" if not errors else "Some conversations need another check", errors=errors)


def _worker(job):
    from tiktok_dm_android import Browser, Unavailable
    try:
        job.run(Browser(job.service, job.check))
    except Interrupted:
        job.status("Interrupted")
    except Exception as exc:
        job.status(str(exc) if isinstance(exc, Unavailable) else "Inbox check failed · " + type(exc).__name__)
    finally:
        with job.world.lock:
            job.world.dm_active = False
            if job.service.dm_due:
                job.service.dm_due = time.monotonic() + INBOX_INTERVAL


def admit(service):
    """Called by the independent daytime shortcuts loop under world.lock."""
    w = service.world
    if getattr(w, "dm_active", False):
        return True
    if not hasattr(service, "thought_budget"):
        return False
    _initialize(service)
    if not service.dm_enabled and not service.dm_requested:
        return False
    if not _available(service) or not w.device.live_observation():
        return False
    from tiktok_dm_android import alert_identity, thread_changed
    from tiktok_study_android import _busy
    alert = alert_identity(w.device.ui)
    if not alert:
        service.dm_alert = False
    if (not service.dm_requested and time.monotonic() < service.dm_due
            and getattr(service, "dm_generation", w.sleep_generation) == w.sleep_generation
            and not (alert and alert != service.dm_alert)
            and not thread_changed(w.device, getattr(service, "dm_watched", None))):
        return False
    # Drain already issued inputs using their normal receipt path before
    # taking the phone. Suspend other resident turns at the next free boundary.
    if (_busy(w) or (w.s.get("activity") or {}).get("action") == "phone"
            or getattr(w, "study_input", None) or w.device.await_next):
        return False
    service.dm_requested = False
    service.dm_alert = alert
    service.dm_generation = w.sleep_generation
    service.dm_due = time.monotonic() + INBOX_INTERVAL
    w.dm_active = True
    job = Sweep(service)
    try:
        service.dm_worker = threading.Thread(target=_worker, args=(job,), name="TikTok conversations", daemon=True)
        service.dm_worker.start()
    except Exception:
        w.dm_active = False
        raise
    return True
