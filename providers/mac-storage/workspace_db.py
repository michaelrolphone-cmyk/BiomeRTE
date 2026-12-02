"""Shared namespace locking and identity checks for the file and S3 interfaces."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from urllib.parse import quote

import volumes

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pi-storage"))
import storage


class WorkspaceError(Exception):
    pass


@contextmanager
def namespace(name, *, create=False, remove=False):
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,62}", name):
        raise WorkspaceError("INVALID_NAMESPACE")
    root = volumes.MOUNT / "namespaces"
    with (volumes.BASE / "namespaces.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if create or remove else fcntl.LOCK_SH)
        if not volumes.mounted():
            raise WorkspaceError("WORKSPACE_OFFLINE")
        root.mkdir(mode=0o700, exist_ok=True)
        path = root / (name + ".sqlite")
        if root.is_symlink() or path.is_symlink():
            raise WorkspaceError("INVALID_NAMESPACE")
        if create and not path.exists():
            with tempfile.TemporaryDirectory(dir=root) as stage:
                tmp = Path(stage) / "new"
                db = sqlite3.connect(tmp, isolation_level=None)
                try:
                    db.execute("PRAGMA auto_vacuum=FULL")
                    db.executescript(storage.SCHEMA)
                    db.execute("INSERT INTO volume VALUES(?)", (name,))
                finally:
                    db.close()
                os.replace(tmp, path)
                volumes.syncdir(root)
        if not path.is_file():
            raise WorkspaceError("NAMESPACE_NOT_FOUND")
        db = sqlite3.connect(
            "file:" + quote(str(path)) + "?mode=rw", uri=True, isolation_level=None, timeout=30
        )
        try:
            db.execute("PRAGMA foreign_keys=ON")
            if db.execute("SELECT uuid FROM volume").fetchall() != [(name,)]:
                raise WorkspaceError("WRONG_NAMESPACE")
            if remove and (
                db.execute("SELECT 1 FROM nodes WHERE id!=1 LIMIT 1").fetchone()
                or db.execute("SELECT 1 FROM handles LIMIT 1").fetchone()
            ):
                raise WorkspaceError("NAMESPACE_NOT_EMPTY")
            yield db
        finally:
            db.close()
        if remove:
            path.unlink()
            volumes.syncdir(root)
