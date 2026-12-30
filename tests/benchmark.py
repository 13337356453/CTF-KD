"""Repeatable offline stress sample, with synthetic distinct notes and an integrity check.

    python -m tests.benchmark 3000
"""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
import sys

from stackkb import auth, store
from stackkb.db import connect, initialize, transaction
from .common import SAMPLE_TEXT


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
                        result = store.write(db, user, rec)
                        if result["status"] != "live":
                            raise AssertionError(result)
            with transaction(db):
                store.import_batch(db, user, {"text": SAMPLE_TEXT, "preview": False})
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
                times = []
                for _ in range(12):
                    t = perf_counter()
                    hits = store.listing(db, actor, {"q":q})["items"]
                    times.append((perf_counter() - t) * 1000)
                    if expected is not None and (hits[0]["id"] if hits else 0) != expected:
                        raise AssertionError("bad first match for " + q)
                print("query=%s median=%.1fms max=%.1fms" % (q, median(times), max(times)), flush=True)
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise AssertionError("integrity check failed")
            print("integrity_check=ok")


if __name__ == "__main__":
    run(int(sys.argv[1]) if len(sys.argv) > 1 else 3000)
