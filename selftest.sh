#!/bin/sh
# Самопроверка: запускает sleepmon с фейковым sysfs — реальное засыпание не требуется.
# Использование: ./selftest.sh
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
PY=python3

# --- 0) форматирование и расшифровка (без sysfs) ----------------------------
SLEEPMON_LOG="$DIR/.selftest_log.jsonl" SLEEPMON_STATE="$DIR/.selftest_state.json" \
"$PY" - "$DIR" <<'PYEOF'
import sys
sys.path.insert(0, sys.argv[1])
import sleepmonlib as lib

assert lib.fmt_duration(41799) == "11 ч 36 мин", lib.fmt_duration(41799)
assert lib.fmt_duration(54) == "54 с", lib.fmt_duration(54)
assert lib.fmt_duration(190000) == "2 д 4 ч", lib.fmt_duration(190000)
assert lib.fmt_duration(125) == "2 мин 05 с", lib.fmt_duration(125)
assert lib.period_label(7 * 86400) == "7 дней"
assert lib.period_label(12 * 3600) == "12 часов"
assert lib.plural(3, "цикл", "цикла", "циклов") == "цикла"
assert lib.explain_wakeup("PNP0C0D:00")["category"] == "крышка"
assert lib.explain_wakeup("serio0")["category"] == "клавиатура"
assert lib.explain_wakeup("PNP0C0A:00")["background"] is True
print("форматирование и расшифровка: OK")
PYEOF

# --- 1) фейковое дерево sysfs ----------------------------------------------
FAKE="$DIR/.selftest_sys"
rm -rf "$FAKE"; mkdir -p "$FAKE/class/power_supply/AC" "$FAKE/class/power_supply/BAT0" \
  "$FAKE/class/wakeup/wakeup42" "$FAKE/class/wakeup/wakeup71" \
  "$FAKE/class/wakeup/wakeup61" "$FAKE/class/wakeup/wakeup11/device" \
  "$FAKE/class/rtc/rtc0"
echo Mains    > "$FAKE/class/power_supply/AC/type"
echo 1        > "$FAKE/class/power_supply/AC/online"
echo Battery  > "$FAKE/class/power_supply/BAT0/type"
echo 87       > "$FAKE/class/power_supply/BAT0/capacity"
echo Charging > "$FAKE/class/power_supply/BAT0/status"

# клавиатура PS/2, крышка, Intel HID и USB-контроллер (device:1c -> xhci_hcd)
echo serio0       > "$FAKE/class/wakeup/wakeup42/name"
echo 5            > "$FAKE/class/wakeup/wakeup42/event_count"
echo PNP0C0D:00   > "$FAKE/class/wakeup/wakeup71/name"
echo 0            > "$FAKE/class/wakeup/wakeup71/event_count"
echo INTC1051:00  > "$FAKE/class/wakeup/wakeup61/name"
echo 1            > "$FAKE/class/wakeup/wakeup61/event_count"
echo device:1c    > "$FAKE/class/wakeup/wakeup11/name"
echo 0            > "$FAKE/class/wakeup/wakeup11/event_count"
echo 'DRIVER=xhci_hcd' > "$FAKE/class/wakeup/wakeup11/device/uevent"

# Будильник на текущее время: selftest должен увидеть таймерное пробуждение.
ALARM="$(date +%H:%M:%S)"
FAKE_RTC_PRE="$FAKE/rtc_pre"
FAKE_RTC_POST="$FAKE/rtc_post"
cat > "$FAKE_RTC_PRE" <<EOF
rtc_time	: 02:00:00
alrm_time	: $ALARM
alrm_date	: $(date +%Y-%m-%d)
alarm_IRQ	: yes
EOF
cat > "$FAKE_RTC_POST" <<EOF
rtc_time	: 02:00:01
alrm_time	: $ALARM
alrm_date	: $(date +%Y-%m-%d)
alarm_IRQ	: no
EOF

LOG="$DIR/.selftest_log.jsonl"
STATE="$DIR/.selftest_state.json"
rm -f "$LOG" "$STATE" "$LOG".*

echo "--- 1) pre (ЗУ подключено, 87%, будильник взведён)"
SLEEPMON_SYS_PREFIX="$FAKE" SLEEPMON_RTC_PROC="$FAKE_RTC_PRE" \
SLEEPMON_LOG="$LOG" SLEEPMON_STATE="$STATE" \
  "$PY" "$DIR/sleepmon" pre
sleep 1

echo "--- 2) post (без ЗУ, 84%; клавиатура, крышка, Intel HID, USB, таймер)"
echo 0            > "$FAKE/class/power_supply/AC/online"
echo 84           > "$FAKE/class/power_supply/BAT0/capacity"
echo Discharging  > "$FAKE/class/power_supply/BAT0/status"
echo 6            > "$FAKE/class/wakeup/wakeup42/event_count"
echo 1            > "$FAKE/class/wakeup/wakeup71/event_count"
echo 2            > "$FAKE/class/wakeup/wakeup61/event_count"
echo 1            > "$FAKE/class/wakeup/wakeup11/event_count"
SLEEPMON_SYS_PREFIX="$FAKE" SLEEPMON_RTC_PROC="$FAKE_RTC_POST" \
SLEEPMON_LOG="$LOG" SLEEPMON_STATE="$STATE" \
  "$PY" "$DIR/sleepmon" post

echo "--- 3) второй цикл: пробуждение клавиатурой, без будильника"
sed 's/alarm_IRQ	: yes/alarm_IRQ	: no/' "$FAKE_RTC_PRE" > "$FAKE/rtc_pre2"
cp "$FAKE/rtc_pre2" "$FAKE/rtc_post2"
echo 84 > "$FAKE/class/power_supply/BAT0/capacity"
SLEEPMON_SYS_PREFIX="$FAKE" SLEEPMON_RTC_PROC="$FAKE/rtc_pre2" \
SLEEPMON_LOG="$LOG" SLEEPMON_STATE="$STATE" \
  "$PY" "$DIR/sleepmon" pre
sleep 1
echo 8  > "$FAKE/class/wakeup/wakeup42/event_count"
echo 2  > "$FAKE/class/wakeup/wakeup11/event_count"
echo 81 > "$FAKE/class/power_supply/BAT0/capacity"
SLEEPMON_SYS_PREFIX="$FAKE" SLEEPMON_RTC_PROC="$FAKE/rtc_post2" \
SLEEPMON_LOG="$LOG" SLEEPMON_STATE="$STATE" \
  "$PY" "$DIR/sleepmon" post

echo "--- 4) show (человекочитаемое время и источники)"
SLEEPMON_LOG="$LOG" SLEEPMON_STATE="$STATE" "$PY" "$DIR/sleepmon" show

echo "--- 5) сводка по умолчанию (неделя)"
SLEEPMON_LOG="$LOG" SLEEPMON_STATE="$STATE" "$PY" "$DIR/sleepmon"

echo "--- 6) сводка за 12 часов"
SLEEPMON_LOG="$LOG" SLEEPMON_STATE="$STATE" "$PY" "$DIR/sleepmon" 12h

echo "--- 7) status (реальная система)"
"$PY" "$DIR/sleepmon" status

echo "--- 8) clear --archive -y"
SLEEPMON_LOG="$LOG" SLEEPMON_STATE="$STATE" "$PY" "$DIR/sleepmon" clear --archive -y
test -s "$LOG" && { echo "ОШИБКА: лог не очищен"; exit 1; }
ls "$LOG".* >/dev/null 2>&1 || { echo "ОШИБКА: архив не создан"; exit 1; }
test -s "$STATE" || { echo "ОШИБКА: отметка очистки не записана"; exit 1; }

echo "--- 9) сводка после очистки"
SLEEPMON_LOG="$LOG" SLEEPMON_STATE="$STATE" "$PY" "$DIR/sleepmon" 1d

echo "--- 10) проверка JSONL архива"
ARCHIVE="$(ls "$LOG".* | tail -1)"
"$PY" - "$ARCHIVE" <<'EOF'
import json, sys
count = 0
for line in open(sys.argv[1]):
    if line.strip():
        json.loads(line)
        count += 1
print(f"строк проверено: {count}")
assert count == 4, count
EOF
echo "лог — валидный JSONL"

echo
echo "SELFTEST OK"
