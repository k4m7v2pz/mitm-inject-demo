#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HTTPS 版：TLS 由本进程终止，再反代到原点 8080
--------------------------------------------------
8443  HTTPS + 注入   → 页面右下角浮窗
8444  HTTPS 不注入   → 同一个页面，干净，用来先验证「证书是否真的被信任」

证书：certs/server.crt（由 certs/ca.crt 签发，SAN 含 192.168.1.100 / 127.0.0.1 / localhost / doubao.lab）
信任方式：把 certs/ca.crt 装进钥匙串并设为「始终信任」，之后浏览器不再弹警告。

用法：
  python3 https_proxy.py --port 8443 --inject
  python3 https_proxy.py --port 8444
"""
import argparse
import ssl
import sys
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CERT = ROOT / "certs" / "server.crt"
KEY = ROOT / "secrets" / "server.key"

INJECT_TAG = b'<script src="/_inject.js" data-injected-by="proxy"></script>\n'
HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "content-length",
    "content-encoding", "host", "server", "date", "content-type",
}

p = argparse.ArgumentParser()
p.add_argument("--port", type=int, default=8443)
p.add_argument("--origin", default="http://127.0.0.1:8080")
p.add_argument("--bind", default="0.0.0.0")
p.add_argument("--inject", action="store_true", help="是否注入脚本")
p.add_argument("--cert", default=str(CERT), help="服务器证书路径")
p.add_argument("--key", default=str(KEY), help="服务器私钥路径")
ARGS = p.parse_args()
DO_INJECT = ARGS.inject


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "HttpsInjectProxy/1.0"

    def log_message(self, fmt, *a):
        sys.stderr.write("[https:%d] %s - %s\n" % (ARGS.port, self.address_string(), fmt % a))

    def do_GET(self):
        self.go(None)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.go(self.rfile.read(n) if n else b"")

    def go(self, body):
        req = urllib.request.Request(ARGS.origin + self.path, data=body, method=self.command)
        for k, v in self.headers.items():
            if k.lower() not in HOP:
                req.add_header(k, v)
        req.add_header("Accept-Encoding", "identity")
        req.add_header("X-Forwarded-Proto", "https")
        req.add_header("X-Forwarded-For", self.client_address[0])
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                status, headers, payload = r.status, r.getheaders(), r.read()
        except urllib.error.HTTPError as e:
            status, headers, payload = e.code, e.headers.items(), e.read()
        except Exception as e:
            self.send_error(502, "origin unreachable: %s" % e)
            return

        ctype = next((v.lower() for k, v in headers if k.lower() == "content-type"), "")
        if DO_INJECT and "text/html" in ctype:
            if b"</body>" in payload:
                payload = payload.replace(b"</body>", INJECT_TAG + b"</body>", 1)
            else:
                payload += INJECT_TAG

        self.send_response(status)
        for k, v in headers:
            if k.lower() in HOP:
                continue
            self.send_header(k, v)
        if ctype:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Strict-Transport-Security", "max-age=0")
        self.send_header("X-Injected-By", "mitm-demo-proxy-https" if DO_INJECT else "none")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)


if __name__ == "__main__":
    srv = ThreadingHTTPServer((ARGS.bind, ARGS.port), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=ARGS.cert, keyfile=ARGS.key)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    print(f"https → 0.0.0.0:{ARGS.port}  inject={DO_INJECT}  origin={ARGS.origin}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
