import sqlite3
import unittest
from unittest.mock import patch

from stackkb import records, search, store
from stackkb.db import SCHEMA, Problem
from .common import EXAMPLES, note


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        self.db.execute("INSERT INTO users(name,password,admin,created) VALUES('admin','x',1,0)")
        self.actor = dict(id=1, name="admin", admin=True, scope="web")
        self.bot = dict(self.actor, admin=False, scope="submit")
        batch = store.import_batch(self.db, self.actor, {"items": EXAMPLES})
        self.assertEqual(batch["counts"]["live"], 6, batch)
        self.assertEqual(self.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def top(self, q, expected):
        found = store.listing(self.db, self.actor, {"q": q})["items"]
        self.assertTrue(found, "no results: " + q)
        self.assertEqual(found[0]["id"], expected, "%s -> %s" % (q, [d["id"] for d in found]))
        for item in found:
            self.assertNotIn("body", item)

    def test_chinese_and_aliases(self):
        for query, expected in [
            ("文件名乱码",3), ("解码失败",1), ("换行符差异",6), ("中文名",3),
            ("时间戳",4), ("大端",2), ("小端",2), ("字节序",2), ("压缩包",3),
            ("首个非法字符",5), ("时间线整理",4), ("报错 JSON",5), ("从偏移",2),
            ("UTF-8 带 BOM",1), ("大端小端 Python",2), ("时间戳毫秒",4),
            ("时间戳 UTC",4), ("路径 乱码",3), ("换行符",6), ("乱码",3), ("换",6),
        ]:
            with self.subTest(q=query):
                self.top(query,expected)

    def test_english_code_and_error_queries(self):
        for query, expected in [
            ("UnicodeDecodeError",1), ("utf-8-sig",1), ("encoding",1),
            ("raw.decode('utf-8-sig')",1), ("struct.unpack_from",2),
            ("struct.unpack_from('<I', buf, 1)[0]",2), ("struct.error: unpack requires a buffer of 4 bytes",2),
            ("ZipFile('sample.zip')",3), ("flag_bits & 0x800",3), ("name.encode('cp437')",3),
            ("dt.isoformat()",4), ("timeStamp",4), ("fromtimestamp",4),
            ("JSONDecodeError: Expecting value: line 1 column 1 (char 0)",5),
            ("Expecting value",5), ("JSONDecode",5), ("json.loads(text)",5),
            ("splitlines()",6), ("CRLF",6), ("\\r\\n",6), ("Ｌｉｎｕｘ",6),
            ("Windows 与 Linux 的换行符差异",6), ("Endian",2),
            ("Traceback (most recent call last):\n  File \"test.py\", line 12\nUnicodeDecodeError: 'utf-8' codec can't decode byte 0xff",1),
        ]:
            with self.subTest(q=query):
                self.top(query,expected)

    def test_mixed_cjk_latin_literal_spacing(self):
        wanted = store.write(self.db, self.bot, note(
            title="UPX魔数被替换的识别与脱壳", tags=["UPX", "魔数替换"],
            body="统计自定义四字节标记的出现位置，恢复标准标记后先验证壳完整性。"))
        other = store.write(self.db, self.bot, note(
            title="UPX 内嵌 PE 的固定输出静态重建", tags=["UPX", "PE"],
            body="若 UPX 魔数被替换，先恢复被替换的字节再脱壳，然后分析固定输出。"))
        for actor in (self.actor, dict(self.actor, admin=False, scope="read")):
            for query in ("UPX魔数", "UPX 魔数", "UPX 魔数替换"):
                with self.subTest(actor=actor["scope"], query=query):
                    found = store.listing(self.db, actor, {"q": query})["items"]
                    self.assertEqual(found[0]["id"], wanted["id"])
                    self.assertNotEqual(found[0]["id"], other["id"])

    def test_mixed_literal_never_joins_fields(self):
        def add(tags, body):
            return store.write(self.db, self.bot, note(
                title="导出 ZYX", tags=tags, body=body))["id"]

        boundary = add(["记录", "其他"], "第一份样本内容")
        control = add(["其他", "记录"], "第二份样本内容")
        actual = add(["其他", "记录"], "第三份样本包含 ZYX 记录")
        for query in ("ZYX记录", "ZYX 记录"):
            scores = search.match(self.db, query)
            # Swapping tags preserves term weights. Only a contiguous phrase
            # inside one field should be eligible for the literal bonus.
            self.assertEqual(scores[boundary], scores[control])
            self.assertGreater(scores[actual], scores[boundary])
            # Simulate a phrase beyond the per-note term index budget.
            with patch.object(search, "query_terms", return_value=({}, set(), {})):
                self.assertEqual(set(search.match(self.db, query)), {actual})

    def test_exact_title_outside_shortlist_and_with_filters(self):
        wanted = store.write(self.db, self.bot, note(
            title="ZDY 样本", tags=["本地"], body="仅有标题和检索词一致。"))["id"]
        for i in range(1, 182):
            store.write(self.db, self.bot, note(
                title="ZDY 样本 %d" % i, tags=["ZDY", "样本", "本地"],
                body="依次核对第 %d 份文件。" % i))
            if i >= 179:
                for query in ("ZDY样本", "ＺＤＹ 样本"):
                    with self.subTest(partials=i, q=query):
                        self.top(query, wanted)
                        reader = dict(self.actor, scope="read", admin=False)
                        items = store.listing(self.db, reader, {"q": query})["items"]
                        self.assertEqual(items[0]["id"], wanted)

        # Exact-title lookup must respect the same subset as the term index.
        outside = store.write(self.db, self.bot, note(
            title="ZDY样本", category="环境", tags=["ZDY", "样本"],
            body="其他方向的同名文件。"))["id"]
        for params in ({"category": "Misc"}, {"tag": "本地"}):
            result = store.listing(self.db, self.actor, dict(q="ZDY样本", **params))
            self.assertEqual(result["items"][0]["id"], wanted)
            self.assertEqual(result["total"], 182)
        subset = ("SELECT id FROM notes WHERE category=?", ("Misc",))
        self.assertNotIn(outside, search.match(self.db, "ZDY样本", subset=subset))

    def test_short_question_targets_the_request_not_just_the_context(self):
        reader = dict(self.actor, scope="read", admin=False)
        store.write(self.db, self.bot, note(title="导入报表的顺序", body="先按年月排序。"))
        store.write(self.db, self.bot, note(title="报表打印", body="打印前检查纸张方向。"))
        params = {"q": "导入报表后如何打印水印？"}
        self.assertFalse(store.listing(self.db, reader, params)["items"])
        self.assertTrue(store.listing(self.db, self.actor, params)["items"])
        found = store.write(self.db, self.bot, note(title="水印", body="选择打印水印选项。"))
        self.assertEqual(store.listing(self.db, reader, params)["items"][0]["id"], found["id"])
        self.assertTrue(store.listing(self.db, reader, {"q": "压缩包如何解决乱码"})["items"])

    def test_compact_title_key_is_only_a_prefilter(self):
        # Regex punctuation is literal, and only mixed-script gaps are optional.
        wanted = store.write(self.db, self.bot, note(
            title="file name[2]字段 1", body="核对第二项。"))["id"]
        store.write(self.db, self.bot, note(
            title="filename[2]字段1", body="注意内部空格。"))
        store.write(self.db, self.bot, note(
            title="file name2字段1", body="保留方括号。"))
        self.top("file name[2]字段1", wanted)
        with patch.object(search, "query_terms", return_value=({}, set(), {})):
            self.assertEqual(set(search.match(self.db, "file name[2]字段1")), {wanted})

    def test_symbols_literal_and_unusual_text(self):
        r = store.write(self.db, self.bot, note(title="C++ 范型容器与编译器诊断",
                  body="例如 std::vector<int> v; 检查 v.size() != 0 后再读元素。操作符 >>= 是右移赋值。"))
        self.assertEqual(r["status"], "live")
        for query in ("C++", "std::vector<int>", "v.size() != 0", ">>=", "::", " != "):
            with self.subTest(q=query):
                self.top(query, r["id"])
        self.assertFalse(store.listing(self.db, self.actor, {"q": "NøSuchIdentifier8462"})["items"])
        self.assertFalse(store.listing(self.db, self.actor, {"q": "doesnotexist739()"})["items"])
        self.assertFalse(store.listing(self.db, self.actor, {"q": "没有此词彙"})["items"])
        with self.assertRaises(Problem):
            store.listing(self.db, self.actor, {"q": "a"*513})

    def test_filters_sort_pagination_and_delete_cascade(self):
        def ids(**kw):
            return [i["id"] for i in store.listing(self.db, self.actor,kw)["items"]]
        self.assertEqual(ids(), [6,5,4,3,2,1])
        self.assertEqual(ids(category="环境"), [6,1])
        self.assertEqual(ids(tag="PYTHON"), [5,2,1])
        self.assertEqual(ids(limit=2,offset=2), [4,3])
        self.assertEqual(ids(q="Python",sort="recent",category="Reverse"), [2])
        self.assertEqual(ids(q="zip",tag="Python"), [])
        self.assertEqual(ids(q="#2"),[2])
        self.assertEqual(ids(q="#2",category="Web"),[])
        v1=store.detail(self.db,self.actor,2,{})
        with self.assertRaises(Problem):
            store.delete(self.db,self.actor,2,v1["version"]+1)
        self.assertEqual(ids(q="unpack_from"),[2])
        store.delete(self.db,self.actor,2,v1["version"])
        self.assertFalse(ids(q="unpack_from"))
        self.assertEqual(self.db.execute("SELECT count(*) FROM postings WHERE rid=2").fetchone()[0],0)
        self.assertEqual(list(self.db.execute("PRAGMA foreign_key_check")),[])

    def test_rank_shortlist_and_large_match_paths_agree(self):
        # A broad query can exceed SQLite's host parameter limit. Both plans
        # must preserve rank, filtering, and pagination.
        cases = [dict(q="Python"), dict(q="Python", category="Reverse"),
                 dict(q="Python", limit=2, offset=1), dict(q="Python", sort="recent"),
                 dict(q="Python", tag="python"), dict(q="不存在xyz91283"),
                 dict(q="struct.unpack_from"), dict(q="JSONDecodeError: Expecting value")]

        def collect(limit):
            with patch.object(store, "SHORTLIST_MAX", limit):
                out = []
                for query in cases:
                    out.append(store.listing(self.db, self.actor, query))
                return out
        self.assertEqual(collect(0), collect(800))

    def test_validation_and_routing(self):
        for item in [None, [], {}, note(tags=1), note(tags=[None]), note(category="bad"),
                     note(summary="a"*241), note(body="文字\u202e测试不可见字符"),
                     note(title=" "), note(body="\n"), note(extra=2),
                     note(evidence="kd_"+"a"*43), note(tags=[str(i) for i in range(11)])]:
            with self.subTest(invalid=str(item)[:25]), self.assertRaises(Problem):
                records.normalize(item)
        normalized = records.normalize(note(tags="Python PYTHON, 编码；BOM",category="misc",summary=""))
        self.assertEqual(normalized["tags"], ["Python","编码","BOM"])
        self.assertTrue(normalized["summary"])
        self.assertEqual(normalized["category"],"Misc")
        self.assertEqual(records.normalize(dict(title="C",body="x"))["summary"],"x")
        for evidence in ("", "未验证", "无", "TODO"):
            rec = records.normalize(note(evidence=evidence))
            self.assertEqual(rec["evidence"], evidence)

    def test_duplicate_and_near_duplicate(self):
        duplicate = store.write(self.db, self.bot,dict(EXAMPLES[2],title="不同的标题",body=EXAMPLES[2]["body"].replace("\n", "  \r\n")))
        self.assertEqual((duplicate["status"],duplicate["id"]),("duplicate",3))
        similar = store.write(self.db, self.bot,dict(EXAMPLES[4],title="近似条目",body=EXAMPLES[4]["body"]+"\n还有不同的一行。"))
        self.assertEqual(similar["status"],"live")
        same_title = store.write(self.db, self.bot,note(title=EXAMPLES[0]["title"]))
        self.assertEqual(same_title["status"],"live")
        self.assertNotEqual(similar["id"],same_title["id"])

    def test_filtered_scope_is_applied_before_ranking_and_literal_fallback(self):
        def find(q, **kw):
            return [r["id"] for r in store.listing(self.db, self.actor, dict(q=q, **kw))["items"]]

        # The first row wins globally. It must not prevent a partial identifier
        # or a less prominent result from showing up in another user's scope.
        strong = store.write(self.db, self.bot, note(
            title="orchid lab deltathread", category="Web", tags=["orchid", "lab"],
            body="对照两组触发记录，追踪服务事件的顺序并核对所有工作线程的输出。"))
        other = store.write(self.db, self.bot, note(
            title="后台任务的状态", category="环境", tags=["观察"],
            body="查看 orchid 任务生成的 deltathreadpool 记录，再按时间先后整理不连续的读数。"))
        self.assertEqual([strong["status"], other["status"]], ["live", "live"])
        for q in ("deltathread", "orchid lab"):
            with self.subTest(query=q):
                self.assertEqual(find(q)[0], strong["id"])
                for filt in ({"category": "环境"}, {"tag": "观察"}):
                    self.assertEqual(find(q, **filt), [other["id"]])

    def test_immediate_index_visibility_and_delete_reversibility(self):
        from stackkb.search import match
        queries = ("struct.unpack_from", "时间戳 UTC", "zip file", "报错 JSON")
        before = [match(self.db, q, concise=True) for q in queries]
        result = store.write(self.db, self.bot, note(
            title="离线手册校对", tags=["时间戳", "UTC", "JSON"],
            body="在索引中添加一个 zip file，再用 struct.unpack_from 记录偏移量和 OffsetLabel。", evidence=""))
        self.assertEqual(result["status"], "live")
        self.assertIn(result["id"], match(self.db, "OffsetLabel", concise=True))
        store.delete(self.db, self.actor, result["id"], 1)
        self.assertEqual(before, [match(self.db, q, concise=True) for q in queries])

    def test_long_trace_and_translated_query_coverage(self):
        reader = dict(self.actor, admin=False, scope="read")

        def find(q):
            return [r["id"] for r in store.listing(self.db, reader, {"q": q})["items"]]

        trace = "\n".join(f"File 'p{i}/a{i}/x{i}/t{i}/s{i}.py', in run{i}" for i in range(11))
        self.assertLess(len(trace), 475)
        self.assertEqual(find(trace + "\nJSONDecodeError: Expecting value")[0], 5)
        self.assertEqual(find("what does little-endian mean")[0], 2)
        self.assertEqual(find("No module named examplepack 报错"), [])
        # A single weak translated mention should not count as several
        # independent terms just because it tokenizes into several bigrams.
        record = store.write(self.db, self.bot, note(
            title="标定参数", tags=["示波器"], summary="核对接收机的时间基准。",
            body="在第一轮扫描中，先用导频计算窗口，载频随时间缓慢漂移，另取样本叠加解调。"
                 "设备上还有一个虚拟机用于抄写结果。"))
        self.assertEqual(record["status"], "live")
        self.assertEqual(find("interpreter snapshot memory export"), [])
        for q in ("pilot carrier drift demodulation", "how to correct carrier drift with pilot symbols"):
            with self.subTest(query=q):
                self.assertEqual(find(q), [record["id"]])
