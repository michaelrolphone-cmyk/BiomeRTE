"""TikTok conversations on the Room database.

The caller holds world.lock and commits each change, including reserve() before
handing Send to Android. Only observations can add messages to the notebook.
"""
from collections import Counter, defaultdict
import re
import time
import json

import tiktok_study_notes as notes


TABLES = ("tiktok_dm_drafts", "tiktok_dm_media", "tiktok_dm_sends", "tiktok_dm_messages", "tiktok_dm_threads")
WRITER = "TikTok conversations · Android"
MAX_REPLIES = 3


class Gap(ValueError):
    """Read further back in the open thread to overlap the previous tail."""


def initialize(db):
    for sql in (
        """CREATE TABLE IF NOT EXISTS tiktok_dm_threads(
            id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL, handle TEXT,
            name TEXT NOT NULL, row_key TEXT, position INTEGER, preview TEXT, unread INTEGER,
            ambiguous INTEGER DEFAULT 0, enabled INTEGER DEFAULT 0, initialized INTEGER DEFAULT 0,
            version INTEGER DEFAULT 0, first_new INTEGER DEFAULT 0, turn INTEGER DEFAULT 0,
            pending INTEGER DEFAULT 0, replies INTEGER DEFAULT 0, awaiting TEXT, note INTEGER, profile INTEGER,
            UNIQUE(account,handle), UNIQUE(account,row_key))""",
        """CREATE TABLE IF NOT EXISTS tiktok_dm_messages(
            thread INTEGER, seq INTEGER, direction TEXT, text TEXT, remote_key TEXT,
            PRIMARY KEY(thread,seq))""",
        """CREATE TABLE IF NOT EXISTS tiktok_dm_drafts(
            account TEXT, peer TEXT, digest TEXT NOT NULL, PRIMARY KEY(account,peer))""",
        """CREATE TABLE IF NOT EXISTS tiktok_dm_media(
            thread INTEGER, seq INTEGER, item TEXT NOT NULL, prepared TEXT, analysis TEXT,
            PRIMARY KEY(thread,seq))""",
        """CREATE TABLE IF NOT EXISTS tiktok_dm_sends(
            operation TEXT PRIMARY KEY, thread INTEGER, turn INTEGER, text TEXT, observed INTEGER,
            batch_size INTEGER NOT NULL)""",
    ):
        db.execute(sql)


def _handle(name):
    if not isinstance(name, str) or not re.fullmatch(r"@[\w.]+", name):
        raise ValueError("A verified TikTok handle is required.")
    return name.lower()


def _rows(db, where="", params=()):
    cursor = db.execute("""SELECT id,account,handle,name,preview,unread,enabled,initialized,
                 ambiguous,version,turn,replies,note,profile,position IS NOT NULL AS visible,
                 awaiting IS NOT NULL AS uncertain,pending
                 FROM tiktok_dm_threads """ + where +
                 " ORDER BY position IS NULL, position, id", params)
    fields = [c[0] for c in cursor.description]
    for values in cursor:
        row = dict(zip(fields, values))
        for field in ("unread", "enabled", "initialized", "ambiguous", "visible", "uncertain"):
            row[field] = bool(row[field])
        yield row


def conversations(db, account=None):
    # Retain selections and saved threads when a later scan no longer
    # shows them. Unselected previews belong to the current inbox only.
    where = """WHERE (position IS NOT NULL OR enabled=1 OR initialized=1 OR note IS NOT NULL
               OR EXISTS (SELECT 1 FROM tiktok_dm_messages WHERE thread=tiktok_dm_threads.id))"""
    if account is None:
        return list(_rows(db, where))
    return list(_rows(db, where+" AND account=?", (_handle(account),)))


def get(db, ident):
    return next(_rows(db, "WHERE id=?", (ident,)), None)


def discover(db, account, rows):
    """Record a full inbox scan in UI order. A display name is a route, never a send identity."""
    account = _handle(account)
    rows = list(rows)
    names = Counter(r.get("name") for r in rows)
    by_key, by_name = {}, defaultdict(list)
    for i, key, name, peer in db.execute(
            "SELECT id,row_key,name,handle FROM tiktok_dm_threads WHERE account=?", (account,)):
        by_key[key] = i
        if peer:
            by_name[name].append(i)
    # A single paired phone shows one inbox at a time. Preserve past
    # selections and history under their own account, never as live rows.
    db.execute("UPDATE tiktok_dm_threads SET position=NULL WHERE position IS NOT NULL")
    ordinals = Counter()
    result = []
    for position, row in enumerate(rows):
        handle = _handle(row["handle"]) if row.get("handle") else None
        name = row.get("name") or handle
        if not name or handle == account:
            raise ValueError("Missing TikTok conversation peer.")
        key = "handle:" + handle if handle else "name:%d:%s" % (ordinals[name], name)
        if not handle and row.get("key"):
            key = "row:" + str(row["key"])
        ambiguous = not handle and not row.get("key") and names[name] > 1
        ordinals[name] += 1
        # A name-only route can be retained after an identity was resolved.
        # Every subsequent open still needs to verify that same handle.
        if handle:
            hit = db.execute("SELECT id FROM tiktok_dm_threads WHERE account=? AND handle=?",
                             (account, handle)).fetchone()
            ident = hit[0] if hit else None
        else:
            ident = by_key.get(key)
            # The inbox can omit a previously visible handle. At most use
            # a unique display name to locate the existing verified route.
            if not ident and not row.get("key") and names[name] == 1 and len(by_name[name]) == 1:
                ident = by_name[name][0]
        if ident is None:
            ident = db.execute("""INSERT INTO tiktok_dm_threads(account,handle,name,row_key)
                                  VALUES(?,?,?,?)""", (account, handle, name, key)).lastrowid
        db.execute("""UPDATE tiktok_dm_threads SET name=?,position=?,preview=?,unread=?,
                      version=version+(ambiguous<>?),ambiguous=? WHERE id=?""",
                   (name, position, row.get("preview") or "", bool(row.get("unread")),
                    ambiguous, ambiguous, ident))
        result.append(get(db, ident))
    return result


def set_enabled(db, ident, enabled):
    row = get(db, ident)
    if not row or type(enabled) is not bool:
        raise ValueError("Choose a conversation and its enabled state.")
    if enabled and row["ambiguous"]:
        raise ValueError("Resolve duplicate TikTok names before enabling a conversation.")
    # Preserve the transcript. Re-enabling starts with a fresh baseline so the
    # disabled interval can supply context without producing retroactive replies.
    db.execute("""UPDATE tiktok_dm_threads SET enabled=?,version=version+1,initialized=0,
                  turn=0,first_new=0,pending=0,replies=0,awaiting=NULL WHERE id=? AND enabled<>?""",
               (enabled, ident, enabled))
    return get(db, ident)


def resolve(db, ident, handle):
    """Bind a selected route to the peer actually verified inside the thread."""
    handle = _handle(handle)
    row = get(db, ident)
    if (not row or row["ambiguous"] or handle == row["account"]
            or row["handle"] and row["handle"] != handle):
        raise ValueError("TikTok conversation identity changed.")
    if row["handle"]:
        return row
    prior = db.execute("SELECT id FROM tiktok_dm_threads WHERE account=? AND handle=?",
                       (row["account"], handle)).fetchone()
    if not prior:
        db.execute("UPDATE tiktok_dm_threads SET handle=?, version=version+1 WHERE id=?", (handle, ident))
        return get(db, ident)
    # The same account may reappear under a changed display name. Reuse its
    # established history, never copy authorization onto a different handle.
    key, position = db.execute("SELECT row_key,position FROM tiktok_dm_threads WHERE id=?",
                               (ident,)).fetchone()
    db.execute("DELETE FROM tiktok_dm_threads WHERE id=?", (ident,))
    db.execute("""UPDATE tiktok_dm_threads SET row_key=?,position=?,name=?,preview=?,unread=?,
                  ambiguous=0,version=version+1 WHERE id=?""",
               (key, position, row["name"], row["preview"], row["unread"], prior[0]))
    if row["enabled"]:
        return set_enabled(db, prior[0], True)
    return get(db, prior[0])


def history(db, ident):
    return [dict(direction=d, text=t, **({"key": k} if k is not None else {}))
            for d, t, k in db.execute("""SELECT direction,text,remote_key FROM tiktok_dm_messages
                                         WHERE thread=? ORDER BY seq""", (ident,))]


def pending_messages(db,ident):
    """Actual ordered inbound turn IDs and their positions in retained history."""
    first=db.execute("SELECT first_new FROM tiktok_dm_threads WHERE id=?",(ident,)).fetchone()
    if not first or not first[0]:return []
    return [dict(seq=seq,index=i,text=text,direction=direction)
            for i,(seq,direction,text) in enumerate(db.execute(
                "SELECT seq,direction,text FROM tiktok_dm_messages WHERE thread=? ORDER BY seq",(ident,)))
            if seq>=first[0] and direction=="in"]


def media_record(db,ident,seq):
    row=db.execute("SELECT item,prepared,analysis FROM tiktok_dm_media WHERE thread=? AND seq=?",(ident,seq)).fetchone()
    return dict(item=row[0],prepared=json.loads(row[1]) if row[1] else None,
                analysis=json.loads(row[2]) if row[2] else None) if row else None


def retain_media(db,ident,seq,item):
    if "_audioCapture" in item:raise ValueError("Raw audio cannot be retained in DM memory")
    if not db.execute("SELECT 1 FROM tiktok_dm_messages WHERE thread=? AND seq=? AND direction='in'",(ident,seq)).fetchone():
        raise ValueError("Shared media must belong to an observed incoming message.")
    db.execute("INSERT OR IGNORE INTO tiktok_dm_media VALUES(?,?,?,?,NULL)",
               (ident,seq,item["key"],json.dumps(item,ensure_ascii=False,allow_nan=False)))


def record_media_analysis(db,ident,seq,analysis,vault=None):
    changed=db.execute("UPDATE tiktok_dm_media SET analysis=?,prepared=NULL WHERE thread=? AND seq=? AND analysis IS NULL",
                       (json.dumps(analysis,ensure_ascii=False,allow_nan=False),ident,seq)).rowcount
    if changed:_project(db,get(db,ident),vault,True)


def media_context(db,ident):
    return [dict(messageSeq=seq,message=text,content=json.loads(analysis)) for seq,text,analysis in db.execute(
        """SELECT m.seq,m.text,v.analysis FROM tiktok_dm_messages m JOIN tiktok_dm_media v
           ON v.thread=m.thread AND v.seq=m.seq WHERE m.thread=? AND v.analysis IS NOT NULL ORDER BY m.seq""",(ident,))]

def _profile(db, handle):
    if db.execute("""SELECT COUNT(*) FROM sqlite_master WHERE name IN
                     ('tiktok_study_profiles','vault_notes','vault_provenance')""").fetchone()[0] == 3:
        found = db.execute("""SELECT n.id,n.body FROM tiktok_study_profiles a
            JOIN vault_notes n ON n.id=a.overview JOIN vault_provenance p ON p.note_id=n.id
            WHERE a.handle=? AND p.writer=? AND n.archived=0 AND n.kind='person'""",
                           (handle, notes.WRITER)).fetchone()
        if found:
            return found
    return None, ""


def _intro(row):
    return f"TikTok direct messages between {row['account']} and {row['handle']}, observed on Android."


def _note(db, row):
    if row["note"] is not None:
        return db.execute("""SELECT n.body,p.writer FROM vault_notes n
            JOIN vault_provenance p ON p.note_id=n.id WHERE n.id=? AND n.archived=0""",
                          (row["note"],)).fetchone()


def _owner_memory(db, row):
    # Only an owner's revision of this particular conversation can supplement
    # its transcript. A profile is a separate reference, with separate provenance.
    if row["note"] is not None:
        return db.execute("""SELECT n.id,n.body FROM vault_links l
            JOIN vault_notes n ON n.id=l.dst JOIN vault_provenance p ON p.note_id=n.id
            WHERE l.src=? AND l.dst IS NOT ? AND n.archived=0 AND p.writer='owner'
            ORDER BY n.stamp DESC LIMIT 1""", (row["note"], row["profile"])).fetchone()


def _project(db, row, vault, changed):
    if vault is None:
        return
    profile, _ = _profile(db, row["handle"])
    if not (changed or row["profile"] != profile or row["note"] is None):
        return
    note = _note(db, row)
    # Do not overwrite an owner's revision or revive an archived note.
    previous = row["note"] if note and note[1] == WRITER else None
    links = [profile] if profile is not None else []
    if note and previous is None:
        links.append(row["note"])
    elif previous is not None:
        owner_note = _owner_memory(db, row)
        if owner_note:
            links.append(owner_note[0])
    lines = [_intro(row)]
    media_by_seq={m["messageSeq"]:m["content"] for m in media_context(db,row["id"])}
    for seq,direction,text in db.execute("SELECT seq,direction,text FROM tiktok_dm_messages WHERE thread=? ORDER BY seq",(row["id"],)):
        speaker=row["account"] if direction=="out" else row["handle"]
        lines.append(f"> {speaker} · "+text.replace("\n","\n> "))
        if seq in media_by_seq:
            lines.append("Shared video\n"+notes._semantic_body(media_by_seq[seq],"Shared video"))
    ident = vault._write(f"TikTok {row['handle']} · messages with {row['account']}",
                         "\n\n".join(lines), "fact", time.time(), links=links, i=previous,
                         writer=WRITER, confidence="observed Android conversation")
    db.execute("UPDATE tiktok_dm_threads SET note=?,profile=? WHERE id=?", (ident, profile, row["id"]))


def link_profile(db, vault, handle):
    """The profiler can finish after the last message or while the resident sleeps."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='tiktok_dm_threads'").fetchone():
        for row in list(_rows(db, "WHERE handle=? AND note IS NOT NULL", (handle,))):
            _project(db, row, vault, False)


def _additions(db, ident, messages):
    incoming = []
    for m in messages:
        if m.get("direction") not in ("in", "out") or not isinstance(m.get("text"), str) or not m["text"]:
            raise ValueError("Missing message direction or content.")
        key = str(m["key"]) if m.get("key") is not None else None
        incoming.append((m["direction"], m["text"], key))
    # A window ends at the live bottom of the open chat. Preserve multiplicity:
    # two identical bubbles in one read are distinct, reading them twice isn't.
    window = db.execute("""SELECT direction,text,remote_key FROM tiktok_dm_messages
                           WHERE thread=? ORDER BY seq DESC LIMIT ?""",
                        (ident, max(1, len(incoming))))
    previous = [tuple(m) for m in window]
    if not previous:
        return [], incoming
    previous.reverse()
    # A deeper scroll can recover history predating the first visible window.
    # Preserve those events without treating them as a fresh turn.
    if len(incoming) > len(previous):
        for i in range(len(incoming)-len(previous)+1):
            if previous[0] == incoming[i] and previous == incoming[i:i+len(previous)]:
                return incoming[:i], incoming[i+len(previous):]
    for n in range(min(len(incoming), len(previous)), 0, -1):
        if previous[-n] == incoming[0] and previous[-n:] == incoming[:n]:
            return [], incoming[n:]
    raise Gap("Read older TikTok messages to overlap the last recorded message.")


def observe(db, ident, messages, *, vault=None):
    row = get(db, ident)
    if not row or not row["enabled"] or row["ambiguous"] or not row["handle"]:
        raise ValueError("Select and verify this conversation before retaining messages.")
    older, added = _additions(db, ident, messages)
    if older:
        # Existing sequence IDs (including in-flight turn IDs) remain stable.
        start = db.execute("SELECT MIN(seq) FROM tiktok_dm_messages WHERE thread=?",
                           (ident,)).fetchone()[0] - len(older)
        db.executemany("INSERT INTO tiktok_dm_messages VALUES(?,?,?,?,?)",
                       ((ident, i, *m) for i, m in enumerate(older, start)))
    changed = bool(older or added) or not row["initialized"]
    if changed:
        first, awaiting = db.execute("SELECT first_new,awaiting FROM tiktok_dm_threads WHERE id=?",
                                     (ident,)).fetchone()
        seq = db.execute("SELECT COALESCE(MAX(seq),0) FROM tiktok_dm_messages WHERE thread=?",
                         (ident,)).fetchone()[0]
        turn, replies, pending = row["turn"], row["replies"], row["pending"]
        for direction, text, key in added:
            seq += 1
            db.execute("INSERT INTO tiktok_dm_messages VALUES(?,?,?,?,?)",
                       (ident, seq, direction, text, key))
            if not row["initialized"]:
                continue
            if direction == "in":
                if not pending:
                    first = seq
                pending += 1
                turn, replies, awaiting = seq, 0, None
            elif awaiting and db.execute("""UPDATE tiktok_dm_sends SET observed=?
                    WHERE operation=? AND text=? AND observed IS NULL""", (seq, awaiting, text)).rowcount:
                awaiting = None
            elif turn and db.execute("""UPDATE tiktok_dm_sends SET observed=? WHERE operation=(
                    SELECT operation FROM tiktok_dm_sends WHERE thread=? AND turn<? AND text=?
                    AND observed IS NULL ORDER BY turn DESC LIMIT 1)""", (seq, ident, turn, text)).rowcount:
                # A previous send can reach the UI *after* a new inbound. It
                # counts toward this interval but did not answer the new prompt.
                replies += 1
            else:
                # A manual response closes the outstanding turn as well.
                first, turn, pending, replies, awaiting = 0, 0, 0, 0, None
        db.execute("""UPDATE tiktok_dm_threads SET initialized=1,first_new=?,turn=?,pending=?,replies=?,
                      awaiting=?,version=version+1 WHERE id=?""",
                   (first, turn, pending, replies, awaiting, ident))
    db.execute("UPDATE tiktok_dm_threads SET unread=0 WHERE id=?", (ident,))
    _project(db, row, vault, changed)
    return get(db, ident)


def context(db, ident, *, turn=None):
    """Normal calls return only unanswered inbound turns. A specific turn
    allows the rest of one Qwen reply batch after each confirmed readback."""
    row = get(db, ident)
    if (not row or not row["enabled"] or not row["initialized"] or not row["turn"]
            or row["ambiguous"] or row["uncertain"] or row["replies"] >= MAX_REPLIES
            or (not row["pending"] if turn is None else turn != row["turn"])):
        return None
    first, floor = db.execute("""SELECT first_new, (SELECT MIN(seq) FROM tiktok_dm_messages WHERE thread=t.id)
                                 FROM tiktok_dm_threads t WHERE id=?""", (ident,)).fetchone()
    messages = history(db, ident)
    prior, batch = messages[:first-floor], messages[first-floor:]
    prior.extend(m for m in batch if m["direction"] == "out")
    profile, body = _profile(db, row["handle"])
    note = _note(db, row)
    owner_note = _owner_memory(db, row)
    memory = note[0] if note and note[1] == "owner" else owner_note[1] if owner_note else _intro(row)
    return dict(account=row["account"], handle=row["handle"], turn=row["turn"], version=row["version"],
                remaining=MAX_REPLIES - row["replies"], thread=prior,
                new=[m for m in batch if m["direction"] == "in"], memory=memory, note=row["note"],
                profile=body, profileNote=profile,
                sharedMedia=[m for m in media_context(db,ident) if m["messageSeq"]>=first],
                earlierSharedMedia=[m for m in media_context(db,ident) if m["messageSeq"]<first])


def reserve(db, ident, version, operation, text):
    """Consume an attempt exactly once, before Send. Lost ACKs cannot replay.
    The next confirmed outgoing permits continuation, a fresh inbound starts anew.
    """
    if not operation or not isinstance(text, str) or not text.strip():
        return False
    current = get(db, ident)
    if not current or current["version"] != version:
        return False
    batch_size = current["pending"]
    changed = db.execute("""UPDATE tiktok_dm_threads SET replies=replies+1,pending=0,awaiting=?,version=version+1
        WHERE id=? AND version=? AND enabled=1 AND initialized=1 AND handle IS NOT NULL
        AND ambiguous=0 AND turn>0 AND replies<? AND awaiting IS NULL
        AND NOT EXISTS(SELECT 1 FROM tiktok_dm_sends WHERE operation=?)""",
                         (operation, ident, version, MAX_REPLIES, operation)).rowcount
    if changed:
        db.execute("""INSERT INTO tiktok_dm_sends(operation,thread,turn,text,batch_size)
                      SELECT ?,id,turn,?,? FROM tiktok_dm_threads WHERE id=?""",
                   (operation, text, batch_size, ident))
    return bool(changed)

def not_started(db, operation):
    """Only a native pre-input rejection can return an attempt to this turn.

    A lost ACK, uncertain physical input, and a tap that started are all
    different from a confirmed non-start. Fresh commands use fresh IDs.
    """
    row = db.execute("""SELECT thread,turn,batch_size FROM tiktok_dm_sends
                        WHERE operation=? AND observed IS NULL""", (operation,)).fetchone()
    if not row:
        return
    db.execute("""UPDATE tiktok_dm_threads SET replies=replies-1,pending=?,awaiting=NULL,
                  version=version+1 WHERE id=? AND turn=? AND awaiting=?""",
               (row[2], row[0], row[1], operation))
    db.execute("UPDATE tiktok_dm_sends SET observed=-1 WHERE operation=?", (operation,))
