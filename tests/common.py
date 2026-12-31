"""Isolated test server, HTTP client and temporary home helpers."""
from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from stackkb.db import connect, initialize
from stackkb.web import Server

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_TEXT = Path(__file__).with_name("fixtures.json").read_text(encoding="utf-8")
EXAMPLES = json.loads(SAMPLE_TEXT)


def note(**fields):
    return dict({
        "title": "CSV 首列多了不可见字符",
        "category": "Misc",
        "tags": ["csv", "编码", "Python"],
        "summary": "文件含 BOM 时试用 utf-8-sig 读取。",
        "body": "先检查原始字节是否以 ef bb bf 开头，再用 utf-8-sig 解码文本并比较首列内容。",
        "source": "离线演练 / Python 3",
        "evidence": "输入带 BOM 的字节串后得到正确的列名 name。",
    }, **fields)


class HttpCase(unittest.TestCase):
    """Real localhost HTTP, with no dependency on the production data directory."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="ctf-kd-test-")
        cls.root = Path(cls.tmp.name)
        cls.path = cls.root / "中文 目录" / "knowledge.sqlite3"
        cls.password = initialize(cls.path)
        cls.http = Server(("127.0.0.1", 0), cls.path)
        cls.port = cls.http.server_port
        cls.url = "http://127.0.0.1:%d" % cls.port
        cls.thread = threading.Thread(target=cls.http.serve_forever, args=(.02,), daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.thread.join(5)
        cls.tmp.cleanup()

    def setUp(self):
        with closing(connect(self.path)) as db:
            for name in ("notes", "sessions", "keys", "retrievals"):
                db.execute("DELETE FROM " + name)
            db.execute("DELETE FROM users WHERE admin=0")
            self.assertEqual(db.execute("SELECT count(*) FROM postings").fetchone()[0], 0)
        self.http.throttle.check("127.0.0.1", success=True)
        self.cookie = self.login()

    def http_request(self, method, path, body=None, cookie=None, token=None, headers=None):
        hdr = {"X-KD": "1"}
        if body is not None:
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            hdr["Content-Type"] = "application/json"
        if cookie:
            hdr["Cookie"] = cookie
        if token:
            hdr["Authorization"] = "Bearer " + token
            hdr.pop("X-KD")
        if headers:
            hdr.update(headers)
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)) as conn:
            conn.request(method, path, body=body, headers=hdr)
            res = conn.getresponse()
            raw = res.read()
            data = json.loads(raw) if res.headers.get_content_type() == "application/json" else raw
            return res.status, data, res.headers

    def login(self, name="admin", password=None):
        status, data, headers = self.http_request("POST", "/api/login",
                                                  dict(name=name, password=password or self.password))
        self.assertEqual(status, 200, data)
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        return cookie.split(";", 1)[0]

    def call(self, path, body=None, method=None, expect=200, **kwargs):
        if "cookie" not in kwargs and "token" not in kwargs:
            kwargs["cookie"] = self.cookie
        method = method or ("GET" if body is None else "POST")
        status, data, _ = self.http_request(method, "/api/" + path, body, **kwargs)
        self.assertEqual(status, expect, str(data)[:500])
        return data

    def member(self, name="队员A"):
        user = self.call("users", {"name": name})
        cookie = self.login(user["name"], user["password"])
        return user, cookie

    def key(self, scope="read", tool="api", **kwargs):
        return self.call("keys", dict(scope=scope, url=self.url, label="比赛设备", tool=tool), **kwargs)

    def run_cli(self, *args, code=0, env=None, stdin=None, cwd=None):
        env_vars = {k: v for k, v in os.environ.items() if k not in ("KD_TOKEN", "KD_URL")}
        env_vars.update({"HOME": str(self.root), "USERPROFILE": str(self.root),
                         "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        if env:
            env_vars.update(env)
        result = subprocess.run([sys.executable, *args], input=stdin, env=env_vars,
                                cwd=cwd or self.root, timeout=20, capture_output=True,
                                encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout.strip() if not code else result.stderr.strip()
