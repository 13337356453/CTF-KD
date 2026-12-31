#!/usr/bin/env python3
"""Standalone CTF-KD client. Copy this file alone; Python 3 standard library."""
import argparse
import errno
import http.client
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlencode, urlsplit

SCRIPT = Path(__file__).resolve()
LOCAL = SCRIPT.parent / ".ctf-kd" / (SCRIPT.stem + ".json")
try:
    CONFIG = Path.home() / ".ctf-kd" / LOCAL.name
except RuntimeError:  # minimal, non-login shell
    CONFIG = None
MAX_BYTES = 512 * 1024


class ClientError(Exception):
    pass


def request(base, path, token=None, data=None):
    url = urlsplit(base)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
            or url.path not in ("", "/") or url.query or url.fragment):
        raise ClientError("地址应为 http://主机:端口 或 https://主机:端口。")
    # A direct connection, no proxy environment variables, cookies or redirects.
    cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = cls(url.hostname, url.port, timeout=15)
    headers = {"Accept": "application/json"}
    if os.environ.get("KD_RUN_ID"):
        headers["X-KD-Run"] = os.environ["KD_RUN_ID"]
    if token:
        headers["Authorization"] = "Bearer " + token
    body = None
    if data is not None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    try:
        conn.request("GET" if body is None else "POST", path, body=body, headers=headers)
        response = conn.getresponse()
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or response.headers.get_content_type() != "application/json":
            raise ClientError("服务返回格式异常，请核对知识库地址。")
        value = json.loads(raw)
        if response.status >= 400:
            raise ClientError(value.get("error", "HTTP %d" % response.status))
        return value
    finally:
        conn.close()


def existing():
    # Never interpret project-local credentials for the generic env client.
    if CONFIG is not None:
        try:
            if CONFIG.is_file():
                return CONFIG
        except (PermissionError, NotADirectoryError):
            pass
    if re.fullmatch(r"kd_[a-f0-9]{8}\.py", SCRIPT.name) and LOCAL.is_file():
        if LOCAL.is_symlink() or LOCAL.parent.is_symlink():
            raise ClientError("项目内凭据路径不应为符号链接。")
        return LOCAL
    return None


def reserve(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path == LOCAL:
        if path.parent.is_symlink():
            raise ClientError("项目内凭据目录不应为符号链接。")
        # Write the ignore marker BEFORE exchanging the ticket. Avoid touching
        # an existing project's ignore rules or following links.
        try:
            with (path.parent / ".gitignore").open("x", encoding="utf-8") as f:
                f.write("*\n")
        except FileExistsError:
            marker = path.parent / ".gitignore"
            if (marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 3
                    or marker.read_bytes() not in (b"*", b"*\n", b"*\r\n")):
                raise ClientError("请先确认项目内 .ctf-kd/.gitignore 仅含 *，避免提交凭据。")
    try:
        return os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ClientError("此客户端已有配置。请直接 search，或换用新生成的脚本名。")


def pair(url, ticket):
    # Never consume a one-time ticket before we have an exclusive writable file.
    if existing() is not None:
        raise ClientError("此客户端已有配置。请直接 search，或换用新生成的脚本名。")
    path = CONFIG
    try:
        if path is None:
            raise PermissionError(errno.EACCES, "没有可用的用户目录")
        fd = reserve(path)
    except OSError as exc:
        if (exc.errno not in (errno.EACCES, errno.EPERM, errno.EROFS, errno.ENOTDIR)
                or not re.fullmatch(r"kd_[a-f0-9]{8}\.py", SCRIPT.name)):
            raise
        path = LOCAL
        fd = reserve(path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            result = request(url, "/api/pair", data={"ticket": ticket})
            if not re.fullmatch(r"kd_[a-zA-Z0-9_-]{43}", result["token"]):
                raise ClientError("无效的接入凭据。")
            json.dump({"url": url, "token": result["token"]}, file)
    except BaseException:
        path.unlink()
        raise
    print("配对成功：" + ("只读检索" if result["scope"] == "read" else "检索及新增总结"))
    if path == LOCAL:
        print("配置保存在脚本旁的 .ctf-kd/，请勿读取、提交或分享该目录。")


def config():
    url, token = os.environ.get("KD_URL"), os.environ.get("KD_TOKEN")
    profile = existing()
    # A generated, already-paired client must not silently switch profiles
    # because a different Harness set credentials in its environment.
    if (url or token) and (SCRIPT.name == "kb.py" or not profile):
        if not (url and token):
            raise ClientError("请同时设置 KD_URL 和 KD_TOKEN，或同时取消后使用本地配对。")
        return url, token
    if not profile:
        raise ClientError("尚未配对。请执行网页话术中的 pair 命令，或设置 KD_URL 和 KD_TOKEN。")
    if os.name == "posix" and profile.stat().st_mode & 0o077:
        raise ClientError("凭据文件权限过宽，请设为 600：" + str(profile))
    obj = json.loads(profile.read_text(encoding="utf-8"))
    return obj["url"], obj["token"]


def read_input(filename):
    if filename == "-":
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    else:
        with open(filename, "rb") as file:
            raw = file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ClientError("输入文件过大。")
    return raw.decode("utf-8-sig").strip()


def summary_input(text):
    # Some local models wrap an otherwise valid JSON object in Markdown.
    match = re.fullmatch(r"\x60{3}(?:json)?[ \t]*\r?\n(.*?)\r?\n\x60{3}", text, re.I | re.S)
    try:
        obj = json.loads(match[1] if match else text)
    except (ValueError, RecursionError):
        raise ClientError('note.json 需要 UTF-8 JSON，例如 {"title":"现象","body":"复用步骤"}。')
    if not isinstance(obj, dict):
        raise ClientError("一次只提交一条 JSON 对象，必填 title 和 body。")
    return obj


def show_results(result):
    if not result["items"]:
        print("无匹配。换用 1–3 个关键词或原始报错。")
        return
    for item in result["items"]:
        ids = result.get("similar", {}).get(str(item["id"]), [])
        more = "（相近 " + "、".join("#%d" % nid for nid in ids[:3]) + "）" if ids else ""
        print("#{id} [{category}] {title} — {summary}".format(**item) + more)


def show_proof(record):
    labels = {
        "platform_accepted": "平台接受",
        "local_reproduced": "本地复现",
        "authoritative_doc": "权威文档",
        "external_writeup": "外部题解（未复现）",
        "hypothesis": "假设（未验证）",
    }
    validation = record.get("validation") or {}
    if validation.get("status"):
        print("验证级别：" + labels.get(validation["status"], validation["status"]))
    if validation.get("answer_contract"):
        print("答案契约：" + validation["answer_contract"])
    if validation.get("url"):
        print("验证来源：" + validation["url"])
    if record.get("source"):
        print("来源：" + record["source"])
    if record.get("evidence"):
        print("验证：" + record["evidence"])


def show_feedback(result):
    for warning in result.get("warnings", []):
        print("提示：" + warning)
    if result.get("similar"):
        print("相近知识：" + "、".join("#%d" % nid for nid in result["similar"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description="栈笺：离线检索与总结")
    cmds = parser.add_subparsers(dest="action", required=True)
    link = cmds.add_parser("pair", help="一次性配对")
    link.add_argument("url")
    link.add_argument("ticket")
    find = cmds.add_parser("search", help="关键词，或用 --file 传入原始报错文件")
    find.add_argument("query", nargs="*")
    find.add_argument("--file", help="UTF-8 文件名，- 表示标准输入")
    show = cmds.add_parser("show", help="按 ID 分段查看")
    show.add_argument("id", type=int)
    show.add_argument("offset", type=int, nargs="?", default=0)
    evidence = cmds.add_parser("evidence", help="只读来源、验证记录和补充记录")
    evidence.add_argument("id", type=int)
    add = cmds.add_parser("add", help="提交一条 JSON 总结")
    add.add_argument("file", help="UTF-8 文件名，- 表示标准输入")
    args = parser.parse_args(argv)
    if args.action == "pair":
        pair(args.url, args.ticket)
        return
    url, token = config()
    if args.action == "search":
        query = read_input(args.file) if args.file else " ".join(args.query)
        if len(query) > 512:
            query = query[-512:]  # exception type and message are typically at the end
        if not query.strip():
            raise ClientError('用法：search "关键词或报错"')
        show_results(request(url, "/api/search?" + urlencode({"q": query}), token))
    elif args.action == "show":
        path = "/api/items/%d?offset=%d" % (args.id, args.offset)
        result = request(url, path, token)
        print("#{id} {title}\n{body}".format(**result))
        show_proof(result)
        show_feedback(result)
        if result.get("observation_count"):
            print("另有 %d 条补充记录，查看请用 evidence %d" % (result["observation_count"], args.id))
        if result["next"] is not None:
            print("下一段：show %d %d" % (args.id, result["next"]))
    elif args.action == "evidence":
        result = request(url, "/api/items/%d?part=evidence" % args.id, token)
        if "observations" not in result:
            raise ClientError("服务端不支持单独查看验证记录，请使用 show。")
        print("#{id} {title}".format(**result))
        show_proof(result)
        if not result["evidence"] and not result["observations"]:
            print("暂无验证记录。")
        for number, item in enumerate(result["observations"], 1):
            print("补充记录 %d" % number)
            show_proof(item)
    elif args.action == "add":
        data = summary_input(read_input(args.file))
        result = request(url, "/api/items?feedback=1", token, data)
        status = {"duplicate": "重复，已跳过", "live": "已入库"}
        if result.get("observations_added"):
            status["duplicate"] = "重复，已追加验证记录"
        print(status[result["status"]] + " #%d" % result["id"])
        show_feedback(result)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException, ClientError) as exc:
        print("错误：" + str(exc), file=sys.stderr)
        sys.exit(1)
