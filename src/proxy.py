#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
中间人（反向代理）注入演示
--------------------------------------------------
origin : 127.0.0.1:8080   普通静态页面，HTML 里没有任何脚本
proxy  : 0.0.0.0:8081     反代它，并在 HTML </body> 前插入 <script src="/_inject.js">

浏览器打开 http://<本机局域网IP>:8081  →  页面右下角多出一个浮窗
打开 http://<本机局域网IP>:8080  →  什么也没有，可对照

用法：python3 proxy.py [--origin-port 8080] [--port 8081]
"""
import argparse
import gzip
import sys
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

INJECT_TAG = b'<script src="/_inject.js" data-injected-by="proxy"></script>\n'
HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "content-length",
    "content-encoding", "host",
}


def parse():
    p = argparse.ArgumentParser()
    p.add_argument("--origin-port", type=int, default=8080)
    p.add_argument("--port", type=int, default=8081)
    p.add_argument("--bind", default="0.0.0.0")
    return p.parse_args()


ARGS = parse()
ORIGIN = f"http://127.0.0.1:{ARGS.origin_port}"


class Proxy(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "InjectProxy/1.0"

    def log_message(self, fmt, *a):
        sys.stderr.write("[proxy] %s - %s\n" % (self.address_string(), fmt % a))

    def do_GET(self):
        self.handle_any(body=None)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.handle_any(body=self.rfile.read(length) if length else b"")

    def handle_any(self, body):
        req = urllib.request.Request(ORIGIN + self.path, data=body, method=self.command)
        for k, v in self.headers.items():
            if k.lower() not in HOP_HEADERS:
                req.add_header(k, v)
        req.add_header("Accept-Encoding", "identity")  # 免得先解压再注入
        req.add_header("X-Forwarded-For", self.client_address[0])

        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                status = resp.status
                headers = resp.getheaders()
                payload = resp.read()
        except urllib.error.HTTPError as e:
            status = e.code
            headers = e.headers.items()
            payload = e.read()
        except Exception as e:  # noqa: BLE001
            self.send_error(502, f"origin unreachable: {e}")
            return

        ctype = ""
        for k, v in headers:
            if k.lower() == "content-type":
                ctype = v.lower()
        if "content-encoding" in "".join(k.lower() for k, _ in headers):
            pass

        # —— 注入点：只动 HTML，其它资源原样透传 ——
        if "text/html" in ctype:
            if b"</body>" in payload:
                payload = payload.replace(b"</body>", INJECT_TAG + b"</body>", 1)
            else:
                payload += INJECT_TAG

        self.send_response(status)
        for k, v in headers:
            if k.lower() in HOP_HEADERS or k.lower() in ("content-type", "server", "date"):
                continue
            self.send_header(k, v)
        if ctype:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Injected-By", "mitm-demo-proxy")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)


if __name__ == "__main__":
    srv = ThreadingHTTPServer((ARGS.bind, ARGS.port), Proxy)
    print(f"proxy  → http://0.0.0.0:{ARGS.port}  (origin {ORIGIN})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
