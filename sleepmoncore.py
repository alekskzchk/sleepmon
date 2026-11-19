"""sleepmoncore — фазы pre (засыпание) / post (пробуждение) и отчёты."""

import datetime
import time

import sleepmonlib as lib


def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def do_pre():
    """Перед сном: время, питание/ЗУ, RTC-будильник, снимок wakeup-счётчиков."""
    event = {
        "type": "sleep",
        "ts": now_iso(),
        "power": lib.read_power(),
        "rtc": lib.read_rtc(),
        "wakeups": lib.snapshot_wakeups(),
    }
    path = lib.append_event(event)
    print("sleepmon: SLEEP logged at", event["ts"], "->", path)


def do_post():
    """После сна: длительность, ЗУ, источник пробуждения (дельта счётчиков + RTC)."""
    events = lib.parse_events()
    sleeps = [e for e in events if e.get("type") == "sleep"]
    if not sleeps:
        print("sleepmon: no previous SLEEP event found; logging wake without duration")
        prev = None
    else:
        prev = sleeps[-1]

    power = lib.read_power()
    deltas = lib.wakeup_deltas(prev.get("wakeups", {})) if prev else []

    # Детект «пробуждения по таймеру»: RTC-будильник был взведён до сна,
    # а после сна — уже не взведён (сработал).
    timer_wake = None
    rtc_after = lib.read_rtc()
    rtc_before = prev.get("rtc", {}) if prev else {}
    if rtc_before.get("alarm_armed") and rtc_after.get("alarm_armed") is False:
        timer_wake = {
            "reason": "RTC-будильник, взведённый до сна, сработал",
            "alarm_time": rtc_after.get("alarm_time") or rtc_before.get("alarm_time"),
            "wakealarm_epoch": rtc_after.get("wakealarm_epoch"),
        }
    elif any(d["name"].startswith("alarmtimer") for d in deltas):
        timer_wake = {"reason": "счётчик alarmtimer вырос — пробуждение программным таймером"}

    wake = {
        "type": "wake",
        "ts": now_iso(),
        "power": power,
        "duration_seconds": (time.time() - _parse_ts(prev["ts"])) if prev else None,
        "sources": deltas,
        "timer_wake": timer_wake,
        "rtc": rtc_after,
    }
    path = lib.append_event(wake)
    print("sleepmon: WAKE logged at", wake["ts"], "->", path)
    if deltas:
        for d in deltas:
            print(f"  source: {d['wakeup']} ({d['name']}) +{d['delta']} — {d['meaning']}")
    if timer_wake:
        print("  timer wake:", timer_wake["reason"])


def _parse_ts(ts):
    return datetime.datetime.fromisoformat(ts).timestamp()


# ------------------------------------------------------------- отчёты

def cmd_status():
    p = lib.read_power()
    r = lib.read_rtc()
    ac = "подключено" if p["ac_online"] else "НЕ подключено"
    print(f"ЗУ: {ac} (источник: {p['ac_source']})")
    if p["battery_percent"] is not None:
        print(f"Батарея: {p['battery_percent']}% ({p['battery_status']})")
    print(f"RTC-будильник: {'взведён' if r['alarm_armed'] else 'не взведён'}"
          + (f" на {r['alarm_time']}" if r["alarm_armed"] else ""))
    if r["wakealarm_epoch"]:
        print(f"/sys wakealarm: {r['wakealarm_epoch']} "
              f"({datetime.datetime.fromtimestamp(r['wakealarm_epoch'])})")


def cmd_show(limit=20):
    events = lib.parse_events()[-limit:]
    if not events:
        print("Лог пуст:", lib.log_path())
        return
    for e in events:
        ts = e.get("ts", "?")
        if e["type"] == "sleep":
            p = e.get("power", {})
            ac = "?" if p.get("ac_online") is None else (
                "ЗУ подключено" if p["ac_online"] else "от батареи")
            bat = f", батарея {p.get('battery_percent')}%" if p.get("battery_percent") is not None else ""
            armed = "будильник взведён" if e.get("rtc", {}).get("alarm_armed") else "будильник не взведён"
            print(f"{ts}  SLEEP    {ac}{bat}, {armed}")
        else:
            dur = e.get("duration_seconds")
            durs = f", спал {int(dur)} c ({dur/60:.1f} мин)" if dur else ""
            p = e.get("power", {})
            ac = "?" if p.get("ac_online") is None else (
                "ЗУ подключено" if p["ac_online"] else "от батареи")
            srcs = "; ".join(f"{d['name']} ({d['meaning']})" for d in e.get("sources", [])) or "неизвестен"
            tw = e.get("timer_wake")
            extra = f"; ТАЙМЕР: {tw['reason']}" if tw else ""
            print(f"{ts}  WAKE     {ac}{durs}; источник: {srcs}{extra}")


def cmd_stats():
    events = lib.parse_events()
    sleeps = [e for e in events if e["type"] == "sleep"]
    wakes = [e for e in events if e["type"] == "wake"]
    print(f"Циклов сна: {len(sleeps)}, пробуждений: {len(wakes)}")
    counts = {}
    for e in wakes:
        srcs = e.get("sources")
        key = "; ".join(d["meaning"] for d in srcs) if srcs else (
            "таймер" if e.get("timer_wake") else "неизвестен")
        counts[key] = counts.get(key, 0) + 1
    if counts:
        print("Источники пробуждений:")
        for k, v in sorted(counts.items(), key=lambda x: -x[1]):
            print(f"  {v:3d}x  {k}")
    by_ac = {}
    for e in wakes:
        ac = e.get("power", {}).get("ac_online")
        label = {True: "на ЗУ", False: "от батареи", None: "?"}.get(ac, "?")
        by_ac[label] = by_ac.get(label, 0) + 1
    if by_ac:
        print("Пробуждения по питанию:", ", ".join(f"{k}: {v}" for k, v in by_ac.items()))
