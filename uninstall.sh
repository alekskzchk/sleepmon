#!/bin/sh
# Удаление sleepmon. Запускать с правами root: sudo ./uninstall.sh
set -e

if [ "$(id -u)" -ne 0 ]; then
    echo "Ошибка: запустите с правами root: sudo ./uninstall.sh" >&2
    exit 1
fi

PREFIX="${PREFIX:-/usr/local}"
LOG="${LOG:-/var/log/sleepmon.jsonl}"

rm -f "$PREFIX/bin/sleepmon" "$PREFIX/bin/sleepmonlib.py" "$PREFIX/bin/sleepmoncore.py"
rm -f /usr/lib/systemd/system-sleep/sleepmon /etc/systemd/system-sleep/sleepmon

if [ -f "$LOG" ]; then
    echo "Лог $LOG сохранён. Удалить? [y/N]"
    read -r answer
    case "$answer" in
        y|Y) rm -f "$LOG" && echo "Лог удалён." ;;
        *)   echo "Лог оставлен: $LOG" ;;
    esac
fi

echo "sleepmon удалён."
