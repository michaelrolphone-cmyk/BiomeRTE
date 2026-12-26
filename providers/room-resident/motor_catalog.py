"""Versioned numeric motor skill store. No observer, scheduler or action side effects.

Additive storage contract. Callers own the SQLite transaction (including
commit), synchronization, and decision to practice or activate a revision.
No deletion is performed. A migration can be verified before selecting it.
"""
import base64
import binascii
import hashlib
import json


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
        ):
            self.db.execute(sql)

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
        return dict(kind=observed.get("kind") or "",seconds=observed.get("seconds"),
                    views=observed.get("views"),labels=observed.get("labels",[]),
                    sources=len(observed.get("sources",[])),
                    controls=len((record.get("detail") or {}).get("keys",[])),
                    version=record.get("version"),runs=record.get("runs",0),
                    hasNets=bool(record.get("nets")))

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
