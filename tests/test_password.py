"""Black-box first-use, persistence and credential-rotation tests."""
from contextlib import closing, contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from stackkb import auth
from stackkb.db import connect, initialize
from .common import ROOT


class PasswordTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory(prefix="ctf-kd-pw-")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.file = self.root / "pass.txt"
        self.db = self.root / "knowledge.sqlite3"
        self.cmd = [sys.executable, "-B", "-S", "-X", "utf8", "-u", str(ROOT/"server.py"),
                    "--data-dir", str(self.root), "--bind", "127.0.0.1", "--port", "0"]

    @contextmanager
    def boot(self, *args):
        proc = subprocess.Popen([*self.cmd, *args], cwd=self.root, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, encoding="utf-8")
        try:
            output = ""
            for line in proc.stdout:
                output += line
                if "Ready." in line:
                    break
            self.assertIn("Ready.", output)
            self.port = int(re.search(r"127\.0\.0\.1:(\d+)", output)[1])
            self.url = "http://127.0.0.1:%d" % self.port
            yield output
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            proc.stdout.close()

    def invoke(self, *args, expected=0):
        result = subprocess.run([*self.cmd, *args], cwd=self.root, timeout=20,
                                capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stdout + result.stderr

    def api(self, path, body=None, status=200, cookie=None, token=None):
        headers = {"X-KD": "1", "Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = cookie
        if token:
            headers["Authorization"] = "Bearer " + token
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=10)) as conn:
            conn.request("GET" if body is None else "POST", "/api/" + path,
                         None if body is None else json.dumps(body).encode(), headers)
            res = conn.getresponse()
            obj = json.loads(res.read())
            self.assertEqual(res.status, status)
            if path == "login" and status == 200:
                return res.getheader("Set-Cookie").split(";")[0]
            return obj

    def login(self, password, status=200):
        return self.api("login", dict(name="admin", password=password), status)

    def token(self, cookie):
        return self.api("keys", dict(scope="submit", tool="api", label="qa", url=self.url),
                        cookie=cookie)["token"]

    def test_random_reboot_no_stdout_and_password_file_is_not_an_input(self):
        with self.boot() as output:
            secret = self.file.read_text(encoding="utf-8").strip()
            self.assertNotIn(secret, output)
            self.assertIn(str(self.file), output)
            if os.name == "posix":
                self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
            self.login(secret)
            for url in ("/pass.txt", "/data/pass.txt", "/../pass.txt", "/%70ass.txt"):
                with closing(HTTPConnection("127.0.0.1", self.port, timeout=10)) as conn:
                    conn.request("GET", url)
                    res = conn.getresponse()
                    self.assertEqual(res.status, 404)
                    self.assertNotIn(secret.encode(), res.read())
        original = self.file.stat().st_mtime_ns
        with self.boot():
            self.login(secret)
            self.assertEqual(self.file.stat().st_mtime_ns, original)
        self.file.unlink()
        with self.boot() as output:
            self.assertIn("--reset-admin", output)
            self.assertFalse(self.file.exists())
            self.login(secret)

    def test_explicit_password_idempotent_relaunch_rotation_and_random_reset(self):
        password = "测试!" + secrets.token_hex(10)
        changed = "换一个@" + secrets.token_hex(10)
        with self.boot("--password", password) as output:
            self.assertNotIn(password, output)
            self.assertFalse(self.file.exists())
            token = self.token(self.login(password))
            self.api("items", {"title":"短记","body":"A"}, token=token)
        for args in ([], ["--password", password]):
            with self.boot(*args):
                self.assertFalse(self.file.exists())
                self.login(password)
                self.assertEqual(self.api("me", token=token)["scope"], "submit")
        with self.boot("--password", changed):
            self.login(password, 401)
            self.api("me", status=401, token=token)
            session = self.login(changed)
            self.assertEqual(self.api("stats", cookie=session)["total"], 1)
        output = self.invoke("--reset-admin")
        first = self.file.read_text().strip()
        self.assertNotIn(first, output)
        with self.boot():
            self.login(changed, 401)
            self.login(first)
        self.invoke("--reset-admin")
        second = self.file.read_text().strip()
        self.assertNotEqual(first, second)
        with self.boot("--password", changed):
            self.assertFalse(self.file.exists())
            self.login(second, 401)
            self.login(changed)

    def test_web_password_change_removes_only_own_random_file(self):
        custom = "网端!" + secrets.token_hex(10)
        with self.boot():
            original = self.file.read_text().strip()
            sid = self.login(original)
            token = self.token(sid)
            self.api("password", dict(old="guess", password=custom), 400, cookie=sid)
            self.assertTrue(self.file.is_file())
            self.api("password", dict(old=original, password=custom), cookie=sid)
            self.assertFalse(self.file.exists())
            self.api("me", status=401, token=token)
            self.api("me", status=401, cookie=sid)
        with self.boot():
            self.login(original, 401)
            self.login(custom)
            self.assertFalse(self.file.exists())

    def test_foreign_file_and_symlink_not_overwritten(self):
        self.file.write_text("pre-existing\n", encoding="utf-8")
        self.assertIn("pass.txt", self.invoke("--reset-admin", expected=1))
        custom = "standalone-" + secrets.token_hex(10)
        self.invoke("--password", custom, "--reset-admin")
        self.assertEqual(self.file.read_text(), "pre-existing\n")
        self.invoke("--reset-admin", expected=1)
        with closing(connect(self.db)) as db:
            self.assertTrue(auth.verify(custom, db.execute("SELECT password FROM users").fetchone()[0]))
        self.file.unlink()
        target = self.root / "elsewhere"
        target.write_text("unchanged", encoding="utf-8")
        try:
            self.file.symlink_to(target)
        except OSError:  # Windows may not grant symlink privilege.
            os.link(str(target), str(self.file))
        self.invoke("--reset-admin", expected=1)
        self.assertEqual(target.read_text(), "unchanged")

    def test_invalid_password_and_bind_failure_do_not_change_state(self):
        self.invoke("--password", "short", expected=1)
        self.assertFalse(self.db.exists())
        self.invoke("--backup", str(self.root / "new"), "--password", secrets.token_hex(10), expected=2)
        self.assertFalse(self.file.exists())
        original = initialize(self.db, pass_file=self.file)
        with closing(socket.socket()) as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen(1)
            self.invoke("--port", str(sock.getsockname()[1]), "--password", secrets.token_hex(12), expected=1)
        self.assertEqual(self.file.read_text().strip(), original)
        with self.boot():
            self.login(original)
