"""Small synthetic retrieval regression set. Run python -B -S -m tests.evaluate_search."""
import sqlite3
from contextlib import closing

from stackkb import store
from stackkb.db import SCHEMA
from .common import EXAMPLES


# Multiple versions of the same answer count once, even if all three slots show it.
FIXTURE_KEYS = ("codec", "endian", "zip", "time", "json", "lines")
EXTRA = [
    ("delimiter", "CSV 导入时列错位", "比较逗号与分号分隔符，检查带引号字段内是否也有逗号。"),
    ("layout", "打印表格时缺了一列", "检查打印区域和纸张方向，在预览中将所有列缩放到一页。"),
    ("queue", "打印队列暂停", "打开打印队列，核对设备名称与暂停状态，恢复任务后打印测试页。"),
] + [
    ("zeros", "CSV 导入时保留前导零", "导入前把编号列指定为文本，核对首行的原始编号和导入结果。" + suffix)
    for suffix in ("", "再检查。", "再确认。")
]

# Each set lists all relevant answers. An empty set means the library has none.
CASES = [
    ("UnicodeDecodeError", {"codec"}),
    ("struct.unpack_from", {"endian"}),
    ("little-endian", {"endian"}),
    ("ZIP文件名乱码", {"zip"}),
    ("秒级与毫秒级时间戳", {"time"}),
    ("Expecting value: line 1 column 1", {"json"}),
    ("Windows 换行符差异", {"lines"}),
    ("ＣＳＶ导入时列错位", {"delimiter"}),
    ("CSV 导入时保留前导零", {"zeros"}),
    ("CSV 导入", {"zeros", "delimiter"}),
    ("打印区域和纸张方向", {"layout"}),
    ("打印队列暂停", {"queue"}),
    ("CSV 导入后如何保留前导零", {"zeros"}),
    ("表格导入后怎么检查打印区域", {"layout"}),
    ("表格导入后怎样查看打印队列", {"queue"}),
    ("海拔高度测量", set()),
    ("No module named examplepack", set()),
    ("CSV 导入后怎么打印水印", set()),
    ("打印队列暂停后如何自动装订", set()),
]


def evaluate(db):
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    db.execute("INSERT INTO users(name,password,admin,created) VALUES('demo','x',1,0)")
    if len(FIXTURE_KEYS) != len(EXAMPLES):
        raise ValueError("Update FIXTURE_KEYS to match tests/fixtures.json")
    records = list(zip(FIXTURE_KEYS, EXAMPLES))
    records.extend((key, dict(title=title, body=body)) for key, title, body in EXTRA)
    labels = {}
    for key, record in records:
        result = store.write(db, dict(id=1, scope="submit"), record)
        if result["status"] != "live":
            raise ValueError("Unexpected duplicate: " + key)
        labels[result["id"]] = key

    print(f"合成小样本，{len(labels)} 条记录，{len(CASES)} 个查询。近重复答案按一份计。")
    top = answered = empty = correct_empty = regressions = 0
    recall = 0.0
    for query, relevant in CASES:
        result = store.listing(db, dict(id=1, scope="read"), dict(q=query, limit=3))
        hits = [labels[item["id"]] for item in result["items"]]
        if relevant:
            answered += 1
            first = bool(hits) and hits[0] in relevant
            top += first
            recall += len(relevant.intersection(hits)) / len(relevant)
            passed = first and relevant.issubset(hits)
        else:
            empty += 1
            correct_empty += not hits
            passed = not hits
        if not passed:
            regressions += 1
            print("回归", repr(query), "预期", sorted(relevant), "实际", hits)
    print(f"Top-1 {top}/{answered} ({top/answered:.1%})，宏平均 Recall@3 {recall/answered:.1%}，"
          f"无答案正确率 {correct_empty}/{empty} ({correct_empty/empty:.1%})")
    return int(regressions > 0)


if __name__ == "__main__":
    with closing(sqlite3.connect(":memory:")) as connection:
        raise SystemExit(evaluate(connection))
