"""Authoritative Room reply and perception receipts.

A conversation can contain unrelated exchanges. Links are explicit actual
message IDs, not guessed relationship, content equality or chronology.
"""
def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS room_reply_links(
        outgoing INTEGER NOT NULL,incoming INTEGER NOT NULL,
        PRIMARY KEY(outgoing,incoming))""")
    db.execute("""CREATE TABLE IF NOT EXISTS room_message_provenance(
        message INTEGER PRIMARY KEY,addressed_to TEXT,thought TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS room_operation_receipts(
        operation TEXT PRIMARY KEY,digest TEXT NOT NULL,outcome TEXT NOT NULL)""")
    db.execute("CREATE TABLE IF NOT EXISTS room_perception_legacy(id INTEGER PRIMARY KEY,watermark INTEGER NOT NULL)")
    db.execute("""CREATE TABLE IF NOT EXISTS room_perception(
        message INTEGER PRIMARY KEY,thought TEXT,perceived_at REAL)""")

def establish_legacy_watermark(db,watermark):
    # Migration preserves exactly the old representation, not invented
    # individual message receipts. Future observations are recorded per ID.
    db.execute("INSERT OR IGNORE INTO room_perception_legacy VALUES(1,?)",(watermark,))

def _perceived_state(message,row,legacy):
    if row:return dict(perceived=True,perceptionSource='individual observation receipt',perceivedAt=row[1])
    if legacy and message<=legacy[0]:return dict(perceived=True,perceptionSource='legacy read-through watermark; individual observation unknown')
    return dict(perceived=False,perceptionSource='no individual receipt')

def perceived_state(db,message):
    row=db.execute("SELECT message,perceived_at FROM room_perception WHERE message=?",(message,)).fetchone()
    legacy=None if row else db.execute("SELECT watermark FROM room_perception_legacy WHERE id=1").fetchone()
    return _perceived_state(message,row,legacy)

def incoming(db,after=None):
    """Read one perception snapshot instead of re-reading each message under the world lock."""
    legacy=db.execute("SELECT watermark FROM room_perception_legacy WHERE id=1").fetchone()
    sql="""SELECT m.id,m.sender,m.body,m.stamp,m.photo,p.message,p.perceived_at
        FROM messages m LEFT JOIN room_perception p ON p.message=m.id
        WHERE m.sender IN ('owner','coach')"""
    if after is not None:sql+=" AND m.id>?"
    for row in db.execute(sql+" ORDER BY m.id",() if after is None else (after,)):
        yield row, _perceived_state(row[0],row[5:] if row[5] is not None else None,legacy)

def reply_index(db):
    """Same resident-only links and ordering as outbound_ids, in one pass."""
    result={}
    for incoming,outgoing in db.execute("""SELECT l.incoming,l.outgoing FROM room_reply_links l
            JOIN messages m ON m.id=l.outgoing AND m.sender='resident' ORDER BY l.outgoing"""):
        result.setdefault(incoming,[]).append(outgoing)
    return result

def _metadata(sender):
    return dict(channel='room',author=sender,recipientRoles=[x for x in ('resident','owner','coach') if x!=sender])

def incoming_metadata(sender,replies,perception):
    return dict(_metadata(sender),linkedResidentReplyIds=replies,**perception)

def pending(db):
    return db.execute("""SELECT id,sender,body,stamp FROM messages
        WHERE sender IN ('owner','coach')
          AND id>coalesce((SELECT watermark FROM room_perception_legacy WHERE id=1),0)
          AND NOT EXISTS(SELECT 1 FROM room_perception WHERE message=messages.id)
        ORDER BY id""").fetchall()

def perceived(db,ids,thought=None,at=None):
    for value in ids:
        row=db.execute("SELECT sender FROM messages WHERE id=?",(value,)).fetchone()
        if row and row[0] in ('owner','coach'):
            db.execute("INSERT OR IGNORE INTO room_perception VALUES(?,?,?)",(value,thought,at))

def reply_ids(db,message):
    return [r[0] for r in db.execute("SELECT incoming FROM room_reply_links WHERE outgoing=? ORDER BY incoming",(message,))]

def outbound_ids(db,message):
    return [r[0] for r in db.execute("""SELECT l.outgoing FROM room_reply_links l
        JOIN messages m ON m.id=l.outgoing AND m.sender='resident'
        WHERE l.incoming=? ORDER BY l.outgoing""",(message,))]

def message_metadata(db,message):
    row=db.execute("SELECT sender FROM messages WHERE id=?",(message,)).fetchone()
    if not row:return {}
    import json
    result=_metadata(row[0])
    if row[0]=='resident':
        refs=reply_ids(db,message)
        if refs:result['replyToMessageIds']=refs
        meta=db.execute("SELECT addressed_to,thought FROM room_message_provenance WHERE message=?",(message,)).fetchone()
        if meta and meta[0]:result['addressedTo']=json.loads(meta[0])
    else:
        return incoming_metadata(row[0],outbound_ids(db,message),perceived_state(db,message))
    return result

def operation_receipt(db,operation,digest):
    import json
    row=db.execute("SELECT digest,outcome FROM room_operation_receipts WHERE operation=?",(operation,)).fetchone()
    if not row:return None
    if row[0]!=digest:raise ValueError('Room delivery receipt conflict')
    return json.loads(row[1])

def save_operation(db,operation,digest,outcome):
    import json
    db.execute("INSERT INTO room_operation_receipts VALUES(?,?,?)",(operation,digest,json.dumps(outcome,ensure_ascii=False,sort_keys=True)))

def record_reply(db,outgoing,refs,addressed_to=None,thought=None):
    import json
    for mid in refs:db.execute("INSERT OR IGNORE INTO room_reply_links VALUES(?,?)",(outgoing,mid))
    addressed=[x for x in (addressed_to or []) if x in ('owner','coach')]
    db.execute("INSERT OR REPLACE INTO room_message_provenance VALUES(?,?,?)",(outgoing,json.dumps(addressed),thought))

def migrate_links(db,mind):
    # Prior gold stored links in its own conversation notes. Only migrate
    # pairs that still name actual resident/owner-or-coach message rows.
    for mid,entry in mind.get('roomThreads',{}).items():
        if not str(mid).isdecimal():continue
        for outgoing in entry.get('replyIds',[]):
            if type(outgoing) is int:
                db.execute("""INSERT OR IGNORE INTO room_reply_links(outgoing,incoming)
                    SELECT a.id,b.id FROM messages a,messages b WHERE a.id=? AND a.sender='resident'
                    AND b.id=? AND b.sender IN ('owner','coach')""",(outgoing,int(mid)))
