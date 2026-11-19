#!/bin/sh
# Самопроверка: запускает sleepmon с фейковым sysfs — реальное засыпание не требуется.
# Использование: ./selftest.sh
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"

# Фейковое дерево sysfs: ЗУ подключено, батарея 87%, RTC-будильник взведён до сна...
FAKE="$DIR/.selftest_sys"
rm -rf "$FAKE"; mkdir -p "$FAKE/class/power_supply/AC" "$FAKE/class/power_supply/BAT0" \
  "$FAKE/class/wakeup/wakeup42" "$FAKE/class/rtc/rtc0"
echo Mains   > "$FAKE/class/power_supply/AC/type"
echo 1       > "$FAKE/class/power_supply/AC/online"
echo Battery > "$FAKE/class/power_supply/BAT0/type"
echo 87      > "$FAKE/class/power_supply/BAT0/capacity"
echo Charging > "$FAKE/class/power_supply/BAT0/status"
echo XHC0    > "$FAKE/class/wakeup/wakeup42/name"
echo 5       > "$FAKE/class/wakeup/wakeup42/event_count"

# Фейковый /proc/driver/rtc: до сна будильник взведён, после — сработал (alarm_IRQ: no)
FAKE_RTC_PRE="$FAKE/rtc_pre"
FAKE_RTC_POST="$FAKE/rtc_post"
cat > "$FAKE_RTC_PRE" <<'EOF'
rtc_time	: 02:00:00
alrm_time	: 07:30:00
alrm_date	: 2026-11-20
alarm_IRQ	: yes
EOF
cat > "$FAKE_RTC_POST" <<'EOF'
rtc_time	: 07:30:01
alrm_time	: 07:30:00
alrm_date	: 2026-11-20
alarm_IRQ	: no
EOF

LOG="$DIR/.selftest_log.jsonl"
rm -f "$LOG"

echo "--- 1) pre (засыпание: ЗУ подключено, будильник взведён)"
SLEEPMON_SYS_PREFIX="$FAKE" SLEEPMON_RTC_PROC="$FAKE_RTC_PRE" SLEEPMON_LOG="$LOG" \
  python3 "$DIR/sleepmon" pre

echo "--- 2) имитация пробуждения: счётчик XHC0 5->7, будильник сработал"
echo 7 > "$FAKE/class/wakeup/wakeup42/event_count"
SLEEPMON_SYS_PREFIX="$FAKE" SLEEPMON_RTC_PROC="$FAKE_RTC_POST" SLEEPMON_LOG="$LOG" \
  python3 "$DIR/sleepmon" post

echo "--- 3) show"
SLEEPMON_LOG="$LOG" python3 "$DIR/sleepmon" show
echo "--- 4) stats"
SLEEPMON_LOG="$LOG" python3 "$DIR/sleepmon" stats

echo "--- 5) status (реальная система)"
python3 "$DIR/sleepmon" status

echo
echo "SELFTEST OK — лог: $LOG"
python3 - "$LOG" <<'EOF' && echo "лог — валидный JSONL"
import json, sys
for i, line in enumerate(open(sys.argv[1]), 1):
    json.loads(line)
print(f"строк проверено: {i}")
EOF
