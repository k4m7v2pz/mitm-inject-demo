# mitm-inject-demo · 本机 HTTPS 中间人实验台

在自己机器上搭一套 HTTP/HTTPS 站点，然后**亲手把它变成被中间人接管的站点**，用来看清一件事：

> HTTPS 挡的是"路上的人"，挡不住"终点的人"，也挡不住"你自己给谁发了信任"。

全部在本机 / 局域网运行，不涉及任何第三方站点，不抓任何外部流量。

> ⚠️ **只在自己有权控制的机器和网络里做。** 同样的手法用在别人的网络或设备上，属于违法侵犯，不是"实验"。
> 仓库里**不含任何私钥**（`secrets/` 被 `.gitignore` 排除），克隆下来要自己生成 CA 与站点证书，见 `docs/certificates.md`。
> 文中 `192.168.1.100` 是占位示例，替换成你自己的局域网地址即可。

## 六组实验，能亲眼看到什么

| # | 实验 | 你看到的现象 | 证明什么 |
|---|---|---|---|
| 1 | 8080 直连原点 | 干净页面 | 对照组：HTML 里没有任何脚本 |
| 2 | 8081 走 HTTP 反代 | 页面多出右下角浮窗 | 明文 HTTP 上，反代可以随意改响应体 |
| 3 | 8444 走 HTTPS（受信 CA） | 绿锁 + 干净页面 | 先确认"证书真的被信任了"，再做后面的对照 |
| 4 | 8443 走 HTTPS（受信 CA + 注入） | 绿锁 **+ 浮窗** | 加密链路里照样能塞东西——只要你信了那张 CA |
| 5 | 8445 换用不受信 CA | 红色 `ERR_CERT_AUTHORITY_INVALID` | 唯一真正的防线：这台机器不认识这张 CA |
| 6 | 8990 正向代理 + 公网站点 | 真站点也会被插入浮窗 | 同一套手法对任何站点都成立（只截图作证，不抓内容） |

第 5 组还留了一个更狠的细节：点「继续前往」之后，页面**仍然是改过的**——"绕过警告"等于亲手把防线关掉。

## 目录结构

```
mitm-inject-demo/
├── README.md                你在这里
├── docs/
│   ├── ports.md             端口地图：每个端口怎么起、怎么验、对应哪张截图
│   └── certificates.md      两套 CA：生成、安装、验证、撤销、IP 变了怎么重签
├── src/
│   ├── proxy.py             HTTP 反代注入（8081）
│   ├── https_proxy.py       HTTPS 前端 / 注入（8443 / 8444 / 8445）
│   └── mitm_proxy.py        正向 MITM 代理（8990 / 8991）
├── web/
│   ├── origin/              原点静态站（8080 服它）
│   └── console/             "内网控制台"假面板，含一个假登录框（8090 / 8445）
├── certs/                   证书模板 + 证书本体（可公开）
├── secrets/                 私钥与现签缓存，整体不入库，只留 README
└── launchd/                 一次性收尾任务（到期关端口、撤信任、弹通知、自我禁用）
```

脚本里的证书路径按 `src/` 的上一级解析，所以从哪个目录调用都能跑。

仓库只存文本。对照截图留在本地 `shots/`（`.gitignore` 已排除），文件名与内容对照见 `docs/ports.md`。

## 快速开始

```bash
cd ~/Code.localized/mitm-inject-demo

# 原点 + HTTP 注入
python3 -m http.server 8080 --directory web/origin &
python3 src/proxy.py --origin-port 8080 --port 8081 &

# HTTPS：先把 certs/ca.crt 装进钥匙串（见 docs/certificates.md），再起
python3 src/https_proxy.py --port 8444           &   # 干净版，用来验证信任
python3 src/https_proxy.py --port 8443 --inject  &   # 注入版
```

浏览器打开：

- `http://<局域网IP>:8080/` → 干净
- `http://<局域网IP>:8081/` → 右下角浮窗
- `https://<局域网IP>:8444/` → 绿锁，干净
- `https://<局域网IP>:8443/` → 绿锁，浮窗

完整端口表、每个端口的启动与验证命令见 **[docs/ports.md](docs/ports.md)**；
证书那套（含"为什么装在浏览器里没用"）见 **[docs/certificates.md](docs/certificates.md)**。

## 注入到底改了什么

`src/proxy.py` 与 `src/https_proxy.py` 里只有这一段动响应体：

```python
if "text/html" in ctype and b"</body>" in payload:
    payload = payload.replace(b"</body>", INJECT_TAG + b"</body>", 1)
```

其它资源（js / 图片 / json）原样透传；响应头带 `X-Injected-By`，`curl -I` 一眼就能确认有没有被改。

`web/console/_inject.js` 演得更多一点：浮窗 + 改写登录框的 placeholder 与按钮文案，用来说明"被改的不只是弹窗"。

## 边界

- 只对自建的 `web/origin`、`web/console` 做实验；公网站点那组只截图作证，不抓、不留内容。
- 私钥一律在 `secrets/`（`.gitignore` 整体排除，只留 README），证书产物不入库；仓库里只留模板 `ca.cnf` / `server.ext` / `rogue.cnf`。
- 实验结束跑 `launchd/` 那套收尾，或手动撤信任：`security remove-trusted-cert certs/ca.crt`。
