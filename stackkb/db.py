"""SQLite storage. Short-lived connections, one transaction per API operation."""
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

VERSION = 2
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
    version INTEGER NOT NULL DEFAULT 1,
    updated INTEGER NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    body TEXT NOT NULL,
    category TEXT NOT NULL,
    tags TEXT NOT NULL,
    source TEXT NOT NULL,
    evidence TEXT NOT NULL,
    validation TEXT NOT NULL DEFAULT '',
    fingerprint TEXT UNIQUE NOT NULL,
    title_key TEXT NOT NULL,
    flat TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS note_time ON notes(updated DESC, id DESC);
CREATE INDEX IF NOT EXISTS note_category ON notes(category);
CREATE INDEX IF NOT EXISTS note_title_compact ON notes(replace(title_key,' ',''));
CREATE TABLE IF NOT EXISTS observations(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    note INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    author INTEGER NOT NULL REFERENCES users(id),
    created INTEGER NOT NULL,
    source TEXT NOT NULL,
    evidence TEXT NOT NULL,
    UNIQUE(note, evidence)
);
CREATE TABLE IF NOT EXISTS postings(
    term TEXT NOT NULL,
    rid INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    weight REAL NOT NULL,
    PRIMARY KEY(term,rid)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS posting_note ON postings(rid);
CREATE TABLE IF NOT EXISTS retrievals(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created INTEGER NOT NULL,
    action TEXT NOT NULL,
    note INTEGER,
    query_hash TEXT NOT NULL DEFAULT '',
    query_chars INTEGER NOT NULL DEFAULT 0,
    results INTEGER NOT NULL DEFAULT 0,
    run_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS retrieval_time ON retrievals(id DESC);
CREATE INDEX IF NOT EXISTS retrieval_run ON retrievals(run_id,id);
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


def create_schema(db):
    # executescript implicitly commits: keep schema, rows, index and version atomic.
    for statement in SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)


def upgrade_v1(db, path):
    # The caller holds BEGIN IMMEDIATE: an independent reader can take a
    # consistent backup, but a second writer cannot change it under us.
    import secrets
    backup = path.with_name("before-v2-%d-%s.sqlite3" % (now(), secrets.token_hex(3)))
    snapshot(path, backup)
    private = db.execute("SELECT count(*) FROM editions WHERE stage='pending'").fetchone()[0]
    seq = db.execute("SELECT seq FROM sqlite_sequence WHERE name='notes'").fetchone()
    db.execute("ALTER TABLE notes RENAME TO old_notes")
    db.execute("ALTER TABLE postings RENAME TO old_postings")
    create_schema(db)
    db.execute("""INSERT INTO notes(id,owner,created,version,updated,title,summary,body,
               category,tags,source,evidence,fingerprint,title_key,flat)
               SELECT n.id,n.owner,n.created,n.version,e.updated,e.title,e.summary,e.body,
               e.category,e.tags,e.source,e.evidence,e.fingerprint,e.title_key,e.flat
               FROM old_notes n JOIN editions e ON e.note=n.id WHERE e.stage='live'""")
    db.execute("""INSERT INTO postings(term,rid,weight)
               SELECT p.term,e.note,p.weight FROM old_postings p
               JOIN editions e ON e.rid=p.rid WHERE e.stage='live'""")
    if seq:  # Never reuse IDs of removed or unpublished legacy documents.
        db.execute("DELETE FROM sqlite_sequence WHERE name='notes'")
        db.execute("INSERT INTO sqlite_sequence(name,seq) VALUES('notes',?)", (seq[0],))
    for table in ("old_postings", "stars", "sketches", "editions", "old_notes"):
        db.execute("DROP TABLE " + table)
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("升级引用校验失败。")
    return backup, private


def initialize(path, reset=False, password=None, pass_file=None):
    from .auth import make_admin, validate_password
    if password is not None:
        validate_password(password)
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists():
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        os.close(fd)
    upgraded = None
    with closing(connect(path)) as db:
        app = db.execute("PRAGMA application_id").fetchone()[0]
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if app == 0 and not version and not db.execute(
                "SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
            pass
        elif app != APP_ID:
            raise ValueError("数据库类型不匹配。")
        elif version not in (1, VERSION):
            raise ValueError("数据库版本不兼容，请使用对应版本。")
        db.execute("PRAGMA journal_mode=WAL")
        with transaction(db):
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 1:
                upgraded = upgrade_v1(db, path)
            else:
                # Add missing indexes and additive v2 tables/columns without
                # rewriting any notes or changing the database format version.
                create_schema(db)
                columns = {row[1] for row in db.execute("PRAGMA table_info(notes)")}
                if "validation" not in columns:
                    db.execute("ALTER TABLE notes ADD COLUMN validation TEXT NOT NULL DEFAULT ''")
                if version == 0:
                    db.execute("PRAGMA application_id=%d" % APP_ID)
            if version != VERSION:
                db.execute("PRAGMA user_version=%d" % VERSION)
            result = make_admin(db, reset, password, pass_file)
    if upgraded:
        print("已升级至 v2。原库完整备份：", upgraded[0])
        if upgraded[1]:
            print("旧库未公开的 %d 条草稿仅保留在原库备份中，未向团队公开。" % upgraded[1])
    return result


def snapshot(source, destination):
    """Online SQLite backup including committed WAL pages. Never clobber a file."""
    source, destination = Path(source), Path(destination)
    if not source.is_file():
        raise ValueError("找不到源数据库。")
    if any(Path(str(destination) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise FileExistsError("目标目录中有同名数据库日志，请换用新目录。")
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        if (src.execute("PRAGMA application_id").fetchone()[0] != APP_ID or
                src.execute("PRAGMA user_version").fetchone()[0] not in (1, VERSION)):
            raise ValueError("不是兼容的 CTF-KD 数据库。")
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
