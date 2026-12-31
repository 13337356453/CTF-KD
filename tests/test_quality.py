"""Quality hints are advisory. Submission checks never change imported notes."""
import json
import unittest

from stackkb import bridge, records
from stackkb.db import Problem


CARD = """【适用信号】打印表格时第二页缺少标题行。
【最小验证】打印预览中切到第二页。
【判定与分支】若标题行缺失，设置重复打印首行，再预览。
【易错点】冻结窗格只影响屏幕显示。
【边界】不适用于已经导出的 PDF。"""
OBSERVATION = "预览三页表格，每页均显示标题行。"


def note(body, evidence=""):
    return records.normalize(dict(title="表格跨页打印", body=body, evidence=evidence,
                                  validation={"status": "local_reproduced"}))


class QualityTests(unittest.TestCase):
    def test_legacy_notes_and_short_code_remain_usable(self):
        for body in ("x", "无", "print('TODO')", "=SUM(A1:A3)", "TODO：检查打印范围"):
            with self.subTest(body=body):
                record = note(body, OBSERVATION)
                records.check_submission(record)
                warnings = records.quality_warnings(record)
                self.assertEqual(len(warnings), 1)
                self.assertIn("普通笔记", warnings[0])
                self.assertEqual(record["body"], body)

    def test_only_submission_rejects_unfilled_templates_and_placeholders(self):
        example = json.loads(bridge.TEMPLATE)["body"]
        for body in (example, "待补充。", " TODO ", "FixMe", "ＴＢＤ", "TODO\n\n待填写",
                     "【适用信号】TODO\n【边界】"):
            with self.subTest(body=body):
                record = note(body)
                self.assertEqual(record["body"], body)
                with self.assertRaises(Problem) as error:
                    records.check_submission(record)
                self.assertEqual(error.exception.status, 422)

    def test_missing_empty_and_placeholder_sections_are_distinct(self):
        record = note("【适用信号】表格跨页。\n【最小验证】：\n【易错点】TODO\n【边界】仅限打印预览。")
        records.check_submission(record)
        warnings = records.quality_warnings(record)
        self.assertEqual(len(warnings), 3)
        self.assertIn("缺少段落：判定与分支", warnings[0])
        self.assertIn("段落未填写：最小验证、易错点", warnings[1])
        self.assertIn("验证记录", warnings[2])

    def test_partial_template_is_advisory(self):
        body = json.loads(bridge.TEMPLATE)["body"].split("\n", 1)[1]
        record = note("【适用信号】打印表格时第二页缺少标题行。\n" + body, OBSERVATION)
        records.check_submission(record)
        warnings = records.quality_warnings(record)
        self.assertEqual(len(warnings), 1)
        self.assertIn("最小验证", warnings[0])
        self.assertNotIn("适用信号", warnings[0])

    def test_evidence_checks_presence_only(self):
        for text in ("", "   ", "无", "未验证", "待验证。", "暂无", "TODO", "n/a", "FixMe\n待补充"):
            with self.subTest(text=text):
                self.assertFalse(records.has_evidence(text))
                warnings = records.quality_warnings(note(CARD, text))
                self.assertEqual(len(warnings), 1)
                self.assertIn("验证记录", warnings[0])
        self.assertTrue(records.has_evidence("TODO\n" + OBSERVATION))
        self.assertEqual(records.quality_warnings(note(CARD, OBSERVATION)), [])
