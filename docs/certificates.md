# 证书这一套

三个角色，别混：

| 角色 | 证书（可公开） | 私钥（`secrets/`，不入库） | 干什么 |
|---|---|---|---|
| 根 CA（受信） | `certs/ca.crt` | `secrets/ca.key` | 给服务器证书盖章；演示"加密链路里也能被改" |
| 根 CA（不受信） | `certs/rogue-ca.crt` | `secrets/rogue-ca.key` | 演"证书不认识 → 浏览器红页面"，从不安装 |
| 服务器证书 | `certs/server.crt` | `secrets/server.key` | 它才是浏览器实际看到的那张 |

**私钥永远不装、不外传、不入库。**拿到 `ca.key` 就能给任意域名伪造一张"你的机器完全信任"的证书——这也是"装上这张 CA"的全部风险来源。

## 仓库里留什么

- 入库：`certs/ca.cnf`、`certs/server.ext`、`certs/rogue.cnf`（模板，无密钥）+ `secrets/README.md`
- 不入库：`certs/*.crt`、`certs/*.cer`、`certs/*.csr`、`certs/macos-roots.pem`、以及 **`secrets/` 下除 README 以外的一切**

## 生成（模板在 certs/，私钥输出到 secrets/）

```bash
cd certs

# 1. 受信根 CA，10 年
openssl req -x509 -newkey rsa:4096 -nodes -sha256 -days 3650 \
  -keyout ../secrets/ca.key -out ca.crt -config ca.cnf
openssl x509 -in ca.crt -outform der -out ca.cer        # 双击安装用的 DER 版

# 2. 服务器证书，397 天（浏览器上限 398）
openssl req -new -newkey rsa:2048 -nodes -sha256 \
  -keyout ../secrets/server.key -out server.csr -subj "/CN=192.168.1.100/O=Doubao Lab"
openssl x509 -req -in server.csr -CA ca.crt -CAkey ../secrets/ca.key -CAcreateserial \
  -days 397 -sha256 -extfile server.ext -out server.crt

# 3. 不受信 CA，30 天
openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 30 \
  -keyout ../secrets/rogue-ca.key -out rogue-ca.crt -config rogue.cnf

chmod 700 ../secrets && chmod 600 ../secrets/*.key
```

`server.ext` 里的 SAN 决定"这张证书能为哪些名字作证"，当前是
`localhost`、`doubao.lab`、`*.doubao.lab`、`127.0.0.1`、`192.168.1.100`。

## 装在 macOS，不是装在浏览器

macOS 上的 Chrome / Vivaldi / Edge / Safari 都用**系统钥匙串**判信任，Chromium 在 macOS 上没有独立证书库——所以在 Vivaldi 里既没入口也没意义。
只有 Firefox 有自家存储，才需要单独导入（设置 → 隐私与安全 → 证书 → 查看证书 → 证书颁发机构）。

三种装法：

```bash
# 1. 图形界面
open ca.cer        # → 钥匙串访问 → 选「登录」→ 添加 → 在该证书上设「始终信任」

# 2. 只对本用户生效（不弹 sudo）
security add-trusted-cert -r trustRoot -k ~/Library/Keychains/login.keychain-db certs/ca.crt

# 3. 全系统生效（要管理员密码）
sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain certs/ca.crt
```

反面例子值得记住：只把证书"添加"进钥匙串、没有设成"始终信任"，验证仍然是 `CSSMERR_TP_NOT_TRUSTED`，浏览器照样报错。**信任标记和证书本体是两件事。**

## 验证

```bash
security verify-cert -c certs/server.crt
#   装之前：CSSMERR_TP_NOT_TRUSTED
#   装之后：certificate verification successful

curl -sI https://192.168.1.100:8444/ --cacert certs/ca.crt | head -1

# 系统里现在有哪些"被显式信任"的证书（自己装的、安装程序塞的都会在这）
security dump-trust-settings | grep '^Cert'
```

## 撤销

```bash
security remove-trusted-cert certs/ca.crt
security delete-certificate -c "Doubao Local Lab CA" ~/Library/Keychains/login.keychain-db
```

`remove-trusted-cert` 只撤信任标记，证书本体还在；两者都做才算干净。

## IP 变了怎么办

CA 不用重装，只重签服务器证书：

```bash
cd certs
# 改 server.ext 里的 IP.2
openssl req -new -newkey rsa:2048 -nodes -sha256 \
  -keyout ../secrets/server.key -out server.csr -subj "/CN=<新IP>/O=Doubao Lab"
openssl x509 -req -in server.csr -CA ca.crt -CAkey ../secrets/ca.key -CAcreateserial \
  -days 397 -sha256 -extfile server.ext -out server.crt
```

## 演示"证书不对"怎么做最干净

不要新开代理、不要改系统代理。直接把 **8445 自己的证书换成 rogue 签的那张**：

```bash
python3 src/https_proxy.py --port 8445 --origin http://127.0.0.1:8090 --inject \
  --cert secrets/hosts-rogue-ca/192.168.1.100.crt \
  --key  secrets/hosts-rogue-ca/192.168.1.100.key
```

- 刷新 → `NET::ERR_CERT_AUTHORITY_INVALID`
- 点「继续前往」→ 页面进来了，但**内容仍是改过的**（`--inject` 一直有效）
- 换回 `certs/server.crt` + `secrets/server.key` → 绿锁

rogue 那张叶子证书可以自己现签，不必依赖缓存：`--ca-name rogue-ca` 会去找
`certs/rogue-ca.crt` + `secrets/rogue-ca.key`，现签结果落到 `secrets/hosts-rogue-ca/`。

```bash
python3 src/mitm_proxy.py --port 8991 --ca-name rogue-ca &
curl -sk https://192.168.1.100:8991/ -o /dev/null    # 触发签发
```

## 一个已知坑

`mitm_proxy.py` 校验上游用的根证书包，不能直接用 Python 自带的 `/private/etc/ssl/cert.pem`（太旧，`example.com` 用的 SSL.com 根不在里面）。
它启动时会用 `security find-certificate -a -p /System/Library/Keychains/SystemRootCertificates.keychain` 导出到 `certs/macos-roots.pem`，再把本地 `certs/ca.crt` 追加进去。
