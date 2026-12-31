from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
import re
import shlex

from stackkb.db import connect
from stackkb.store import CHUNK
from .common import HttpCase, note, ROOT, EXAMPLES


class HarnessTests(HttpCase):
    def test_token_capabilities_and_revoke(self):
        readonly=self.key()
        read=readonly["token"]
        submit=self.key("submit")["token"]
        self.assertFalse(self.call("me",token=read)["admin"])
        self.assertEqual(self.call("me",token=read)["scope"],"read")
        self.call("items",note(),token=read,expect=403)
        one=self.call("items",note(),token=submit)
        self.assertEqual(one["status"],"live")
        item="items/%d"%one["id"]
        self.assertEqual(self.call(item,token=read)["body"],note()["body"])
        for token in (read,submit):
            for path in ("users","keys","export","stats","changes","retrievals"):
                self.call(path,token=token,expect=403)
            self.call(item,dict(note(),version=1),method="PUT",token=token,expect=403)
            self.call(item,dict(version=1),method="DELETE",token=token,expect=403)
            self.call(item+"/review",dict(action="approve",version=1),token=token,expect=403)
            self.call("import",dict(items=EXAMPLES),token=token,expect=403)
            self.call("keys",dict(scope="submit"),token=token,expect=403)
            self.call("password",{},token=token,expect=403)
            self.call("items",{},method="DELETE",token=token,expect=403)
        self.call("keys/%d"%readonly["id"],{},"DELETE")
        self.call(item,token=read,expect=401)
        with closing(connect(self.path)) as db:
            db.execute("UPDATE keys SET expires=0")
        self.call(item,token=submit,expect=401)

    def test_search_budget_code_and_detail_pagination(self):
        self.call("import",dict(items=EXAMPLES))
        reader=self.key()["token"]
        self.call("search",token=reader,expect=400)
        self.call("search?q=python&limit=99",token=reader,expect=400)
        result=self.call("search?q=python",token=reader)
        self.assertEqual(len(result["items"]),3)
        self.assertGreater(result["total"],3)
        self.assertLess(len(json.dumps(result,ensure_ascii=False)),1100)
        self.assertEqual(set(result["items"][0]),{"id","title","summary","category","tags"})
        body="多字节汉字与 emoji ☃️🍀 需要按字符分页，逐段拼接不会出现遗漏。\n"+"这是长正文🍂\n"*700
        nid=self.call("items",note(body=body),token=self.key("submit")["token"])["id"]
        offset=0
        chunks=[]
        while offset is not None:
            part=self.call("items/%d?offset=%d"%(nid,offset),token=reader)
            chunks.append(part["body"])
            self.assertLessEqual(len(part["body"]), CHUNK)
            self.assertEqual(part["offset"],offset)
            self.assertEqual("source" in part,offset==0)
            offset=part["next"]
        self.assertEqual("".join(chunks),body.rstrip("\n"))
        self.call("items/%d?offset=999999"%nid,token=reader,expect=400)
        entry=self.call("items",dict(title="简记",body="ShortRecordWord"),token=self.key("submit")["token"])
        self.assertEqual(entry["status"],"live")
        self.assertEqual(self.call("search?q=ShortRecordWord",token=reader)["total"],1)
        self.assertEqual(self.call("items/%d"%entry["id"],token=reader)["body"],"ShortRecordWord")

    def test_single_use_claim_expiry_and_no_url_secret(self):
        key=self.key(tool="python")
        self.assertFalse(key["token"])
        ticket=re.search(r"pair_[a-zA-Z0-9_-]{32}",key["prompt"])[0]
        self.assertNotIn("?ticket",key["prompt"])
        self.assertNotIn(ticket,str(self.call("keys")))
        with closing(connect(self.path)) as db:
            self.assertNotIn(ticket,"\n".join(db.iterdump()))
        def use(_):
            return self.http_request("POST","/api/pair",{"ticket":ticket},headers={"X-KD":""})[:2]
        with ThreadPoolExecutor(max_workers=4) as pool:
            result=list(pool.map(use,range(4)))
        self.assertEqual(sorted(status for status,_ in result),[200,401,401,401])
        token=next(item["token"] for status,item in result if status==200)
        self.assertNotIn(token,str(self.call("keys")))
        self.assertEqual(self.call("me",token=token)["scope"],"read")
        key=self.key(tool="python3")
        ticket=re.search(r"pair_[a-zA-Z0-9_-]{32}",key["prompt"])[0]
        with closing(connect(self.path)) as db:
            db.execute("UPDATE keys SET claim_until=0")
        self.call("pair",dict(ticket=ticket),expect=401)

    def test_generated_prompts_require_staged_search_and_atomic_cards(self):
        for scope in ("read", "submit"):
            with self.subTest(scope=scope):
                prompt = self.key(scope, "python")["prompt"]
                for phrase in ("认证机制", "权限边界", "解析器", "关键报错", "大量变体测试前也先搜索"):
                    self.assertIn(phrase, prompt)
                if scope == "read":
                    self.assertNotIn("知识卡分别撰写", prompt)
                    continue
                for phrase in ("0–3 条", "可独立利用的漏洞必须分开", "没有可复用的新方法就跳过",
                               "真实变量名或实际路由", "已有相同方法不重复", "权威文档支持",
                               "未验证内容只能标为假设"):
                    self.assertIn(phrase, prompt)
                example = json.loads(next(line for line in prompt.splitlines()
                                          if line.startswith('{"title":')))
                for section in ("【适用信号】", "【最小验证】", "【判定与分支】", "【易错点】", "【边界】"):
                    self.assertIn(section, example["body"])

    def test_both_generated_prompts_run_as_written(self):
        self.call("import",dict(items=EXAMPLES))
        for scope,tool in [("read","python"),("submit","python3")]:
            with self.subTest(scope=scope):
                key=self.key(scope,tool)
                lines=key["prompt"].splitlines()
                self.assertIn("再搜一次",key["prompt"])
                bootstrap=shlex.split(next(l for l in lines if l.startswith(tool+" -c ")))
                pairing=shlex.split(next(l for l in lines if " pair " in l))
                self.assertEqual(bootstrap[:2],[tool,"-c"])
                self.assertEqual(pairing[0],tool)
                script=pairing[1]
                self.assertRegex(script,r"^kd_[a-f0-9]{8}\.py$")
                self.assertEqual(self.run_cli(*bootstrap[1:]),"")
                self.assertEqual((self.root/script).read_bytes(),(ROOT/"kb.py").read_bytes())
                self.assertIn("配对成功",self.run_cli(*pairing[1:]))
                config=self.root/".ctf-kd"/(script[:-3]+".json")
                obj=json.loads(config.read_text(encoding="utf-8"))
                self.assertEqual(obj["url"],self.url)
                self.assertNotIn(obj["token"],key["prompt"])
                if os.name=="posix":
                    self.assertEqual(config.stat().st_mode & 0o077,0)
                out=self.run_cli(script,"search","文件名乱码")
                self.assertIn("ZIP 文件名乱码",out.splitlines()[0])
                self.assertNotIn("archive.infolist()",out)
                self.assertLessEqual(len(out.splitlines()),3)
                nid=out.split()[0][1:]
                self.assertIn("archive.infolist()",self.run_cli(script,"show",nid))
                other_env={"KD_URL":"http://127.0.0.1:1","KD_TOKEN":"other-profile"}
                self.assertIn("ZIP 文件名乱码",self.run_cli(script,"search","乱码",env=other_env))
                self.assertIn("已有配置",self.run_cli(*pairing[1:],code=1))
                (self.root/"note.json").write_text(json.dumps(note(),ensure_ascii=False),encoding="utf-8-sig")
                if scope=="read":
                    self.assertNotIn(" add note.json",key["prompt"])
                    self.assertIn("权限",self.run_cli(script,"add","note.json",code=1))
                else:
                    self.assertIn(" add note.json",key["prompt"])
                    self.assertIn("已入库",self.run_cli(script,"add","note.json"))
                    self.assertIn("重复",self.run_cli(script,"add","note.json"))
                    fenced = "```json\n" + json.dumps(dict(title="单行摘要", body="smallbody")) + "\n```"
                    self.assertIn("已入库",self.run_cli(script,"add","-",stdin=fenced))
                    self.assertIn("一条",self.run_cli(script,"add","-",stdin="null",code=1))
                    self.assertIn("已入库",self.run_cli(script,"add","-",stdin=json.dumps(
                        dict(EXAMPLES[1],body="这段总结正文只有一些新的临时想法，缺少验证记录。",evidence=""))))
                self.call("keys/%d"%key["id"],{},"DELETE")
                self.assertIn("已撤销",self.run_cli(script,"search","ZIP",code=1))

    def test_env_mode_cli_stdin_and_error_handling(self):
        token=self.key()["token"]
        env={"KD_URL":self.url,"KD_TOKEN":token}
        self.call("import",dict(items=EXAMPLES))
        text="Traceback (most recent call last):\n"+" "*540+"\nJSONDecodeError: Expecting value: line 1 column 1 (char 0)"
        result=self.run_cli(str(ROOT/"kb.py"),"search","--file","-",stdin=text,env=env)
        self.assertIn("JSONDecodeError",result.splitlines()[0])
        self.assertNotIn(token,result)
        self.assertIn("无匹配",self.run_cli(str(ROOT/"kb.py"),"search","nosuchfeature5839",env=env))
        self.assertIn("尚未配对",self.run_cli(str(ROOT/"kb.py"),"show","1",code=1))
        self.assertIn("错误",self.run_cli(str(ROOT/"kb.py"),"add","-",env=env,stdin="{",code=1))

    def test_curl_and_invalid_prompt_parameters(self):
        for tool in ("curl","curl.exe"):
            result=self.key("submit",tool)
            self.assertIn(tool+" -sS",result["prompt"])
            self.assertIn("Bearer "+result["token"],result["prompt"])
            self.assertIn("--data-binary",result["prompt"])
            self.assertNotIn(" pair ",result["prompt"])
        options=dict(url=self.url,tool="python",label="fixture",scope="read",days=30)
        for invalid in (dict(url="http://0.0.0.0"),dict(url="http://bad.invalid/a"),
                        dict(url="https://host:70000"),dict(tool="unknown"),dict(label=" "),
                        dict(scope="admin"),dict(days=True),dict(days=0),dict(days=366)):
            self.call("keys",dict(options,**invalid),expect=400)
        self.assertEqual(len(self.call("keys")["items"]),2)
