"""The resident's local notebook. SQLite is authoritative; Markdown is a private projection.

Use the world's lock and open transaction for edits. Call export only after commit.
The model gets data and numeric references. It never chooses paths or reads files.
"""
from datetime import datetime
import hashlib
import heapq
import html
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import unicodedata


OPS = ['save', 'revise', 'archive', 'recall']
KINDS = ['fact', 'person', 'preference', 'project', 'goal', 'skill', 'episode']
NOTE_SCHEMA = {'type':'object', 'additionalProperties':False, 'properties':{
    'op':{'type':'string', 'enum':OPS},
    'id':{'type':'integer', 'minimum':1},
    'title':{'type':'string','description':'Optional for save; if omitted or blank, a title is derived from the body.'}, 'kind':{'type':'string', 'enum':KINDS},
    'body':{'type':'string'}, 'query':{'type':'string'},
    'links':{'type':'array','items':{'type':'integer','minimum':1},'description':'IDs of notebook notes, not experience event IDs.'},
    'experienceRefs':{'type':'array','items':{'type':'integer','minimum':1},'description':'IDs of actual experience-history events, not notebook notes.'},
}}
GUIDE = """
You keep a private linked notebook. Notes can be mistaken. Their sources describe what
was measured at the time. Treat interpretations and candidate skills as revisable.
Keep your own interests, people, preferences, projects, goals and learned skills across days.
Use remember for a brief durable takeaway with an ordinary action, not a transcript. Never save
passwords, codes, account identifiers, raw messages or screen contents. Do not invent history.
For deliberate notebook work choose action memory and one target:
save with note {body,kind,optional title,links} using kind fact, person, preference, project, goal, skill or episode. A missing title is derived from the body.
Optional links are existing numeric note IDs. Revise by id with the corrected body. Archive by id.
Recall by query or id if needed, then use the returned memories and continue the original task.
Example {"action":"memory","target":"recall","note":{"query":"painting"},"intent":"Find my plan","text":""}.
Avoid repeated lookups. A plan is not proof an action happened.
"""

_STOP = set('a an i to it of in my me or if for we she him her you us as the this that with from '
            'have been what when where would want will about their your just they then please'.split())
_GENERIC = set('remember wants owner asked likes favorite prefers really need working project '
               'goal still trying today going ready saved phone room'.split())


class NoteError(ValueError):
    """An editor error with a public reason code and no note contents."""
    def __init__(self,code,message):
        self.code=code
        super().__init__(message)


def _clean(value, maximum, *, owner=False):
    if not isinstance(value, str):
        raise ValueError('Use a short plain-text note')
    value = ' '.join(unicodedata.normalize('NFKC',value).split())
    if not value or len(value)>maximum:
        raise ValueError(f'Use 1 to {maximum} characters for this note field')
    return value


def _body(value):
    # Body storage is lossless; shorten only context presentation when needed.
    if not isinstance(value,str) or not value.strip():
        raise ValueError('Provide non-empty note text')
    return value


def _tokens(value):
    text=''.join(c for c in unicodedata.normalize('NFKD',value.casefold()) if not unicodedata.combining(c))
    words = re.findall(r'[^\W_]+',text)
    return list(dict.fromkeys(w for w in words if w not in _STOP and len(w)>1))[:20]


def _iso(stamp):
    return datetime.fromtimestamp(stamp).astimezone().isoformat(timespec='seconds')


def _valid_id(i):
    return type(i) is int and 0<i<2**63


def automatic_note(note, *, explicitly_recalled=False):
    """Automatic evidence search need not replay its own unsupported prose.
    Keep source identity and citation outcomes; deliberate recall is lossless.
    """
    if explicitly_recalled or note.get('source') in ('owner','journal','action log'):
        return note
    if note.get('kind') not in ('fact','episode','skill') or note.get('status') == 'historical measurement':
        return note
    fields = note.get('sources') or []
    if any(f.get('measured') for f in fields):
        return note
    # A thought or unknown delivery citation does not support factual prose.
    result = dict(note)
    result.pop('note',None)
    result.pop('title',None)
    result.update(contentOmitted=True,contextLookupId='memory:'+str(note['id']),
                  automaticRecall='Unsupported resident-authored interpretation; full prose available by explicit recall, not evidence of an event.')
    return result


def model_note(note, observation=None):
    """Separate the author's interpretation from what the cited events measured."""
    result = {k: note[k] for k in ('id','title','kind','note','when','source','status','confidence','contentOmitted','contextLookupId','automaticRecall')
              if k in note}
    result.setdefault('status', 'unverified')
    if result.get('kind') == 'fact' and result['status'] != 'historical measurement':
        result['kind'] = 'hypothesis' if result.get('source') != 'owner' else 'report'
    if result.get('kind') == 'skill':
        result['kind'] = 'candidate skill'
    fields = note.get('sources', [])
    if fields:
        result['experienceRefs'] = [f['id'] for f in fields]
        result['citationTypes'] = sorted({str(f.get('confidence') or f.get('kind') or 'unknown') for f in fields})
        if result.get('automaticRecall'):
            result['citationOutcomes'] = [{k:f[k] for k in ('id','kind','action','target','confidence','status','goalOutcome','endpoint') if k in f} for f in fields]
        # A skill may cite competing approaches. Keep each reported finding
        # tied to its own method, including failures and uncertain delivery.
        if note.get('kind') == 'skill':
            findings = {}
            for f in fields:
                if 'action' not in f or not ('confidence' in f or 'status' in f):
                    continue
                key = tuple((k,f[k]) for k in ('action','target','confidence','status','endpoint','goalOutcome')
                            if k in f)
                if key in findings:
                    prior = findings[key]
                    prior['citations'] = prior.get('citations', 1) + 1
                else:
                    findings[key] = dict(key, id=f['id'])
            if findings:
                result['sourceFindings'] = list(findings.values())
    # Latest per field, by observation time rather than note creation or insertion.
    latest = {}
    for row in sorted(fields, key=lambda f: (f['at'] if isinstance(f.get('at'),(float,int)) else 0, f['id'])):
        for name, value in row.get('measured', {}).items():
            latest[name] = dict(event=row['id'], at=row.get('at'), value=value)
    if latest:
        result['historicalMeasurements'] = latest
    current = observation or {}
    android = current.get('android') or {}
    for name, prior in latest.items():
        if name == 'android.package':
            from resident_grounding import current_device
            if not current_device(android):
                continue
            now = android.get('package')
        else:
            now = current.get(name)
        if now is not None and now != prior['value']:
            result.setdefault('differsNow', {})[name] = now
    return result


def related_notes(db, event_ids):
    """Return current citations before historical graph links, scoped to local notes."""
    if not event_ids:
        return
    rows = db.execute('''SELECT n.id,n.title,n.kind,p.writer,
            max(EXISTS (SELECT 1 FROM json_each(p.refs) WHERE value=l.event_id)) AS cited
        FROM json_each(?) src JOIN resident_experience_skill_links l ON l.event_id=src.value
        JOIN vault_notes n ON n.id=l.note_id LEFT JOIN vault_provenance p ON p.note_id=n.id
        WHERE n.archived=0 AND NOT EXISTS (SELECT 1 FROM app_guides a WHERE a.note_id=n.id)
        GROUP BY n.id ORDER BY cited DESC,n.stamp DESC,n.id DESC''', (json.dumps(event_ids),))
    for ident,title,kind,source,cited in rows:
        yield ident,title,kind,source,bool(cited)


class Vault:
    def __init__(self, db, path):
        self.db=db
        self.root=None if str(path) in ('',':memory:') else Path(path).absolute().parent/'Memory'
        self.error=''
        # Do not use executescript, which commits unrelated pending edits.
        for statement in (
            'CREATE TABLE IF NOT EXISTS vault_notes(id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'title TEXT, kind TEXT, body TEXT, stamp REAL, archived INTEGER DEFAULT 0, auto INTEGER DEFAULT 0)',
            'CREATE TABLE IF NOT EXISTS app_guides(note_id INTEGER PRIMARY KEY, package TEXT NOT NULL)',
            'CREATE INDEX IF NOT EXISTS guides_by_app ON app_guides(package)',
            'CREATE INDEX IF NOT EXISTS vault_recent ON vault_notes(archived,stamp DESC,id DESC)',
            'CREATE INDEX IF NOT EXISTS vault_title ON vault_notes(title COLLATE NOCASE)',
            'CREATE TABLE IF NOT EXISTS vault_links(src INTEGER,dst INTEGER,PRIMARY KEY(src,dst))',
            'CREATE INDEX IF NOT EXISTS vault_backlinks ON vault_links(dst,src)',
            'CREATE TABLE IF NOT EXISTS resident_experience_skill_links(note_id INTEGER,event_id INTEGER,PRIMARY KEY(note_id,event_id))',
            'CREATE TABLE IF NOT EXISTS vault_unresolved_refs(note_id INTEGER,field TEXT,value TEXT,reason TEXT,PRIMARY KEY(note_id,field,value))',
            'CREATE TABLE IF NOT EXISTS vault_provenance(note_id INTEGER PRIMARY KEY,writer TEXT,confidence TEXT,refs TEXT)',
            'CREATE TABLE IF NOT EXISTS vault_meta(k TEXT PRIMARY KEY,v TEXT)',
            'CREATE TABLE IF NOT EXISTS vault_retired(digest TEXT PRIMARY KEY)',
            'CREATE TABLE IF NOT EXISTS vault_files(id INTEGER PRIMARY KEY,digest TEXT,dirty INTEGER)',
        ):
            db.execute(statement)
        try:
            db.execute('CREATE VIRTUAL TABLE IF NOT EXISTS vault_fts USING fts5(title,body)')
            db.execute('SELECT rowid FROM vault_fts LIMIT 0')
            self.fts=True
        except sqlite3.OperationalError:
            self.fts=False
        if self.fts and self._meta('indexed')!='yes':
            db.execute('DELETE FROM vault_fts')
            db.execute('INSERT INTO vault_fts(rowid,title,body) SELECT id,title,body FROM vault_notes WHERE archived=0')
            self._set('indexed','yes')
        elif not self.fts:
            self._set('indexed','no')
        if not self._meta('migrated'):
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories'").fetchone():
                for stamp,body in db.execute('SELECT stamp,note FROM memories ORDER BY id'):
                    self._remember(body,stamp,writer='legacy')
            self._set('migrated','yes')
            self._dirty(0)
        elif self.root and not self.root.exists():
            # Restore an absent projection from the authoritative notebook.
            db.execute('UPDATE vault_files SET dirty=1')
            self._dirty(0)
        if not self._meta('provenance'):
            # Never reinterpret old authored categories or confidence prefixes
            # as evidence. Reproject prior files via the guarded outbox.
            db.execute('UPDATE vault_files SET dirty=1')
            self._set('provenance','1')

    def _meta(self,key):
        row=self.db.execute('SELECT v FROM vault_meta WHERE k=?',(key,)).fetchone()
        return row[0] if row else ''

    def _set(self,key,value):
        self.db.execute('INSERT OR REPLACE INTO vault_meta VALUES(?,?)',(key,value))

    def _dirty(self,*ids):
        if self.root is not None:
            self.db.executemany('INSERT INTO vault_files(id,dirty) VALUES(?,1) '
                                'ON CONFLICT(id) DO UPDATE SET dirty=1',((i,) for i in set(ids)))

    def _edges(self,i,reverse=False,limit=-1):
        src,dst=('dst','src') if reverse else ('src','dst')
        rows=self.db.execute(f'SELECT n.id,n.title FROM vault_links l JOIN vault_notes n ON n.id=l.{dst} '
                             f'WHERE l.{src}=? AND n.archived=0 ORDER BY n.stamp DESC,n.id DESC LIMIT ?',
                             (i,limit))
        return [dict(id=j,title=t) for j,t in rows]

    def _get(self,i,limit=8,*,include_archived=False):
        row=self.db.execute('SELECT title,kind,body,stamp FROM vault_notes WHERE id=? AND (archived=0 OR ?)',(i,include_archived)).fetchone()
        if row:
            title,kind,body,stamp=row
            refs=[x[0] for x in self.db.execute('SELECT event_id FROM resident_experience_skill_links WHERE note_id=? ORDER BY event_id',(i,))]
            source,confidence,declared=self.db.execute('SELECT writer,confidence,refs FROM vault_provenance WHERE note_id=?',(i,)).fetchone() or ('legacy',None,'[]')
            import resident_experience
            cited=refs if source=='legacy' else sorted(set(refs).intersection(json.loads(declared)))
            sources=resident_experience.source_summaries(self.db,cited)
            status={'skill':'untested interpretation','project':'intention','goal':'intention',
                    'preference':'subjective','episode':'recollection'}.get(kind,'hypothesis')
            if source=='owner':status='reported'
            elif source=='legacy':status='unverified'
            elif source=='action log':status='recorded feedback'
            elif source=='resident reflection':status='reflection'
            elif kind=='fact':
                # A controlled, single field=value claim can be compared exactly.
                # A true subclaim never proves surrounding prose, title or causation.
                for event in sources:
                    for name,value in event.get('measured',{}).items():
                        if body.strip()==name+'='+json.dumps(value,ensure_ascii=False):
                            status='historical measurement'
            return dict(id=i,title=title,kind=kind,note=body,when=_iso(stamp),
                        source=source,status=status,sources=sources,**({'confidence':confidence} if confidence else {}),
                        links=self._edges(i,False,limit),backlinks=self._edges(i,True,limit),
                        experienceRefs=refs,
                        unresolvedRefs=[dict(field=x[0],value=json.loads(x[1]),reason=x[2]) for x in self.db.execute('SELECT field,value,reason FROM vault_unresolved_refs WHERE note_id=? ORDER BY field,value',(i,))])

    def _neighbors(self,i):
        return {r[0] for r in self.db.execute(
            'SELECT dst FROM vault_links WHERE src=? UNION SELECT src FROM vault_links WHERE dst=?',(i,i))}

    def _remove(self,i,prune=False):
        self._dirty(0,i,*self._neighbors(i))
        self.db.execute('DELETE FROM vault_links WHERE src=? OR dst=?',(i,i))
        if self.fts:
            self.db.execute('DELETE FROM vault_fts WHERE rowid=?',(i,))
        if prune:
            self.db.execute('DELETE FROM vault_provenance WHERE note_id=?',(i,))
            self.db.execute('DELETE FROM resident_experience_skill_links WHERE note_id=?',(i,))
            self.db.execute('DELETE FROM vault_unresolved_refs WHERE note_id=?',(i,))
            self.db.execute('DELETE FROM vault_notes WHERE id=?',(i,))
        else:
            self.db.execute('UPDATE vault_notes SET archived=1 WHERE id=?',(i,))

    def _bind_references(self,i,links=None,experience_refs=None):
        # Reference resolution is supplementary evidence, never a note-save condition.
        # If the declared namespace resolves, use it. Otherwise recover an
        # unambiguous reference in the other namespace or retain it unresolved.
        if links is None and experience_refs is None:return {}
        event_table=self.db.execute("SELECT 1 FROM sqlite_master WHERE name='resident_experience_events'").fetchone()
        notes=set();events=set();recovered=0;unresolved=0
        for field,values in (('links',links),('experienceRefs',experience_refs)):
            if values is None:continue
            for value in values if isinstance(values,(list,tuple)) else [values]:
                valid=_valid_id(value)
                note_exists=valid and value!=i and self.db.execute('SELECT 1 FROM vault_notes WHERE id=? AND archived=0',(value,)).fetchone()
                event_exists=valid and event_table and self.db.execute('SELECT 1 FROM resident_experience_events WHERE seq=?',(value,)).fetchone()
                if field=='links' and note_exists:notes.add(value)
                elif field=='experienceRefs' and event_exists:events.add(value)
                elif field=='links' and event_exists:events.add(value);recovered+=1
                elif field=='experienceRefs' and note_exists:notes.add(value);recovered+=1
                else:
                    reason='Self reference' if field=='links' and valid and value==i else 'Unknown or unavailable reference'
                    try:encoded=json.dumps(value,ensure_ascii=False,allow_nan=False)
                    except (ValueError,TypeError):encoded=json.dumps(str(value),ensure_ascii=False)
                    self.db.execute('INSERT OR IGNORE INTO vault_unresolved_refs VALUES(?,?,?,?)',(i,field,encoded,reason))
                    unresolved+=1
        # Invalid-only references do not erase prior valid edges. An explicit
        # empty notebook-link list still clears the existing outgoing edges.
        old=self._neighbors(i)
        if isinstance(links,(list,tuple)) and (not links or notes):
            self.db.execute('DELETE FROM vault_links WHERE src=?',(i,))
        self.db.executemany('INSERT OR IGNORE INTO vault_links VALUES(?,?)',((i,j) for j in sorted(notes)))
        self.db.executemany('INSERT OR IGNORE INTO resident_experience_skill_links VALUES(?,?)',((i,j) for j in sorted(events)))
        self._dirty(0,i,*old,*self._neighbors(i))
        return dict(recovered=recovered,unresolved=unresolved)

    def _write(self,title,body,kind,now,links=None,i=None,auto=False,*,owner=False,experience_refs=None,reference_receipt=None,writer='resident',confidence=None):
        title=_clean(title,96,owner=owner)
        body=_body(body)
        if kind not in KINDS:
            raise ValueError('Choose a notebook kind')
        # Unlinked notes (including legacy memories) should still find their
        # neighborhood. Explicit links, including [], take precedence. Keep
        # previously authored edges when correcting only a note's text.
        if links is None and i is None:
            links=self._related(title,body)
        if i is None:
            i=self.db.execute('INSERT INTO vault_notes(title,kind,body,stamp,auto) VALUES(?,?,?,?,?)',
                              (title,kind,body,now,auto)).lastrowid
        else:
            self._dirty(*self._neighbors(i))
            self.db.execute('UPDATE vault_notes SET title=?,kind=?,body=?,stamp=?,auto=? WHERE id=?',
                            (title,kind,body,now,auto,i))
        receipt=self._bind_references(i,links,experience_refs)
        # The graph can retain historical associations across revisions. Only
        # explicit current citations are evidence candidates for this wording.
        declared=[]
        if isinstance(experience_refs,list):
            resolved={r[0] for r in self.db.execute('SELECT event_id FROM resident_experience_skill_links WHERE note_id=?',(i,))}
            declared=[x for x in experience_refs if _valid_id(x) and x in resolved]
        self.db.execute('INSERT OR REPLACE INTO vault_provenance VALUES(?,?,?,?)',
                        (i,'owner' if owner else writer,confidence,json.dumps(declared)))
        if reference_receipt is not None:reference_receipt.update(receipt)
        if self.fts:
            self.db.execute('INSERT OR REPLACE INTO vault_fts(rowid,title,body) VALUES(?,?,?)',(i,title,body))
        self._dirty(0,i,*self._neighbors(i))
        return i

    def _remember(self,body,now,*,writer='resident'):
        try:
            body=_body(body)
        except ValueError:
            return None
        # An old conversation can still contain a fact that was corrected.
        # Only deliberate notebook actions may bring that fact back.
        digest=hashlib.sha256(body.casefold().encode()).hexdigest()
        if self.db.execute('SELECT 1 FROM vault_retired WHERE digest=?',(digest,)).fetchone():
            return None
        row=self.db.execute('SELECT id FROM vault_notes WHERE body=? AND archived=0',(body,)).fetchone()
        if row:
            return row[0]
        if self._retired('body',body):return None
        return self._write(body[:64],body,'fact',now,writer=writer)

    def _retire(self,kind,value):
        digest=self._key(kind,value)
        self.db.execute('INSERT OR IGNORE INTO vault_retired VALUES(?)',(digest,))

    @staticmethod
    def _key(kind,value):
        return hashlib.sha256((kind+':'+ ' '.join(value.casefold().split())).encode()).hexdigest()

    def _retired(self,kind,value):
        return bool(self.db.execute('SELECT 1 FROM vault_retired WHERE digest=?',
                                    (self._key(kind,value),)).fetchone())

    def project(self,title,summary,now,links=None):
        """Keep a stable identity for a named objective as new evidence arrives."""
        try:
            title=_clean(title,96)
            if self._retired('project',title) or self._retired('body',summary):
                return None
            row=self.db.execute("SELECT id,body FROM vault_notes WHERE title=? COLLATE NOCASE "
                                "AND kind='project' AND archived=0",(title,)).fetchone()
            if row and row[1]==summary and links is None:
                return row[0]
            return self._write(title,summary,'project',now,links,row[0] if row else None)
        except ValueError:
            return None

    def episode(self,title,summary,now,links=(),*,writer='journal',confidence=None):
        """Retain the origin of a short journal entry separately from its text."""
        try:
            title=_clean(title,96)
            summary=_body(summary)
            if self._retired('body',summary):return None
            row=self.db.execute('SELECT id FROM vault_notes JOIN vault_provenance ON id=note_id '
                                'WHERE auto=1 AND title=? AND body=? AND writer=? '
                                'AND archived=0 AND stamp>=?',(title,summary,writer,now-86400)).fetchone()
            if row:
                return row[0]
            i=self._write(title,summary,'episode',now,links,auto=True,writer=writer,confidence=confidence)
        except ValueError:
            return None
        return i

    def experience(self,action,observation,confidence,now,*,before=None,after=None):
        # Observed feedback may be useful even when an action did not start.
        # Never confuse an accepted input with a verified external outcome.
        context=''
        if before:
            changed={k:v for k,v in before.items() if after is not None and k in after and v!=after[k]}
            if changed:
                context='; observed change '+', '.join(f'{k}={v} → {after[k]}' for k,v in changed.items())
            elif confidence=='observed failure':
                context='; observed before '+', '.join(f'{k}={v}' for k,v in before.items())
        return self.episode('Experience · '+str(action)[:65],
                            str(confidence)+': '+str(observation)[:200]+context[:100],now,
                            writer='action log',confidence=confidence)

    def apply(self,decision,now,*,owner=False,writer='resident'):
        """Apply only the intentional note fields of an accepted decision."""
        note=decision.get('note')
        explicit=decision.get('action')=='memory'
        focus=[]
        result=''
        reference_receipt={}
        if explicit or note:
            if note is None: note={}
            if not isinstance(note,dict):
                raise ValueError('Supply a note object')
            op=decision.get('target') if explicit else note.get('op','save')
            if op not in OPS or note.get('op',op)!=op:
                raise ValueError('Choose one valid memory operation')
            i=note.get('id')
            if i is not None and not _valid_id(i):
                raise ValueError('Use a numeric note ID')
            if op=='recall':
                query='#'+str(i) if i else _clean(note.get('query') or note.get('title'),200)
                focus=[n['id'] for n in self.search(query,4)]
                result=f'Found {len(focus)} matching notes'
            elif op in ('archive','revise'):
                old=self._get(i) if i else None
                if not old:
                    raise ValueError('Choose an existing note by ID')
                if op=='archive':
                    self._remove(i)
                    result=f'Archived note #{i}'
                else:
                    body=_body(note.get('body'))
                    title=body[:64] if old['title']==old['note'][:64].strip() else old['title']
                    self._write(note.get('title',title),body,note.get('kind',old['kind']),
                                now,note.get('links'),i,owner=owner,writer=writer,experience_refs=note.get('experienceRefs'),reference_receipt=reference_receipt)
                    result=f'Revised note #{i}'
                if op=='archive' or old['note']!=note.get('body'):
                    digest=hashlib.sha256(old['note'].casefold().encode()).hexdigest()
                    self.db.execute('INSERT OR IGNORE INTO vault_retired VALUES(?)',(digest,))
            else:
                body=_body(note.get('body'))
                if not owner and self._retired('body',body):
                    return 'Skipped previously deleted note'
                supplied=note.get('title')
                derived=not owner and (supplied is None or isinstance(supplied,str) and not supplied.strip())
                if derived:
                    # Use the notebook's existing body-derived title convention.
                    # Only the label is shortened; the authored body is intact.
                    title=body[:64].strip()
                    if len(body)>64 and not body[64].isspace() and ' ' in title:
                        title=title.rsplit(' ',1)[0]
                    try:title=_clean(title,96)
                    except ValueError:title='Memory note'
                else:title=_clean(supplied,96,owner=owner)
                def matching(label):
                    return self.db.execute('SELECT id,body FROM vault_notes WHERE title=? COLLATE NOCASE AND archived=0',
                                           (label,)).fetchone()
                row=matching(title)
                if derived:
                    base=title;index=2
                    while row and row[1]!=body:
                        title=f'{base} · {index}';index+=1
                        row=matching(title)
                if row and row[1]!=body:
                    raise NoteError('duplicate',f'Title exists. Revise note #{row[0]} to correct it')
                if row:
                    i=row[0]
                    reference_receipt.update(self._bind_references(i,note.get('links'),note.get('experienceRefs')))
                else:
                    i=self._write(title,body,note.get('kind','fact'),now,note.get('links'),owner=owner,writer=writer,
                                  experience_refs=note.get('experienceRefs'),reference_receipt=reference_receipt)
                result=f'Saved note #{i}'
        elif decision.get('remember'):
            i=self._remember(decision['remember'],now,writer=writer)
            if i: result=f'Saved note #{i}'
        if focus or self._meta('focus'):
            self._set('focus',json.dumps(focus) if focus else '')
        if reference_receipt.get('recovered'):result+="; resolved %d reference(s) in the other evidence namespace"%reference_receipt['recovered']
        if reference_receipt.get('unresolved'):result+="; retained %d unresolved reference(s) separately"%reference_receipt['unresolved']
        return result

    def _related(self,title,body):
        terms={w for w in _tokens(title+' '+body) if len(w)>=4 and w not in _GENERIC}
        links=[]
        if not terms:
            return []
        for (i,) in self._matches(sorted(terms),12):
            name,content,kind=self.db.execute('SELECT title,body,kind FROM vault_notes WHERE id=?',(i,)).fetchone()
            named=kind in ('person','project','goal','skill') and name.casefold() in body.casefold()
            if named or len(terms.intersection(_tokens(name+' '+content)))>=2:
                links.append(i)
                if len(links)==2: break
        return links

    def _matches(self,words,limit):
        if self.fts:
            # Compile terms ourselves. Never let user syntax become an FTS expression.
            expr=' OR '.join('"'+w+'"*' for w in words)
            return self.db.execute('SELECT rowid FROM vault_fts WHERE vault_fts MATCH ? '
                                   'ORDER BY bm25(vault_fts,5.0,1.0),rowid DESC LIMIT ?',(expr,limit))
        def scores():
            for i,title,body,stamp in self.db.execute(
                    'SELECT id,title,body,stamp FROM vault_notes WHERE archived=0'):
                heading=title.casefold()
                content=body.casefold()
                score=sum(5*(w in heading)+(w in content) for w in words)
                if score: yield score,stamp,i
        return [(i,) for _,_,i in heapq.nlargest(limit,scores())]

    def search(self,query='',limit=25):
        """Search active notes without mutating the resident's recall focus."""
        limit=max(0,min(100,int(limit)))
        query=query.strip()[:2048]
        words=_tokens(query)
        if re.fullmatch(r'#\d{1,18}',query):
            rows=[(int(query[1:]),)]
        elif not query:
            rows=self.db.execute('SELECT id FROM vault_notes WHERE archived=0 ORDER BY stamp DESC,id DESC LIMIT ?',(limit,))
        elif not words:
            return []
        else:
            rows=self._matches(words,limit)
        return [n for (i,) in rows if limit and (n:=self._get(i))]

    def _owner_version(self,i):
        row=self.db.execute('SELECT title,kind,body,stamp,auto FROM vault_notes WHERE id=? AND archived=0',(i,)).fetchone()
        if row is None:
            raise NoteError('missing','Note no longer exists')
        return hashlib.sha256(json.dumps(list(row),ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

    def owner_search(self,query=''):
        items=self.search(query)
        if query.strip().casefold()=='tiktok criteria':
            row=self.db.execute("SELECT id FROM vault_notes WHERE title='TikTok criteria' COLLATE NOCASE AND archived=0").fetchone()
            if row and all(n['id']!=row[0] for n in items):items.insert(0,self._get(row[0]))
        return [dict(note,version=self._owner_version(note['id'])) for note in items]

    def owner_edit(self,edit,now):
        """Owner-only caller holds the world lock and database transaction."""
        op=edit.get('op')
        allowed={'save':{'op','title','body','kind'},
                 'revise':{'op','id','version','title','body','kind'},
                 'archive':{'op','id','version'},
                 'delete':{'op','id','version'}}
        if op not in allowed or set(edit)!=allowed[op]:
            raise ValueError('Invalid memory edit')
        if op!='save':
            i=edit['id']
            if not _valid_id(i) or not isinstance(edit['version'],str) or self._owner_version(i)!=edit['version']:
                raise NoteError('changed','Note changed; refresh before editing')
            old=self._get(i)
            if old['kind']=='project':
                # Do not overwrite an owner's correction on the next phone tick.
                self._retire('project',old['title'])
            if op=='delete':
                self._retire('body',old['note'])
                self._remove(i,prune=True)
                focus=json.loads(self._meta('focus') or '[]')
                self._set('focus',json.dumps([j for j in focus if j!=i]))
                if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='memories'").fetchone():
                    self.db.execute('DELETE FROM memories WHERE note=?',(old['note'],))
                return f'Deleted note #{i}'
        # Preserve the resident's current recall focus and authored links.
        note={k:v for k,v in edit.items() if k not in ('op','version')}
        focus=self._meta('focus')
        result=self.apply({'action':'memory','target':op,'note':note},now,owner=True)
        if focus:
            self._set('focus',focus)
        return result

    def relevant(self,query,byte_budget=4096,*,kind=None,evidence=()):
        """Rank by topic before recency. This is a candidate page for token packing."""
        words=_tokens(query)
        # Search within the right namespace before ranking. App-only guidance
        # or a large body of log entries cannot bury a particular skill.
        rows=" FROM vault_notes n WHERE n.archived=0 AND NOT EXISTS (SELECT 1 FROM app_guides g WHERE g.note_id=n.id)"
        params=[]
        if kind:
            rows+=' AND n.kind=?'
            params.append(kind)
        if words and self.fts:
            expr=' OR '.join('"'+w+'"*' for w in words)
            sql=('SELECT rowid FROM vault_fts WHERE vault_fts MATCH ? AND rowid IN (SELECT n.id'+rows+') '
                 'ORDER BY (SELECT auto FROM vault_notes WHERE id=vault_fts.rowid),bm25(vault_fts,5.0,1.0),rowid DESC')
            params.insert(0,expr)
        elif words:
            weights=['(5*(instr(lower(title),?)>0)+(instr(lower(body),?)>0))' for w in words]
            sql='SELECT id FROM (SELECT n.id,n.stamp,n.auto,'+'+'.join(weights)+' AS relevance'+rows+') WHERE relevance>0 ORDER BY auto,relevance DESC,stamp DESC'
            params=[term for word in words for term in (word,word)]+params
        else:
            # A quiet moment can surface interests without replaying the log.
            sql='SELECT id'+rows+' AND n.auto=0 ORDER BY stamp DESC,id DESC'
        explicit = set(json.loads(self._meta('focus') or '[]'))
        def ranked():
            if not kind:
                for ident in explicit:
                    if not self.db.execute('SELECT 1 FROM app_guides WHERE note_id=?',(ident,)).fetchone():
                        yield ident
                # The current wording of a general lesson may share no
                # vocabulary with its original example. Revisit it by ID.
                for ident,_,_,_,cited in related_notes(self.db,evidence):
                    if cited:
                        yield ident
            for (ident,) in self.db.execute(sql,params):
                yield ident
        notes={}
        bodies=set()
        for ident in ranked():
            if ident in notes:continue
            note=self._get(ident)
            if not note:continue
            if note['note'] in bodies:continue
            body=note['note']
            note=automatic_note(note,explicitly_recalled=ident in explicit)
            size=len(json.dumps(model_note(note),ensure_ascii=False,separators=(',',':')).encode())
            if size>byte_budget:
                # A long journal or cited source cannot displace every other
                # hit. Keep an address instead of turning an excerpt into a claim.
                if notes:break
                note={k:note[k] for k in ('id','title','kind','when','source','status','automaticRecall') if k in note}
                note.update(links=[],backlinks=[],contentOmitted=True,contextLookupId='memory:'+str(ident))
                size=len(json.dumps(model_note(note),ensure_ascii=False,separators=(',',':')).encode())
                if size>byte_budget:break
            notes[ident]=note
            bodies.add(body)
            byte_budget-=size
            if byte_budget<=0:break
        # A related note can use different language. Follow actual outgoing
        # and incoming graph edges with the remaining space after direct hits.
        if not kind and words and byte_budget>0:
            for note in list(notes.values()):
                for edge in note['links']+note['backlinks']:
                    ident=edge['id']
                    if ident in notes or self.db.execute('SELECT 1 FROM app_guides WHERE note_id=?',(ident,)).fetchone():
                        continue
                    linked=self._get(ident)
                    if not linked or linked['note'] in bodies:continue
                    body=linked['note']
                    linked=automatic_note(linked,explicitly_recalled=ident in explicit)
                    size=len(json.dumps(model_note(linked),ensure_ascii=False,separators=(',',':')).encode())
                    if size>byte_budget:continue
                    notes[ident]=linked
                    bodies.add(body)
                    byte_budget-=size
        return list(notes.values())

    def recall(self,query='',limit=8):
        """Blend explicit lookup results, topic matches, local graph and recent context."""
        limit=max(1,min(int(limit),16))
        notes={}
        def add(n):
            if (n and len(notes)<limit and not self.db.execute(
                    'SELECT 1 FROM app_guides WHERE note_id=?',(n['id'],)).fetchone()):
                notes[n['id']]=n
        for i in json.loads(self._meta('focus') or '[]'):
            add(self._get(i))
        matches=self.search(query,limit) if query else []
        for n in matches[:max(1,limit//2)]: add(n)
        if matches:
            for link in (matches[0]['links']+matches[0]['backlinks'])[:2]:
                add(self._get(link['id']))
        for n in self.search('',limit): add(n)
        return list(notes.values())

    def learning_evidence(self,query='',limit=None,*,byte_budget=4096):
        """Rank episode matches and contrast with recent feedback, by transport cost."""
        notes={}
        def add(note):
            nonlocal byte_budget
            if not note or note['id'] in notes:return True
            if limit is not None and len(notes)>=limit:return False
            entry=model_note(note)
            confidence=entry.get('confidence') if note.get('source')=='action log' else None
            if confidence:
                if 'note' in entry:entry['note']=entry['note'].removeprefix(confidence+': ')
            else:
                entry['confidence']='historical note; outcome unverified'
            cost=len(json.dumps(entry,ensure_ascii=False,separators=(',',':')).encode())+1
            if cost>byte_budget:return False
            notes[note['id']]=entry
            byte_budget-=cost
            return True

        # Reserve space for contrasting receipts even if one topic has many hits.
        if _tokens(query):
            for note in self.relevant(query,byte_budget*2//3,kind='episode'):
                if not add(note):break
        # Interleave observed outcome classes. A run of similar submissions
        # should not remove evidence of prior failures from every review.
        base=(" FROM vault_notes n JOIN vault_provenance p ON p.note_id=n.id "
              "WHERE n.archived=0 AND n.kind='episode' AND p.writer='action log'")
        streams=[iter(self.db.execute("SELECT n.id"+base+" AND p.confidence IS ? ORDER BY n.stamp DESC,n.id DESC",(level,)))
                 for (level,) in self.db.execute("SELECT DISTINCT p.confidence"+base+" ORDER BY p.confidence")]
        while streams and byte_budget>0:
            active=[]
            for stream in streams:
                for (ident,) in stream:
                    if ident in notes:continue
                    if add(self._get(ident)):active.append(stream)
                    break
            streams=active
        return list(notes.values())

    def learning_skills(self,query='',limit=None):
        """Return source-linked candidates, never a claim of mastery."""
        notes=self.relevant(query,kind='skill')
        skills=[]
        for note in notes[:limit]:
            entry=model_note(note)
            entry.setdefault('experienceRefs',[])
            skills.append(entry)
        return skills

    def stats(self):
        active,archived=self.db.execute('SELECT count(*)-coalesce(sum(archived),0),coalesce(sum(archived),0) '
                                        'FROM vault_notes').fetchone()
        linked=self.db.execute('SELECT count(*) FROM vault_links').fetchone()[0]
        pending=self.db.execute('SELECT count(*) FROM vault_files WHERE dirty=1').fetchone()[0]
        return dict(active=active,archived=archived,linked=linked,pending=pending,
                    fts=self.fts,exported=bool(self.root and not pending and not self.error),error=self.error)

    def _markdown(self,i):
        def link(n):
            title=html.escape(re.sub(r'[|\[\]#^\\]',' ',n['title']),quote=False)
            return f"- [[Note-{n['id']:06d}|{title}]]"
        if i==0:
            lines=['# My notebook','','Private view generated from my room. I make changes in the room.',
                   '','## Recent notes','']
            lines.extend(link(n) for n in self.search('',40))
            for kind in ('goal','project','person','preference','skill'):
                rows=self.db.execute('SELECT id,title FROM vault_notes WHERE kind=? AND archived=0 '
                                     'ORDER BY stamp DESC,id DESC LIMIT 40',(kind,)).fetchall()
                if rows:
                    lines.extend(['','## '+kind.title()+'s',''])
                    lines.extend(link(dict(id=j,title=t)) for j,t in rows)
        else:
            n=self._get(i,-1)
            if not n: return None
            escape=lambda v: re.sub(r'([\\\[\]*_`#~|!])',r'\\\1',html.escape(v,quote=False))
            view=model_note(n)
            lines=['---','aliases: '+json.dumps([n['title']],ensure_ascii=False),'kind: '+view['kind'],
                   'source: '+json.dumps(n['source']),'status: '+n['status'],
                   'updated: '+n['when'],'---','','# '+escape(n['title']),'',escape(n['note'])]
            if n['sources']:
                lines.extend(['','## Cited observations','','These records do not establish a cause or confirm the interpretation.',''])
                lines.extend('- '+escape(json.dumps(row,ensure_ascii=False)) for row in n['sources'])
            for key,heading in [('links','Links'),('backlinks','Backlinks')]:
                if n[key]:
                    lines.extend(['','## '+heading,''])
                    lines.extend(link(item) for item in n[key])
            if n['experienceRefs']:
                lines.extend(['','## Related events (including earlier revisions)','']+[f'- Event {ref}' for ref in n['experienceRefs']])
            if n['unresolvedRefs']:
                lines.extend(['','## Unresolved references','']+[escape(json.dumps(ref,ensure_ascii=False)) for ref in n['unresolvedRefs']])
        return ('\n'.join(lines)+'\n').encode()

    def _publish(self,folder,i,previous):
        name=f'Note-{i:06d}.md' if i else 'Home.md'
        data=self._markdown(i)
        digest=hashlib.sha256(data).hexdigest() if data else None
        try:
            fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=folder)
        except FileNotFoundError:
            if not data: return None
        else:
            with os.fdopen(fd,'rb') as f:
                if not stat.S_ISREG(os.fstat(fd).st_mode): raise OSError('Unexpected notebook entry')
                old=hashlib.file_digest(f,'sha256').hexdigest() if hasattr(hashlib,'file_digest') else hashlib.sha256(f.read()).hexdigest()
            if old==digest: return digest
            if old!=previous: raise OSError('Preserving another file or manual edit')
            if not data:
                os.unlink(name,dir_fd=folder)
                return None
        temp='.writing-'+secrets.token_hex(12)
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600,dir_fd=folder)
        try:
            with os.fdopen(fd,'wb') as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp,name,src_dir_fd=folder,dst_dir_fd=folder)
        finally:
            try: os.unlink(temp,dir_fd=folder)
            except FileNotFoundError: pass
        return digest

    def export(self,limit=48):
        """Replay a bounded committed outbox. An unavailable vault never stalls a turn."""
        if self.root is None or self.db.in_transaction: return 0
        rows=self.db.execute('SELECT id,digest FROM vault_files WHERE dirty=1 ORDER BY id LIMIT ?',(limit,)).fetchall()
        if not rows: return 0
        written=0
        self.error=''
        try:
            self.root.mkdir(mode=0o700,exist_ok=True)
            folder=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                if os.fstat(folder).st_mode & 0o077: raise OSError('Memory folder must be private')
                with self.db:
                    for i,previous in rows:
                        try:
                            digest=self._publish(folder,i,previous)
                        except OSError:
                            self.error='Check notebook permissions or manually edited files'
                            continue
                        if digest:
                            self.db.execute('UPDATE vault_files SET dirty=0,digest=? WHERE id=?',(digest,i))
                        else:
                            self.db.execute('DELETE FROM vault_files WHERE id=?',(i,))
                        written+=1
            finally:
                os.close(folder)
        except OSError:
            self.error='Private notebook folder unavailable'
        return written
