#!/usr/bin/env bash
# Пятничный бэкап Антраши, пока Mac включён и пользователь вошёл в систему.
# launchd поднимает скрипт при входе и раз в 15 минут — это только страховка,
# если предыдущий процесс умер. Сам скрипт в пятницу не заканчивается на VPN
# или ошибке: раз в 5 минут проверяет сеть и снимает архив, как только VPN выключен.
# Успех за день отмечается один раз. Суббота останавливает ожидание.
#
# Отметка о успехе лежит вне Documents: фоновому заданию macOS не даёт читать эту папку.
#
#   bash scripts/pull-backup-friday.sh
#
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STATE_DIR="${HOME}/Library/Application Support/Antrasha"
STAMP_FILE="$STATE_DIR/last-db-backup-day"
LOCK_DIR="$STATE_DIR/db-backup.lock"
NOTIFIED_FILE="$STATE_DIR/backup-waiting-notified"
RETRY_SECONDS=300
TITLE="Бэкап Антраша"

export PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin:${PATH:-}"

if [[ -z "${SSH_AUTH_SOCK:-}" ]]; then
  sock="$(launchctl getenv SSH_AUTH_SOCK 2>/dev/null || true)"
  if [[ -n "$sock" ]]; then
    export SSH_AUTH_SOCK="$sock"
  fi
fi

# Печатает причину и возвращает 0, если сессия пойдёт через VPN.
vpn_reason() {
  local line iface
  line="$(scutil --nc list 2>/dev/null | grep '(Connected)' | head -1 || true)"
  if [[ -n "$line" ]]; then
    printf '%s' "$line"
    return 0
  fi
  iface="$(route -n get default 2>/dev/null | awk '/interface:/{print $2; exit}' || true)"
  case "$iface" in
    utun*|ipsec*|ppp*)
      printf 'маршрут по умолчанию через %s' "$iface"
      return 0
      ;;
  esac
  return 1
}

notify() {
  osascript -e "display notification \"$1\" with title \"$TITLE\"" || true
}

notify_once() {
  local kind="$1"
  local message="$2"
  local marker="$kind $(date +%Y-%m-%d)"
  if [[ -f "$NOTIFIED_FILE" ]] && [[ "$(cat "$NOTIFIED_FILE")" == "$marker" ]]; then
    return
  fi
  mkdir -p "$STATE_DIR"
  printf '%s\n' "$marker" > "$NOTIFIED_FILE"
  notify "$message"
}

already_done() {
  [[ -f "$STAMP_FILE" ]] && [[ "$(cat "$STAMP_FILE")" == "$(date +%Y-%m-%d)" ]]
}

acquire_lock() {
  mkdir -p "$STATE_DIR"
  if mkdir "$LOCK_DIR" 2>/dev/null; then
    printf '%s\n' "$$" > "$LOCK_DIR/pid"
    return 0
  fi
  local old_pid=""
  old_pid="$(cat "$LOCK_DIR/pid" 2>/dev/null || true)"
  if [[ -n "$old_pid" ]] && kill -0 "$old_pid" 2>/dev/null; then
    return 1
  fi
  rm -rf "$LOCK_DIR"
  mkdir "$LOCK_DIR" 2>/dev/null || return 1
  printf '%s\n' "$$" > "$LOCK_DIR/pid"
}

if [[ "$(date +%u)" != "5" ]]; then
  exit 0
fi

if already_done; then
  exit 0
fi

if ! acquire_lock; then
  exit 0
fi
cleanup() { rm -rf "$LOCK_DIR"; }
trap cleanup EXIT

wait_n=0
while [[ "$(date +%u)" == "5" ]]; do
  if already_done; then
    exit 0
  fi

  if reason="$(vpn_reason)"; then
    if (( wait_n % 12 == 0 )); then
      echo "$(date '+%Y-%m-%d %H:%M:%S') VPN включён, проверяю каждые 5 минут ($reason)"
    fi
    notify_once "vpn" "VPN включён. Архив сниму сам, как только он будет выключен."
    wait_n=$((wait_n + 1))
    sleep "$RETRY_SECONDS"
    continue
  fi
  wait_n=0

  echo "$(date '+%Y-%m-%d %H:%M:%S') старт пятничного бэкапа"
  if bash "$ROOT/scripts/pull-backup.sh"; then
    printf '%s\n' "$(date +%Y-%m-%d)" > "$STAMP_FILE"
    notify "Архив лежит в Documents/backups"
    exit 0
  else
    status=$?
    echo "$(date '+%Y-%m-%d %H:%M:%S') бэкап не удался (код ${status}), повтор через 5 минут"
    notify_once "fail" "Не удалось снять бэкап. Повторяю сам каждые 5 минут. Подробности в логе."
    sleep "$RETRY_SECONDS"
  fi
done
