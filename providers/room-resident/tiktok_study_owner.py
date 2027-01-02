"""Owner-only account nominations and asynchronous questions via /api/memory.

The request queue lives with the notebook. Questions and replies are transient
and never enter the resident's conversation, goals, or nightly progress.
"""
from collections import deque
import secrets
import threading
import time

import tiktok_study as study
import tiktok_study_notes as notes
import tiktok_study_questions as questions


def username(value):
    from urllib.parse import urlsplit,unquote
    if isinstance(value,str):
        name=value.strip()
        if "://" in name or name.startswith(("www.tiktok.com/","tiktok.com/","m.tiktok.com/")):
            parsed=urlsplit(name if "://" in name else "https://"+name)
            if parsed.scheme in ("http","https") and parsed.hostname in ("www.tiktok.com","tiktok.com","m.tiktok.com"):
                name=unquote(parsed.path).strip("/").split("/")[0]
            else:raise ValueError("Enter a TikTok profile URL or username.")
        name=name.removeprefix("@").lower()
        if study.HANDLE.fullmatch("@"+name):return "@"+name
    raise ValueError("Enter a TikTok profile URL or username.")


def _accounts(service, subject=None):
    """Read under world.lock. Never include unrelated accounts in detail results."""
    db = service.world.db
    accounts = {}

    def account(name):
        if name not in accounts:
            sections = {s: dict(count=0, status="not scanned") for s in study.SECTIONS}
            accounts[name] = dict(handle=name, requested=False, retained=0, sections=sections)
        return accounts[name]

    where, params = (" WHERE handle=?", (subject,)) if subject else ("", ())
    for (name,) in db.execute("SELECT handle FROM tiktok_study_requests" + where, params):
        account(name)["requested"] = True
    # Relationship receipt is separate from indexed observations.
    for name,status,observed in db.execute("""SELECT f.handle,f.status,f.observed
             FROM tiktok_study_follow_requests f JOIN tiktok_study_requests r
             ON r.handle=f.handle AND r.added=f.added""" + (" WHERE f.handle=?" if subject else ""), params):
        account(name)["relationship"]=dict(status=status,observedAt=observed)
    scans = db.execute("SELECT handle,section,status FROM tiktok_study_scans" + where, params)
    for name, section, status in scans:
        account(name)["sections"][section]["status"] = status
    counts = db.execute("""SELECT i.handle,i.section,count(*) FROM tiktok_study_items i
                           JOIN vault_notes n ON n.id=i.note
                           JOIN vault_provenance p ON p.note_id=i.note
                           WHERE n.archived=0 AND n.kind='fact' AND p.writer=?""" +
                        (" AND i.handle=?" if subject else "") + " GROUP BY i.handle,i.section",
                        (notes.WRITER, *params))
    for name, section, count in counts:
        row = account(name)
        row["sections"][section]["count"] = count
        row["retained"] += count
    active = getattr(service, "tiktok_active_subject", None)
    for name, row in accounts.items():
        statuses = {item["status"] for item in row["sections"].values()}
        if active and active[0] == name:
            phase = "Indexing"
        elif statuses == {"not scanned"}:
            phase = "Queued for sleep"
        elif statuses == {"private"}:
            phase = "Private"
        elif "pending" in statuses or "not scanned" in statuses:
            phase = "Partial" if row["retained"] else "Pending"
        elif "incomplete" in statuses:
            phase = "Incomplete"
        elif "private" in statuses:
            phase = "Some lists private"
        else:
            phase = "Indexed" if row["retained"] else "No visible items"
        row["phase"] = phase
    if subject is None:
        return dict(accounts=[{k: v for k, v in accounts[h].items() if k != "sections"}
                              for h in sorted(accounts)])
    if subject not in accounts:
        return dict(error="This account is no longer in the index.")
    row = accounts[subject]
    # Suppress summaries whose evidence may no longer be available after an
    # edit, archive or reset, even before the next scheduled refresh.
    overview = db.execute("""SELECT n.body,a.revision FROM tiktok_study_profiles a
                             JOIN vault_notes n ON n.id=a.overview
                             JOIN vault_provenance p ON p.note_id=n.id
                             WHERE a.handle=? AND p.writer=? AND n.archived=0 AND n.kind='person'""",
                          (subject, notes.WRITER)).fetchone()
    row["overview"] = ""
    if overview:row["overview"]=overview[0]
    return row


def _change(service, name, add):
    w = service.world
    with w.db:
        if add:
            added=time.time()
            changed = w.db.execute("INSERT OR IGNORE INTO tiktok_study_requests VALUES(?,?)",
                                   (name, added)).rowcount
            if changed:
                w.db.execute("INSERT INTO tiktok_study_follow_requests(handle,added,status) VALUES(?,?,'queued')",
                             (name,added))
        else:
            changed = w.db.execute("DELETE FROM tiktok_study_requests WHERE handle=?", (name,)).rowcount
    if changed:
        service.tiktok_queue_revision = getattr(service, "tiktok_queue_revision", 0) + 1
        service.tiktok_study_next = None
        active = getattr(service, "tiktok_active_subject", None)
        if not add:
            from tiktok_study_prepared import PreparedStore
            data=getattr(service,"data",None)
            if data is not None:PreparedStore(data).remove_handle(name)
            for key in list(getattr(service,"tiktok_study_ready_capture",{})):
                if key[1]==name:service.tiktok_study_ready_capture.pop(key,None)
            for key in list(getattr(service,"tiktok_study_pending_capture",{})):
                if key[0]==name:service.tiktok_study_pending_capture.pop(key,None)
        if not add and active and active[0] == name and active[2]:
            ticket = getattr(w, "study_input", None)
            if ticket and not ticket.get("issued"):
                ticket["ok"] = False


class Replies:
    """One model lane for this service, shared by all its owner views.

    Never hold the world lock while waiting for inference. A ticket identifies
    both the exact question and its subject across delayed mobile responses.
    """
    def __init__(self, service):
        self.service = service
        self.pending = deque()
        self.jobs = {}
        self.worker = None

    def check(self):
        if self.service.stop.is_set() or self.service.model_priority.active:
            raise InterruptedError()

    def ask(self, name, question):
        if not isinstance(question, str) or not question.strip():
            return dict(error="Enter a question.")
        if not self.service.world.db.execute(questions.FACTS + " LIMIT 1", (name, notes.WRITER)).fetchone():
            return dict(error="No saved observations yet. Index this username during sleep first.")
        if self.service.stop.is_set() or self.service.model_priority.active:
            return dict(error="Qwen is unavailable right now. Try again after the current work finishes.")
        ticket = secrets.token_hex(16)
        receipt = dict(ticket=ticket, handle=name, status="pending")
        self.jobs[ticket] = (receipt, None)
        self.pending.append((ticket, name, question.strip()))
        if self.worker is None:
            self.worker = threading.Thread(target=self.run, name="tiktok-question", daemon=True)
            self.worker.start()
        return receipt

    def refresh(self, name):
        if not self.service.world.db.execute('SELECT 1 FROM tiktok_study_profiles WHERE handle=?',(name,)).fetchone():
            return dict(error='No completed profile overview.')
        ticket=secrets.token_hex(16)
        receipt=dict(ticket=ticket,handle=name,status='pending')
        self.jobs[ticket]=(receipt,None)
        self.pending.append((ticket,name,None))
        if self.worker is None:
            self.worker=threading.Thread(target=self.run,name='tiktok-question',daemon=True)
            self.worker.start()
        return receipt

    def run(self):
        while True:
            with self.service.world.lock:
                if not self.pending or self.service.stop.is_set():
                    self.worker = None
                    return
                ticket, name, question = self.pending.popleft()
            try:
                if question is None:
                    answer=study.refresh_creator_synthesis(self.service,name,self.check)
                else:answer = questions.answer(self.service, name, question, self.check)
                self.check()
                result = dict(ticket=ticket, handle=name, status="complete", **answer)
            except InterruptedError:
                result = dict(handle=name, error="Qwen was interrupted. Ask again when the model is available.")
            except ValueError:
                result = dict(handle=name, error="Qwen could not verify an answer against the saved notes. Try a narrower question.")
            except Exception:
                # Never expose model payloads, runtime paths or credentials.
                result = dict(handle=name, error="The local Qwen request failed. Check model availability and try again.")
            with self.service.world.lock:
                self.jobs[ticket] = (result, None)

    def read(self, name, ticket):
        entry = self.jobs.get(ticket) if isinstance(ticket, str) else None
        if not entry or entry[0]["handle"] != name:
            return dict(error="This answer is unavailable for the selected account. Ask again.")
        reply = entry[0]
        return reply

def handle(service, data):
    """Only the existing authenticated owner branch in server.py calls this."""
    action = data.get("action")
    if action in ("burst-local","burst-enable"):
        import quinn_study_burst as burst
        try:
            if action == "burst-local":
                burst.opt_out(service.data)
                return dict(profileBurst=burst.owner_status(service.data))
            return dict(profileBurst=burst.opt_in(service.data))
        except (OSError,ValueError) as exc:
            return dict(error=str(exc))
    if action not in ("list", "detail", "add", "remove", "ask", "result", "refresh-synthesis"):
        return dict(error="Unknown profile action.")
    try:
        name = None if action == "list" else username(data.get("handle"))
    except ValueError as exc:
        return dict(error=str(exc))
    with service.world.lock:
        with service.world.db:
            study.initialize(service.world.db)
        if action in ("add", "remove"):
            _change(service, name, action == "add")
        if action in ("ask", "result", "refresh-synthesis"):
            if not hasattr(service, "tiktok_replies"):
                service.tiktok_replies = Replies(service)
            replies = service.tiktok_replies
            if action == "ask":
                return replies.ask(name, data.get("question"))
            if action == "refresh-synthesis":
                return replies.refresh(name)
            return replies.read(name, data.get("ticket"))
        result = _accounts(service, name if action == "detail" else None)
        if action != "detail":
            import quinn_study_burst as burst
            result["profileBurst"]=burst.owner_status(service.data)
        if action == "detail" and data.get("displayTicket") and "error" not in result:
            # Recheck a displayed answer when returning from editing Memory.
            replies = getattr(service, "tiktok_replies", None)
            receipt = replies.read(name, data["displayTicket"]) if replies else {}
            result["answerCurrent"] = receipt.get("status") == "complete"
        return result
