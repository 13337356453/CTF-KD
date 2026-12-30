"""A clean install must never inherit the developer's knowledge or configuration."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build
from stackkb.db import connect, initialize

from .common import HttpCase


class DistributionTests(unittest.TestCase):
    def test_two_fresh_databases_start_empty_and_independent(self):
        with TemporaryDirectory() as tmp:
            passwords = []
            for name in ("first", "second"):
                db_file = Path(tmp) / name / "knowledge.sqlite3"
                passwords.append(initialize(db_file))
                self.assertTrue(passwords[-1])
                self.assertIsNone(initialize(db_file))
                with closing(connect(db_file)) as db:
                    users = [tuple(r) for r in db.execute("SELECT name,admin FROM users")]
                    self.assertEqual(users, [("admin", 1)])
                    self.assertFalse(db.execute("SELECT name FROM sqlite_master WHERE name IN ('stars','editions','sketches')").fetchall())
                    for table in ("notes", "postings", "keys", "sessions"):
                        self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
            self.assertNotEqual(*passwords)

    def test_kit_contains_only_app_and_docs(self):
        with TemporaryDirectory() as tmp:
            outputs = build.build(tmp)
            app, kit, manifest = outputs
            files = {f.name: f.read_bytes() for f in outputs}
            self.assertEqual(files, {f.name: f.read_bytes() for f in build.build(tmp)})
            for line in manifest.read_text(encoding="ascii").splitlines():
                expected, name = line.split("  ")
                self.assertEqual(sha256(files[name]).hexdigest(), expected)
            with ZipFile(kit) as z:
                self.assertEqual(sorted(z.namelist()), [
                    "CTF-KD/API.md", "CTF-KD/CTF-KD.pyz", "CTF-KD/README.md"])
                self.assertEqual(z.read("CTF-KD/CTF-KD.pyz"), app.read_bytes())
                with ZipFile(BytesIO(z.read("CTF-KD/CTF-KD.pyz"))) as runtime:
                    for name in runtime.namelist():
                        self.assertTrue(name.startswith(("static/", "stackkb/")) or
                                        name in ("kb.py", "__main__.py"))
                        self.assertIn(Path(name).suffix, (".html", ".js", ".css", ".svg", ".py"))
            with self.assertRaises(ValueError):
                build.pack(Path(tmp) / "unwanted.pyz", build.runtime() + ["tests/fixtures.json"])


class EmptyServiceTests(HttpCase):
    def test_empty_export_and_no_preloaded_resources(self):
        self.assertEqual(self.call("stats")["total"], 0)
        self.assertEqual(self.call("export?format=json").strip(), b"[]")
        self.assertEqual(self.call("export?format=jsonl"), b"")
        for path in ("/examples.json", "/tests/fixtures.json", "/config.txt", "/pass.txt", "/data/pass.txt", "/.git/config"):
            self.assertEqual(self.http_request("GET", path)[0], 404)
        self.assertNotIn(b"/examples.json", self.http_request("GET", "/tools.js")[1])
        for asset in ("/", "/notes.js", "/app.js", "/tools.js", "/kb.py"):
            text = self.http_request("GET", asset)[1].decode("utf-8")
            for word in ("data-samples", "审核", "预检", "新建知识", "编辑知识", "editNote",
                         "填入空白模板", "import-text", "pending", "review", "starred"):
                self.assertNotIn(word, text, (asset, word))
