"""Non-destructive, end-to-end database recovery check. python -m tests.roundtrip"""
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from stackkb import store
from stackkb.db import connect, initialize, snapshot, transaction
from .common import ROOT, SAMPLE_TEXT


def verify(path, expected):
    who=dict(id=1, name="admin", admin=True, scope="web")
    with closing(connect(path)) as db:
        stats=store.stats(db,who)
        hits=store.listing(db,who,{"q":"文件名乱码"})
        if (stats["total"],hits["total"])!=expected:
            raise RuntimeError("unexpected result: %s, %s" % (stats, hits))
        if db.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
            raise RuntimeError("integrity check failed")
        output="live=%d hits=%d"%expected
        if expected[1]:
            top=hits["items"][0]["id"]
            if top!=3:
                raise RuntimeError("wrong search result")
            output+=" top=#%d"%top
        return output


def main():
    with TemporaryDirectory(prefix="ctf-kd-roundtrip-") as td:
        root=Path(td)
        original=root/"original.sqlite3"
        work=root/"modified.sqlite3"
        restored=root/"restored"/"knowledge.sqlite3"
        initialize(original)
        print("BASELINE "+verify(original,(0,0)))
        before=sha256(original.read_bytes()).digest()
        snapshot(original,work)
        who=dict(id=1,name="admin",admin=True,scope="web")
        with closing(connect(work)) as db, transaction(db):
            store.import_batch(db,who,dict(text=SAMPLE_TEXT,preview=False))
        print("MODIFIED "+verify(work,(6,1)))
        shell=shutil.which("sh")
        if shell:
            cmd=[shell,str(ROOT/"ROLLBACK.sh"),str(original),str(restored.parent)]
        else:
            cmd=[sys.executable,str(ROOT/"server.py"),"--data-dir",str(restored.parent),"--restore",str(original)]
        env=dict(os.environ,PYTHON=sys.executable,PYTHONDONTWRITEBYTECODE="1")
        result=subprocess.run(cmd,env=env,timeout=30,stdout=subprocess.PIPE)
        result.check_returncode()
        if b"RESTORE OK" not in result.stdout:
            raise RuntimeError("restore command did not report completion")
        if sha256(original.read_bytes()).digest()!=before:
            raise RuntimeError("original was modified")
        verify(work,(6,1))
        print("ROLLBACK "+verify(restored,(0,0))+" original=unchanged")


if __name__=="__main__":
    main()
