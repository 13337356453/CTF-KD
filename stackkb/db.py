"""SQLite storage. Short-lived connections, one transaction per API operation."""
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

VERSION = 1
APP_ID = 0x4B443031  # KD01
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY,
    name TEXT UNIQUE COLLATE NOCASE NOT NULL,
    password TEXT NOT NULL,
    admin INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions(
    digest TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS session_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS keys(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(scope IN ('read','submit')),
    digest TEXT UNIQUE,
    ticket TEXT UNIQUE,
    claim_until INTEGER,
    created INTEGER NOT NULL,
    expires INTEGER NOT NULL,
    CHECK ((digest IS NULL) != (ticket IS NULL))
);
CREATE TABLE IF NOT EXISTS notes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner INTEGER NOT NULL REFERENCES users(id),
    created INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);
-- Edits awaiting approval never displace a working version.
CREATE TABLE IF NOT EXISTS editions(
    rid INTEGER PRIMARY KEY,
    note INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    stage TEXT NOT NULL CHECK(stage IN ('live','pending')),
    editor INTEGER NOT NULL REFERENCES users(id),
    updated INTEGER NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    body TEXT NOT NULL,
    category TEXT NOT NULL,
    tags TEXT NOT NULL,
    source TEXT NOT NULL,
    evidence TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    title_key TEXT NOT NULL,
    flat TEXT NOT NULL,
    score INTEGER NOT NULL,
    reasons TEXT NOT NULL,
    reviewer INTEGER REFERENCES users(id),
    UNIQUE(note,stage)
);
CREATE INDEX IF NOT EXISTS recent ON editions(stage, updated DESC, note DESC);
CREATE INDEX IF NOT EXISTS by_category ON editions(stage, category);
CREATE INDEX IF NOT EXISTS by_title ON editions(title_key);
CREATE INDEX IF NOT EXISTS exact ON editions(fingerprint);
CREATE TABLE IF NOT EXISTS stars(
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    note INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    PRIMARY KEY(user_id,note)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS postings(
    term TEXT NOT NULL,
    rid INTEGER NOT NULL REFERENCES editions(rid) ON DELETE CASCADE,
    weight REAL NOT NULL,
    PRIMARY KEY(term,rid)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS posting_owner ON postings(rid);
CREATE TABLE IF NOT EXISTS sketches(
    sample INTEGER NOT NULL,
    rid INTEGER NOT NULL REFERENCES editions(rid) ON DELETE CASCADE,
    PRIMARY KEY(sample,rid)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS sketch_owner ON sketches(rid);
"""


class Problem(Exception):
    def __init__(self, message, status=400):
        self.status = status
        super().__init__(message)


def now():
    return int(time.time())


def connect(path):
    db = sqlite3.connect(str(path), timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


@contextmanager
def transaction(db, write=True):
    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise


def initialize(path, reset=False):
    from .auth import make_admin
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists():
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        os.close(fd)
    with closing(connect(path)) as db:
        app = db.execute("PRAGMA application_id").fetchone()[0]
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if app == 0 and not version and not db.execute(
                "SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
            pass  # Empty file.
        elif app != APP_ID:
            raise ValueError("数据库类型不匹配。")
        elif version != VERSION:
            raise ValueError("数据库版本不兼容，请使用对应版本。")
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
        db.execute("PRAGMA application_id=%d" % APP_ID)
        db.execute("PRAGMA user_version=%d" % VERSION)
        password = make_admin(db, reset)
        db.commit()
        return password


def snapshot(source, destination):
    """Online SQLite backup including committed WAL pages. Never clobber a file."""
    source, destination = Path(source), Path(destination)
    if not source.is_file():
        raise ValueError("找不到源数据库。")
    if any(Path(str(destination) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise FileExistsError("目标目录中有同名数据库日志，请换用新目录。")
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        if (src.execute("PRAGMA application_id").fetchone()[0] != APP_ID or
                src.execute("PRAGMA user_version").fetchone()[0] != VERSION):
            raise ValueError("不是当前版本的 CTF-KD 数据库。")
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(str(destination), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        os.close(fd)
        try:
            with closing(connect(destination)) as dst:
                src.backup(dst)
                if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("备份校验失败。")
                if dst.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("备份引用校验失败。")
        except BaseException:
            destination.unlink()
            raise
