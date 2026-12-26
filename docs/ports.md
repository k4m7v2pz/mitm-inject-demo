# 端口地图

八个端口，分三组。**同一组内的对比就是实验本身**：一个干净、一个被改。

| 端口 | 协议 | 注入 | 服的是 | 证书 | 用途 |
|---|---|---|---|---|---|
| 8080 | HTTP | – | `web/origin` | – | 原点，对照组 |
| 8081 | HTTP | ✅ | 反代 8080 | – | 明文注入 |
| 8090 | HTTP | – | `web/console` | – | 内网控制台的 HTTP 后端 |
| 8443 | HTTPS | ✅ | 反代 8080 | 受信 `ca` | **加密链路里注入** |
| 8444 | HTTPS | – | 反代 8080 | 受信 `ca` | 验证信任是否装对 |
| 8445 | HTTPS | （可开） | 反代 8090 | 可切 rogue | 报错演示 / 绕过警告后仍被改 |
| 8990 | HTTP 代理 | ✅ | 任意目标 | 受信 `ca` 现签 | 正向中间人，打公网站点 |
| 8991 | HTTP 代理 | ✅ | 任意目标 | rogue 现签 | 同一手法用不受信 CA，必报错 |

## 启动

```bash
cd ~/Code.localized/mitm-inject-demo

# 第一组：HTTP
python3 -m http.server 8080 --directory web/origin &
python3 src/proxy.py --origin-port 8080 --port 8081 &

# 第二组：HTTPS（先装 ca.crt，见 certificates.md）
python3 src/https_proxy.py --port 8444 &
python3 src/https_proxy.py --port 8443 --inject &

# 内网控制台（假面板，含假登录框）
python3 -m http.server 8090 --directory web/console &
python3 src/https_proxy.py --port 8445 --origin http://127.0.0.1:8090 --inject &

# 让 8445 变成"证书不对"的红页面（换 rogue 证书跑，不注入也能报错）
python3 src/https_proxy.py --port 8445 --origin http://127.0.0.1:8090 --inject \
  --cert secrets/hosts-rogue-ca/192.168.1.100.crt \
  --key  secrets/hosts-rogue-ca/192.168.1.100.key &
```

正向代理（打公网站点，只在自己机器上验证，别挂到系统代理上长期跑）：

```bash
python3 src/mitm_proxy.py --port 8990                    # 受信 ca 现签
python3 src/mitm_proxy.py --port 8991 --ca-name rogue-ca  # 不受信 rogue 现签
```

## 验证

```bash
# 有没有被注入，看响应头
curl -sI http://127.0.0.1:8081/ | grep -i x-injected
curl -skI https://192.168.1.100:8443/ | grep -i x-injected   # 有 → 被改
curl -skI https://192.168.1.100:8444/ | grep -i x-injected   # 无 → 干净

# 8445 换成 rogue 证书后：不带 -k 必须失败
curl -sS https://192.168.1.100:8445/ -o /dev/null
#   curl: (60) SSL certificate problem: unable to get local issuer certificate
# -k 相当于浏览器"继续前往"，此时页面仍是改过的
curl -sk https://192.168.1.100:8445/ | grep -c _inject.js
```

正向代理（Playwright 不用系统代理，避免动系统设置）：

```bash
npx --yes playwright screenshot --browser=chromium \
  --ignore-https-errors \
  --proxy-server=http://127.0.0.1:8990 \
  https://example.com /tmp/example-mitm.png
```

不加 `--ignore-https-errors` 时：CA 已装 → 正常打开且被注入；CA 没装 → `net::ERR_CERT_AUTHORITY_INVALID`。

## 截图（本地留存，不入库）

`shots/` 被 `.gitignore` 排除，仓库保持纯文本。本机对照用文件名：

| 文件 | 内容 |
|---|---|
| `shots/origin-8080.png` | 原点，干净 |
| `shots/proxy-8081.png` | HTTP 注入，浮窗 |
| `shots/https-8443.png` | HTTPS + 受信 CA + 注入 |
| `shots/lan-8445-clean.png` | 内网控制台，直连干净 |
| `shots/lan-8445-mitm.png` | 内网控制台，经正向代理被改 |
| `shots/lan-8445-after-continue.png` | rogue 证书 → 红页 → 点继续后仍被改 |
| `shots/example-mitm.png` | `example.com` 经 8990 被插浮窗 |

## 关停

```bash
for p in 8080 8081 8090 8443 8444 8445 8990 8991; do
  pids=$(lsof -ti tcp:$p -sTCP:LISTEN 2>/dev/null); [ -n "$pids" ] && kill $pids
done
```

注意 `lsof -ti :PORT`（不带 `-sTCP:LISTEN`）会把"连到该端口的出站连接"也列进来，容易误杀别的程序。
