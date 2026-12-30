from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json

from stackkb import auth
from stackkb.db import connect
from stackkb.web import MAX_BODY, STATIC
from .common import EXAMPLES, SAMPLE_TEXT, HttpCase, note


class ApiTests(HttpCase):
    def test_site_assets_and_headers(self):
        for path, (name, mime) in STATIC.items():
            with self.subTest(path=path):
                status, data, headers = self.http_request("GET", path)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Content-Type"], mime)
                self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertNotIn("Access-Control-Allow-Origin", headers)
                if name.endswith((".html", ".css")):
                    self.assertNotRegex(data, rb'(?:href=|src=|url\()[^>)]*https?://')
        for path in ("/data/knowledge.sqlite3", "/server.py", "/auth.py", "/README.md", "/static"):
            self.assertEqual(self.http_request("GET", path)[0], 404)

    def test_session_and_request_boundaries(self):
        self.assertEqual(self.call("me")["scope"],"web")
        for path in ("me","stats","items/1","search","users","keys","export"):
            self.call(path,cookie=None,expect=401)
        self.call("login",dict(name="admin",password="wrong"),expect=401)
        self.call("items",note(),headers={"X-KD":""},expect=403)
        self.call("items",note(),headers={"Origin":"http://example.invalid"},expect=403)
        self.call("items",note(),headers={"Content-Type":"text/plain"},expect=415)
        self.call("items",note(),headers={"Content-Length":str(MAX_BODY+1)},expect=413)
        self.call("items",b"{invalid",expect=400)
        self.call("items",b'{"title":"\\ud800"}',expect=400)
        self.call("items",[],expect=400)
        self.call("items",{"title":None},expect=422)
        self.call("search?offset=-1",expect=400)
        self.call("search?limit=10000",expect=400)
        self.call("search?stage=other",expect=400)
        self.call("me",cookie=self.cookie,token="malformed",expect=401)
        self.assertEqual(self.call("stats")["total"],0)
        self.call("logout",{})
        self.call("me",expect=401)

    def test_failed_login_throttle(self):
        guard = self.http.throttle
        for _ in range(10):
            guard.check("127.0.0.1")
        self.call("login",{"name":"admin","password":self.password},expect=429)
        guard.check("127.0.0.1",success=True)
        self.assertTrue(self.login())

    def test_secrets_not_persisted_in_plaintext(self):
        key=self.key()
        sid=self.cookie.split("=",1)[1]
        with closing(connect(self.path)) as db:
            dump="\n".join(db.iterdump())
            self.assertNotIn(self.password,dump)
            self.assertNotIn(sid,dump)
            self.assertNotIn(key["token"],dump)
            self.assertIn(auth.digest(key["token"]),dump)
            self.assertGreaterEqual(len(self.password),22)
            self.assertTrue(auth.verify(self.password,db.execute("SELECT password FROM users").fetchone()[0]))
            db.execute("UPDATE sessions SET expires=0")
        self.call("stats",expect=401)

    def test_credentials_and_team_permissions(self):
        user, member = self.member()
        other, second = self.member("队员B")
        self.call("users",cookie=member,expect=403)
        self.call("users",{"name":"another"},cookie=member,expect=403)
        self.call("users",{"name":"ADMIN"},expect=409)
        self.call("users/1",{"action":"disable"},expect=404)
        active=self.call("items",note(),cookie=member)
        path="items/%d"%active["id"]
        self.assertTrue(self.call(path)["editable"])
        self.assertFalse(self.call(path,cookie=second)["editable"])
        self.call(path,dict(note(),version=1),method="PUT",cookie=second,expect=403)
        self.call(path,{"version":1},method="DELETE",cookie=second,expect=403)
        token=self.key(cookie=member)
        self.assertFalse(self.call("keys",cookie=second)["items"])
        self.call("keys/%d"%token["id"],{},"DELETE",cookie=second,expect=404)
        self.assertEqual(len(self.call("keys")["items"]),1)
        member_path="users/%d"%user["id"]
        self.call(member_path,{"action":"disable"})
        self.call("me",cookie=member,expect=401)
        self.call("me",token=token["token"],expect=401)
        self.call("login",dict(name=user["name"],password=user["password"]),expect=401)
        self.call(member_path,{"action":"enable"})
        fresh=self.call(member_path,{"action":"reset"})
        self.assertNotEqual(user["password"],fresh["password"])
        member=self.login(user["name"],fresh["password"])
        self.call("password",dict(old=fresh["password"],password="1234"),cookie=member,expect=400)
        self.call("password",dict(old=fresh["password"],password="多字符组合OnlyForTesting"),cookie=member)
        self.call("me",cookie=member,expect=401)
        self.assertTrue(self.login(user["name"],"多字符组合OnlyForTesting"))
        self.assertEqual(self.call("stats")["total"],1)

    def test_approval_isolation_conflict_and_live_edit(self):
        _,member=self.member()
        _,second=self.member("另一队员")
        entry=self.call("items",note(evidence=""),cookie=member)
        self.assertEqual(entry["status"],"pending")
        path="items/%d"%entry["id"]
        self.call(path,expect=404)
        self.call(path+"?stage=pending",cookie=second,expect=404)
        self.assertEqual(self.call("search?stage=pending",cookie=second)["total"],0)
        self.assertEqual(self.call("stats",cookie=member)["pending"],1)
        self.assertEqual(self.call("stats")["total"],0)
        self.call(path+"/review",dict(version=1,action="approve"),cookie=member,expect=403)
        self.call(path+"/review",dict(version=1,action="approve"))
        live=self.call(path)
        self.assertEqual(live["reviewer"],"admin")
        self.assertEqual(live["version"],2)
        self.call(path,dict(note(),version=1),"PUT",expect=409)
        self.call(path,dict(note(),version=True),"PUT",expect=409)
        self.call(path,dict(note(),version=2,body="修改后还有细节待确认，保留原版直到新内容审核完毕。"),"PUT")
        self.assertEqual(self.call(path)["body"],note()["body"])
        self.assertNotEqual(self.call(path+"?stage=pending")["body"],note()["body"])
        self.call(path+"/review",dict(action="reject",version=3))
        self.assertEqual(self.call(path)["version"],4)
        self.call(path+"?stage=pending",expect=404)
        self.call(path+"/star",dict(starred=True))
        self.assertEqual(self.call("search?starred=1")["total"],1)
        self.assertEqual(self.call("search?starred=1",cookie=member)["total"],0)
        update=dict(note(),title="修改后的笔记",version=4)
        self.assertEqual(self.call(path,update,"PUT",cookie=member)["status"],"live")
        self.assertEqual(self.call(path)["version"],5)
        self.assertEqual(self.call(path,dict(update,version=5),"PUT")["status"],"unchanged")
        self.call(path,dict(version=4),"DELETE",expect=409)
        self.call(path,dict(version=5),"DELETE",cookie=member)
        self.call(path,expect=404)
        self.assertEqual(self.call("stats")["starred"],0)

    def test_review_automatic_recheck_and_rejection(self):
        rec=self.call("items",note(evidence="未实测"))
        path="items/%d"%rec["id"]
        result=self.call(path,dict(note(),version=1),"PUT")
        self.assertEqual(result["status"],"live")
        self.assertEqual(self.call("stats")["pending"],0)
        rec=self.call("items",dict(EXAMPLES[3],evidence="待验证"))
        self.call("items/%d/review"%rec["id"],{"action":"reject","version":1})
        self.assertEqual(self.call("stats")["pending"],0)
        self.assertEqual(self.call("items",EXAMPLES[3])["status"],"live")

    def test_batch_preview_mixed_input_and_lossless_roundtrip(self):
        clean=note(body="  if True:\r\n      print('原始缩进、换行与中文 🍀')  \r\n")
        text="\ufeff"+"\n".join([json.dumps(obj,ensure_ascii=False) for obj in
                     [clean,clean,dict(EXAMPLES[3],evidence=""),note(tags=[False])]])+"\n{bad line"
        batch={"text":text,"format":"jsonl"}
        for preview in (True,False):
            result=self.call("import",dict(batch,preview=preview))
            self.assertEqual(result["counts"],dict(live=1,pending=1,duplicate=1,invalid=2))
            self.assertEqual(result["items"][-1]["line"],5)
            self.assertEqual(self.call("stats")["total"],0 if preview else 1)
            self.assertEqual(self.call("stats")["pending"],0 if preview else 1)
            with closing(connect(self.path)) as db:
                if preview:
                    for table in ("editions","postings","notes","sketches"):
                        self.assertEqual(db.execute("SELECT count(*) FROM "+table).fetchone()[0],0)
        export=self.call("export")
        result=json.loads(export)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["body"],clean["body"].replace("\r\n","\n").strip("\n"))
        self.assertEqual(set(result[0]),set(clean))
        self.assertEqual(len(json.loads(self.call("export?stage=pending"))),1)
        self.assertEqual(self.call("export?format=jsonl&category=Web"),b"")
        self.assertEqual(json.loads(self.call("export?format=jsonl")),result[0])
        self.call("export?format=html",expect=400)
        duplicate=self.call("import",dict(text=export.decode(),preview=False))
        self.assertEqual(duplicate["counts"]["duplicate"],1)
        self.call("import",dict(text="{"),expect=400)
        self.call("import",dict(text="[{}"),expect=400)
        self.call("import",dict(text="[]"),expect=400)
        self.call("import",dict(text=json.dumps([{}]*1001)),expect=400)
        self.call("import",dict(text="[]",preview="false"),expect=400)
        self.assertEqual(self.call("import",dict(text=SAMPLE_TEXT))["counts"]["live"],5)

    def test_concurrent_writes_conflict_and_deduplication(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            arrivals=list(pool.map(lambda i:self.call("items",note()),range(12)))
        self.assertEqual(sum(row["status"]=="live" for row in arrivals),1)
        self.assertEqual(sum(row["status"]=="duplicate" for row in arrivals),11)
        nid=arrivals[0]["id"]
        self.assertTrue(all(row["id"]==nid for row in arrivals))
        def edit(i):
            data=dict(note(),title="并发修订 %d"%i,version=1)
            return self.http_request("PUT","/api/items/%d"%nid,data,cookie=self.cookie)[0]
        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses=list(pool.map(edit,range(8)))
        self.assertEqual(statuses.count(200),1)
        self.assertEqual(statuses.count(409),7)
        self.assertEqual(self.call("stats")["total"],1)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(list(db.execute("PRAGMA foreign_key_check")),[])
