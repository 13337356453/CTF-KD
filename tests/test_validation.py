"""Answer contracts, validation provenance and privacy-preserving retrieval audits."""
import hashlib
import json
from urllib.parse import quote

from stackkb import bridge, records
from stackkb.db import Problem
from .common import HttpCase, ROOT, note


CARD = ("【适用信号】签名源码暴露固定私钥派生。\n"
        "【最小验证】复算候选私钥并比较公钥点。\n"
        "【判定与分支】匹配后按题目要求序列化，否则检查曲线和哈希。\n"
        "【易错点】十进制字符串和固定长度字节串会得到不同摘要。\n"
        "【边界】固定种子实现不能推出一般签名机制不安全。")


def validated(status="local_reproduced", contract="比较完整公钥点，不比较 PEM 文本。", url=""):
    value = {"status": status, "answer_contract": contract}
    if url:
        value["url"] = url
    return value


class ValidationTests(HttpCase):
    def test_validation_constraints_and_quality_levels(self):
        for value in ({"status": "platform_accepted"},
                      {"status": "authoritative_doc"},
                      {"status": "external_writeup"},
                      {"status": "unknown"},
                      {"status": []},
                      {"status": "local_reproduced", "extra": True},
                      {"status": "external_writeup", "url": "https://user:pass@example.invalid/writeup"},
                      {"status": "local_reproduced", "answer_contract": "flag{abcdefgh}"}):
            with self.subTest(value=value):
                with self.assertRaises(Problem):
                    records.normalize(note(body=CARD, validation=value))
        for status, url, expected in (("external_writeup", "https://example.invalid/writeup", "外部题解"),
                                      ("hypothesis", "", "假设")):
            rec = records.normalize(note(body=CARD, validation=validated(status, url=url)))
            self.assertIn(expected, "".join(records.quality_warnings(rec)))
        legacy = records.normalize(note(body=CARD))
        self.assertIn("未声明验证级别", "".join(records.quality_warnings(legacy)))

    def test_detail_cli_search_export_and_reimport(self):
        writer = self.key("submit")["token"]
        reader = self.key()["token"]
        validation = validated("platform_accepted", "对固定长度私钥字节串计算 MD5；排除十进制字符串。")
        created = self.call("items", note(body=CARD, validation=validation), token=writer)
        path = "items/%d" % created["id"]
        for detail in (self.call(path), self.call(path, token=reader),
                       self.call(path + "?part=evidence", token=reader)):
            self.assertEqual(detail["validation"], validation)
        self.assertEqual(self.call("search?q=" + quote("固定长度私钥字节串"), token=reader)["total"], 1)
        env = dict(KD_URL=self.url, KD_TOKEN=reader)
        output = self.run_cli(str(ROOT / "kb.py"), "show", str(created["id"]), env=env)
        self.assertIn("平台接受", output)
        self.assertIn("固定长度私钥字节串", output)
        exported = self.call("export?format=jsonl")
        state = self.call("changes")
        self.call("items", dict(revision=state["revision"], confirm="清空 1"), "DELETE")
        self.call("import", dict(items=[json.loads(exported)]))
        self.assertEqual(self.call("export?format=jsonl"), exported)

    def test_duplicate_upgrades_validation_without_replacing_card(self):
        writer = self.key("submit")["token"]
        original = note(body=CARD, source="原题",
                        validation=validated("external_writeup", "使用十进制字符串。",
                                             "https://example.invalid/ecdsa"))
        nid = self.call("items", original, token=writer)["id"]
        before = self.call("changes")
        upgraded = dict(original, source="复验", evidence="平台接受固定长度字节串表示。",
                        validation=validated("platform_accepted", "对固定长度私钥字节串计算 MD5。"))
        result = self.call("items", upgraded, token=writer)
        self.assertTrue(result["validation_updated"])
        self.assertNotEqual(self.call("changes"), before)
        doc = self.call("items/%d" % nid)
        self.assertEqual(doc["title"], original["title"])
        self.assertEqual(doc["source"], original["source"])
        self.assertEqual(doc["validation"], upgraded["validation"])
        self.assertEqual(doc["version"], 2)
        before_downgrade = self.call("changes")
        conflict = self.call("items?feedback=1", original, token=writer)
        self.assertIn("未覆盖", "".join(conflict["warnings"]))
        self.assertEqual(self.call("changes"), before_downgrade)
        self.assertEqual(self.call("items/%d" % nid)["validation"], upgraded["validation"])
        self.assertEqual(self.call("items/%d" % nid)["version"], 2)

    def test_retrieval_audit_is_scoped_hashed_and_supports_run_id(self):
        reader = self.key()["token"]
        self.call("import", dict(items=[note(body=CARD)]))
        query = "固定私钥派生"
        self.call("search?q=" + quote(query), token=reader, headers={"X-KD-Run": "bench-ecdsa:1"})
        nid = self.call("search?q=" + quote(query), token=reader)["items"][0]["id"]
        self.call("items/%d" % nid, token=reader, headers={"X-KD-Run": "bench-ecdsa:1"})
        self.call("items/%d?part=evidence" % nid, token=reader)
        self.call("retrievals", token=reader, expect=403)
        events = self.call("retrievals")["items"]
        self.assertEqual(len(events), 4)
        self.assertEqual({event["action"] for event in events}, {"search", "show", "evidence"})
        self.assertEqual(sum(event["run_id"] == "bench-ecdsa:1" for event in events), 2)
        self.assertNotIn(query, str(events))
        hashed = hashlib.sha256(query.encode()).hexdigest()
        self.assertTrue(any(event["query_hash"] == hashed for event in events))
        env = dict(KD_URL=self.url, KD_TOKEN=reader, KD_RUN_ID="bench-cli")
        self.run_cli(str(ROOT / "kb.py"), "search", "固定私钥", env=env)
        events = self.call("retrievals")["items"]
        self.assertEqual(events[0]["run_id"], "bench-cli")
        self.assertEqual(len(events), 5)

    def test_generated_prompts_require_answer_contract_and_verdict_checks(self):
        for scope in ("read", "submit"):
            prompt = self.key(scope, "python")["prompt"]
            self.assertIn("answer_contract", prompt)
            self.assertIn("数字提交编号", prompt)
            self.assertIn("外部公开题解", prompt)
            if scope == "submit":
                self.assertIn("validation.status", prompt)
                self.assertIn("platform_accepted", prompt)
                self.assertIn("是否只讲一种独立方法", prompt)
        example = json.loads(next(line for line in self.key("submit", "python")["prompt"].splitlines()
                                  if line.startswith('{"title":')))
        self.assertEqual(example["validation"]["status"], "local_reproduced")
        self.assertIn("数字提交编号", self.key("read", "python")["prompt"])
        self.assertEqual(example, json.loads(bridge.TEMPLATE))
