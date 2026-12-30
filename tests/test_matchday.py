"""Regressions for isolated workspaces, cold starts, and team handoff."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shlex
import tempfile
from urllib.parse import urlencode

from .common import HttpCase, note, SAMPLE_TEXT, ROOT


class Matchday(HttpCase):
    def test_workspace_only_pairing_survives_fresh_shell(self):
        # Simulate a HOME whose writes return EACCES even as a root CI user.
        with tempfile.TemporaryDirectory(dir=self.root) as work:
            folder = Path(work)
            key = self.key("submit", tool="python")
            cmd = shlex.split(next(l for l in key["prompt"].splitlines() if " pair " in l))
            _, script, _, url, ticket = cmd
            client = folder / script
            client.write_bytes((ROOT / "kb.py").read_bytes())
            simulate = """
import importlib.util, pathlib, sys, errno
spec = importlib.util.spec_from_file_location("client", sys.argv[1])
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)
reserve = client.reserve
def readonly(path):
    if path == client.CONFIG:
        raise PermissionError(errno.EACCES, "read only")
    return reserve(path)
client.reserve = readonly
client.pair(sys.argv[2], sys.argv[3])
"""
            out = self.run_cli("-c", simulate, script, url, ticket, cwd=work)
            self.assertIn("配对成功", out)
            self.assertIn(".ctf-kd/", out)
            local = folder / ".ctf-kd"
            self.assertEqual((local / ".gitignore").read_text().strip(), "*")
            pairfile = local / (script[:-3]+".json")
            token = json.loads(pairfile.read_text(encoding="utf-8"))["token"]
            if os.name == "posix":
                self.assertEqual(pairfile.stat().st_mode & 0o077, 0)
            self.assertNotIn(token, out)
            self.assertFalse((self.root / ".ctf-kd" / pairfile.name).exists())
            # New subprocess, different working directory and unrelated env.
            env = dict(KD_URL="http://127.0.0.1:1", KD_TOKEN="wrong")
            out = self.run_cli(str(client), "search", "缺失资料", env=env)
            self.assertIn("无匹配", out)
            out = self.run_cli(str(client), "add", "-", stdin=json.dumps(note()), env=env)
            self.assertIn("已发布", out)
            self.assertIn("不可见字符", self.run_cli(str(client), "search", "首列", env=env))
            self.assertIn("已有配置", self.run_cli(str(client), "pair", url, ticket, code=1))
            self.call("keys/%d" % key["id"], {}, "DELETE")
            self.assertIn("已撤销", self.run_cli(str(client), "search", "首列", code=1))

    def test_pairing_reserved_before_claim_and_failure_cleans_up(self):
        key = self.key("read", tool="python")
        cmd = shlex.split(next(l for l in key["prompt"].splitlines() if " pair " in l))
        _, script, _, url, ticket = cmd
        with tempfile.TemporaryDirectory(dir=self.root) as work:
            path = Path(work)
            (path/script).write_bytes((ROOT/"kb.py").read_bytes())
            home = dict(HOME=work, USERPROFILE=work)
            config = path/".ctf-kd"
            config.mkdir()
            marker = config/".gitignore"
            marker.write_text("keep\n", encoding="utf-8")
            self.assertIn("gitignore", self.run_cli(*cmd[1:], env=home, cwd=path, code=1))
            self.assertEqual(marker.read_text().strip(), "keep")
            marker.write_text("*\n", encoding="utf-8")
            self.assertIn("配对码", self.run_cli(script, "pair", url, "invalid", env=home, cwd=path, code=1))
            self.assertFalse(list(config.glob("*.json")))
            self.assertIn("配对成功", self.run_cli(*cmd[1:], env=home, cwd=path))
            self.call("pair", dict(ticket=ticket), expect=401)

    def test_long_question_does_not_force_irrelevant_detail(self):
        reader = self.key()["token"]

        def find(q):
            return self.call("search?"+urlencode(dict(q=q)), token=reader)["items"]

        self.call("items", note(title="本地模拟计分板", summary="按事件版本重建页面。",
                                body="先在本地模拟事件。再读取十六进制格式的二次归档并比对时间。"))
        self.call("items", note(title="表示层的数值转换", body="输出使用十六进制数字，保留全部前导零方便后续对照并校验。"))
        for q in ("对象池 弱引用 最短路径 路径计数 模 1000000007", "二次漂移 四进制 导频 帧同步 相位"):
            self.assertEqual(find(q), [])
        self.assertTrue(find("模"))
        result = self.call("items", note(title="带抖动的导频与载频",
                    body="遇到二次漂移时，先检查每帧的四进制符号，再从导频提取本帧对应的载频。"))
        for q in ("二次漂移 四进制 导频 帧同步 相位", "pilot drift carrier", "载频", "导频与载频"):
            self.assertEqual(find(q)[0]["id"], result["id"])
        self.assertEqual([row["id"] for row in find("四进制 导频 漂移")], [result["id"]])
        self.call("import",dict(text=SAMPLE_TEXT, preview=False))
        traceback = 'Traceback (most recent call last):\n  File "quiz.py", line 17\n' \
                    'JSONDecodeError: Expecting value: line 1 column 1 (char 0)'
        self.assertIn("JSONDecodeError", find(traceback)[0]["title"])
        self.assertTrue(find("struct.unpack_from('<I', buf, 1)[0]"))

    def test_summarizer_category_default_and_secret_gate(self):
        key = self.key("submit")["token"]
        for i, (tags, category, want, via_api) in enumerate([
            (["awdp", "队列"], "通用", "AWDP", True),
            (["Web", "Reverse"], "通用", "通用", True),
            (["Web"], "通用", "通用", False),
            (["AWDP"], "Misc", "Misc", True),
        ]):
            r = note(title="复盘记录%d" % i, tags=tags, category=category,
                     body=("使用不同方向的标签时需要保留原先明确选择的分类，核对记录是否一致。" if i==0 else
                           ["", "通过日志与读数交叉检查同一批数据，多个类别时选择通用方向。",
                            "网页指定的分类不能被队友提供的标签反向覆盖，保存后重新打开核对。",
                            "客户明确选择一个具体方向时不因测试元数据额外增加的标签发生改变。"][i]))
            response = self.call("items", r, **({"token": key} if via_api else {}))
            self.assertEqual(response["status"], "live", response)
            self.assertEqual(self.call("items/%d" % response["id"])["category"], want)
        for leak in ("内容sk-" + "a"*31, "密钥kd_" + "X"*43, "测试CTF{DEMO00000000}", "令牌pair_" + "t"*32):
            data = self.call("items", note(source=leak), token=key, expect=422)
            self.assertNotIn(leak, str(data))

    def test_handoff_conflict_review_visibility_and_export(self):
        _, user_a = self.member("训练手")
        _, user_b = self.member("检索手")
        submit = self.key("submit", cookie=user_a)["token"]
        read = self.key("read", cookie=user_b)["token"]
        record = note(title="从校准单步推断跳转", tags=["VM","SLEB128"], category="Reverse",
                      summary="比较执行前后 PC 和实际指令长度。",
                      body="以相邻两个状态的 PC 差和有符号位移为证据，比较跳转是以起点还是终点为基准。",
                      evidence="记录中起点 20，长度 2，位移 -3，结果 19 符合终点基准。")
        obj = self.call("items", record, token=submit)
        self.assertEqual(obj["status"], "live")
        path = "items/%d"%obj["id"]
        hits = self.call("search?q=SLEB128", token=read)["items"]
        self.assertNotIn("body", hits[0])
        self.assertEqual(self.call(path, token=read)["body"], record["body"])
        self.call(path+"/star", {"starred":True}, cookie=user_b)
        self.call(path, dict(record, version=1), "PUT", token=submit, expect=403)
        self.call(path, dict(record, version=1), "PUT", cookie=user_b, expect=403)
        rev = dict(record, body="待确认：另一个分支基准适用于新样本。跟踪 PilotCandidate 后再复核。", version=1)
        self.assertEqual(self.call(path, rev, "PUT", cookie=user_a)["status"], "pending")
        self.assertEqual(self.call("search?q=PilotCandidate",token=read)["total"],0)
        self.assertEqual(self.call(path, token=read)["body"], record["body"])
        self.call(path+"/review", dict(action="approve",version=1), expect=409)
        self.call(path+"/review", dict(action="reject",version=2))
        self.assertEqual(self.call(path,cookie=user_a)["version"], 3)
        saved = self.call("export?starred=1&format=jsonl",cookie=user_b)
        self.assertEqual(json.loads(saved),record)
        self.call(path, dict(version=3), "DELETE", cookie=user_a)
        self.call(path, token=read, expect=404)
        self.assertEqual(self.call("stats",cookie=user_b)["starred"],0)
        self.assertEqual(self.call("import",dict(text=saved.decode(),preview=False))["counts"]["live"],1)

    def test_many_readers_and_batch_visibility(self):
        token = self.key()["token"]
        def read(_):
            result = self.call("search?q=Python",token=token)
            self.assertLessEqual(len(result["items"]),3)
            return result["total"]
        def write(preview):
            return self.call("import",dict(text=SAMPLE_TEXT,preview=preview))["counts"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            readers = [pool.submit(read, i) for i in range(6)]
            preview = pool.submit(write,True)
            commit = pool.submit(write,False)
            readers.extend(pool.submit(read, i) for i in range(24))
            self.assertEqual(commit.result()["live"],6)
            self.assertEqual(sum(preview.result().values()),6)
            counts = set(item.result() for item in readers)
        self.assertTrue(counts.issubset({0,read(0)}))
        self.assertEqual(self.call("stats")["total"], 6)
