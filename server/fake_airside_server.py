#!/usr/bin/env python3
"""Airside 本地账号服务器（仅监听 127.0.0.1）。

启动器会访问 https://account.airsideatc.com 的若干接口。项目通过 hosts
把该域名指向本机，并使用本地 CA 签发的证书提供 HTTPS。本模块复现启动和
心跳所需的接口：

- GET  /health                 健康检查，服务标识为 airside-local
- GET  /api/news               新闻列表
- POST /api/release            启动放行
- POST /api/refresh            返回续期后的许可证 JSON
- POST /api/account            返回已购买账号状态
- POST /api/session            返回非 demo 的会话/燃料状态
- POST /api/notices 等         返回成功

未完全实现：/api/credits/open 对应的 X25519 加密会话通道。当前只返回成功，
模拟器会周期性重试，但不会阻止模拟器打开。
"""

from __future__ import annotations

import argparse
import base64
import datetime
import json
import os
import pathlib
import ssl
import sys
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_LOCAL_DIR = REPO_ROOT / "local"
FIXTURES_DIR = pathlib.Path(__file__).resolve().parent / "fixtures"
FAR_EXP = 2082758400  # 2036-01-01T00:00:00Z


@dataclass(frozen=True)
class ServerPaths:
    local_dir: pathlib.Path

    @property
    def cert(self) -> pathlib.Path:
        return self.local_dir / "certs" / "server.crt"

    @property
    def key(self) -> pathlib.Path:
        return self.local_dir / "certs" / "server.key"

    @property
    def base_licence(self) -> pathlib.Path:
        return self.local_dir / "decrypted" / "licence.json.dec"

    @property
    def log_file(self) -> pathlib.Path:
        return self.local_dir / "logs" / "fake_server_requests.log"


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def read_json(path: pathlib.Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def append_log(paths: ServerPaths, message: str) -> None:
    try:
        paths.log_file.parent.mkdir(parents=True, exist_ok=True)
        with paths.log_file.open("a", encoding="utf-8") as handle:
            handle.write(
                f"{datetime.datetime.now(datetime.timezone.utc).isoformat()} "
                f"pid={os.getpid()} {message}\n"
            )
    except OSError:
        # 日志失败不应影响主流程。
        pass


def fresh_licence(paths: ServerPaths) -> dict:
    """基于本机原始许可证生成一份 2036 年到期的 paid 许可证。

    载荷中的 Ed25519 签名沿用原始值；客户端已经打过验签补丁，所以仍然有效。
    许可证编号、machine、watermark 等字段沿用本机原值，避免设备不一致。
    """
    base = read_json(paths.base_licence)
    payload_b64, signature_b64 = base["blob"].rsplit(".", 1)
    payload = json.loads(b64url_decode(payload_b64))
    payload["iat"] = int(time.time())
    payload["exp"] = FAR_EXP
    payload["kind"] = "paid"
    payload_b64 = b64url(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    blob = payload_b64 + "." + signature_b64

    now = datetime.datetime.now(datetime.timezone.utc)
    written = now.strftime("%Y-%m-%dT%H:%M:%S.%f0+00:00")
    seen = now.strftime("%Y-%m-%dT%H:%M:%S.0000000+00:00")
    return {
        "v": 1,
        "licence": base["licence"],
        "machine": base["machine"],
        "blob": blob,
        "kid": base.get("kid", 1),
        "expires": FAR_EXP - 27,
        "watermark": base.get("watermark", ""),
        "server": base.get("server", "https://account.airsideatc.com"),
        "written": written,
        "signed_in": written,
        "seen_utc": seen,
        "ok": True,
    }


class LocalHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, handler_class, paths: ServerPaths):
        self.paths = paths
        super().__init__(server_address, handler_class)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AirsideLocal/1.0"
    sys_version = ""

    def log_message(self, fmt, *args):
        append_log(
            self.server.paths,
            f"{self.client_address[0]} {fmt % args}",
        )

    def _send(self, body, status: int = 200, content_type: str = "application/json"):
        if not isinstance(body, bytes):
            if isinstance(body, str):
                body = body.encode("utf-8")
            else:
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/news":
            news_file = FIXTURES_DIR / "news.json"
            if news_file.exists():
                self._send(read_json(news_file))
            else:
                self._send({"ok": True, "posts": [], "trailer": False})
            return
        if path in ("/", "/health"):
            self._send({"ok": True, "service": "airside-local", "version": 1})
            return
        if path.startswith("/api/"):
            self._send({"ok": True})
            return
        self._send({"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length:
            try:
                self.rfile.read(length)
            except OSError:
                pass

        if path == "/api/release":
            self._send({"ok": True})
        elif path == "/api/refresh":
            try:
                self._send(fresh_licence(self.server.paths))
            except Exception as exc:  # 许可证基础文件缺失或格式异常
                append_log(self.server.paths, f"生成许可证失败：{exc}")
                self._send({"ok": False, "error": "licence base missing"}, 500)
        elif path == "/api/account":
            self._send(read_json(FIXTURES_DIR / "fake_account.json"))
        elif path in ("/api/notices", "/api/layouts/notices"):
            self._send({"ok": True, "notices": []})
        elif path == "/api/session":
            self._send(read_json(FIXTURES_DIR / "fake_session.json"))
        elif path == "/api/credits/open":
            # 真实的加密会话通道尚未复现；先返回成功，避免模拟器因该接口关闭。
            self._send({"ok": True})
        else:
            self._send({"ok": True})


def verify_local_files(paths: ServerPaths) -> None:
    missing = [
        str(path)
        for path in (
            paths.cert,
            paths.key,
            paths.base_licence,
            FIXTURES_DIR / "fake_account.json",
            FIXTURES_DIR / "fake_session.json",
        )
        if not path.exists()
    ]
    if missing:
        raise SystemExit(
            "缺少本地运行文件：\n  "
            + "\n  ".join(missing)
            + "\n请先以管理员身份运行 Setup-AirsideBypass.ps1。"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Airside 本地账号服务器")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认仅本机")
    parser.add_argument("--port", type=int, default=443, help="监听端口，默认 443")
    parser.add_argument(
        "--local-dir",
        default=str(DEFAULT_LOCAL_DIR),
        help="本地运行数据目录（默认 local）",
    )
    args = parser.parse_args()

    paths = ServerPaths(pathlib.Path(args.local_dir))
    verify_local_files(paths)
    paths.log_file.parent.mkdir(parents=True, exist_ok=True)

    try:
        httpd = LocalHTTPServer((args.host, args.port), Handler, paths)
    except OSError as exc:
        raise SystemExit(
            f"无法监听 {args.host}:{args.port}：{exc}\n"
            "请确认 443 端口没有被其它程序占用。"
        ) from exc

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(paths.cert), str(paths.key))
    try:
        context.set_alpn_protocols(["http/1.1"])
    except NotImplementedError:
        pass
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)

    append_log(paths, f"listening on {args.host}:{args.port}")
    print(
        f"Airside 本地账号服务器已启动：https://account.airsideatc.com "
        f"({args.host}:{args.port})",
        flush=True,
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
