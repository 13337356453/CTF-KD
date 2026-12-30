#!/usr/bin/env python3
"""CTF-KD: python server.py  |  python3 server.py"""
import argparse
import os
from pathlib import Path
import sqlite3
import ssl
import sys

from stackkb import __version__
from stackkb.assets import ROOT
from stackkb.db import initialize, snapshot
from stackkb.web import Server

def main(argv=None):
    parser = argparse.ArgumentParser(description="栈笺 · CTF 离线知识库")
    parser.add_argument("--bind", default="0.0.0.0", help="监听 IPv4，默认 0.0.0.0")
    parser.add_argument("--port", type=int, default=8765, help="端口，默认 8765；0 自动分配")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data", help="数据目录，默认程序旁的 data")
    parser.add_argument("--cert", type=Path, help="HTTPS 证书链 PEM，配合 --key")
    parser.add_argument("--key", type=Path, help="HTTPS 私钥 PEM")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--reset-admin", action="store_true", help="重置管理员密码并注销该账号所有会话和令牌")
    group.add_argument("--backup", type=Path, metavar="FILE", help="在线备份到新文件，然后退出")
    group.add_argument("--restore", type=Path, metavar="FILE", help="恢复到新的数据目录，然后退出")
    args = parser.parse_args(argv)
    if bool(args.cert) != bool(args.key):
        parser.error("--cert 和 --key 必须一起使用。")
    if not 0 <= args.port <= 65535:
        parser.error("端口应为 0–65535。")
    if os.name == "posix":
        os.umask(0o077)
    db_path = args.data_dir.resolve() / "knowledge.sqlite3"
    if args.backup:
        snapshot(db_path, args.backup)
        print("BACKUP OK:", args.backup.resolve())
        return
    if args.restore:
        snapshot(args.restore, db_path)
        print("RESTORE OK:", db_path)
        return
    if args.reset_admin:
        password = initialize(db_path, reset=True)
        print("Admin: admin\nPassword:", password, flush=True)
        return
    context = None
    if args.cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(str(args.cert), str(args.key))
    # Bind before bootstrapping credentials, so a bad port cannot swallow the first password.
    with Server((args.bind, args.port), db_path, context) as http:
        password = initialize(db_path)
        scheme = "https" if context else "http"
        host = "127.0.0.1" if args.bind == "0.0.0.0" else args.bind
        print("CTF-KD %s | %s://%s:%d | bind %s" %
              (__version__, scheme, host, http.server_port, args.bind))
        print("Data:", db_path)
        if password:
            print("Admin: admin\nPassword:", password)
            print("首次创建，仅显示一次。请妥善保管，登录后可修改。")
        if args.bind == "0.0.0.0":
            print("队友请用本机的局域网 IP 访问。", end="")
            if not context:
                print(" HTTP 仅用于可信隔离网络。", end="")
            print()
        print("Ready. Ctrl+C to stop.", flush=True)
        try:
            http.serve_forever(poll_interval=.3)
        except KeyboardInterrupt:
            print("\nStopped.")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        main()
    except (OSError, ValueError, sqlite3.Error) as exc:
        print("启动或数据操作失败：", exc, file=sys.stderr)
        sys.exit(1)
