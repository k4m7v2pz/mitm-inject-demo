#!/bin/bash
# ============================================================================
# MITM 注入实验 · 到期收尾任务（launchd LaunchAgent 调用）
# ============================================================================
# 必须放在 ~/Library/Application Support/doubao-mitm-demo/ 这类非 TCC 保护目录：
# launchd 拉起的 /bin/bash 读不了 ~/Documents（沙盒外 TCC 保护），
# 放 Documents 里会直接 exit 126 "Operation not permitted"。
#
# 做的事：
#   1. 关掉 8080 / 8081 / 8443 / 8444 上的演示进程（只认这几个脚本，不误杀别人）
#   2. 从登录钥匙串撤销 "Doubao Local Lab CA" 的信任并删掉证书
#   3. 右上角弹通知报告成功/失败
#   4. 把自己 bootout + disable（只禁用不删除，plist 留在 ~/Library/LaunchAgents）
#
# 参数：
#   --dry-run     只检查 + 发通知，不动服务和证书，也不禁用自己
#   --no-disable  做完但不禁用自己（调试用）
#   --keep-ca     只关端口，保留证书信任
# ============================================================================
set -uo pipefail

SELF_DIR="$(cd "$(dirname "$0")" && pwd)"
LOG="${SELF_DIR}/cleanup.log"
LABEL="com.doubao.mitm-demo.cleanup"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
CA_CRT="${SELF_DIR}/ca.crt"
LEAF_CRT="${SELF_DIR}/server.crt"
CA_CN="Doubao Local Lab CA"
DEADLINE="2026-12-28 21:00:00"

DRY=0; DISABLE=1; KEEP_CA=0
for a in "$@"; do
  case "$a" in
    --dry-run)    DRY=1; DISABLE=0 ;;
    --no-disable) DISABLE=0 ;;
    --keep-ca)    KEEP_CA=1 ;;
  esac
done

say() { printf '%s  %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >>"${LOG}"; }

# 带超时执行：钥匙串万一弹授权框，不能让任务永远挂着。
# 注意不能用 perl 的 alarm（exec 之后定时器就没了），要后台看门狗。
tmo() {
  local secs="$1"; shift
  "$@" &
  local pid=$!
  ( sleep "${secs}"; kill -9 "${pid}" 2>/dev/null ) &
  local wd=$!
  wait "${pid}" 2>/dev/null
  local rc=$?
  kill "${wd}" 2>/dev/null
  return "${rc}"
}

# ---------- 0. 到期闸门 ----------
# plist 同时设了 RunAtLoad（每次登录跑一次）和 StartCalendarInterval（12/28 21:00）。
# 登录那次靠这个闸门立刻退出；过了 DEADLINE 才真动手，
# 这样即使 12/28 那个时刻机器关着、错过日历事件，下次登录也会补上。
if [ "${DRY}" = 0 ]; then
  NOW="$(date +%s)"
  DL="$(date -j -f "%Y-%m-%d %H:%M:%S" "${DEADLINE}" +%s 2>/dev/null)"
  if [ -n "${DL}" ] && [ "${NOW}" -lt "${DL}" ]; then
    say "gate: 还没到 ${DEADLINE}，本次什么也不做"
    exit 0
  fi
fi

FAIL=0
DETAIL=()
PORTS_OK=0
PORTS_ALL=8

# ---------- 1. 关端口 ----------
# 只认 LISTEN 状态的监听进程，且命令行必须属于本演示。
# 用 lsof -ti :port 会把「连到该端口的出站连接」也列进来（FlClash 曾因
# 一条碰巧用 8443 的出站连接被列成待杀进程），必须收紧。
for p in 8080 8081 8443 8444 8445 8090 8990 8991; do
  raw="$(lsof -ti tcp:"${p}" -sTCP:LISTEN 2>/dev/null)"
  pids=""
  for pid in ${raw}; do
    cmd="$(ps -o command= -p "${pid}" 2>/dev/null)"
    case "${cmd}" in
      *mitm-inject-demo*|*http.server*|*https_proxy.py*|*proxy.py*)
        pids="${pids} ${pid}" ;;
      *)
        DETAIL+=("${p} 被别的程序占着(pid ${pid})，跳过")
        say "port ${p}: skip pid ${pid} ($(printf '%s' "${cmd}" | cut -c1-60))" ;;
    esac
  done
  pids="${pids# }"

  if [ -z "${pids}" ]; then
    PORTS_OK=$((PORTS_OK+1))
    DETAIL+=("${p} 无需处理")
    say "port ${p}: no demo listener"
    continue
  fi
  if [ "${DRY}" = 1 ]; then
    PORTS_OK=$((PORTS_OK+1))
    DETAIL+=("${p} 有进程(未动)")
    say "port ${p}: pid ${pids//$'\n'/ } (dry-run, kept)"
    continue
  fi
  if kill ${pids} 2>/dev/null; then
    sleep 0.4
    if lsof -ti tcp:"${p}" -sTCP:LISTEN >/dev/null 2>&1; then
      kill -9 $(lsof -ti tcp:"${p}" -sTCP:LISTEN) 2>/dev/null
    fi
    if lsof -ti tcp:"${p}" -sTCP:LISTEN >/dev/null 2>&1; then
      FAIL=1; DETAIL+=("${p} 关不掉"); say "port ${p}: still alive"
    else
      PORTS_OK=$((PORTS_OK+1)); DETAIL+=("${p} 已关"); say "port ${p}: killed ${pids}"
    fi
  else
    FAIL=1; DETAIL+=("${p} 关闭失败"); say "port ${p}: kill failed"
  fi
done

# ---------- 2. 撤销证书信任 ----------
CA_SUM=""
if [ "${KEEP_CA}" = 1 ]; then
  CA_SUM="证书按 --keep-ca 保留"
  DETAIL+=("证书保留")
  say "ca: kept by flag"
elif [ "${DRY}" = 1 ]; then
  if security find-certificate -c "${CA_CN}" >/dev/null 2>&1; then
    CA_SUM="根证书仍在钥匙串(未动)"
  else
    CA_SUM="根证书已不在钥匙串"
  fi
  say "ca: dry-run, present=$(security find-certificate -c "${CA_CN}" >/dev/null 2>&1 && echo yes || echo no)"
else
  [ -f "${CA_CRT}" ] && tmo 15 security remove-trusted-cert "${CA_CRT}" >/dev/null 2>&1 \
    && say "ca: remove-trusted-cert ok"
  if security find-certificate -c "${CA_CN}" >/dev/null 2>&1; then
    tmo 20 security delete-certificate -c "${CA_CN}" ~/Library/Keychains/login.keychain-db >/dev/null 2>&1 \
      || tmo 20 security delete-certificate -c "${CA_CN}" >/dev/null 2>&1
  fi
  if security find-certificate -c "${CA_CN}" >/dev/null 2>&1; then
    FAIL=1; CA_SUM="根证书还在，需手动删"; DETAIL+=("证书没删掉"); say "ca: still present"
  else
    CA_SUM="根证书已撤信"; DETAIL+=("证书已移除"); say "ca: gone"
  fi
  if [ -f "${LEAF_CRT}" ] && security verify-cert -c "${LEAF_CRT}" 2>&1 | grep -q "verification successful"; then
    FAIL=1; DETAIL+=("服务器证书仍受信"); say "ca: server.crt STILL trusted"
  else
    say "ca: server.crt no longer trusted"
  fi
fi

# ---------- 3. 通知 ----------
if [ "${FAIL}" = 1 ]; then
  TITLE="❌ MITM 实验收尾有失败项"
  SUB="有东西没清干净，需要看一眼"
else
  TITLE="✅ MITM 实验收尾完成"
  SUB=$([ "${DRY}" = 1 ] && echo "dry-run：只看没动手" || echo "端口已关、证书已撤信")
fi
# 通知正文只放一句摘要，细节都在 cleanup.log，避免被系统截断
if [ "${DRY}" = 1 ]; then
  MSG="端口 ${PORTS_OK}/${PORTS_ALL} 有演示进程（未动）；${CA_SUM}"
else
  MSG="端口 ${PORTS_OK}/${PORTS_ALL} 已释放；${CA_SUM}"
fi
[ "${FAIL}" = 1 ] && MSG="${MSG}（详见 cleanup.log）"

NOTIFIED=0
if [ -x /opt/homebrew/bin/terminal-notifier ]; then
  /opt/homebrew/bin/terminal-notifier -title "${TITLE}" -subtitle "${SUB}" \
      -message "${MSG}" -sound Glass -group "${LABEL}" >/dev/null 2>&1 && NOTIFIED=1
  say "notify: terminal-notifier ok=${NOTIFIED}"
fi
if [ "${NOTIFIED}" = 0 ]; then
  osascript -e "display notification \"${MSG}\" with title \"${TITLE}\" subtitle \"${SUB}\" sound name \"Glass\"" >/dev/null 2>&1 \
    && { NOTIFIED=1; say "notify: osascript ok"; } || { say "notify: 两条通道都失败"; FAIL=1; }
fi

# ---------- 4. 自我禁用（不删除） ----------
if [ "${DISABLE}" = 1 ]; then
  say "self: disabling ${LABEL}"
  launchctl bootout "gui/$(id -u)/${LABEL}" >/dev/null 2>&1
  /usr/libexec/PlistBuddy -c "Delete :Disabled" "${PLIST}" >/dev/null 2>&1
  /usr/libexec/PlistBuddy -c "Add :Disabled bool true" "${PLIST}" >/dev/null 2>&1
  launchctl disable "gui/$(id -u)/${LABEL}" >/dev/null 2>&1
  say "self: disabled（plist 保留在 ${PLIST}）"
fi

say "done (fail=${FAIL})"
exit "${FAIL}"
