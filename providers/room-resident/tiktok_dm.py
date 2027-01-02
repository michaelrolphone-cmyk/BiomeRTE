"""Owner inbox access at any time, with awake-only resident conversation replies.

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
        selected = [row for row in memory.conversations(db) if row["enabled"]]
        service.dm_enabled = bool(selected)
        service.dm_requested = False
        # A restart can interrupt the first read requested by an owner
        # selection. Resume only those incomplete reads, never a reply.
        service.dm_baselines = {row["id"] for row in selected if not row["initialized"]}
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
            return dict(conversation=row, messages=memory.history(w.db, ident),
                        sharedMedia=memory.media_context(w.db,ident))
        if action == "set":
            try:
                row = memory.set_enabled(w.db, ident, data.get("enabled"))
            except ValueError as exc:
                return {"error": str(exc)}
            if not row["enabled"]:
                service.dm_baselines.discard(ident)
            elif not row["initialized"] and (resident_sleep.asleep(w) or w.s.get("paused")):
                # Establish the selected thread now, so later arrivals during
                # sleep are still new when resident engagement resumes.
                service.dm_baselines.add(ident)
            service.dm_revision += 1
            service.dm_watched = None
            service.dm_enabled = any(r["enabled"] for r in memory.conversations(w.db))
            service.dm_due = 0
        elif action == "scan":
            service.dm_requested = True
        elif action != "list":
            return {"error": "Unknown conversation action."}
        status = dict(service.dm_status, asleep=resident_sleep.asleep(w))
        queued = bool(service.dm_requested or service.dm_baselines)
        if w.device.manual:
            status["phase"] = "Waiting for control of the paired phone"
        elif not w.device.live_observation():
            status["phase"] = "Waiting for the paired Android phone"
        elif queued:
            status["phase"] = "Inbox check queued" if service.dm_requested else "Reading selected history"
        elif status["asleep"] and status["phase"] == "Monitoring":
            status["phase"] = "Inbox checked"
        elif (not service.dm_enabled and not getattr(w, "dm_active", False)
              and status["phase"] in ("Ready", "Monitoring", "Interrupted")):
            status["phase"] = "Automatic replies off"
        return dict(status=status, conversations=memory.conversations(w.db),
                    checkedAt=getattr(service, "dm_checked", None),
                    active=bool(getattr(w, "dm_active", False) or queued))


def _available(service, owner_read=False):
    w = service.world
    if service.stop.is_set() or (w.s.get("paused") and not owner_read) or w.device.manual:
        return False
    return owner_read or not (resident_sleep.asleep(w) or service.model_priority.active
                              or service.brain.get("imagePriority") or service.brain.get("captionPriority"))


class Sweep:
    def __init__(self, service, *, owner_read=False, baselines=()):
        self.service = service
        self.owner_read = owner_read
        self.baselines = frozenset(baselines)
        self.inbox_committed=False
        self.requested=bool(getattr(service,"dm_requested",False))
        self.world = w = service.world
        self.session = w.device.session
        self.sleep = w.sleep_generation
        self.paused = w.s.get("pauseTime")
        self.revision = service.dm_revision

    def check(self):
        w = self.world
        with w.lock:
            if (not w.dm_active or (not self.owner_read and self.paused != w.s.get("pauseTime"))
                    or self.session != w.device.session or not _available(self.service, self.owner_read)):
                raise Interrupted()
            if not self.owner_read and (self.revision != self.service.dm_revision
                                        or self.sleep != w.sleep_generation):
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
        if self.owner_read:
            return
        import tiktok_dm_qwen
        with w.lock:
            self.check()
            context = memory.context(w.db, ident)
            if not context:return
            pending=memory.pending_messages(w.db,ident)
            # Only stale resident thoughts yield. Owner jobs and receipts are
            # independent. Keep the interrupted resident objective in place.
            service.epoch += 1
            for ticket in tuple(getattr(service, "dm_yieldable", ())):ticket.cancel()
        turn=context["turn"]
        # A video shared in this turn is an actual piece of context, not a
        # text link for Quinn to hallucinate about. Capture it through the
        # same native playback/OCR/ASR pipeline as profile analysis and retain
        # the complete prepared item across model interruption.
        import tiktok_study_notes as notes
        from tiktok_study_prepared import prepare_media_item
        for message in pending:
            self.check()
            with w.lock:
                record=memory.media_record(w.db,ident,message["seq"])
            if record and record["analysis"] is not None:continue
            if record and record["prepared"] is not None:item=record["prepared"]
            else:
                import hashlib
                key=hashlib.sha256(repr((row["account"],row["handle"],ident,message["seq"],message["text"])).encode()).hexdigest()
                self.status("Checking incoming message for shared media",id=ident)
                item=browser.shared_item(message,expected,key)
                if item is None:continue
                self.status("Preparing shared video audio and text",id=ident)
                item=prepare_media_item(service,item,self.check)
                with w.lock,w.db:
                    self.check();memory.retain_media(w.db,ident,message["seq"],item)
            self.status("Quinn is analysing shared video",id=ident)
            analysis=notes.analyze(service,row["handle"],"posts",item,self.check,shared=True)
            with w.lock,w.db:
                self.check();memory.record_media_analysis(w.db,ident,message["seq"],analysis,w.vault)
        # Re-read the verified thread before authorship. A new incoming turn
        # while a shared clip was playing supersedes the removed draft context.
        row,expected=self._observe(ident,browser.messages(previous=expected))
        with w.lock:
            self.check()
            context=memory.context(w.db,ident)
            if not context or context["turn"]!=turn:
                service.dm_due=0;return
            context["package"]=(w.device.ui or {}).get("package")
        self.status("Qwen is replying",id=ident)
        replies=tiktok_dm_qwen.replies(service,context,self.check)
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
        # Pass only actual resolved account/peer routes to the browser.
        # The native reader remains independent of the memory database.
        with w.lock:
            browser.verified_peers={}
            for saved in memory.conversations(w.db):
                if saved.get("handle"):
                    browser.verified_peers.setdefault(saved["account"],set()).add(saved["name"])
        account, rows = browser.inbox()
        with w.lock, w.db:
            self.check()
            previous = {r["id"]: r for r in memory.conversations(w.db, account)}
            visible = memory.discover(w.db, account, rows)
            self.service.dm_checked = time.time()
            self.service.dm_status = dict(phase="Inbox checked")
        self.inbox_committed=True
        selected = [r for r in visible if r["enabled"] and not r["ambiguous"]]
        if self.owner_read:
            # Checking the inbox alone never opens a thread or marks it read.
            selected = [r for r in selected if r["id"] in self.baselines and not r["initialized"]]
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
        phase = "Inbox checked" if self.owner_read else "Monitoring"
        self.status("Some conversations need another check" if errors else phase, errors=errors)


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
            job.world.dm_owner_read = False
            if job.owner_read:
                service=job.service
                if job.requested and not job.inbox_committed:
                    service.dm_requested=True
                retry={ident for ident in job.baselines
                       if (row:=memory.get(job.world.db,ident)) and row["enabled"] and not row["initialized"]}
                service.dm_baselines.update(retry)
                # An unsuccessful owner read remains queued, but the next
                # genuine profile item gets its turn before retrying again.
                if (service.dm_requested or retry) and resident_sleep.asleep(job.world):
                    import tiktok_study
                    service.dm_yield_profile=bool(tiktok_study.pending_owner_requests(job.world.db))

            if not job.owner_read and job.service.dm_due:
                job.service.dm_due = time.monotonic() + INBOX_INTERVAL


def admit(service):
    """Called by the independent shortcuts loop under world.lock, day and night."""
    w = service.world
    if getattr(w, "dm_active", False):
        return True
    owner_read = bool(getattr(service, "dm_requested", False) or getattr(service, "dm_baselines", None))
    if not owner_read and (resident_sleep.asleep(w) or not hasattr(service, "thought_budget")):
        return False
    _initialize(service)
    if not owner_read and not service.dm_enabled:
        return False
    if not _available(service, owner_read) or not w.device.live_observation():
        return False
    from tiktok_dm_android import alert_identity, thread_changed
    from tiktok_study_android import _busy
    alert = alert_identity(w.device.ui)
    if not alert:
        service.dm_alert = False
    if (not owner_read and time.monotonic() < service.dm_due
            and getattr(service, "dm_generation", w.sleep_generation) == w.sleep_generation
            and not (alert and alert != service.dm_alert)
            and not thread_changed(w.device, getattr(service, "dm_watched", None))):
        return False
    # Drain already issued inputs using their normal receipt path before
    # taking the phone. Suspend other resident turns at the next free boundary.
    if (_busy(w) or (w.s.get("activity") or {}).get("action") == "phone"
            or getattr(w, "study_input", None) or w.device.await_next):
        return False
    # Do not take a temporarily free native-input slot from a live
    # profiler item. Its durable observation or genuine terminal failure
    # hands control back to this queued owner request.
    study_worker=getattr(service,"tiktok_study_worker",None)
    if study_worker and study_worker.is_alive():
        # A captured-item Quinn consumer does not own the handset. The
        # producer yields only at its actual capture boundary; owner read
        # may use the phone while that independent committed analysis runs.
        if not (getattr(service,"tiktok_study_pipeline_active",False)
                and not getattr(service,"tiktok_study_phone_owned",True)):
            return False
    if owner_read and getattr(service,"dm_yield_profile",False):
        import tiktok_study
        if resident_sleep.asleep(w) and tiktok_study.pending_owner_requests(w.db):return False
        service.dm_yield_profile=False
    job = Sweep(service, owner_read=owner_read, baselines=service.dm_baselines)
    if owner_read:
        w.dm_navigation = getattr(w, "dm_navigation", 0) + 1
        service.dm_requested = False
        service.dm_baselines.clear()
    else:
        service.dm_alert = alert
        service.dm_generation = w.sleep_generation
        service.dm_due = time.monotonic() + INBOX_INTERVAL
    w.dm_active = True
    w.dm_owner_read = owner_read
    try:
        service.dm_worker = threading.Thread(target=_worker, args=(job,), name="TikTok conversations", daemon=True)
        service.dm_worker.start()
    except Exception:
        w.dm_active = False
        w.dm_owner_read = False
        if owner_read:
            service.dm_requested = True
            service.dm_baselines.update(job.baselines)
        raise
    return True
