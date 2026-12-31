"""Card feedback, independent verification records and old-library compatibility."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stackkb import bridge, store
from stackkb.db import connect, initialize, snapshot, transaction
from .common import HttpCase, ROOT, note

BODY = "用文本编辑器选择 UTF-8 读取，并核对首行列名和实际数据。"


class ObservationTests(HttpCase):
    def test_feedback_and_rejection_are_scoped_to_submit(self):
        writer = self.key("submit")["token"]
        for empty in (note(body="TODO"), json.loads(bridge.TEMPLATE)):
            self.call("items", empty, token=writer, expect=422)
        self.assertEqual(self.call("stats")["total"], 0)
        legacy = self.call("import", {"items": [note(body="TODO")]})
        self.assertEqual(legacy["counts"]["live"], 1)
        plain = note(body=BODY, evidence="")
        first = self.call("items?feedback=1", plain, token=writer)
        self.assertEqual(len(first["warnings"]), 2)
        near = self.call("items?feedback=1", dict(plain, body=BODY + "再检查。"), token=writer)
        self.assertEqual(near["similar"], [first["id"]])
        self.assertEqual(near["status"], "live")
        self.call("items?feedback=invalid", plain, token=writer, expect=400)
        self.call("items", dict(plain, observations=[]), token=writer, expect=422)

    def test_append_is_idempotent_scoped_searchable_and_portable(self):
        user, member = self.member("复验人")
        writer = self.key("submit")["token"]
        reader = self.key()["token"]
        second = self.key("submit", cookie=member)["token"]
        original = note(body=BODY, evidence="未验证")
        nid = self.call("items", original, token=writer)["id"]
        path = "items/%d" % nid
        state = self.call("changes")
        extra = dict(original, title="不同标题", tags=["不同标签"], source="二次核对",
                     evidence="校对。" * 150 + " ObservationTail79")
        self.call("items", extra, token=reader, expect=403)
        self.call("items", dict(extra, evidence="TODO"), token=second)
        self.assertEqual(self.call("changes"), state)
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(lambda _: self.call("items", extra, token=second), range(6)))
        self.assertEqual(sum(r.get("observations_added", 0) for r in responses), 1)
        self.assertTrue(all(r["id"] == nid and r["status"] == "duplicate" for r in responses))
        self.assertNotEqual(self.call("changes")["revision"], state["revision"])
        found = self.call("search?q=ObservationTail79", token=reader)
        self.assertEqual([item["id"] for item in found["items"]], [nid])
        doc = self.call(path)
        self.assertEqual(doc["version"], 2)
        self.assertEqual(doc["author"], "admin")
        self.assertEqual(doc["observations"][0]["author"], user["name"])
        self.assertFalse(self.call(path, cookie=member)["deletable"])
        for field, content in original.items():
            self.assertEqual(doc[field], content)
        detail = self.call(path, token=reader)
        self.assertEqual(detail["observation_count"], 1)
        self.assertNotIn("验证记录", "".join(detail["warnings"]))
        proof = self.call(path + "?part=evidence", token=reader)
        self.assertNotIn("body", proof)
        self.assertEqual(proof["observations"], [dict(source=extra["source"], evidence=extra["evidence"])])
        self.call(path + "?part=evidence&offset=1", token=reader, expect=400)
        self.call(path, {"version": 1}, "DELETE", expect=409)
        self.call("items", dict(revision=state["revision"], confirm="清空 1"), "DELETE", expect=409)
        data = self.call("export?format=jsonl")
        exported = json.loads(data)
        self.assertEqual(exported, dict(original, observations=proof["observations"]))
        self.assertNotIn(user["name"], data.decode())
        self.call(path, {"version": 2}, "DELETE")
        self.assertEqual(self.call("search?q=ObservationTail79", token=reader)["total"], 0)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM observations").fetchone()[0], 0)
        for expected in [1, 0]:
            result = self.call("import", dict(items=[exported]))
            self.assertEqual(result["observations_added"], expected)
            self.assertEqual(self.call("export?format=jsonl"), data)
        self.assertEqual(self.call("search?q=ObservationTail79", token=reader)["total"], 1)

    def test_import_validates_before_writing_and_never_trusts_attribution(self):
        bad = [{"source": "无内容"}, {"evidence": "x" * 601}, {"evidence": "TODO"},
               {"evidence": "结果", "author": "fake"}, {"evidence": "kd_" + "a" * 43}]
        items = [note(observations=[{"evidence": "第一项合格"}, value]) for value in bad]
        res = self.call("import", dict(items=items))
        self.assertEqual(res["counts"]["invalid"], len(items))
        self.assertEqual(self.call("stats")["total"], 0)
        batch = [dict(evidence="校对第 %d 页" % i) for i in range(store.MAX_OBSERVATIONS)]
        self.call("import", dict(items=[note(), note(observations=batch)]))
        before = self.call("export")
        self.assertEqual(len(json.loads(before)[0]["observations"]), len(batch))
        writer = self.key("submit")["token"]
        self.call("items", note(evidence="超过上限"), token=writer, expect=422)
        self.assertEqual(self.call("export"), before)

    def test_correct_an_observation_without_deleting_the_note(self):
        _, author = self.member("校验者")
        _, unrelated = self.member("其他队员")
        token = self.key("submit", cookie=author)["token"]
        nid = self.call("items", note(), token=self.key("submit")["token"])["id"]
        path = "items/%d" % nid
        for value in ("ReviewMarker72", "KeepMarker31"):
            self.call("items", note(evidence=value), token=token)
        doc = self.call(path, cookie=author)
        proof = doc["observations"][0]
        self.assertTrue(proof["deletable"])
        self.assertFalse(self.call(path, cookie=unrelated)["observations"][0]["deletable"])
        remove = path + "/observations/%d" % proof["id"]
        revision = self.call("changes")["revision"]
        for permission in (dict(token=token), dict(cookie=unrelated)):
            self.call(remove, {"version": 3}, "DELETE", expect=403, **permission)
        self.call(remove, {"version": 2}, "DELETE", cookie=author, expect=409)
        self.call(remove, {"version": 3}, "DELETE", cookie=author)
        self.assertNotEqual(self.call("changes")["revision"], revision)
        self.assertEqual(self.call("search?q=ReviewMarker72", token=token)["total"], 0)
        self.assertEqual(self.call("search?q=KeepMarker31", token=token)["total"], 1)
        self.assertEqual(self.call(path)["body"], note()["body"])
        self.assertEqual(self.call(path)["version"], 4)

    def test_cli_reads_full_evidence_and_optional_supplements(self):
        env = dict(KD_URL=self.url, KD_TOKEN=self.key("submit")["token"])
        cli = str(ROOT / "kb.py")
        record = note(evidence="列。" * 294 + " Tail77")
        result = self.run_cli(cli, "add", "-", stdin=json.dumps(record), env=env)
        self.assertIn("普通笔记", result)
        nid = result.splitlines()[0].split("#")[1]
        self.assertIn("Tail77", self.run_cli(cli, "show", nid, env=env))
        record["evidence"] = "再次核对 Marker333"
        self.assertIn("已追加", self.run_cli(cli, "add", "-", stdin=json.dumps(record), env=env))
        env["KD_TOKEN"] = self.key()["token"]
        self.assertIn("evidence " + nid, self.run_cli(cli, "show", nid, env=env))
        output = self.run_cli(cli, "evidence", nid, env=env)
        self.assertIn("Tail77", output)
        self.assertIn("Marker333", output)
        self.assertNotIn(record["body"], output)


class ExistingDatabaseTests(unittest.TestCase):
    def test_v2_additive_upgrade_and_backup(self):
        bot = dict(scope="submit", id=1, admin=False)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.sqlite3"
            copy = Path(tmp) / "copy.sqlite3"
            initialize(path)
            with closing(connect(path)) as db, transaction(db):
                nid = store.write(db, bot, note())["id"]
                db.execute("DROP INDEX note_title_compact")
                db.execute("DROP TABLE observations")
                db.execute("ALTER TABLE notes DROP COLUMN validation")
            initialize(path)
            with closing(connect(path)) as db, transaction(db):
                self.assertIsNotNone(db.execute("SELECT 1 FROM sqlite_master "
                                                "WHERE name='note_title_compact'").fetchone())
                self.assertIn("validation", {row[1] for row in db.execute("PRAGMA table_info(notes)")})
                self.assertEqual(store.write(db, bot, note(evidence="复核表头"))["id"], nid)
            initialize(path)
            snapshot(path, copy)
            with closing(connect(copy)) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
                self.assertEqual(store.detail(db, bot, nid, {})["observation_count"], 1)
