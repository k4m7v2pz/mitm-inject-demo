# secrets/

本地私钥专用目录，**整体不入库**（根 `.gitignore`：`/secrets/*` + `!/secrets/README.md`）。
这个 README 是唯一随仓库走的文件：clone 下来就知道私钥该放哪、怎么生成，目录本身靠它保留。

## 放什么

```
secrets/
├── ca.key              受信根 CA 的私钥（拿到它 = 能给任意域名伪造合法证书）
├── ca.srl              签发流水号
├── rogue-ca.key        不受信 CA 的私钥（只用于演示红页面）
├── rogue-ca.srl
├── server.key          服务器证书私钥（8443 / 8444 用它起 TLS）
├── hosts/              mitm_proxy 现签的叶子证书缓存（含私钥）
└── hosts-rogue-ca/     --ca-name rogue-ca 时的现签缓存
```

文件名就是调用的名字：`mitm_proxy.py --ca-name rogue-ca` 会去找 `certs/rogue-ca.crt` + `secrets/rogue-ca.key`，把现签结果落到 `secrets/hosts-rogue-ca/`。

## 与 certs/ 的分工

- **`certs/`**：可公开的东西 —— 模板（`ca.cnf` / `server.ext` / `rogue.cnf`）、证书本体（`.crt` / `.cer`）。
- **`secrets/`**：私钥与现签缓存。**任何 `.key` 都不该出现在 `certs/` 里**，也不该出现在 `git status` 里。

## 怎么生成

见 `docs/certificates.md`。所有 `openssl -keyout` 都输出到本目录。

## 权限与备份

```bash
chmod 700 secrets && chmod 600 secrets/*.key
```

- 值不许写进代码、README 正文、截图，也别贴进聊天记录。
- `ca.key` 丢了不影响已装好的机器（信任的是 `ca.crt`），但要重签服务器证书就得重新生成一套 CA 并在钥匙串里换掉旧的。
- 备份拷到离线介质即可，**不要**把它塞回仓库。

## 为什么不本地加密

威胁模型是"仓库被误推或公开"，不是"磁盘被攻破"。排除出版本控制就能挡住前者；本地再套一层加密只会逼人把主口令写到别的地方。
