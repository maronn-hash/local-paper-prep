from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import sqlite3
import tempfile

def now():
    return datetime.now(timezone.utc).isoformat()

def atomic_write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    binary = isinstance(content, bytes)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".writing-")
    try:
        with os.fdopen(fd, "wb" if binary else "w", **({} if binary else {"encoding": "utf-8"})) as f:
            f.write(content)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)

def write_json(path, value):
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2))

@contextmanager
def run_lock(root):
    """OS advisory lock: automatically released after a crash, on Windows and Unix."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with (root / "pipeline.lock").open("a+b") as f:
        f.seek(0, 2)
        if f.tell() == 0:
            f.write(b"0")
            f.flush()
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("別の収集処理が動作中です") from exc
        try:
            yield
        finally:
            f.seek(0)
            if os.name == "nt":
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)

class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "catalog.sqlite3")
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS documents (
          id TEXT PRIMARY KEY, source_id TEXT, logical_key TEXT,
          title TEXT, url TEXT, kind TEXT, current_sha TEXT, last_seen TEXT);
        CREATE TABLE IF NOT EXISTS versions (
          doc_id TEXT, sha TEXT, status TEXT, directory TEXT, created_at TEXT,
          metadata TEXT, error TEXT, PRIMARY KEY(doc_id, sha));
        CREATE TABLE IF NOT EXISTS sources (id TEXT PRIMARY KEY, last_success TEXT);
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY, timestamp TEXT, source_id TEXT, level TEXT, message TEXT);
        ''')

    def close(self):
        self.db.close()

    def event(self, source_id, level, message):
        self.db.execute("INSERT INTO events(timestamp,source_id,level,message) VALUES(?,?,?,?)",
                        (now(), source_id, level, str(message)))
        self.db.commit()

    def checkpoint(self, source_id):
        row = self.db.execute("SELECT last_success FROM sources WHERE id=?", (source_id,)).fetchone()
        return row[0] if row else None

    def mark_success(self, source_id, started):
        self.db.execute("INSERT OR REPLACE INTO sources VALUES(?,?)", (source_id, started))
        self.db.commit()

    def observe(self, doc_id, item, sha):
        self.db.execute("INSERT OR REPLACE INTO documents VALUES(?,?,?,?,?,?,?,?)", (
            doc_id, item.source_id, item.key, item.title, item.url, item.kind, sha, now()))
        self.db.commit()

    def version(self, doc_id, sha):
        return self.db.execute("SELECT * FROM versions WHERE doc_id=? AND sha=?", (doc_id, sha)).fetchone()

    def save_version(self, doc_id, sha, status, directory, metadata, error=None):
        self.db.execute("INSERT OR REPLACE INTO versions VALUES(?,?,?,?,?,?,?)", (
            doc_id, sha, status, str(directory), now(), json.dumps(metadata, ensure_ascii=False), error))
        self.db.commit()

    def versions(self):
        return self.db.execute('''SELECT v.*, d.title, d.kind, d.url, d.source_id,
            v.sha=d.current_sha AS is_current FROM versions v JOIN documents d ON d.id=v.doc_id
            ORDER BY v.created_at DESC''').fetchall()
