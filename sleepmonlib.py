"""sleepmonlib — низкоуровневые читатели sysfs/RTC и работа с логом (только stdlib)."""

import json
import os

# Пути можно переопределить для тестов (selftest подставляет фейковое дерево).
SYS_PREFIX = os.environ.get("SLEEPMON_SYS_PREFIX", "/sys")
RTC_PROC = os.environ.get("SLEEPMON_RTC_PROC", "/proc/driver/rtc")


def log_path():
    return os.environ.get("SLEEPMON_LOG", "/var/log/sleepmon.jsonl")


def read_file(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


# ---------------------------------------------------------------- power supply

def read_power():
    """Состояние зарядного устройства и батареи из /sys/class/power_supply."""
    ps_dir = os.path.join(SYS_PREFIX, "class", "power_supply")
    result = {"ac_online": None, "ac_source": None,
              "battery_percent": None, "battery_status": None}
    if not os.path.isdir(ps_dir):
        return result
    ac_online = None
    for dev in sorted(os.listdir(ps_dir)):
        base = os.path.join(ps_dir, dev)
        ptype = read_file(os.path.join(base, "type"))
        if ptype == "Mains" or ptype == "USB" or ptype == "ADP":
            online = read_file(os.path.join(base, "online"), "")
            if online != "":
                val = online == "1"
                ac_online = val if ac_online is None else (ac_online or val)
                if val:
                    result["ac_source"] = dev
        elif ptype == "Battery":
            cap = read_file(os.path.join(base, "capacity"), "")
            status = read_file(os.path.join(base, "status"), "")
            if cap.isdigit():
                result["battery_percent"] = int(cap)
            if status and not result["battery_status"]:
                result["battery_status"] = status
    # запасной вариант: по статусу батареи
    if ac_online is None and result["battery_status"]:
        ac_online = result["battery_status"] in ("Charging", "Full")
    result["ac_online"] = ac_online
    return result


# ---------------------------------------------------------------------- RTC

def read_rtc():
    """Состояние аппаратного RTC-будильника (best-effort)."""
    info = {"alarm_armed": None, "alarm_time": None, "wakealarm_epoch": None}
    for line in read_file(RTC_PROC).splitlines():
        parts = line.split(":", 1)
        if len(parts) != 2:
            continue
        key, val = parts[0].strip(), parts[1].strip()
        if key == "alarm_IRQ":
            info["alarm_armed"] = val.lower() == "yes"
        elif key == "alrm_time":
            info["alarm_time"] = val
    wakealarm = read_file(os.path.join(SYS_PREFIX, "class", "rtc", "rtc0", "wakealarm"), "")
    if wakealarm.isdigit():
        info["wakealarm_epoch"] = int(wakealarm)
    return info


# ------------------------------------------------------- wakeup-устройства

# Расшифровка типовых ACPI/PCI имён устройств.
FRIENDLY = {
    "LNXVIDEO": "видео (ACPI, крышка/клавиши видео)",
    "LNXPWRBN": "кнопка питания",
    "PNP0C0C": "кнопка питания (ACPI)",
    "PNP0C0D": "крышка (lid)",
    "PNP0C0E": "кнопка сна",
    "PNP0C0A": "батарея",
    "ACPI0003": "разъём питания (AC plug)",
    "AC": "разъём питания (AC)",
    "PNP0B00": "CMOS RTC",
    "PNP0C09": "EC (embedded controller)",
    "alarmtimer": "программный таймер ядра (будильник процессов)",
    "serio": "PS/2-порт (клавиатура/тачпад)",
    "HPQ6001": "датчик HP (HDD protection)",
    "WACF": "Wacom-дигитайзер",
}


def friendly_name(raw):
    base = raw.split(":")[0].split(".")[0]
    for prefix, label in FRIENDLY.items():
        if base.startswith(prefix):
            return label
    if base.count(".") == 3 or (base[0:4].isdigit() and ":" in raw):
        return "PCI-устройство (" + raw + ")"
    return raw


def snapshot_wakeups():
    """{имя устройства: event_count} — снимок счётчиков пробуждений."""
    wdir = os.path.join(SYS_PREFIX, "class", "wakeup")
    snap = {}
    if not os.path.isdir(wdir):
        return snap
    for dev in os.listdir(wdir):
        cnt = read_file(os.path.join(wdir, dev, "event_count"), "")
        if cnt.isdigit():
            snap[dev] = int(cnt)
    return snap


def wakeup_deltas(before):
    """Список устройств, чей счётчик событий вырос: [(delta, name, friendly)]."""
    after = snapshot_wakeups()
    deltas = []
    for dev, cnt in sorted(after.items()):
        diff = cnt - before.get(dev, cnt)
        if diff > 0:
            raw = read_file(os.path.join(SYS_PREFIX, "class", "wakeup", dev, "name"), dev)
            deltas.append({"delta": diff, "wakeup": dev, "name": raw,
                           "meaning": friendly_name(raw)})
    return deltas


# ------------------------------------------------------------------- лог

def append_event(event):
    """Дописать одно JSON-событие в лог (построчно)."""
    path = log_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    return path


def parse_events(path=None):
    """Прочитать лог; повреждённые строки пропускаются."""
    path = path or log_path()
    events = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        pass
    return events
