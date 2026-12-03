#!/bin/sh
# Установка sleepmon: sleepmon -> $PREFIX/bin, хук -> system-sleep.
# Запускать с правами root из обычного терминала хоста: sudo ./install.sh
set -e

if [ "$(id -u)" -ne 0 ]; then
    echo "Ошибка: запустите с правами root: sudo ./install.sh" >&2
    exit 1
fi

DIR="$(cd "$(dirname "$0")" && pwd)"

# проверка окружения
command -v python3 >/dev/null || { echo "Ошибка: python3 не найден" >&2; exit 1; }
if [ ! -d /run/systemd/system ]; then
    echo "Предупреждение: systemd не обнаружен; хук system-sleep может не работать." >&2
fi

# каталог хуков: обычно /usr/lib/systemd/system-sleep, иногда /etc/systemd/system-sleep
HOOK_DIR="${HOOK_DIR:-/usr/lib/systemd/system-sleep}"
[ -d "$(dirname "$HOOK_DIR")" ] || HOOK_DIR=/etc/systemd/system-sleep
mkdir -p "$HOOK_DIR"

PREFIX="${PREFIX:-/usr/local}"
install -d -m 0755 "$PREFIX/bin"
install -d -m 0755 "${STATE_DIR:-/var/lib/sleepmon}"
install -m 0755 "$DIR/sleepmon" "$PREFIX/bin/sleepmon"
install -m 0644 "$DIR/sleepmonlib.py" "$DIR/sleepmoncore.py" "$PREFIX/bin/"
install -m 0755 "$DIR/sleepmon-hook" "$HOOK_DIR/sleepmon"

touch "${LOG:-/var/log/sleepmon.jsonl}"
chmod 0644 "${LOG:-/var/log/sleepmon.jsonl}"

echo "Установлено:"
echo "  $PREFIX/bin/sleepmon (+ sleepmonlib.py, sleepmoncore.py)"
echo "  $HOOK_DIR/sleepmon"
echo "  лог: ${LOG:-/var/log/sleepmon.jsonl}"
echo "  отметка очистки: ${STATE_DIR:-/var/lib/sleepmon}/state.json"
echo "Проверка: sleepmon simulate && sleepmon"
