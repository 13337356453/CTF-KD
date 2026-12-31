import sqlite3
import unittest

from stackkb import diversity, store
from stackkb.db import SCHEMA


CSV = "用文本编辑器选择 UTF-8 读取，并核对首行列名和实际数据。"
LOG = "合并每天的值班记录时，先按时间排序，再检查排班是否存在缺漏。"


class DiversityTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE notes(id INTEGER PRIMARY KEY, title TEXT, body TEXT)")

    def add(self, body, title="CSV 读取"):
        return self.db.execute("INSERT INTO notes(title,body) VALUES (?,?)",
                               (title, body)).lastrowid

    def test_stable_groups_with_highest_ranked_representatives(self):
        a = self.add(CSV)
        b = self.add(LOG)
        c = self.add(CSV + "再检查。")
        d = self.add(CSV + "再确认。")
        e = self.add(LOG + "再看看。")
        f = self.add("遇到单元格内部带引号的情况，应核对空白字符和引号的实际数量。")
        ranked = [d, c, a, e, b, f]
        grouped = {}
        result = diversity.rerank(self.db, ranked, grouped)
        self.assertEqual(result, [d, e, f, c, a, b])
        self.assertEqual(grouped, {c: d, a: d, b: e})
        self.assertEqual(diversity.rerank(self.db, ranked), result)
        self.assertEqual(ranked, [d, c, a, e, b, f])

    def test_preserve_code_numbers_and_opposite_conclusions(self):
        for left, right in [
            ("print(row[0])", "print(row[1])"),
            (CSV + "\nprint(row['A'])", CSV + "\nprint(row['B'])"),
            (CSV + "读取第 10 行。", CSV + "读取第 11 行。"),
            (CSV + "建议删除表头。", CSV + "建议保留表头。"),
            (CSV + "应当合并。", CSV + "不应当合并。"),
            ("Check the BOM and column names. Accept.", "Check the BOM and column names. Reject."),
        ]:
            with self.subTest(left=left):
                ranked = [self.add(left), self.add(right), self.add(LOG)]
                groups = {}
                self.assertEqual(diversity.rerank(self.db, ranked, groups), ranked)
                self.assertEqual(groups, {})

    def test_only_compare_complete_cards_in_the_window(self):
        preamble = CSV * 80
        ids = [self.add(preamble + "换行"), self.add(preamble + "分隔符"), self.add(LOG)]
        ids.extend(self.add(str(i)) for i in range(diversity.WINDOW - len(ids)))
        ids.extend([self.add(LOG + "再核对。"), self.add(CSV)])
        groups = {}
        self.assertEqual(diversity.rerank(self.db, ids, groups), ids)
        self.assertEqual(groups, {})
        self.assertEqual(diversity.rerank(None, []), [])
        self.assertEqual(diversity.rerank(None, ids[:1]), ids[:1])


class ListingDiversityTests(unittest.TestCase):
    def test_group_links_follow_visible_representatives_across_pages(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        db.execute("INSERT INTO users(name,password,admin,created) VALUES('admin','x',1,0)")
        writer = dict(scope="submit", id=1, admin=False)
        reader = dict(writer, scope="read")
        web = dict(writer, scope="web", admin=True)
        title = "表格归档"
        bodies = ["按日期汇总第 %d 页。" % i for i in range(diversity.WINDOW + 7)]
        bodies[0:3] = [CSV, CSV + "再检查。", CSV + "再确认。"]
        bodies[7:9] = [LOG, LOG + "再看看。"]
        # Equal title scores, so create in reverse order for descending ID ties.
        ids = [store.write(db, writer, dict(title=title, body=body))["id"]
               for body in reversed(bodies)][::-1]
        full = store.listing(db, web, dict(q=title, limit=50))
        self.assertEqual([row["id"] for row in full["items"]], ids)
        self.assertNotIn("similar", full)

        links = {str(ids[0]): ids[1:3], str(ids[7]): [ids[8]]}
        expected = [rid for i, rid in enumerate(ids) if i not in (1, 2, 8)]
        for offset in range(0, len(expected) + 5, 5):
            page = store.listing(db, reader, dict(q=title, limit=5, offset=offset))
            visible = [row["id"] for row in page["items"]]
            self.assertEqual(page["total"], len(expected))
            self.assertEqual(visible, expected[offset:offset + 5])
            self.assertEqual(page.get("similar", {}),
                             {str(k): links[str(k)] for k in visible if str(k) in links})
        direct = store.listing(db, reader, dict(q="#%d" % ids[1]))
        self.assertEqual([row["id"] for row in direct["items"]], [ids[1]])
