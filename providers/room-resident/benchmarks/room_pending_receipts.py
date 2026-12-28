"""Read-only aggregate evidence during the currently outstanding physical action.

No prompts, response bodies, Android targets, external input, transcripts or
operation identifiers are returned. Uses receipt timestamps from the live DB.
"""
import json
from pathlib import Path
import sqlite3
import time


def receipts(data):
    db = sqlite3.connect((data/'room.sqlite').as_uri()+'?mode=ro',uri=True)
    try:
        db.execute('BEGIN')
        s = json.loads(db.execute('SELECT data FROM state WHERE id=1').fetchone()[0])
        a = s.get('activity') or {}
        begin = a.get('start')
        now = time.time()
        if not begin or not 0 < begin < now:
            return {'eligible':False}
        def rows(sql):
            return db.execute(sql,(begin,now)).fetchall()
        return dict(eligible=True, action=a.get('action'),ageSeconds=round(now-begin,2),
                    goalRevision=((s.get('residentMind') or {}).get('novaGoal') or {}).get('revision'),
                    phoneHeld=s.get('phoneHeld'),grip=bool(s.get('fabricHold')),
                    elapsed=(a.get('physicalFrame') or {}).get('elapsed'),
                    quilt=(s.get('quiltSurface') or {}).get('seq'),
                    messages=rows('SELECT sender,count(*) FROM messages WHERE stamp BETWEEN ? AND ? GROUP BY sender'),
                    linkedReplies=rows('''SELECT count(*),round(min(o.stamp-i.stamp),3),round(max(o.stamp-i.stamp),3)
                         FROM room_reply_links r JOIN messages o ON o.id=r.outgoing JOIN messages i ON i.id=r.incoming
                         WHERE i.stamp BETWEEN ? AND ? AND o.stamp>=i.stamp''')[0],
                    models=rows('''SELECT kind,model,status,count(*),min(elapsed),round(avg(elapsed),2),max(elapsed)
                         FROM model_calls WHERE started BETWEEN ? AND ? GROUP BY kind,model,status ORDER BY count(*) DESC LIMIT 16'''),
                    android=rows('''SELECT json_extract(body,'$.confidence'),count(*) FROM
                         (SELECT body FROM resident_experience_events ORDER BY seq DESC LIMIT 3000)
                         WHERE json_extract(body,'$.at') BETWEEN ? AND ? AND json_extract(body,'$.action')='phone'
                         AND json_extract(body,'$.kind')='action result' GROUP BY 1'''))
    finally:
        db.close()


if __name__ == '__main__':
    print(json.dumps(receipts(Path.home()/'.local/share/biome-room/data')))
