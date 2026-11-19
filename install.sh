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

install -m 0755 "$DIR/sleepmon" "${PREFIX:-/usr/local}/bin/sleepmon"
install -m 0644 "$DIR/sleepmonlib.py" "$DIR/sleepmoncore.py" "${PREFIX:-/usr/local}/bin/"
install -m 0755 "$DIR/sleepmon-hook" "$HOOK_DIR/sleepmon"

touch "${LOG:-/var/log/sleepmon.jsonl}"
chmod 0644 "${LOG:-/var/log/sleepmon.jsonl}"

echo "Установлено:"
echo "  ${PREFIX:-/usr/local}/bin/sleepmon (+ sleepmonlib.py, sleepmoncore.py)"
echo "  $HOOK_DIR/sleepmon"
echo "  лог: ${LOG:-/var/log/sleepmon.jsonl}"
echo "Проверка: sleepmon simulate && sleepmon show"
