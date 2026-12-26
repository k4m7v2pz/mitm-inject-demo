#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地 MITM 正向代理（教学用）
==================================================
浏览器把代理指向 127.0.0.1:8990 之后：

  浏览器 --CONNECT--> 本代理 --(自己签的证书)--> 假扮成目标站点
                          └── 同时以客户端身份去和真站点握手，拿真内容

对每个域名，代理用 certs/ca.crt 现签一张证书（缓存到 certs/hosts/），
所以浏览器看到的锁头是"合法"的——因为根 CA 已经被信任了。
HTML 响应里会被塞进一段浮窗脚本，用来证明"内容在途中被改写"。

注意：这是个演示工具，它能看到并改写你所有的 HTTP(S) 明文内容。
不要拿它去过银行、支付、公司内网之类的地方。

用法：python3 mitm_proxy.py [--port 8990]
"""
import argparse
import gzip
import http.client
import os
import queue
import re
import socket
import ssl
import subprocess
import sys
import threading
from urllib.parse import urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CERT_DIR = os.path.join(ROOT, "certs")       # 可公开：模板 + 证书
SECRETS = os.path.join(ROOT, "secrets")      # 不入库：私钥 + 现签缓存
HOST_CERT_DIR = os.path.join(SECRETS, "hosts")
CA_CRT = os.path.join(CERT_DIR, "ca.crt")
CA_KEY = os.path.join(SECRETS, "ca.key")
CA_SRL = os.path.join(SECRETS, "ca.srl")
ROOTS_PEM = os.path.join(CERT_DIR, "macos-roots.pem")
OPENSSL = "/usr/bin/openssl"

HOP = {
    "connection", "keep-alive", "proxy-connection", "proxy-authenticate",
    "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade",
}

INJECT_PATH = "/_mitm_inject.js"

INJECT_JS = r"""
(function(){
  if (window.__mitmDemo) return; window.__mitmDemo = true;
  var h = document.createElement('div');
  h.id = '__mitm_demo_box';
  h.innerHTML =
    '<div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">' +
      '<span style="width:8px;height:8px;border-radius:50%;background:#f87171;box-shadow:0 0 8px #f87171"></span>' +
      '<strong style="font-size:13px">这段是你没写的</strong></div>' +
    '<div style="font-size:12px;line-height:1.7;color:#c3c9d4">' +
      '当前站点：<code style="color:#7fd6a4" id="__mitm_host"></code><br>' +
      '证书由本地 CA 现签，浏览器认为它是本站。<br>' +
      '<span style="color:#8b95a5">HTTPS 加密了链路，但没加密"内容是谁写的"。</span></div>' +
    '<button id="__mitm_close" style="margin-top:10px;padding:5px 12px;border-radius:8px;' +
      'border:1px solid #333a48;background:#1d222c;color:#cfd6e2;font-size:12px;cursor:pointer">知道了</button>';
  h.style.cssText = 'position:fixed;right:18px;bottom:18px;z-index:2147483647;width:270px;' +
    'padding:14px;border-radius:14px;background:rgba(23,26,33,.95);color:#e8eaed;' +
    'border:1px solid #2c3342;box-shadow:0 12px 40px rgba(0,0,0,.55);backdrop-filter:blur(10px);' +
    'font-family:-apple-system,\"PingFang SC\",sans-serif';
  function mount(){
    document.body.appendChild(h);
    document.getElementById('__mitm_host').textContent = location.host;
    document.getElementById('__mitm_close').onclick = function(){ h.remove(); };
  }
  if (document.body) mount(); else document.addEventListener('DOMContentLoaded', mount);
})();
""".encode()

_lock = threading.Lock()


def ensure_roots():
    """把 macOS 系统根证书导出成 PEM，供上游校验用。
    Python 自带的 /private/etc/ssl/cert.pem 太旧（比如 example.com 用的
    SSL.com 根它就没有），直接用它会出现 "unable to get local issuer certificate"。"""
    if not (os.path.exists(ROOTS_PEM) and os.path.getsize(ROOTS_PEM) > 10000):
        try:
            out = subprocess.run(
                ["/usr/bin/security", "find-certificate", "-a", "-p",
                 "/System/Library/Keychains/SystemRootCertificates.keychain"],
                check=True, capture_output=True).stdout
            if b"BEGIN CERTIFICATE" in out:
                with open(ROOTS_PEM, "wb") as f:
                    f.write(out)
                sys.stderr.write("[mitm] exported %d system roots\n" % out.count(b"BEGIN CERTIFICATE"))
        except Exception as e:  # noqa: BLE001
            sys.stderr.write("[mitm] export roots failed: %s\n" % e)
    # 把本地 CA 也加进上游信任：不然代理去访问 https://192.168.1.100:8445
    # 这种由本地 CA 签发的内网站点，上游校验会失败
    try:
        if os.path.exists(CA_CRT):
            bundle = open(ROOTS_PEM, "rb").read() if os.path.exists(ROOTS_PEM) else b""
            ca = open(CA_CRT, "rb").read()
            body = b"".join(l for l in ca.splitlines() if b"BEGIN" not in l and len(l) > 40)
            if body.strip() and body.strip()[:40] not in bundle:
                with open(ROOTS_PEM, "ab") as f:
                    f.write(b"\n# local lab CA\n" + ca)
                sys.stderr.write("[mitm] appended local CA to upstream trust\n")
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("[mitm] append local CA failed: %s\n" % e)
    return ROOTS_PEM if os.path.exists(ROOTS_PEM) else None


def cert_for(host):
    """返回 (crt, key)，必要时用本地 CA 现签一张（缓存复用）"""
    os.makedirs(HOST_CERT_DIR, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", host)
    crt = os.path.join(HOST_CERT_DIR, safe + ".crt")
    key = os.path.join(HOST_CERT_DIR, safe + ".key")
    csr = os.path.join(HOST_CERT_DIR, safe + ".csr")
    ext = os.path.join(HOST_CERT_DIR, safe + ".ext")
    if os.path.exists(crt) and os.path.exists(key):
        return crt, key
    with _lock:
        if os.path.exists(crt) and os.path.exists(key):
            return crt, key
        san = ("IP:%s" % host) if re.match(r"^\d+\.\d+\.\d+\.\d+$", host) else ("DNS:%s" % host)
        with open(ext, "w") as f:
            f.write(
                "basicConstraints=critical,CA:FALSE\n"
                "keyUsage=critical,digitalSignature,keyEncipherment\n"
                "extendedKeyUsage=serverAuth\n"
                "subjectAltName=%s\n" % san
            )
        subprocess.run(
            [OPENSSL, "req", "-new", "-newkey", "rsa:2048", "-nodes", "-sha256",
             "-keyout", key, "-out", csr, "-subj", "/CN=%s" % host[:60]],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(
            [OPENSSL, "x509", "-req", "-in", csr, "-CA", CA_CRT, "-CAkey", CA_KEY,
             "-CAcreateserial", "-CAserial", CA_SRL, "-days", "397", "-sha256",
             "-extfile", ext, "-out", crt],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        sys.stderr.write("[mitm] issued cert for %s\n" % host)
    return crt, key


def read_head(f):
    line = f.readline()
    if not line:
        return None, None
    head = {}
    while True:
        l = f.readline()
        if l in (b"\r\n", b"\n", b""):
            break
        k, _, v = l.decode("latin-1").partition(":")
        head[k.strip().lower()] = v.strip()
    return line, head


def handle_request(sock, f, method, target, version, headers, scheme, host_hint):
    """转发一个请求并把响应写回去（只处理一次，然后关闭连接）"""
    if target.startswith("http://") or target.startswith("https://"):
        u = urlsplit(target)
        scheme, host, path = u.scheme, u.netloc, (u.path or "/") + ("?" + u.query if u.query else "")
    else:
        host, path = host_hint, target

    hostname = host.split(":")[0]
    port = int(host.split(":")[1]) if ":" in host else (443 if scheme == "https" else 80)

    # 拦截注入脚本本身
    if path.split("?")[0] == INJECT_PATH:
        body = INJECT_JS
        sock.sendall(("HTTP/1.1 200 OK\r\nContent-Type: application/javascript; charset=utf-8\r\n"
                      "Content-Length: %d\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n"
                      % len(body)).encode() + body)
        return False

    length = int(headers.get("content-length") or 0)
    body = f.read(length) if length else None

    fwd = {k: v for k, v in headers.items() if k not in HOP}
    fwd["accept-encoding"] = "identity"          # 免得拿到压缩体还得解
    fwd.pop("host", None)

    try:
        if scheme == "https":
            roots = ensure_roots()
            ctx = ssl.create_default_context(cafile=roots) if roots else ssl.create_default_context()
            conn = http.client.HTTPSConnection(hostname, port, timeout=25, context=ctx)
        else:
            conn = http.client.HTTPConnection(hostname, port, timeout=25)
        conn.request(method, path, body=body, headers=fwd)
        resp = conn.getresponse()
        data = resp.read()
        resp_headers = resp.getheaders()
    except Exception as e:  # noqa: BLE001
        msg = ("网关错误：%s" % e).encode()
        sock.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Type: text/plain; charset=utf-8\r\n"
                     b"Content-Length: " + str(len(msg)).encode() + b"\r\nConnection: close\r\n\r\n" + msg)
        sys.stderr.write("[mitm] upstream fail %s%s: %s\n" % (hostname, path, e))
        return False

    enc = next((v for k, v in resp_headers if k.lower() == "content-encoding"), "")
    if "gzip" in enc.lower():
        try:
            data = gzip.decompress(data)
        except Exception:  # noqa: BLE001
            pass

    ctype = next((v for k, v in resp_headers if k.lower() == "content-type"), "")
    injected = False
    if "text/html" in ctype.lower():
        tag = ('<script src="%s" data-injected-by="local-mitm"></script>\n' % INJECT_PATH).encode()
        if b"</body>" in data:
            data = data.replace(b"</body>", tag + b"</body>", 1)
        else:
            data += tag
        injected = True

    out = ["HTTP/1.1 %d %s" % (resp.status, resp.reason)]
    for k, v in resp_headers:
        lk = k.lower()
        if lk in HOP or lk in ("content-length", "content-encoding", "content-type"):
            continue
        out.append("%s: %s" % (k, v))
    if ctype:
        out.append("Content-Type: " + ctype)
    out.append("Content-Length: %d" % len(data))
    out.append("X-Intercepted-By: local-mitm-demo")
    out.append("Connection: close")
    sock.sendall(("\r\n".join(out) + "\r\n\r\n").encode() + data)
    sys.stderr.write("[mitm] %s %s%s%s\n" % (method, hostname, path,
                                             "  [INJECTED]" if injected else ""))
    return False


def serve(sock, addr):
    try:
        sock.settimeout(30)
        f = sock.makefile("rb")
        line, headers = read_head(f)
        if not line:
            return
        # 有些程序（扫描器/残留连接）不做 CONNECT 直接把 TLS 字节塞进来，
        # 那不是 HTTP 请求，静默丢弃，别往日志里刷乱码
        if not re.match(rb"^[A-Z]+ ", line):
            return
        parts = line.decode("latin-1").split()
        if len(parts) < 2:
            return
        method, target = parts[0], parts[1]

        if method.upper() == "CONNECT":
            host = target
            hostname = host.split(":")[0]
            crt, key = cert_for(hostname)
            sock.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=crt, keyfile=key)
            ctx.set_alpn_protocols(["http/1.1"])
            tls = ctx.wrap_socket(sock, server_side=True)
            tf = tls.makefile("rb")
            while True:
                l2, h2 = read_head(tf)
                if not l2:
                    break
                p2 = l2.decode("latin-1").split()
                if len(p2) < 2:
                    break
                if not handle_request(tls, tf, p2[0], p2[1], p2[2] if len(p2) > 2 else "HTTP/1.1",
                                      h2, "https", host):
                    break
            try:
                tls.close()
            except Exception:  # noqa: BLE001
                pass
        else:
            handle_request(sock, f, method, target, parts[2] if len(parts) > 2 else "HTTP/1.1",
                           headers, "http", headers.get("host", ""))
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("[mitm] conn error from %s: %s\n" % (addr, e))
    finally:
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8990)
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--workers", type=int, default=24)
    ap.add_argument("--ca-name", default="ca",
                    help="用 certs/<名字>.crt + secrets/<名字>.key 签证书；给个没装进钥匙串的 CA 就能演示红页面")
    args = ap.parse_args()

    global CA_CRT, CA_KEY, CA_SRL, HOST_CERT_DIR
    if args.ca_name != "ca":
        CA_CRT = os.path.join(CERT_DIR, args.ca_name + ".crt")
        CA_KEY = os.path.join(SECRETS, args.ca_name + ".key")
        CA_SRL = os.path.join(SECRETS, args.ca_name + ".srl")
        HOST_CERT_DIR = os.path.join(SECRETS, "hosts-" + args.ca_name)
        sys.stderr.write("[mitm] signing with %s (browser trust: none)\n" % CA_CRT)

    # 用固定线程池而不是「一连接一线程」：
    # macOS 每用户进程/线程上限常见 2666，浏览器开着的时候很容易撞到
    # "can't start new thread"，之前就是这样把代理打死的。
    q = queue.Queue(maxsize=512)

    def worker():
        while True:
            conn, addr = q.get()
            try:
                serve(conn, addr)
            except Exception:  # noqa: BLE001
                pass
            finally:
                q.task_done()

    for _ in range(args.workers):
        threading.Thread(target=worker, daemon=True).start()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((args.bind, args.port))
    srv.listen(128)
    print("mitm proxy → %s:%d （浏览器代理指向它）" % (args.bind, args.port), flush=True)
    while True:
        try:
            c, a = srv.accept()
        except KeyboardInterrupt:
            break
        try:
            q.put_nowait((c, a))
        except queue.Full:
            sys.stderr.write("[mitm] queue full, dropping %s\n" % (a,))
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


if __name__ == "__main__":
    main()
