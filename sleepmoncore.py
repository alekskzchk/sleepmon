"""sleepmoncore — фазы pre/post, отчёты и очистка лога."""

import datetime
import os
import re
import sys
import time

import sleepmonlib as lib

_PERIOD_RE = re.compile(r"^(\d+)\s*([smhdw]?)$")
_PERIOD_ALIASES = {
    "day": 86400, "день": 86400, "дня": 86400, "дней": 86400,
    "week": 7 * 86400, "неделя": 7 * 86400, "неделю": 7 * 86400,
    "month": 30 * 86400, "месяц": 30 * 86400,
}
_PERIOD_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 7 * 86400}


def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _now():
    return datetime.datetime.now().astimezone()


def _dt(event):
    return lib.parse_ts(event.get("ts")) if event else None


def _kv(label, value, width=22):
    return f"  {label:<{width}}{value}"


def _alarm_matches(wake_dt, alarm_time):
    """Совпадает ли время RTC-будильника с моментом пробуждения (±5 минут)."""
    if not alarm_time:
        return False
    try:
        parts = [int(x) for x in str(alarm_time).split(":")]
        if len(parts) < 2:
            return False
        hour, minute = parts[0], parts[1]
        second = parts[2] if len(parts) > 2 else 0
        alarm = wake_dt.replace(hour=hour, minute=minute, second=second, microsecond=0)
    except (TypeError, ValueError):
        return False
    diff = abs((wake_dt - alarm).total_seconds()) % 86400
    return min(diff, 86400 - diff) <= 300


def parse_period(spec):
    """«7d», «12h», «90m», «2w», «3» (дня), «all» -> секунды или None."""
    if spec is None or str(spec).strip() == "":
        return lib.DEFAULT_PERIOD
    text = str(spec).strip().lower().replace(" ", "")
    if text in ("all", "все", "весь", "всё"):
        return None
    if text in _PERIOD_ALIASES:
        return _PERIOD_ALIASES[text]
    match = _PERIOD_RE.match(text)
    if not match:
        raise ValueError(spec)
    number, unit = match.groups()
    seconds = int(number) * _PERIOD_UNITS.get(unit or "d", 86400)
    if seconds <= 0:
        raise ValueError(spec)
    return seconds


# ------------------------------------------------------------- фазы сна

def do_pre():
    """Перед сном: время, питание/ЗУ, RTC-будильник, снимок wakeup-счётчиков."""
    event = {
        "type": "sleep",
        "ts": now_iso(),
        "epoch": time.time(),
        "power": lib.read_power(),
        "rtc": lib.read_rtc(),
        "wakeups": lib.snapshot_wakeups(),
    }
    try:
        path = lib.append_event(event)
    except OSError as exc:
        print(f"sleepmon: не удалось записать лог {lib.log_path()}: {exc}", file=sys.stderr)
        return 1
    print("sleepmon: сон зафиксирован", lib.fmt_ts(event["ts"]),
          "·", lib.fmt_power(event["power"]),
          "·", lib.fmt_rtc(event["rtc"]),
          "->", path)
    return 0


def do_post():
    """После сна: длительность, ЗУ/батарея, источник пробуждения."""
    events = lib.parse_events()

    # Берём последний SLEEP, только если после него ещё не было WAKE.
    prev = None
    for event in reversed(events):
        if event.get("type") == "wake":
            break
        if event.get("type") == "sleep":
            prev = event
            break

    if prev is None:
        print("sleepmon: предыдущее засыпание не найдено; пробуждение без длительности")

    power = lib.read_power()
    deltas = lib.wakeup_deltas(prev.get("wakeups", {})) if prev else []

    # Детект пробуждения по таймеру: RTC-будильник был взведён до сна
    # и после сна уже не взведён, либо вырос счётчик alarmtimer.
    timer_wake = None
    rtc_after = lib.read_rtc()
    rtc_before = (prev or {}).get("rtc") or {}
    alarm_time = rtc_after.get("alarm_time") or rtc_before.get("alarm_time")
    # Будильник мог быть снят systemd при пробуждении по другой причине,
    # поэтому сверяем время будильника с фактическим моментом пробуждения.
    if (rtc_before.get("alarm_armed") and rtc_after.get("alarm_armed") is False
            and _alarm_matches(datetime.datetime.now().astimezone(), alarm_time)):
        timer_wake = {
            "reason": "RTC-будильник, взведённый до сна, сработал",
            "alarm_time": alarm_time,
            "wakealarm_epoch": rtc_after.get("wakealarm_epoch"),
        }
    elif any(d.get("category") == "таймер" for d in deltas):
        timer_wake = {"reason": "счётчик таймера ядра вырос — пробуждение по таймеру"}

    duration = None
    if prev:
        if prev.get("epoch") is not None:
            try:
                duration = time.time() - float(prev["epoch"])
            except (TypeError, ValueError):
                duration = None
        if duration is None:
            start_dt = _dt(prev)
            duration = time.time() - start_dt.timestamp() if start_dt else None

    event = {
        "type": "wake",
        "ts": now_iso(),
        "epoch": time.time(),
        "power": power,
        "duration_seconds": duration,
        "sources": deltas,
        "timer_wake": timer_wake,
        "rtc": rtc_after,
    }
    before_pct = ((prev or {}).get("power") or {}).get("battery_percent")
    after_pct = power.get("battery_percent")
    if before_pct is not None and after_pct is not None:
        event["battery_delta"] = after_pct - before_pct

    try:
        path = lib.append_event(event)
    except OSError as exc:
        print(f"sleepmon: не удалось записать лог {lib.log_path()}: {exc}", file=sys.stderr)
        return 1

    parts = ["пробуждение", lib.fmt_ts(event["ts"])]
    if duration is not None:
        parts.append("спал " + lib.fmt_duration(duration))
    change = lib.fmt_battery_change((prev or {}).get("power"), power)
    if change:
        parts.append(change)
    print("sleepmon:", " · ".join(parts), "->", path)
    for line in _source_lines(event):
        print("  " + line)
    return 0


# --------------------------------------------------------- источники

def _explained_sources(event):
    """Расшифрованные источники события, без повторов, с приоритетом."""
    found = {}
    for src in event.get("sources") or []:
        info = lib.explain_wakeup(src.get("name") or src.get("wakeup") or "?")
        info["delta"] = src.get("delta")
        key = (info["category"], info["label"], info["raw"])
        if key in found:
            first = found[key].get("delta") or 0
            found[key]["delta"] = first + (info.get("delta") or 0)
        else:
            found[key] = info
    timer = _timer_source(event)
    if timer:
        found[("таймер", "таймер", "таймер")] = timer
        # Если причина — таймер, отдельные счётчики таймера только дублируют её.
        found = {k: v for k, v in found.items() if not (k[0] == "таймер" and k[2] != "таймер")}
    items = list(found.values())
    items.sort(key=lambda x: (x["background"], x["rank"]))
    return items


def _timer_source(event):
    info = event.get("timer_wake")
    if not info:
        return None
    reason = info.get("reason") or "сработал запланированный будильник"
    alarm = info.get("alarm_time")
    if alarm:
        reason += f" (будильник на {alarm})"
    return {"raw": "таймер", "category": "таймер", "label": "таймер",
            "hint": reason, "rank": 5, "background": False}


def _source_text(info):
    if info["raw"] == "таймер":
        return f"таймер — {info['hint']}"
    text = f"{info['label']} — {info['hint']} ({info['raw']})"
    if info["background"]:
        text = "фон: " + text
    return text


def _source_lines(event):
    items = _explained_sources(event)
    if not items:
        return ["источник: не определён (счётчики ядра не изменились)"]
    lines = []
    for info in items:
        if info["background"]:
            lines.append(_source_text(info))
        elif not lines:
            lines.append("источник: " + _source_text(info))
        else:
            lines.append("также: " + _source_text(info))
    return lines


def _primary_info(event):
    items = [info for info in _explained_sources(event) if not info["background"]]
    if items:
        return min(items, key=lambda x: x["rank"])
    # Только фоновые ACPI-события (батарея, разъём питания) — это не причина.
    return {"label": "не определён", "category": "неизвестно", "rank": 99,
            "background": False, "raw": "?", "hint": ""}


# ------------------------------------------------------------- отчёты

def cmd_status():
    power = lib.read_power()
    rtc = lib.read_rtc()
    print("Питание:", lib.fmt_power(power))
    if power.get("ac_source"):
        print(f"  источник ЗУ: {power['ac_source']}")
    if power.get("battery_percent") is not None:
        status = lib.AC_LABELS.get(power.get("battery_status"), power.get("battery_status"))
        print(f"  батарея: {power['battery_percent']}% ({status})")
    print("RTC-будильник:", lib.fmt_rtc(rtc))
    if rtc.get("wakealarm_epoch"):
        when = datetime.datetime.fromtimestamp(rtc["wakealarm_epoch"]).astimezone()
        print("  /sys wakealarm:", lib.fmt_datetime(when))


def cmd_show(limit=20):
    events = lib.parse_events()
    if not events:
        print("Лог пуст:", lib.log_path())
        return 0
    limit = max(1, int(limit))
    shown = events[-limit:]
    print(f"Последние {len(shown)} из {len(events)} событий · {lib.log_path()}")

    prev_sleep = None
    for event in events[:-len(shown)]:
        if event.get("type") == "sleep":
            prev_sleep = event

    for event in shown:
        ts = lib.fmt_ts(event.get("ts"))
        if event.get("type") == "sleep":
            print(f"{ts:<18}  {'ЗАСЫПАНИЕ':<12} {lib.fmt_power(event.get('power'))}"
                  f" · {lib.fmt_rtc(event.get('rtc'))}")
            prev_sleep = event
            continue

        details = []
        duration = event.get("duration_seconds")
        if duration is not None:
            details.append("спал " + lib.fmt_duration(duration))
        else:
            details.append("длительность неизвестна")
        change = lib.fmt_battery_change((prev_sleep or {}).get("power"), event.get("power"))
        if change:
            details.append(change)
        print(f"{ts:<18}  {'ПРОБУЖДЕНИЕ':<12} " + " · ".join(details))
        for line in _source_lines(event):
            print("    " + line)
        prev_sleep = None
    return 0


def cmd_summary(spec=None):
    try:
        period = parse_period(spec)
    except ValueError:
        print(f"Не понимаю период «{spec}». Примеры: 7d, 12h, 90m, 2w, 3, all",
              file=sys.stderr)
        return 2

    now = _now()
    start = now - datetime.timedelta(seconds=period) if period else None
    cleared = lib.cleared_at()
    if cleared and (start is None or cleared > start):
        start = cleared

    events = lib.parse_events()
    title = lib.period_label(period)
    if not events and not cleared:
        print("Лог пуст:", lib.log_path())
        print("События появятся после первого цикла сна/пробуждения.")
        return 0

    cycles, pending = _cycles(events)
    selected = [c for c in cycles if _in_window(c, start)]

    print(f"sleepmon {lib.VERSION} — сводка за {title}")
    if start:
        print(f"Период: {_bound(start)} — {_bound(now)}")
    elif selected:
        print(f"Период: {_bound(_dt(selected[0][0]) or _dt(selected[0][1]))} — {_bound(now)}")
    if cleared:
        print(f"Учтено с момента очистки: {lib.fmt_datetime(cleared)}")

    if not selected:
        print("\nЗа выбранный период циклов сна нет.")
        if events:
            last = max((e for e in events if _dt(e)), key=_dt, default=None)
            if last:
                print(f"Всего в логе {len(events)} событий; последняя запись: "
                      f"{lib.fmt_ts(last.get('ts'))}.")
            print("Попробуйте: sleepmon 30d")
        return 0

    _print_totals(selected)
    _print_sources(selected)
    _print_battery(selected)
    _print_days(selected, period)

    if pending is not None and _in_window((pending, None), start):
        print(f"\nСейчас: сон с {lib.fmt_ts(pending.get('ts'))} (продолжается)")
    print("\nПодробности: sleepmon show · очистка: sleepmon clear")
    return 0


def cmd_stats(spec=None):
    """Совместимость со старой командой stats."""
    return cmd_summary(spec)


def _cycles(events):
    """Спарить SLEEP -> WAKE по всему логу."""
    cycles = []
    pending = None
    for event in events:
        kind = event.get("type")
        if kind == "sleep":
            pending = event
        elif kind == "wake":
            cycles.append((pending, event))
            pending = None
    return cycles, pending


def _in_window(cycle, start):
    sleep, wake = cycle
    stamp = _dt(sleep) or _dt(wake)
    return stamp is not None and (start is None or stamp >= start)


def _bound(dt):
    if dt is None:
        return "?"
    if dt.year == _now().year:
        return dt.strftime("%d.%m %H:%M")
    return dt.strftime("%d.%m.%Y %H:%M")


def _print_totals(cycles):
    durations = [float(w["duration_seconds"]) for _, w in cycles
                 if w.get("duration_seconds") is not None]
    total = sum(durations)
    print("\nСон")
    print(_kv("Циклов:", len(cycles)))
    if durations:
        print(_kv("Всего во сне:", lib.fmt_duration(total)))
        print(_kv("Средний цикл:", lib.fmt_duration(total / len(durations))))
    else:
        print(_kv("Всего во сне:", "нет данных о длительности"))
    if cycles:
        valid = [(s, w) for s, w in cycles if w.get("duration_seconds") is not None]
        if valid:
            longest = max(valid, key=lambda c: c[1]["duration_seconds"])
            shortest = min(valid, key=lambda c: c[1]["duration_seconds"])
            print(_kv("Самый долгий:", lib.fmt_duration(longest[1]["duration_seconds"])))
            print("    " + _span(longest))
            if len(valid) > 1:
                print(_kv("Самый короткий:", lib.fmt_duration(shortest[1]["duration_seconds"])))
                print("    " + _span(shortest))
        orphan = sum(1 for s, _ in cycles if s is None)
        if orphan:
            print(_kv("Без пары SLEEP:", orphan))


def _span(cycle):
    sleep, wake = cycle
    if sleep is None:
        return lib.fmt_ts(wake.get("ts")) + " (начало неизвестно)"
    return f"{lib.fmt_ts(sleep.get('ts'))} → {lib.fmt_ts(wake.get('ts'))}"


def _print_sources(cycles):
    counts = {}
    for _, wake in cycles:
        label = _primary_info(wake)["label"]
        counts[label] = counts.get(label, 0) + 1
    total = len(cycles)
    print("\nПробуждения")
    print(_kv("Всего:", total))
    for label, number in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        percent = round(100 * number / total)
        print(f"  {label:<26}{number:>4}  ({percent:>3}%)")
    timers = sum(1 for _, wake in cycles if wake.get("timer_wake"))
    if timers:
        print(_kv("в т.ч. по таймеру:", timers))


def _print_battery(cycles):
    first = cycles[0][0] or cycles[0][1]
    last = cycles[-1][1]
    first_pct = (first.get("power") or {}).get("battery_percent")
    last_pct = (last.get("power") or {}).get("battery_percent")
    percents = []
    for sleep, wake in cycles:
        for event in (sleep, wake):
            pct = ((event or {}).get("power") or {}).get("battery_percent")
            if pct is not None:
                percents.append(pct)
    if first_pct is None and last_pct is None and not percents:
        return

    print("\nБатарея")
    if first_pct is not None and last_pct is not None:
        print(_kv("Заряд за период:", f"{first_pct}% → {last_pct}% ({last_pct - first_pct:+d}%)"))
    elif last_pct is not None:
        print(_kv("Заряд в конце:", f"{last_pct}%"))
    if percents:
        print(_kv("Минимум:", f"{min(percents)}%"))

    drop_total = 0
    hours = 0.0
    drain_cycles = 0
    for sleep, wake in cycles:
        if sleep is None:
            continue
        p1 = sleep.get("power") or {}
        p2 = wake.get("power") or {}
        a, b = p1.get("battery_percent"), p2.get("battery_percent")
        duration = wake.get("duration_seconds")
        if a is None or b is None or duration is None:
            continue
        if p1.get("ac_online") is True or p2.get("ac_online") is True:
            continue
        drop = a - b
        if drop < 0:
            continue
        drop_total += drop
        hours += float(duration) / 3600.0
        drain_cycles += 1
    if hours >= 0.1:
        print(_kv("Расход за час сна:", f"{drop_total / hours:.1f}%"))
        print(_kv("Циклов в расчёте:", drain_cycles))
    elif drain_cycles:
        print(_kv("Расход за час сна:", "мало данных"))

    ac_cycles = sum(1 for sleep, _ in cycles
                    if sleep and (sleep.get("power") or {}).get("ac_online") is True)
    print(_kv("Засыпаний на ЗУ:", f"{ac_cycles} из {len(cycles)}"))


def _print_days(cycles, period):
    if period is not None and period > 14 * 86400:
        return
    days = {}
    for sleep, wake in cycles:
        stamp = _dt(sleep) or _dt(wake)
        if stamp is None:
            continue
        record = days.setdefault(stamp.date(), {"n": 0, "sleep": 0.0, "drop": 0, "drops": 0})
        record["n"] += 1
        if wake.get("duration_seconds") is not None:
            record["sleep"] += float(wake["duration_seconds"])
        if sleep is not None:
            p1 = sleep.get("power") or {}
            p2 = wake.get("power") or {}
            a, b = p1.get("battery_percent"), p2.get("battery_percent")
            if a is not None and b is not None and a >= b and p1.get("ac_online") is not True:
                record["drop"] += a - b
                record["drops"] += 1
    if not days:
        return
    print("\nПо дням")
    for day in sorted(days):
        record = days[day]
        stamp = datetime.datetime.combine(day, datetime.time())
        word = lib.plural(record["n"], "цикл", "цикла", "циклов")
        drop = (f"-{record['drop']}%" if record["drop"] else "0%") if record["drops"] else "—"
        print(f"  {lib.fmt_day(stamp):<11} {record['n']:>2} {word:<6} "
              f"{lib.fmt_duration(record['sleep']):<11} {drop}")


# ------------------------------------------------------------- очистка

def cmd_clear(assume_yes=False, archive=False):
    path = lib.log_path()
    lines, size = lib.log_info()
    if lines == 0:
        print(f"Лог уже пуст: {path}")
        return 0
    if not os.access(path, os.W_OK):
        print(f"Недостаточно прав для записи {path}.")
        print("Запустите с правами root: sudo sleepmon clear")
        return 1

    print(f"Лог: {path}")
    print(f"Событий: {lines}, размер: {lib.fmt_size(size)}")
    if not assume_yes:
        try:
            answer = input("Очистить лог? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes", "д", "да"):
            print("Отменено.")
            return 0

    if archive:
        dest = lib.archive_log()
        if dest:
            print("Сохранена копия:", dest)

    lib.truncate_log()
    state = lib.read_state()
    state["cleared_at"] = now_iso()
    state["cleared_events"] = lines
    try:
        lib.write_state(state)
    except OSError as exc:
        print(f"Предупреждение: не удалось сохранить отметку очистки: {exc}",
              file=sys.stderr)
    print(f"Лог очищен: удалено {lines} {lib.plural(lines, 'событие', 'события', 'событий')}.")
    return 0
