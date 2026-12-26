# launchd/ · 到期收尾任务

一个**一次性**定时任务：原定 2026-12-28 21:00 跑一次，关掉八个演示端口的监听进程、撤销并删除根证书、右上角弹通知，然后把自己 disable（不删除）。

**当前状态：已于 2026-12-25 手动提前执行完，任务已 `disabled`。**要重玩再重新武装即可（见下）。

## 为什么执行体不在仓库里

macOS 的 TCC 会拦 launchd 拉起的 `/bin/bash` 读 `~/Documents`，脚本放仓库里会直接 `exit 126: Operation not permitted`。
所以**真正被执行的那份**在：

```
~/Library/Application Support/doubao-mitm-demo/
├── cleanup.sh                              # 执行体（仓库里的是只读副本）
├── ca.crt / server.crt                     # 撤信任要用的证书副本（只有公钥）
├── com.doubao.mitm-demo.cleanup.plist      # 源文件（实际加载的是 ~/Library/LaunchAgents/ 那份）
├── cleanup.log                             # 每次运行的详细日志
└── launchd.out.log / launchd.err.log       # launchd 自己的 stdout/stderr
```

改完仓库副本要同步过去：

```bash
D="$HOME/Library/Application Support/doubao-mitm-demo"
cp launchd/cleanup.sh launchd/com.doubao.mitm-demo.cleanup.plist "$D/"
chmod +x "$D/cleanup.sh"
```

## 结构

- 触发：`RunAtLoad`（每次登录跑一次，脚本有到期闸门，没到时间立刻退出）+ `StartCalendarInterval`（12/28 21:00）
- `StartCalendarInterval` **不支持 Year**，所以这条规则每年 12/28 都会命中 —— 这正是跑完必须 `disable` 自己的原因
- 睡眠中错过时间点：唤醒后补跑；整机断电错过：下次登录由 `RunAtLoad` + 闸门补跑
- 脚本内 `DEADLINE` 与 plist 的日历时间同值；2026-12-25 为手动提前收尾，`DEADLINE` 已被改成当天
- 端口清单 `8080 8081 8090 8443 8444 8445 8990 8991`，`PORTS_ALL=8`

## 常用操作

```bash
L="gui/$(id -u)/com.doubao.mitm-demo.cleanup"

launchctl print "$L"                      # 看状态（runs / last exit code / 日历触发器）
launchctl bootout "$L"                    # 立刻卸载
launchctl bootout "$L"; launchctl disable "$L"   # 卸载并禁用，重新登录也不会加载
launchctl enable "$L"; launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/com.doubao.mitm-demo.cleanup.plist  # 重新武装

# 手动干跑 / 立即收尾
bash "$HOME/Library/Application Support/doubao-mitm-demo/cleanup.sh" --dry-run
bash "$HOME/Library/Application Support/doubao-mitm-demo/cleanup.sh"
```

参数：`--dry-run`（只看不动、不禁用自己）、`--no-disable`（做完不禁用）、`--keep-ca`（只关端口，留证书信任）。

## 安全边界

- 关端口只认 `lsof -ti tcp:PORT -sTCP:LISTEN`，且命令行必须匹配 `mitm-inject-demo` / `http.server` / `proxy.py` / `https_proxy.py`。
  裸 `lsof -ti :PORT` 会把"连到该端口的出站连接"也算进来，实测把 FlClash 的 pid 列成待杀进程过。
- 钥匙串操作都套了超时看门狗（`tmo`），万一弹授权框也不会让任务永远挂着。**不能用 `perl -e 'alarm shift; exec @ARGV'`**：alarm 不跨 exec 存活，等于没有超时。
- 通知优先走 `/opt/homebrew/bin/terminal-notifier`（绝对路径，因为 launchd 的 PATH 只有 `/usr/bin:/bin:/usr/sbin:/sbin`），失败回退 `osascript display notification`。
