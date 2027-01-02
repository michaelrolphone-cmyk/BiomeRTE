"""Owner-only account nominations and asynchronous questions via /api/memory.

The request queue lives with the notebook. Owner conversation threads are stored separately and never enter the resident's conversation, goals, or nightly progress.
"""
from collections import deque
import secrets
import json
import re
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


def initialize_threads(db):
    db.execute("""CREATE TABLE IF NOT EXISTS tiktok_owner_threads(
      id TEXT PRIMARY KEY, handle TEXT NOT NULL, title TEXT NOT NULL,
      created REAL NOT NULL, updated REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS tiktok_owner_turns(
      ticket TEXT PRIMARY KEY, thread TEXT NOT NULL, question TEXT NOT NULL,
      created REAL NOT NULL, status TEXT NOT NULL, result TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS tiktok_owner_threads_handle ON tiktok_owner_threads(handle,updated)")
    db.execute("CREATE INDEX IF NOT EXISTS tiktok_owner_turns_thread ON tiktok_owner_turns(thread,created)")


class Replies:
    """Durable per-account conversations, with one ordered Qwen owner lane."""
    def __init__(self, service):
        self.service=service
        self.pending=deque()
        self.jobs={}
        self.worker=None
        with service.world.db:
            initialize_threads(service.world.db)
        self.pending.extend((r[0],r[1],r[2],r[3]) for r in service.world.db.execute(
            """SELECT t.ticket,h.handle,t.question,h.id FROM tiktok_owner_turns t
               JOIN tiktok_owner_threads h ON h.id=t.thread WHERE t.status='pending'
               ORDER BY t.created,t.rowid"""))
        self.start()

    def start(self):
        if self.pending and self.worker is None and not self.service.stop.is_set():
            self.worker=threading.Thread(target=self.run,name="tiktok-question",daemon=True)
            self.worker.start()

    def check(self):
        if self.service.stop.is_set() or self.service.model_priority.active:
            raise InterruptedError()

    @property
    def db(self):
        return self.service.world.db

    def thread(self,name,thread):
        return self.db.execute("SELECT id,title,created,updated FROM tiktok_owner_threads WHERE handle=? AND id=?",(name,thread)).fetchone()

    def list(self,name):
        return dict(handle=name,threads=[dict(id=r[0],title=r[1],created=r[2],updated=r[3],
            turns=r[4],pending=r[5] or 0) for r in self.db.execute(
            """SELECT h.id,h.title,h.created,h.updated,count(t.ticket),
                      sum(t.status='pending') FROM tiktok_owner_threads h
               LEFT JOIN tiktok_owner_turns t ON t.thread=h.id WHERE h.handle=?
               GROUP BY h.id ORDER BY h.updated DESC,h.created DESC""",(name,))])

    def new(self,name,title=None):
        thread=secrets.token_hex(16);now=time.time()
        with self.db:
            self.db.execute("INSERT INTO tiktok_owner_threads VALUES(?,?,?,?,?)",
                            (thread,name,title.strip() if isinstance(title,str) and title.strip() else "New discussion",now,now))
        return self.detail(name,thread)

    def save(self,name,thread,title):
        if not self.thread(name,thread):return dict(error="Discussion not found for this profile.")
        if not isinstance(title,str) or not title.strip():return dict(error="Enter a discussion title.")
        with self.db:
            self.db.execute("UPDATE tiktok_owner_threads SET title=?,updated=? WHERE id=?",(title.strip(),time.time(),thread))
        return self.detail(name,thread)

    def detail(self,name,thread):
        row=self.thread(name,thread)
        if not row:return dict(error="Discussion not found for this profile.")
        turns=[]
        for ticket,question,created,status,result in self.db.execute(
                "SELECT ticket,question,created,status,result FROM tiktok_owner_turns WHERE thread=? ORDER BY created,rowid",(thread,)):
            turns.append(dict(ticket=ticket,question=question,created=created,status=status,**(json.loads(result) if result else {})))
        return dict(handle=name,thread=dict(id=row[0],title=row[1],created=row[2],updated=row[3],turns=turns))

    def ask(self,name,question,thread=None,ticket=None):
        if not isinstance(question,str) or not question.strip():return dict(error="Enter a question.")
        if not self.db.execute(questions.FACTS+" LIMIT 1",(name,notes.WRITER)).fetchone():
            return dict(error="No saved observations yet. Index this username during sleep first.")
        if self.service.stop.is_set():return dict(error="Qwen is unavailable right now.")
        # Client-supplied request identity permits a retry after lost receipt,
        # never duplicates a turn or attaches it to another conversation.
        if ticket is not None:
            if not isinstance(ticket,str) or not re.fullmatch('[0-9a-f]{32}',ticket):
                return dict(error="Invalid question ticket.")
            prior=self.db.execute("""SELECT h.handle,t.thread,t.question FROM tiktok_owner_turns t
              JOIN tiktok_owner_threads h ON h.id=t.thread WHERE t.ticket=?""",(ticket,)).fetchone()
            if prior:
                if tuple(prior)!=(name,thread,question.strip()):return dict(error="Question ticket belongs to another request.")
                return self.read(name,ticket)
        if thread is None:
            row=self.db.execute("SELECT id FROM tiktok_owner_threads WHERE handle=? ORDER BY updated DESC LIMIT 1",(name,)).fetchone()
            thread=row[0] if row else self.new(name)["thread"]["id"]
        selected=self.thread(name,thread)
        if not selected:return dict(error="Discussion not found for this profile.")
        ticket=ticket or secrets.token_hex(16);now=time.time()
        question=question.strip()
        with self.db:
            self.db.execute("INSERT INTO tiktok_owner_turns VALUES(?,?,?,?,?,NULL)",(ticket,thread,question,now,"pending"))
            self.db.execute("UPDATE tiktok_owner_threads SET title=CASE WHEN title='New discussion' THEN ? ELSE title END, updated=? WHERE id=?",(question,now,thread))
        self.pending.append((ticket,name,question,thread));self.start()
        return dict(ticket=ticket,handle=name,thread=thread,status="pending")

    def refresh(self,name):
        if not self.db.execute('SELECT 1 FROM tiktok_study_profiles WHERE handle=?',(name,)).fetchone():
            return dict(error='No completed profile overview.')
        ticket=secrets.token_hex(16);receipt=dict(ticket=ticket,handle=name,status='pending')
        self.jobs[ticket]=(receipt,None)
        self.pending.append((ticket,name,None,None));self.start()
        return receipt

    def history(self,thread,ticket):
        # Only earlier completed turns in this exact discussion. An answer
        # still queued in another discussion never becomes this one's history.
        rows=[]
        for previous,question,status,result in self.db.execute(
                "SELECT ticket,question,status,result FROM tiktok_owner_turns WHERE thread=? ORDER BY created,rowid",(thread,)):
            if previous==ticket:break
            if status=="complete" and result:
                value=json.loads(result)
                rows.append(dict(question=question,answer=value.get("answer",""),sources=[n["id"] for n in value.get("sources",[])]))
        return rows

    def run(self):
        while True:
            with self.service.world.lock:
                if not self.pending or self.service.stop.is_set():
                    self.worker=None;return
                ticket,name,question,thread=self.pending[0]
                history=self.history(thread,ticket) if thread else []
            # An explicit owner inference-resource handoff can temporarily
            # hold this request. Do not discard a durable question because
            # it arrived while another operation owns the model.
            if self.service.model_priority.active:
                if self.service.stop.wait(.25):return
                continue
            try:
                if question is None:answer=study.refresh_creator_synthesis(self.service,name,self.check)
                elif history:answer=questions.answer(self.service,name,question,self.check,history=history)
                else:answer=questions.answer(self.service,name,question,self.check)
                self.check()
                status="complete";result=answer
            except InterruptedError:
                if self.service.stop.is_set():return
                continue
            except ValueError as exc:
                import resident_priority
                if isinstance(exc,resident_priority.Yielded):continue
                status="error";result=dict(error="Qwen could not answer this question against the saved notes.")
            except Exception:
                status="error";result=dict(error="The local Qwen request failed. Check model availability and try again.")
            with self.service.world.lock:
                if thread:
                    with self.db:
                        self.db.execute("UPDATE tiktok_owner_turns SET status=?,result=? WHERE ticket=?",(status,json.dumps(result,ensure_ascii=False),ticket))
                        self.db.execute("UPDATE tiktok_owner_threads SET updated=? WHERE id=?",(time.time(),thread))
                else:self.jobs[ticket]=(dict(ticket=ticket,handle=name,status=status,**result),None)
                self.pending.popleft()

    def read(self,name,ticket):
        entry=self.jobs.get(ticket) if isinstance(ticket,str) else None
        if entry and entry[0]["handle"]==name:return entry[0]
        row=self.db.execute("""SELECT t.status,t.result,t.thread FROM tiktok_owner_turns t
          JOIN tiktok_owner_threads h ON h.id=t.thread WHERE h.handle=? AND t.ticket=?""",(name,ticket)).fetchone()
        if not row:return dict(error="This answer is unavailable for the selected account.")
        result=json.loads(row[1]) if row[1] else {}
        if row[0]=="complete" and result.get("sources"):
            current={r[0]:questions._excerpt(r) for r in self.db.execute(questions.FACTS,(name,notes.WRITER))}
            if any(current.get(source.get("id"))!=source.get("text") for source in result["sources"]):
                return dict(error="A cited note changed. The original discussion is retained.")
        return dict(ticket=ticket,handle=name,thread=row[2],status=row[0],**result)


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
    if action not in ("list", "detail", "add", "remove", "ask", "result", "refresh-synthesis", "thread-list", "thread-new", "thread-detail", "thread-save"):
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
        if action in ("ask", "result", "refresh-synthesis", "thread-list", "thread-new", "thread-detail", "thread-save"):
            if not hasattr(service, "tiktok_replies"):
                service.tiktok_replies = Replies(service)
            replies = service.tiktok_replies
            if action == "ask":
                return replies.ask(name, data.get("question"),data.get("thread"),data.get("ticket"))
            if action == "thread-list":return replies.list(name)
            if action == "thread-new":return replies.new(name,data.get("title"))
            if action == "thread-detail":return replies.detail(name,data.get("thread"))
            if action == "thread-save":return replies.save(name,data.get("thread"),data.get("title"))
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
