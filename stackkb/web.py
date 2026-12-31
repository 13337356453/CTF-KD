"""Bounded HTTP service. Only explicit static routes; cookies and Bearer never mix."""
from collections import deque
from contextlib import closing, nullcontext
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import shutil
import sqlite3
import sys
from tempfile import SpooledTemporaryFile
import threading
import time
from urllib.parse import parse_qsl, urlsplit

from . import auth, bridge, store
from .assets import read_asset
from .db import Problem, connect, transaction

STATIC = {
    "/": ("static/index.html", "text/html; charset=utf-8"),
    "/style.css": ("static/style.css", "text/css; charset=utf-8"),
    "/app.js": ("static/app.js", "text/javascript; charset=utf-8"),
    "/notes.js": ("static/notes.js", "text/javascript; charset=utf-8"),
    "/tools.js": ("static/tools.js", "text/javascript; charset=utf-8"),
    "/mark.svg": ("static/mark.svg", "image/svg+xml"),
    "/sheets.svg": ("static/sheets.svg", "image/svg+xml"),
    "/kb.py": ("kb.py", "text/plain; charset=utf-8"),
}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
       "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; "
       "object-src 'none'")
MAX_BODY = 512 * 1024
MAX_IMPORT = 12 * 1024 * 1024


class Throttle:
    def __init__(self):
        self.failures = {}
        self.lock = threading.Lock()

    def check(self, ip, success=False):
        with self.lock:
            if success:
                self.failures.pop(ip, None)
                return
            ts = time.monotonic()
            if len(self.failures) > 2048:
                self.failures = {k: v for k, v in self.failures.items() if v[-1] > ts - 60}
            queue = self.failures.setdefault(ip, deque())
            while queue and queue[0] <= ts - 60:
                queue.popleft()
            if len(queue) >= 10:
                raise Problem("尝试过多，请 1 分钟后再登录。", 429)
            queue.append(ts)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"
    request_queue_size = 64

    def __init__(self, address, path, context=None, pass_file=None):
        self.pass_file = pass_file
        self.path = path
        self.context = context
        self.throttle = Throttle()
        self.capacity = threading.BoundedSemaphore(48)
        # SQLite row iteration and Python ranking repeatedly cross the GIL.
        # Limit only that phase, not detail reads, downloads or writes.
        self.rank_gate = threading.BoundedSemaphore(2 if os.name == "nt" else 1)
        super().__init__(address, Handler)
        self.cookie_name = "kd_session_%d" % self.server_port

    def server_bind(self):
        # HTTPServer.server_bind calls getfqdn, which may do a DNS lookup offline.
        import socketserver
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def process_request(self, request, client_address):
        if not self.capacity.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.capacity.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.capacity.release()

    def finish_request(self, request, client_address):
        request.settimeout(15)
        if self.context:
            with self.context.wrap_socket(request, server_side=True) as secure:
                super().finish_request(secure, client_address)
        else:
            super().finish_request(request, client_address)

    def handle_error(self, request, client_address):
        # Request content, headers, and URLs never go to the terminal.
        if not isinstance(sys.exc_info()[1], OSError):
            print("HTTP error:", sys.exc_info()[0].__name__, file=sys.stderr, flush=True)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "CTF-KD"
    sys_version = ""

    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        super().end_headers()

    def respond(self, code, mime, length, cookie=None, filename=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        if cookie is not None:
            value = "%s=%s; Path=/api/; HttpOnly; SameSite=Strict; Max-Age=%d" % (
                self.server.cookie_name, cookie, auth.SESSION_TTL if cookie else 0)
            if self.server.context:
                value += "; Secure"
            self.send_header("Set-Cookie", value)
        if filename:
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % filename)
        self.end_headers()

    def json_response(self, payload, code=200, cookie=None):
        raw = store.compact(payload).encode("utf-8", "backslashreplace")
        self.respond(code, "application/json; charset=utf-8", len(raw), cookie)
        self.wfile.write(raw)

    def read_json(self, path):
        if self.headers.get_content_type() != "application/json":
            raise Problem("需要 Content-Type: application/json。", 415)
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,12}", lengths[0]):
            raise Problem("缺少或无效的 Content-Length。", 411)
        size = int(lengths[0])
        if size > (MAX_IMPORT if path == "/api/import" else MAX_BODY):
            raise Problem("请求过大，请分批提交。", 413)
        body = self.rfile.read(size)
        self.body_read = True
        if len(body) != size:
            raise Problem("请求不完整。")
        try:
            result = json.loads(body.decode("utf-8-sig"))
            if not isinstance(result, dict):
                raise Problem("请求必须为 JSON 对象。")
            # Validate escaped surrogate pairs as well as the outer UTF-8 bytes.
            store.compact(result).encode("utf-8")
        except (ValueError, RecursionError):
            raise Problem("JSON 解析失败，请检查 UTF-8 编码和数据格式。")
        return result

    def credentials(self):
        authorization = self.headers.get_all("Authorization") or []
        if authorization:
            if len(authorization) != 1 or not authorization[0].startswith("Bearer "):
                raise Problem("请使用 Bearer Token。", 401)
            return None, authorization[0][7:]
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except CookieError:
            pass
        cookie = jar.get(self.server.cookie_name)
        return (cookie.value if cookie else ""), None

    def same_origin(self):
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        expected = ("https://" if self.server.context else "http://") + host
        if (origin and origin.lower() != expected.lower()) or self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise Problem("不接受跨站请求。", 403)

    def dispatch(self):
        if len(self.path) > 8192 or not self.path.startswith("/") or "Transfer-Encoding" in self.headers:
            raise Problem("请求格式不受支持。")
        method = self.command
        try:
            url = urlsplit(self.path)
            path = url.path
            params = dict(parse_qsl(url.query, keep_blank_values=True, max_num_fields=24, errors="strict"))
        except ValueError:
            raise Problem("无效的 URL 参数。")
        if method == "GET" and path in STATIC:
            name, mime = STATIC[path]
            body = read_asset(name)
            self.respond(200, mime, len(body))
            self.wfile.write(body)
            return
        if not path.startswith("/api/"):
            raise Problem("未找到资源。", 404)
        self.same_origin()
        sid, bearer = self.credentials()
        write = method != "GET"
        if write and bearer is None and path != "/api/pair" and self.headers.get("X-KD") != "1":
            raise Problem("需要同源网页请求。", 403)
        key = (method, path)
        if key == ("POST", "/api/login"):
            self.server.throttle.check(self.client_address[0])
        # Public routes are limited to password login and exchange of a one-time code.
        public = key in (("POST", "/api/login"), ("POST", "/api/pair"))
        cookie = None
        with closing(connect(self.server.path)) as db:
            if not public:
                auth.authenticate(db, sid, bearer)  # before accepting a large upload
            data = self.read_json(path) if write else {}
            if key == ("GET", "/api/export"):
                with SpooledTemporaryFile(max_size=2**20) as output:
                    with transaction(db, False):
                        actor = auth.authenticate(db, sid, bearer)
                        if actor["scope"] != "web":
                            raise Problem(auth.DENIED, 403)
                        store.export_into(db, actor, params, output)
                    fmt = params.get("format", "json")
                    self.respond(200, "application/octet-stream", output.tell(),
                                 filename=time.strftime("ctf-kd-%Y%m%d-%H%M%S.") + fmt)
                    output.seek(0)
                    shutil.copyfileobj(output, self.wfile)
                return
            ranking = key == ("GET", "/api/search") and params.get("q", "").strip()
            gate = self.server.rank_gate if ranking else nullcontext()
            # Start the snapshot and recheck auth after queuing for ranking.
            with gate, transaction(db, write):
                if key == ("POST", "/api/login"):
                    result, cookie = auth.login(db, data)
                    self.server.throttle.check(self.client_address[0], success=True)
                elif key == ("POST", "/api/pair"):
                    result = auth.claim(db, data)
                else:
                    actor = auth.authenticate(db, sid, bearer)
                    if key == ("POST", "/api/logout") and actor["scope"] == "web":
                        db.execute("DELETE FROM sessions WHERE digest=?", (auth.digest(sid),))
                        result = {"ok": True}
                    else:
                        result = route(db, actor, method, path, params, data, self.server.pass_file,
                                       self.headers.get("X-KD-Run", ""))
                    if key in (("POST", "/api/logout"), ("POST", "/api/password")):
                        cookie = ""
        self.json_response(result, cookie=cookie)

    def discard_rejected_body(self):
        # Windows can reset a connection (discarding an already-written error)
        # if it is closed with incoming POST data still in the socket buffer.
        if self.body_read or self.command == "GET":
            return
        size = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,12}", size):
            return
        remaining = min(int(size), MAX_IMPORT)
        deadline = time.monotonic() + .2
        try:
            self.connection.settimeout(.15)
            while remaining > 0 and time.monotonic() < deadline:
                chunk = self.rfile.read1(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            pass

    def run(self):
        self.body_read = False
        try:
            self.dispatch()
        except Problem as exc:
            self.json_response({"error": str(exc)}, exc.status)
            self.discard_rejected_body()
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except sqlite3.OperationalError as exc:
            print("SQLite:", str(exc), file=sys.stderr, flush=True)
            self.json_response({"error": "存储暂不可用，请检查磁盘或稍后重试。"}, 503)
        except Exception as exc:
            print("Request error:", type(exc).__name__, file=sys.stderr, flush=True)
            self.json_response({"error": "服务内部错误，操作未完成。"}, 500)

    do_GET = do_POST = do_PUT = do_DELETE = run


def route(db, actor, method, path, params, data, pass_file=None, run_id=""):
    key = method, path
    note = re.fullmatch(r"/api/items/([1-9][0-9]{0,14})", path)
    if key == ("GET", "/api/me"):
        return actor
    if key == ("GET", "/api/search"):
        result = store.listing(db, actor, params)
        store.audit_retrieval(db, actor, "search", params.get("q", ""), result["total"], run_id=run_id)
        return result
    if note and method == "GET":
        result = store.detail(db, actor, int(note[1]), params)
        action = "evidence" if params == {"part": "evidence"} else "show"
        store.audit_retrieval(db, actor, action, results=1, nid=int(note[1]), run_id=run_id)
        return result
    if key == ("POST", "/api/items"):
        if params and params != {"feedback": "1"}:
            raise Problem("不支持的提交参数。")
        return store.write(db, actor, data, feedback=bool(params))
    # Explicit allow-list above: even an admin's token is not a browser session.
    if actor["scope"] != "web":
        raise Problem(auth.DENIED, 403)
    if note and method == "DELETE":
        return store.delete(db, actor, int(note[1]), data.get("version"))
    observation = re.fullmatch(r"/api/items/([1-9][0-9]{0,14})/observations/([1-9][0-9]{0,14})", path)
    if observation and method == "DELETE":
        return store.remove_observation(db, actor, int(observation[1]), int(observation[2]),
                                        data.get("version"))
    if key == ("DELETE", "/api/items"):
        return store.clear(db, actor, data)
    if key == ("GET", "/api/retrievals"):
        return store.retrieval_history(db, actor, params)
    if key == ("GET", "/api/changes"):
        return store.revision(db)
    if key == ("GET", "/api/stats"):
        return store.stats(db, actor)
    if key == ("POST", "/api/import"):
        return store.import_batch(db, actor, data)
    if key == ("POST", "/api/password"):
        return auth.change_password(db, actor, data, pass_file)
    if key == ("GET", "/api/keys"):
        return {"items": auth.list_keys(db, actor)}
    if key == ("POST", "/api/keys"):
        return bridge.issue(db, actor, data)
    revoke = re.fullmatch(r"/api/keys/([1-9][0-9]{0,14})", path)
    if revoke and method == "DELETE":
        return auth.revoke_key(db, actor, int(revoke[1]))
    member = re.fullmatch(r"/api/users/([1-9][0-9]{0,14})", path)
    if member or path == "/api/users":
        if not actor["admin"]:
            raise Problem(auth.DENIED, 403)
        if method == "GET" and not member:
            return {"items": auth.users(db)}
        if method == "POST":
            return auth.manage_user(db, data, int(member[1]) if member else None)
    raise Problem("未找到接口或方法不正确。", 404)
