"""Repeatable offline stress sample, with synthetic distinct notes and an integrity check.

    python -m tests.benchmark 3000
    python -m tests.benchmark 3000 --long
"""
from argparse import ArgumentParser
from contextlib import closing
from hashlib import sha256
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from stackkb import auth, store
from stackkb.db import connect, create_schema, initialize, transaction
from .common import EXAMPLES


def measure(db, reader, query, expected=None, repeats=40):
    times = []
    for _ in range(repeats):
        start = perf_counter()
        hits = store.listing(db, reader, {"q": query})["items"]
        times.append((perf_counter() - start) * 1000)
        if expected is not None and (hits[0]["id"] if hits else 0) != expected:
            raise AssertionError("bad first match for " + query)
    p95 = sorted(times)[ceil(repeats * .95) - 1]
    print("query=%s median=%.2fms p95=%.2fms max=%.2fms" %
          (query, median(times), p95, max(times)), flush=True)


def long_cards():
    """Isolate body scan costs with common terms and an in-memory database."""
    text = ("【适用信号】Python 读入 CSV 中文文档，检查表头首个字节。\n"
            "【最小验证】对照多行结果，记录版本号与列名差别。\n")
    writer = dict(id=1, scope="submit", admin=False)
    for size in (500, 4000, 16000):
        with closing(connect(":memory:")) as db:
            create_schema(db)
            db.execute("INSERT INTO users(name,password,admin,created) VALUES('admin','x',1,0)")
            with transaction(db):
                for i in range(200):
                    body = ("%04d " % i + text * (size // len(text) + 1))[:size]
                    store.write(db, writer, dict(title="Python 表格勘误 - %04d" % i,
                                                 body=body, tags=["Python", "CSV"]))
            print("notes=200 chars=%d in-memory" % size)
            for q in ("Python", "CSV 中文", "CSV中文"):
                measure(db, dict(writer, scope="read"), q)


def run(size):
    with TemporaryDirectory() as work:
        path = Path(work) / "knowledge.sqlite3"
        password = initialize(path)
        with closing(connect(path)) as db:
            user, _ = auth.login(db, {"name": "admin", "password": password})
            actor = dict(user, admin=False, scope="read")
            t = perf_counter()
            for start in range(0, size, 500):
                with transaction(db):
                    for n in range(start, min(start+500, size)):
                        key = sha256(str(n).encode()).hexdigest()
                        # Non-identical technical text. Repeated boilerplate stresses common terms.
                        rec = dict(title="练习 %04d：检查本地记录" % n,
                                   summary="用 Python 读取和核对归档目录中的测试数据，编号 %04d。" % n,
                                   category=("环境", "Misc", "Web")[n % 3], tags=["测试", "Python"],
                                   body="记录 %d\n%s\n核对行号并保存记录\n%s\n处理本地记录结束。" %
                                        (n, " ".join(key[i:i+8] for i in range(0, 64, 8)), key[::-1]),
                                   source="offline test %s" % n, evidence="核对输入行号 %d 及输出编号 %s。" % (n, key[:10]))
                        result = store.write(db, dict(actor, scope="submit"), rec)
                        if result["status"] != "live":
                            raise AssertionError(result)
            with transaction(db):
                store.import_batch(db, user, {"items": EXAMPLES})
            elapsed = perf_counter() - t
            count = store.stats(db, user)["total"]
            if count != size + 6:
                raise AssertionError("unexpected total")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            print("notes=%d build=%.2fs database=%.1fMiB" %
                  (count, elapsed, path.stat().st_size / 2**20), flush=True)
            checks = {"文件名乱码":size+3, "struct.unpack_from":size+2, "UnicodeDecodeError":size+1,
                      "Expecting value: line 1 column 1":size+5, "Python":None, "没有这个关键词":0}
            for q, expected in checks.items():
                measure(db, actor, q, expected)
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise AssertionError("integrity check failed")
            print("integrity_check=ok")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("size", nargs="?", type=int, default=3000)
    parser.add_argument("--long", action="store_true", help="also measure long, mixed-script notes")
    args = parser.parse_args()
    run(args.size)
    if args.long:
        long_cards()
