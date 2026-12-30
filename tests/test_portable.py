"""Exercise the installed entry point, snapshots and isolated test fixtures."""
import ast
from contextlib import closing
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from build import pack, runtime
from stackkb import auth, store
from stackkb.db import connect, initialize, snapshot, transaction
from .common import ROOT, EXAMPLES


class PortabilityTests(unittest.TestCase):
    def test_single_file_distribution(self):
        with tempfile.TemporaryDirectory() as work:
            app = Path(work) / "离线工具" / "CTF-KD.pyz"
            checksum = pack(app, runtime(), app=True)
            self.assertEqual(checksum,pack(app,runtime(),app=True))
            with ZipFile(app) as zf:
                self.assertIn("__main__.py",zf.namelist())
                self.assertTrue(all(not n.startswith(("tests/","data/")) for n in zf.namelist()))
            process=subprocess.Popen([sys.executable,"-B","-S",str(app),"--bind","127.0.0.1","--port","0"],
                                     cwd=work,env=dict(os.environ,PYTHONUTF8="1"),
                                     stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding="utf-8")
            try:
                lines=[]
                for line in process.stdout:
                    lines.append(line)
                    if "Ready." in line or len(lines)>15:
                        break
                text="".join(lines)
                self.assertIn("Ready.",text)
                port=int(re.search(r"127\.0\.0\.1:(\d+)",text)[1])
                self.assertTrue((app.parent/"data"/"knowledge.sqlite3").is_file())
                self.assertTrue((app.parent/"pass.txt").is_file())
                self.assertFalse((Path(work)/"pass.txt").exists())
                for url,source in [("/","static/index.html"),("/app.js","static/app.js"),
                                    ("/kb.py","kb.py"),("/tools.js","static/tools.js")]:
                    with closing(http.client.HTTPConnection("127.0.0.1",port,timeout=10)) as conn:
                        conn.request("GET",url)
                        response=conn.getresponse()
                        self.assertEqual(response.status,200)
                        self.assertEqual(response.read(),(ROOT/source).read_bytes())
            finally:
                process.terminate()
                process.wait(timeout=10)
                process.stdout.close()

    def test_example_evidence(self):
        # Independent assertions; never execute user-supplied Markdown.
        self.assertEqual(bytes.fromhex("ef bb bf e4 b8 ad").decode("utf-8-sig"),"中")
        buf=bytes.fromhex("aa 01 00 00 00")
        self.assertEqual(struct.unpack_from("<I",buf,1)[0],1)
        self.assertEqual(struct.unpack_from(">I",buf,1)[0],16777216)
        self.assertTrue(2048 & 0x800)
        self.assertEqual("测试".encode("gbk").decode("cp437").encode("cp437").decode("gbk"),"测试")
        self.assertEqual(datetime.fromtimestamp(1700000000000/1000,timezone.utc).isoformat(),
                         "2023-11-14T22:13:20+00:00")
        with self.assertRaises(json.JSONDecodeError) as exc:
            json.loads("<html>")
        self.assertEqual((exc.exception.lineno,exc.exception.colno),(1,1))
        value=b"first\r\nsecond\n"
        self.assertEqual((len(value),value.splitlines()),(14,[b"first",b"second"]))

    def test_source_portability_and_no_third_party_runtime(self):
        files=[ROOT/"kb.py",ROOT/"server.py",*(ROOT/"stackkb").glob("*.py")]
        for path in files:
            tree=ast.parse(path.read_text(encoding="utf-8"),filename=str(path),feature_version=(3,8))
            if not hasattr(sys,"stdlib_module_names"):
                continue
            for node in ast.walk(tree):
                if isinstance(node,ast.Import):
                    modules=[m.name for m in node.names]
                elif isinstance(node,ast.ImportFrom) and not node.level:
                    modules=[node.module]
                else:
                    continue
                for module in modules:
                    self.assertIn(module.split(".")[0],sys.stdlib_module_names|{"stackkb"})

    def test_first_start_restart_and_reset(self):
        with tempfile.TemporaryDirectory() as work:
            path=Path(work)/"目录 with spaces"/"knowledge.sqlite3"
            original=initialize(path)
            self.assertIsNone(initialize(path))
            with closing(connect(path)) as db:
                actor,sid=auth.login(db,dict(name="admin",password=original))
                auth.new_key(db,actor,dict(label="key",scope="read",mode="token"))
                self.assertTrue(sid)
                store.import_batch(db,actor,dict(items=EXAMPLES))
            fresh=initialize(path,True)
            self.assertNotEqual(fresh,original)
            with closing(connect(path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM keys").fetchone()[0],0)
                self.assertEqual(db.execute("SELECT count(*) FROM sessions").fetchone()[0],0)
                self.assertEqual(db.execute("SELECT count(*) FROM notes").fetchone()[0],6)
                self.assertTrue(auth.verify(fresh,db.execute("SELECT password FROM users").fetchone()[0]))
            if os.name=="posix":
                self.assertEqual(path.stat().st_mode & 0o077,0)

    def test_online_backup_rollback_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as work:
            path=Path(work)/"工作目录"/"knowledge.sqlite3"
            target=Path(work)/"备份 copy.sqlite3"
            dest=Path(work)/"恢复"/"knowledge.sqlite3"
            pw=initialize(path)
            with closing(connect(path)) as db:
                actor,_=auth.login(db,dict(name="admin",password=pw))
                with transaction(db):
                    store.import_batch(db,actor,dict(items=EXAMPLES))
                snapshot(path,target)
                store.delete(db,actor,1,1)
                self.assertEqual(store.stats(db,actor)["total"],5)
                with self.assertRaises(FileExistsError):
                    snapshot(path,target)
                snapshot(target,dest)
                with closing(connect(dest)) as restored:
                    self.assertEqual(store.stats(restored,actor)["total"],6)
                    self.assertEqual(store.listing(restored,actor,{"q":"UnicodeDecodeError"})["items"][0]["id"],1)
            with self.assertRaises(ValueError):
                snapshot(Path(work)/"missing",target)

    def test_standalone_one_command_start_without_site_packages(self):
        with tempfile.TemporaryDirectory() as td:
            cmd=[sys.executable,"-B","-S",str(ROOT/"server.py"),"--port","0","--data-dir",td]
            env=dict(os.environ,PYTHONUTF8="1")
            for first in (True,False):
                process=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                         encoding="utf-8",cwd=td,env=env)
                try:
                    lines=[]
                    for _ in range(10):
                        line=process.stdout.readline()
                        if not line: break
                        lines.append(line)
                        if "Ready." in line: break
                    text="".join(lines)
                    self.assertIn("bind 0.0.0.0",text)
                    self.assertNotIn("Password: ", text)
                    self.assertIn("pass.txt", text)
                    raw=(Path(td)/"pass.txt").read_text(encoding="utf-8").strip()
                    self.assertRegex(raw,r"^[a-zA-Z0-9_-]{24}$")
                    self.assertNotIn(raw,text)
                    if first:
                        original=raw
                    else:
                        self.assertEqual(raw,original)
                    port=int(re.search(r"127\.0\.0\.1:(\d+)",text)[1])
                    with closing(http.client.HTTPConnection("127.0.0.1",port,timeout=10)) as conn:
                        conn.request("GET","/")
                        response=conn.getresponse()
                        self.assertEqual(response.status,200)
                        self.assertIn("登录知识库",response.read().decode())
                finally:
                    process.terminate()
                    process.wait(timeout=10)
                    process.stdout.close()
            backup=Path(td)/"backup.sqlite3"
            def invoke(args):
                return subprocess.run([sys.executable,"-B","-S",str(ROOT/"server.py"),*args],
                                      cwd=td,env=env,timeout=10,capture_output=True,encoding="utf-8")
            self.assertIn("BACKUP OK",invoke(["--data-dir",td,"--backup",str(backup)]).stdout)
            result=invoke(["--data-dir",str(Path(td)/"restored"),"--restore",str(backup)])
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn("RESTORE OK",result.stdout)
            self.assertNotEqual(invoke(["--data-dir",td,"--restore",str(backup)]).returncode,0)
            self.assertIn("pass.txt",invoke(["--data-dir",td,"--reset-admin"]).stdout)
            self.assertNotEqual((Path(td)/"pass.txt").read_text(encoding="utf-8").strip(),original)
