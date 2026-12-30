"""Isolated HTTP behavior probe for a .pyz, including older versions.

    python -B -S tests/check_build.py release/CTF-KD.pyz
"""
import argparse
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode


def check(app):
    with TemporaryDirectory(prefix="kd-build-probe-") as tmp:
        proc = subprocess.Popen([sys.executable, "-B", "-S", "-X", "utf8", "-u", str(app.resolve()),
                                 "--bind", "127.0.0.1", "--port", "0", "--data-dir", tmp],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf8")
        cookie = None
        try:
            startup = ""
            for line in proc.stdout:
                startup += line
                if line.startswith("Ready."):
                    break
            if "Ready." not in startup:
                raise ValueError("Test instance did not start")
            version = re.search(r"CTF-KD ([0-9.]+)", startup)[1]
            port = int(re.search(r"127\.0\.0\.1:(\d+)", startup)[1])

            def api(route, data=None, token=None, status_only=False):
                nonlocal cookie
                headers = {"X-KD": "1", "Content-Type": "application/json"}
                if token:
                    headers["Authorization"] = "Bearer " + token
                elif cookie:
                    headers["Cookie"] = cookie
                client = HTTPConnection("127.0.0.1", port, timeout=10)
                try:
                    client.request("POST" if data else "GET", "/api/"+route,
                                   json.dumps(data).encode() if data else None, headers)
                    response = client.getresponse()
                    val = json.loads(response.read())
                    if status_only:
                        return response.status
                    if response.status != 200:
                        raise ValueError((route, response.status))
                    if response.getheader("Set-Cookie"):
                        cookie = response.getheader("Set-Cookie").split(";", 1)[0]
                    return val
                finally:
                    client.close()

            f = Path(tmp) / "pass.txt"
            pw = f.read_text(encoding="utf-8").strip() if f.exists() else re.search(r"Password: (\S+)", startup)[1]
            api("login", dict(name="admin", password=pw))
            writer = api("keys", dict(url="http://127.0.0.1:%d" % port, scope="submit", tool="api", label="QA"))
            status = api("items", dict(title="导频与载频漂移", category="Misc",
                         summary="先由导频标定每帧载频的漂移。",
                         body="从前八个已知符号分别求频率，对照相邻窗口，逐帧更新局部映射。",
                         source="离线样本", evidence="输入 8 个符号，观察到 4 个不同频率。"), token=writer["token"])
            if status["status"] != "live":
                raise ValueError("Test note was not published")
            key = api("keys", dict(url="http://127.0.0.1:%d" % port, scope="read", tool="api", label="QA"))
            query = "pilot drift carrier"
            found = api("search?"+urlencode(dict(q=query)), token=key["token"])
            top = "#%d" % found["items"][0]["id"] if found["items"] else "-"
            if top != "#1" or found["total"] != 1:
                raise ValueError("wrong search result")
            # An intentionally short, valid summary distinguishes immediate
            # ingestion from the legacy staging route. No real accounts or notes.
            short = {"title": "偏移标记", "body": "OffsetLabel = 17"}
            added = api("items", short, token=writer["token"])
            hits = api("search?q=OffsetLabel", token=key["token"])["total"]
            web = api("items", {"title": "网页权限", "body": "BrowserInput = 19"}, status_only=True)
            actual = (f.is_file(), web, added["status"], hits)
            expected = (False, 200, "pending", 0) if version.startswith("1.") else (True, 403, "live", 1)
            if actual != expected:
                raise ValueError(("wrong first start or permissions", actual))
            print('version=%s pass.txt=%s web_POST=%d AI=%s hits=%d' % (version, *actual))
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            proc.stdout.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    check(parser.parse_args().app)
