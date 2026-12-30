from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json

from stackkb import auth
from stackkb.db import connect
from stackkb.web import MAX_BODY, STATIC
from .common import EXAMPLES, HttpCase, note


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
        self.call("items",{"title":None},token=self.key("submit")["token"],expect=422)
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
        active=self.call("items",note(),token=self.key("submit",cookie=member)["token"])
        path="items/%d"%active["id"]
        self.assertTrue(self.call(path)["deletable"])
        self.assertFalse(self.call(path,cookie=second)["deletable"])
        self.call(path,dict(note(),version=1),method="PUT",cookie=second,expect=404)
        self.call(path,{"version":1},method="DELETE",cookie=second,expect=403)
        token=self.key(cookie=member)
        self.assertFalse(self.call("keys",cookie=second)["items"])
        self.call("keys/%d"%token["id"],{},"DELETE",cookie=second,expect=404)
        self.assertEqual(len(self.call("keys")["items"]),2)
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

    def test_only_ai_can_create_and_no_edit_or_workflow(self):
        _,member=self.member()
        for web in (member,self.cookie):
            self.call("items", note(), cookie=web, expect=403)
        writer=self.key("submit", cookie=member)["token"]
        data={"title":"AI 短记","body":"offset=2"}
        obj=self.call("items",data,token=writer)
        self.assertEqual(set(obj),{"id","status"})
        self.assertEqual(obj["status"],"live")
        path="items/%d"%obj["id"]
        self.call(path,dict(data,version=1),"PUT",expect=404)
        self.call(path+"/review",dict(action="approve"),expect=404)
        self.call(path+"/star",{"starred":True},expect=404)
        self.call(path+"?stage=pending",expect=400)
        self.call("search?stage=pending",expect=400)
        self.call("search?starred=1",expect=400)
        self.assertEqual(self.call(path)["summary"],"offset=2")
        self.assertEqual(self.call("search?mine=1",cookie=member)["total"],1)
        self.assertEqual(self.call("search?mine=1")["total"],0)
        for row in (self.call("search")["items"][0],self.call(path),self.call("stats")):
            self.assertFalse({"score","reasons","pending","has_pending","reviewer","stage",
                              "editable","starred"}.intersection(row))
        self.call(path,dict(version=True),"DELETE",expect=409)
        self.call(path,dict(version=2),"DELETE",expect=409)
        self.call(path,dict(version=1),"DELETE")
        self.call(path,expect=404)

    def test_file_merge_mixed_input_and_lossless_roundtrip(self):
        batch=[EXAMPLES[0],dict(EXAMPLES[0],title="同一篇"),None,{},note(evidence="",source="")]
        result=self.call("import",{"items":batch})
        self.assertEqual(result["counts"],dict(live=2,duplicate=1,invalid=2))
        self.assertEqual([r["line"] for r in result["errors"]],[3,4])
        self.assertEqual(self.call("stats")["total"],2)
        self.assertEqual(self.call("import",dict(items=EXAMPLES))["counts"]["live"],5)
        export=self.call("export")
        lines=self.call("export?format=jsonl")
        docs=json.loads(export)
        self.assertEqual(docs,[json.loads(line) for line in lines.decode().splitlines()])
        self.assertEqual(len(docs),7)
        for doc in docs:
            self.assertEqual(set(doc),{"title","tags","source","evidence","category","body","summary"})
        self.assertEqual(self.call("import",dict(items=docs))["counts"]["duplicate"],7)
        rev=self.call("changes")["revision"]
        self.call("items",dict(revision=rev,confirm="清空 7"),"DELETE")
        self.assertEqual(self.call("import",dict(items=docs))["counts"]["live"],7)
        self.assertEqual(self.call("export"),export)
        self.assertEqual(self.call("export?format=jsonl"),lines)
        self.call("export?format=csv",expect=400)
        self.call("export?stage=pending",expect=400)
        for bad in ({"items":[]},{"items":[{}]*1001},{"text":"[]"},{"items":docs,"preview":True}):
            self.call("import",bad,expect=400)

    def test_clear_requires_current_count_revision_admin_and_keeps_keys(self):
        _,member=self.member()
        writer=self.key("submit")["token"]
        self.call("import",dict(items=EXAMPLES))
        state=self.call("changes")
        confirm=dict(revision=state["revision"],confirm="清空 6")
        for opts in (dict(cookie=member),dict(token=writer)):
            self.call("items",confirm,"DELETE",expect=403,**opts)
        self.call("items",dict(confirm,confirm="清空"),"DELETE",expect=400)
        first=self.call("search")["items"][-1]
        self.call("items/%d"%first["id"],dict(version=1),"DELETE")
        self.call("items",note(),token=writer)
        self.assertEqual(self.call("changes")["total"],6)
        self.call("items",confirm,"DELETE",expect=409)
        confirm["revision"]=self.call("changes")["revision"]
        self.assertEqual(self.call("items",confirm,"DELETE"),{"deleted":6})
        self.assertEqual(self.call("stats")["total"],0)
        self.assertEqual(self.call("me",token=writer)["scope"],"submit")
        self.assertEqual(self.call("me",cookie=member)["scope"],"web")
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM postings").fetchone()[0],0)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_concurrent_same_input_and_delete(self):
        writer=self.key("submit")["token"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            arrivals=list(pool.map(lambda _: self.call("items", note(),token=writer),range(16)))
        self.assertEqual(sum(r["status"]=="live" for r in arrivals),1)
        self.assertEqual(len({r["id"] for r in arrivals}),1)
        nid=arrivals[0]["id"]
        def remove(_):
            return self.http_request("DELETE","/api/items/%d"%nid,dict(version=1),cookie=self.cookie)[0]
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sorted(pool.map(remove, range(4))),[200,404,404,404])
        self.assertEqual(self.call("stats")["total"],0)
