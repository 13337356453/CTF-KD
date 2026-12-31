"""Legacy fixtures are synthetic: no installed database or account is opened."""
from contextlib import closing, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stackkb import auth, records, search, store
from stackkb.db import connect, initialize, transaction
from .common import EXAMPLES


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / "knowledge.sqlite3"
        password = initialize(self.path)
        with closing(connect(self.path)) as db:
            actor, self.sid = auth.login(db, dict(name="admin", password=password))
            self.token = auth.new_key(db, actor, dict(scope="submit", label="test", mode="token"))["token"]
            db.executescript("""
                DROP TABLE observations;
                DROP TABLE postings;
                DROP TABLE notes;
                CREATE TABLE notes(id INTEGER PRIMARY KEY AUTOINCREMENT,owner,created,version);
                CREATE TABLE editions(rid INTEGER PRIMARY KEY, note REFERENCES notes(id), stage,
                       updated,title,summary,body,category,tags,source,evidence,fingerprint,title_key,flat);
                CREATE TABLE postings(term,rid REFERENCES editions(rid),weight);
                CREATE TABLE sketches(sample,rid REFERENCES editions(rid));
                CREATE TABLE stars(user_id,note REFERENCES notes(id));
                INSERT INTO notes VALUES(18,1,101,3),(41,1,102,1),(50,1,103,1);
                INSERT INTO stars VALUES(1,18);
                DELETE FROM notes WHERE id=50;
                PRAGMA user_version=1;
            """)
            for rid, nid, stage, row in [(9,18,"live",EXAMPLES[1]),
                                         (10,18,"pending",dict(title="PrivateRevision",body="PrivateText")),
                                         (11,41,"pending",dict(title="PrivateNote",body="OtherPrivateText"))]:
                rec = records.normalize(row)
                terms, flat = search.build(rec)
                db.execute("INSERT INTO editions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (rid,nid,stage,201,rec["title"],rec["summary"],rec["body"],rec["category"],
                            store.compact(rec["tags"]),rec["source"],rec["evidence"],records.fingerprint(rec),
                            search.norm(rec["title"]),flat))
                db.execute("INSERT INTO sketches VALUES(123,?)", (rid,))
                db.executemany("INSERT INTO postings VALUES(?,?,?)",
                               ((term, rid, weight) for term, weight in terms.items()))

    def assert_legacy(self, path):
        with closing(connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM editions").fetchone()[0],3)
            self.assertEqual(db.execute("SELECT count(*) FROM stars").fetchone()[0],1)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_upgrade_remaps_index_and_archives_nonpublic_data(self):
        out = StringIO()
        with redirect_stdout(out):
            self.assertIsNone(initialize(self.path))
            self.assertIsNone(initialize(self.path))
        self.assertIn("2 条草稿",out.getvalue())
        backups = list(self.folder.glob("before-v2-*.sqlite3"))
        self.assertEqual(len(backups),1)
        self.assert_legacy(backups[0])
        with closing(connect(self.path)) as db, transaction(db):
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],2)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            web = auth.authenticate(db,self.sid,None)
            bot = auth.authenticate(db,None,self.token)
            self.assertEqual(store.stats(db,web)["total"],1)
            self.assertEqual(store.listing(db,bot,dict(q="struct.unpack_from"))["items"][0]["id"],18)
            self.assertEqual(store.detail(db,web,18,{})["version"],3)
            self.assertEqual(store.write(db,bot,EXAMPLES[1]),dict(status="duplicate",id=18))
            self.assertFalse(store.listing(db,bot,dict(q="PrivateText"))["items"])
            export=BytesIO()
            store.export_into(db,web,{},export)
            self.assertNotIn(b"Private",export.getvalue())
            self.assertEqual(store.write(db,bot,EXAMPLES[0])["id"],51)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")

    def test_failure_before_and_during_migration_rolls_back(self):
        with patch("stackkb.db.snapshot", side_effect=PermissionError("read only")):
            with self.assertRaises(PermissionError):
                initialize(self.path)
        self.assert_legacy(self.path)
        with patch("stackkb.db.create_schema", side_effect=RuntimeError("simulated error")):
            with self.assertRaises(RuntimeError):
                initialize(self.path)
        self.assert_legacy(self.path)
        self.assert_legacy(next(self.folder.glob("before-v2-*.sqlite3")))
