"""Versioned numeric motor skill store. No observer, scheduler or action side effects.

Additive storage contract. Callers own the SQLite transaction (including
commit), synchronization, and decision to practice or activate a revision.
No deletion is performed. A migration can be verified before selecting it.
"""
import base64
import binascii
import hashlib
import json
import math
import re
import unicodedata
from collections import OrderedDict
from collections.abc import MutableMapping
from copy import deepcopy


def canonical(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


class RevisionConflict(Exception):
    pass


class Catalog:
    def __init__(self, connection):
        self.db=connection
        # execute independently: executescript commits any open transaction.
        for sql in (
            "CREATE TABLE IF NOT EXISTS motion_tensor (digest TEXT PRIMARY KEY, payload BLOB NOT NULL) WITHOUT ROWID",
            "CREATE TABLE IF NOT EXISTS motion_manifest (digest TEXT PRIMARY KEY, document TEXT NOT NULL) WITHOUT ROWID",
            """CREATE TABLE IF NOT EXISTS motion_version (
               skill TEXT NOT NULL, revision INTEGER NOT NULL, manifest TEXT NOT NULL,
               parent INTEGER, PRIMARY KEY(skill,revision)) WITHOUT ROWID""",
            """CREATE TABLE IF NOT EXISTS motion_head (
               skill TEXT PRIMARY KEY, revision INTEGER NOT NULL, manifest TEXT NOT NULL,
               kind TEXT NOT NULL, seconds REAL, metadata TEXT NOT NULL) WITHOUT ROWID""",
            "CREATE INDEX IF NOT EXISTS motion_kind_skill ON motion_head(kind,skill)",
            "CREATE INDEX IF NOT EXISTS motion_kind_duration ON motion_head(kind,seconds,skill)",
            """CREATE TABLE IF NOT EXISTS motion_alias (
               skill TEXT, label TEXT, author TEXT, source TEXT, stamp REAL NOT NULL, revision INTEGER NOT NULL,
               PRIMARY KEY(skill,label,author,source)) WITHOUT ROWID""",
            """CREATE TABLE IF NOT EXISTS motion_term (
               skill TEXT, term TEXT, family TEXT NOT NULL, priority REAL NOT NULL,
               PRIMARY KEY(skill,term)) WITHOUT ROWID""",
            "CREATE INDEX IF NOT EXISTS motion_by_term ON motion_term(term,priority,skill)",
            "CREATE INDEX IF NOT EXISTS motion_by_family ON motion_term(family,term,priority,skill)",
            """CREATE TABLE IF NOT EXISTS motion_recent (
               serial INTEGER PRIMARY KEY, skill TEXT UNIQUE NOT NULL, kind TEXT NOT NULL)""",
            "CREATE INDEX IF NOT EXISTS motion_by_recency ON motion_recent(kind,serial DESC)",
            "CREATE TABLE IF NOT EXISTS motion_catalog_schema(version INTEGER PRIMARY KEY, stamp BLOB NOT NULL)",
        ):
            self.db.execute(sql)
        schema=self.db.execute("SELECT max(version) FROM motion_catalog_schema").fetchone()[0]
        if schema is not None and schema!=1:
            raise ValueError("Incompatible catalog index")
        if schema is None and self.db.execute("SELECT 1 FROM motion_head LIMIT 1").fetchone():
            # The original Catalog already held immutable versions but no
            # search terms. Upgrade its derived index once without rewriting
            # history. Index update order is not demonstration chronology.
            for name, in self.db.execute("SELECT skill FROM motion_head ORDER BY skill"):
                meta=self._metadata(self.read(name))
                self.db.execute("UPDATE motion_head SET metadata=? WHERE skill=?",(canonical(meta),name))
                self._index(name,meta)
            self._changed()

    def _changed(self):
        # Transactional cache generation. A rollback restores the old stamp
        # even when a later write reuses the same candidate revision number.
        self.db.execute("INSERT OR REPLACE INTO motion_catalog_schema VALUES(1,randomblob(16))")

    def _split(self, value, path, weights):
        if isinstance(value,dict):
            out={}
            for k,v in value.items():
                # The tree is user data. Do not use magic JSON values or key
                # names as sentinels; locations to materialize live in the
                # manifest's separate path list. Preserve unknown net formats.
                if k=="weights" and "width" in value and "size" in value and isinstance(v,str):
                    try: raw=base64.b64decode(v,validate=True)
                    except (ValueError,binascii.Error): raw=None
                    if raw is not None and base64.b64encode(raw).decode("ascii")==v:
                        digest=hashlib.sha256(raw).hexdigest()
                        self.db.execute("INSERT OR IGNORE INTO motion_tensor VALUES(?,?)",(digest,raw))
                        weights.append(([*path,k],digest))
                        out[k]=None
                        continue
                out[k]=self._split(v,[*path,k],weights)
            return out
        if isinstance(value,list):
            return [self._split(v,[*path,i],weights) for i,v in enumerate(value)]
        return value

    @staticmethod
    def _metadata(record):
        observed=record.get("observed") or {}
        native=record.get("nativeMotion") or {}
        nets=record.get("nets") or {}
        detail=record.get("detail") or {}
        practice=record.get("practice") or {}
        meta=dict(kind=observed.get("kind") or "",seconds=observed.get("seconds",record.get("durationSeconds")),
                  views=observed.get("views"),labels=observed.get("labels",[]),
                  sources=len(observed.get("sources",[])),controls=len(detail.get("keys",[])),
                  version=record.get("version"),runs=record.get("runs",0),hasNets=bool(nets),
                  hasBody=bool(nets.get("body")) if isinstance(nets,dict) else False)
        meta.update({k:observed[k] for k in ("popularity","context","confidence","coverage","bodyChannels")
                     if k in observed})
        hints=sorted({r["possibleObject"] for r in (observed.get("latestObservation") or {}).get("projectedProximity",[])
                      if isinstance(r.get("possibleObject"),str) and r["possibleObject"]})
        if hints:meta["possibleObjects"]=hints
        if record.get("motionRig"):
            meta["motionRig"]=record["motionRig"]
        if record.get("partialTracks"):
            meta["channels"]=sorted(record["partialTracks"])
            meta["controls"]=len(meta["channels"])
        if native:
            body=native.get("body") or {}
            tracks=(native,body)
            provenance=native.get("provenance",[])
            meta.update(durationSeconds=record.get("durationSeconds"),
                        nativeStatus=native.get("status"),
                        sources=len(provenance),operationCount=len(provenance),
                        actions=sorted({r["action"] for r in provenance if isinstance(r.get("action"),str)}),
                        postures=sorted({p for track in tracks for p in track.get("postures",[])}),
                        bodyChannels=(body.get("validation") or {}).get("bones",[]),
                        trainedDirectControls=bool(nets.get("direct")),trainedSkeleton=bool(nets.get("bodyPose")),
                        validation=native.get("validation"),bodyValidation=(native.get("body") or {}).get("validation"),
                        effectEvidence=native.get("effectEvidence"),trainingOperations=native.get("trainingOperations"),
                        sensors=[v.get("path") for track in tracks for v in track.get("features",[]) if isinstance(v,dict)],
                        channels=[v.get("name") for v in native.get("channels",[]) if isinstance(v,dict)])
        if practice:
            meta["practice"]={k:practice[k] for k in ("status","operationId","modelVersion","transitions",
                              "contact","workshop","inverseEligible","updated","posture") if k in practice}
            inputs={x[0] for heads in record.get("practiceModel",{}).values()
                    for head in heads.values() for x in head.get("features",[])}
            if inputs:meta.setdefault("sensors",[]).extend(sorted(inputs))
        if detail.get("keys"):
            meta["channels"]=detail["keys"]
        return meta

    def _index(self,name,meta):
        family=_family(name,meta)
        terms=_terms(name,meta,[row["label"] for row in self.aliases(name)])
        self.db.execute("DELETE FROM motion_term WHERE skill=?",(name,))
        self.db.executemany("INSERT INTO motion_term VALUES(?,?,?,?)",
                            ((name,term,family,_priority(meta)) for term in terms))
        self.db.execute("INSERT OR REPLACE INTO motion_recent(skill,kind) VALUES(?,?)",(name,meta["kind"]))

    def write(self,name,record,*,expected):
        """Compare-and-swap: expected=0 means absent. Caller commits on success."""
        if not isinstance(name,str) or not name or not isinstance(record,dict):
            raise ValueError("expected skill name and mapping")
        canonical(record)  # reject non-finite/non-JSON input before any write.
        if not self.db.in_transaction:self.db.execute("BEGIN IMMEDIATE")
        self.db.execute("SAVEPOINT motion_put")
        try:
            # Take a write lock before reading the current head on this
            # connection. SQLite serializes other writers, not other readers.
            self.db.execute("UPDATE motion_head SET revision=revision WHERE 0")
            row=self.db.execute("SELECT revision,manifest FROM motion_head WHERE skill=?",(name,)).fetchone()
            number,old=(row[0],row[1]) if row is not None else (0,None)
            if number!=expected:
                raise RevisionConflict(f"{name}: expected revision {expected}, found {number}")
            tensors=[]
            doc=canonical([self._split(record,[],tensors),sorted(tensors,key=lambda r:canonical(r[0]))])
            digest=hashlib.sha256(doc.encode()).hexdigest()
            if digest!=old:
                meta=self._metadata(record)
                self.db.execute("INSERT OR IGNORE INTO motion_manifest VALUES(?,?)",(digest,doc))
                self.db.execute("INSERT INTO motion_version VALUES(?,?,?,?)",(name,number+1,digest,number or None))
                self.db.execute("""INSERT INTO motion_head VALUES(?,?,?,?,?,?)
                    ON CONFLICT(skill) DO UPDATE SET revision=excluded.revision,manifest=excluded.manifest,
                    kind=excluded.kind,seconds=excluded.seconds,metadata=excluded.metadata""",
                    (name,number+1,digest,meta["kind"],meta["seconds"],canonical(meta)))
                self._index(name,meta)
                self._changed()
                number+=1
        except BaseException:
            self.db.execute("ROLLBACK TO motion_put")
            raise
        finally:
            self.db.execute("RELEASE motion_put")
        return number

    def read(self,name,*,revision=None):
        """Reconstitute exactly one selected revision; no unrelated weights are loaded."""
        if revision is None:
            row=self.db.execute("SELECT manifest FROM motion_head WHERE skill=?",(name,)).fetchone()
        else:
            row=self.db.execute("SELECT manifest FROM motion_version WHERE skill=? AND revision=?",(name,revision)).fetchone()
        if row is None:raise KeyError((name,revision))
        manifest=row[0]
        row=self.db.execute("SELECT document FROM motion_manifest WHERE digest=?",(manifest,)).fetchone()
        if row is None or hashlib.sha256(row[0].encode()).hexdigest()!=manifest:
            raise ValueError("missing or damaged motion manifest")
        record,paths=json.loads(row[0])
        loaded={}
        for path,digest in paths:
            if digest not in loaded:
                row=self.db.execute("SELECT payload FROM motion_tensor WHERE digest=?",(digest,)).fetchone()
                if row is None or hashlib.sha256(row[0]).hexdigest()!=digest:
                    raise ValueError("missing or damaged motion weights")
                loaded[digest]=base64.b64encode(row[0]).decode("ascii")
            node=record
            for k in path[:-1]: node=node[k]
            node[path[-1]]=loaded[digest]
        return record

    def head(self,name):
        row=self.db.execute("SELECT revision FROM motion_head WHERE skill=?",(name,)).fetchone()
        return row[0] if row else 0

    def summaries(self,*,after=None,kind=None,limit=None):
        """Keyset-paged metadata only; limit bounds this request, never retention."""
        terms,params=[],[]
        if kind is not None: terms.append("kind=?");params.append(kind)
        if after is not None: terms.append("skill>?");params.append(after)
        where=" WHERE "+" AND ".join(terms) if terms else ""
        query="SELECT skill,revision,metadata FROM motion_head"+where+" ORDER BY skill"
        if limit is not None:
            if type(limit)!=int or limit<0:raise ValueError("invalid page size")
            query+=" LIMIT ?";params.append(limit)
        for name,revision,metadata in self.db.execute(query,params):
            yield name,revision,json.loads(metadata)

    def import_legacy(self,book):
        """Copy new entries; an identical repeat is safe. Never override newer history."""
        for name,record in book.items():
            head=self.head(name)
            if head:
                if self.read(name)!=record:raise RevisionConflict(f"{name}: import would replace a different skill")
            else:
                self.write(name,record,expected=0)

    def export(self):
        """Explicit compatibility/rollback export, not a frame-path operation."""
        return {name:self.read(name) for name,_,_ in self.summaries()}

    def aliases(self,skill):
        rows=self.db.execute("""SELECT label, author, source, stamp, revision FROM motion_alias
                                WHERE skill=? ORDER BY stamp,label,author,source""",(skill,))
        return [dict(skill=skill,label=l,author=a,source=s,stamp=t,revision=r) for l,a,s,t,r in rows]

    def label(self,skill,label,*,author,source,stamp):
        """One alias may refer to different skills. It never selects or merges them."""
        if not all(isinstance(x,str) and x.strip() for x in (skill,label,author,source)):
            raise ValueError("Expected a stable motion key, label, author and source")
        if type(stamp) not in (int,float) or not math.isfinite(stamp):
            raise ValueError("Expected a finite label timestamp")
        label=label.strip()
        if not self.db.in_transaction:self.db.execute("BEGIN IMMEDIATE")
        row=self.db.execute("SELECT revision,metadata FROM motion_head WHERE skill=?",(skill,)).fetchone()
        if row is None:raise KeyError(skill)
        inserted=self.db.execute("INSERT OR IGNORE INTO motion_alias VALUES(?,?,?,?,?,?)",
                                 (skill,label,author,source,stamp,row[0]))
        if inserted.rowcount:
            meta=json.loads(row[1])
            self.db.executemany("INSERT OR IGNORE INTO motion_term VALUES(?,?,?,?)",
                                ((skill,t,_family(skill,meta),_priority(meta)) for t in _tokens(label)))
            self._changed()
        return next(x for x in self.aliases(skill) if (x["label"],x["author"],x["source"])==(label,author,source))

    def recall(self,query="",*,family=None,limit=12,after=None):
        """Metadata only. Rank term matches first. 'after' is a full stable skill key."""
        terms=_query(query,limit)
        condition="family=? AND " if family else ""
        params=[family] if family else []
        if len(terms)==1:
            # Common case: the category and single keyword pages are covering
            # index seeks, even for a term shared by the entire catalog.
            sql="SELECT skill FROM motion_term WHERE "+condition+"term=?"
            params.append(next(iter(terms)))
            if after is not None:
                sql+=" AND (priority,skill)>(SELECT priority,skill FROM motion_term WHERE skill=? AND term='')"
                params.append(after)
            sql+=" ORDER BY priority,skill LIMIT ?"
        else:
            # Rank compound context by overlap. Bind through json_each so the
            # query never turns into a SQL expression or a variable per token.
            sql="""WITH matches AS (
                   SELECT skill,priority,-count(*) AS score FROM motion_term WHERE """+condition+"""
                   term IN (SELECT value FROM json_each(?)) GROUP BY skill)
                   SELECT skill FROM matches"""
            params.append(canonical(sorted(terms)))
            if after is not None:
                sql+=" WHERE (score,priority,skill)>(SELECT score,priority,skill FROM matches WHERE skill=?)"
                params.append(after)
            sql+=" ORDER BY score,priority,skill LIMIT ?"
        rows=[]
        for name, in self.db.execute(sql,params+[limit]):
            revision,metadata=self.db.execute("SELECT revision,metadata FROM motion_head WHERE skill=?",(name,)).fetchone()
            rows.append(_summary(name,revision,json.loads(metadata),[r["label"] for r in self.aliases(name)]))
        return rows

    def candidates(self,kinds,label,seconds,*,window=4):
        """Generate a sparse shortlist. No automatic label-based merge.

        Separate per-kind seeks preserve slower and faster variants. Include
        recent different-angle, different-caption samples as well as exact
        names. The observer still compares measured trajectories itself.
        """
        names={}
        for kind in ([kinds] if isinstance(kinds,str) else sorted(kinds)):
            if label:
                phrase=_phrase(label)
                names.update(self.db.execute("""SELECT t.skill, 1 FROM motion_term t
                        JOIN motion_head h ON h.skill=t.skill WHERE t.term=? AND h.kind=?
                        ORDER BY t.priority,t.skill LIMIT ?""",(phrase,kind,window)))
            names.update(self.db.execute("""SELECT skill, 1 FROM motion_recent
                    WHERE kind=? ORDER BY serial DESC LIMIT ?""",(kind,window)))
            if seconds is not None:
                for comparison,order in (("<","DESC"),(">=","ASC")):
                    names.update(self.db.execute(f"""SELECT skill, 1 FROM motion_head
                        WHERE kind=? AND seconds{comparison}? ORDER BY seconds {order},skill {order} LIMIT ?""",
                        (kind,seconds,window)))
        return names


def _family(name,meta):
    if name.startswith("articulation ") and (meta.get("trainedDirectControls") or meta.get("trainedSkeleton")):
        return "native"
    if "nativeStatus" in meta:
        return "fragment"
    if meta["kind"]:
        if name.startswith("dance ") and meta["kind"]!="fragment" and meta["hasBody"]:
            return "observed"
        return "fragment"
    return "other"


def _priority(meta):
    # Preserve imitation.priority's preference without loading weights.
    return -(math.log1p(max(0,meta["views"] or 0))+.8*(meta.get("popularity") or 0))


def _words(text):
    return re.findall(r"[^\W_]+",unicodedata.normalize("NFKC",text).casefold())


def _phrase(text):
    return " ".join(_words(text)) or unicodedata.normalize("NFKC",text).strip().casefold()


def _tokens(text):
    return set(_words(text))|{_phrase(text)}


def _terms(name,meta,aliases):
    terms={""}
    for value in (name,name.partition(" ")[2],meta["kind"],*aliases,*meta["labels"]):
        if isinstance(value,str):
            terms.update(_tokens(value))
    # Scene descriptors, control names and sensor paths aid contextual recall.
    # Operator notes, private captions, sample bodies and outcomes stay out.
    for key in ("context","channels","bodyChannels","sensors","possibleObjects","postures","actions"):
        if meta.get(key):
            text=canonical(meta[key])
            terms.update(_words(text))
            terms.update(_words(re.sub(r"(?<=[a-z])(?=[A-Z])"," ",text)))
    return terms


def _query(query,limit):
    if not isinstance(query,str) or type(limit)!=int or limit<0:
        raise ValueError("Expected a text query and non-negative page size")
    return _tokens(query.strip())


def _summary(name,revision,meta,aliases):
    family=_family(name,meta)
    status={"fragment":"partial observation","observed":"visual prior","native":"fitted trajectory",
            "other":"stored model" if meta["hasNets"] else "provisional"}[family]
    if family=="fragment" and "nativeStatus" in meta:status="partial native evidence"
    if meta.get('kind')=='combination':status='combined prior'
    return dict(meta,skill=name,revision=revision,family=family,status=status,aliases=list(dict.fromkeys(aliases)))


def recall(book,query="",*,family=None,limit=12,after=None):
    """Same routing contract for active books and detached legacy mappings."""
    if isinstance(book,(LazyBook,Catalog)):
        return book.recall(query,family=family,limit=limit,after=after)
    terms=_query(query,limit)
    rows=[]
    for name,record in book.items():
        meta=Catalog._metadata(record)
        if family and family!=_family(name,meta):continue
        score=len(terms&_terms(name,meta,[]))
        if score:rows.append((-score,_priority(meta),name,_summary(name,None,meta,[])))
    rows.sort()
    start=0 if after is None else next((i+1 for i,r in enumerate(rows) if r[2]==after),len(rows))
    return [r[-1] for r in rows[start:start+limit]]


class LazyBook(MutableMapping):
    """A World-lock-scoped working set on the same SQLite connection.

    Existing fitters mutate nested dictionaries in place. Keep only entries
    actually used between persist calls and compare them at that boundary.
    Failed transactions cannot leave tentative revisions in the cache.
    """
    def __init__(self,catalog):
        self.catalog=catalog
        self.loaded={}
        self._pages=OrderedDict()
        self._generation=None

    def __getitem__(self,name):
        if name not in self.loaded:
            head=self.catalog.head(name)
            if not head:raise KeyError(name)
            record=self.catalog.read(name,revision=head)
            self.loaded[name]=(head,canonical(record),record)
        return self.loaded[name][2]

    def __setitem__(self,name,record):
        if not isinstance(name,str) or not name or not isinstance(record,dict):
            raise ValueError("Expected skill name and mapping")
        head=self.loaded[name][0] if name in self.loaded else self.catalog.head(name)
        self.loaded[name]=(head,None,record)

    def __delitem__(self,name):
        raise TypeError("Motion history is retained across resident resets")

    def __contains__(self,name):
        return name in self.loaded or bool(self.catalog.head(name))

    def __iter__(self):
        for name, in self.catalog.db.execute("SELECT skill FROM motion_head ORDER BY skill"):
            yield name
        yield from (k for k,v in self.loaded.items() if not v[0])

    def __bool__(self):
        return bool(self.loaded or self.catalog.db.execute("SELECT 1 FROM motion_head LIMIT 1").fetchone())

    def __len__(self):
        stored=self.catalog.db.execute("SELECT count(*) FROM motion_head").fetchone()[0]
        return stored+sum(not v[0] for v in self.loaded.values())

    def __deepcopy__(self,memo):
        # Explicit detached snapshots only. Ordinary retrieval uses recall().
        return {k:deepcopy(v,memo) for k,v in self.items()}

    def flush(self):
        try:
            for name,(revision,original,record) in self.loaded.items():
                if original is None or original!=canonical(record):
                    self.catalog.write(name,record,expected=revision)
        finally:
            self.loaded.clear()

    def label(self,skill,label,*,author,source,stamp):
        self.flush()
        return self.catalog.label(skill,label,author=author,source=source,stamp=stamp)

    def aliases(self,skill):
        return self.catalog.aliases(skill)

    def recall(self,query="",*,family=None,limit=12,after=None):
        """Recall indexed revisions as of the last World.persist/flush.

        World.snapshot requests the same pages every frame. Cache only
        metadata, never mutable result objects, uncommitted model edits or
        weights. Check the catalog generation under the caller's world lock.
        """
        _query(query,limit)
        row=self.catalog.db.execute("SELECT stamp FROM motion_catalog_schema WHERE version=1").fetchone()
        generation=row[0] if row else None
        if generation!=self._generation:
            self._pages.clear()
            self._generation=generation
        key=(query,family,limit,after)
        if key in self._pages:
            self._pages.move_to_end(key)
            return json.loads(self._pages[key])
        page=self.catalog.recall(query,family=family,limit=limit,after=after)
        # An LRU for repeated small display pages. Large explicit exports
        # remain possible and do not displace the hot-path summaries.
        if limit<=64:
            self._pages[key]=canonical(page)
            if len(self._pages)>8:self._pages.popitem(last=False)
        return page

    def observation_candidates(self,kinds,label,seconds):
        # The fitted records are mutable scratch inputs, never live references.
        names=self.catalog.candidates(kinds,label,seconds)
        if isinstance(kinds,str):kinds=[kinds]
        for name,(_,_,record) in self.loaded.items():
            if (record.get("observed") or {}).get("kind") in kinds:names[name]=1
        return {name:deepcopy(self.loaded[name][2]) if name in self.loaded else self.catalog.read(name)
                for name in names}


def attach(db,state,*,defer_empty=True):
    """Bind one native catalog per enrolled world. Caller owns the transaction.

    A fresh world without skills can still be copied as plain JSON by the
    existing portrait setup. Its first persisted model promotes the mapping.
    """
    legacy=state.get("motorSkills",{})
    if isinstance(legacy,LazyBook):return legacy
    marker=state.get("_motorCatalog")
    if marker is not None and marker!=1:
        raise ValueError("Incompatible procedural memory schema")
    if not marker and not state.get("silk") and not legacy:return None
    catalog=Catalog(db)
    if defer_empty and not marker and not legacy and not db.execute("SELECT 1 FROM motion_head LIMIT 1").fetchone():
        return state.setdefault("motorSkills",{})
    if legacy:
        catalog.import_legacy(legacy)
        for key,value in legacy.items():
            if canonical(value)!=canonical(catalog.read(key)):
                raise RevisionConflict("Cannot verify legacy movement "+key)
    state.pop("_motorCatalog",None)
    state["motorSkills"]=LazyBook(catalog)
    return state["motorSkills"]


def state_for_storage(db,state):
    """Store the catalog and world state in one caller-owned transaction."""
    book=state.get("motorSkills")
    if not isinstance(book,LazyBook):
        if not state.get("silk") or not book:return state
        book=attach(db,state)
    if book.catalog.db is not db:raise ValueError("Catalog bound to another world")
    book.flush()
    result=dict(state)
    del result["motorSkills"]
    result["_motorCatalog"]=1
    return result
