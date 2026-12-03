"""sleepmonlib — низкоуровневые читатели sysfs/RTC, лог и форматирование.

Только стандартная библиотека Python 3. Пути можно переопределить
переменными окружения — это используется в selftest.sh.
"""

import datetime
import fcntl
import json
import os
import re
import shutil

SYS_PREFIX = os.environ.get("SLEEPMON_SYS_PREFIX", "/sys")
RTC_PROC = os.environ.get("SLEEPMON_RTC_PROC", "/proc/driver/rtc")

VERSION = "0.2.0"
DEFAULT_PERIOD = 7 * 86400  # сводка по умолчанию — неделя


def log_path():
    return os.environ.get("SLEEPMON_LOG", "/var/log/sleepmon.jsonl")


def state_path():
    return os.environ.get("SLEEPMON_STATE", "/var/lib/sleepmon/state.json")


def read_file(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


# --------------------------------------------------------------- форматирование

WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")


def plural(n, one, few, many):
    """Русская форма слова для числа n."""
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def parse_ts(ts):
    """ISO-строка события -> aware datetime (или None)."""
    try:
        dt = datetime.datetime.fromisoformat(str(ts))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt


def fmt_duration(seconds):
    """41799 -> «11 ч 36 мин», 54 -> «54 с», 190000 -> «2 д 4 ч»."""
    if seconds is None:
        return "?"
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        return "?"
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days} д {hours} ч" if hours else f"{days} д"
    if hours:
        return f"{hours} ч {minutes:02d} мин" if minutes else f"{hours} ч"
    if minutes:
        return f"{minutes} мин {secs:02d} с" if minutes < 10 and secs else f"{minutes} мин"
    return f"{secs} с"


def period_label(seconds):
    """86400*7 -> «7 дней», 3600*12 -> «12 часов»."""
    if seconds is None:
        return "весь лог"
    seconds = int(seconds)
    if seconds % 86400 == 0:
        n = seconds // 86400
        return f"{n} {plural(n, 'день', 'дня', 'дней')}"
    if seconds % 3600 == 0:
        n = seconds // 3600
        return f"{n} {plural(n, 'час', 'часа', 'часов')}"
    n = max(1, seconds // 60)
    return f"{n} {plural(n, 'минута', 'минуты', 'минут')}"


def fmt_datetime(dt, now=None):
    """«сегодня 13:30», «вчера 22:32», «пн 01.12, 13:30», «01.12.2025 13:30»."""
    if dt is None:
        return "?"
    if dt.tzinfo is None:
        dt = dt.astimezone()
    now = now or datetime.datetime.now().astimezone()
    local = dt.astimezone(now.tzinfo)
    day = local.date()
    delta_days = (now.date() - day).days
    if delta_days == 0:
        return "сегодня " + local.strftime("%H:%M")
    if delta_days == 1:
        return "вчера " + local.strftime("%H:%M")
    if 2 <= delta_days <= 6:
        return f"{WEEKDAYS[local.weekday()]} {local.strftime('%d.%m')}, {local.strftime('%H:%M')}"
    if local.year == now.year:
        return local.strftime("%d.%m.%Y %H:%M")
    return local.strftime("%d.%m.%Y %H:%M")


def fmt_ts(ts, now=None):
    dt = parse_ts(ts)
    return fmt_datetime(dt, now) if dt else str(ts or "?")


def fmt_day(dt):
    return f"{WEEKDAYS[dt.weekday()]} {dt.strftime('%d.%m')}"


def fmt_size(num):
    num = float(num)
    for unit in ("Б", "КиБ", "МиБ", "ГиБ"):
        if num < 1024 or unit == "ГиБ":
            return f"{num:.0f} {unit}" if unit == "Б" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} ГиБ"


# ------------------------------------------------------------------ питание

AC_LABELS = {
    "Charging": "заряжается",
    "Discharging": "разряжается",
    "Full": "заряжена",
    "Not charging": "не заряжается",
    "Unknown": "статус неизвестен",
}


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
        if ptype in ("Mains", "USB", "ADP"):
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
    if ac_online is None and result["battery_status"]:
        ac_online = result["battery_status"] in ("Charging", "Full")
    result["ac_online"] = ac_online
    return result


def fmt_power(power, short=False):
    """«на ЗУ, 87%», «от батареи, 32%», «заряд неизвестен»."""
    if not power:
        return "питание неизвестно"
    pct = power.get("battery_percent")
    ac = power.get("ac_online")
    if ac is True:
        return f"на ЗУ, {pct}%" if pct is not None else "на ЗУ"
    if ac is False:
        return f"от батареи, {pct}%" if pct is not None else "от батареи"
    return f"заряд {pct}%" if pct is not None else "питание неизвестно"


def fmt_battery_change(before, after):
    """«87% → 32% (-55%)» + смена ЗУ, если была."""
    if not before or not after:
        return ""
    a, b = before.get("battery_percent"), after.get("battery_percent")
    parts = []
    if a is not None and b is not None:
        if a == b:
            parts.append(f"{a}% (без изменений)")
        else:
            diff = b - a
            sign = "+" if diff > 0 else ""
            parts.append(f"{a}% → {b}% ({sign}{diff}%)")
    if before.get("ac_online") is not None and after.get("ac_online") is not None \
            and before["ac_online"] != after["ac_online"]:
        parts.append("ЗУ подключено" if after["ac_online"] else "ЗУ отключено")
    return ", ".join(parts)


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


def fmt_rtc(rtc):
    if not rtc or not rtc.get("alarm_armed"):
        return "будильник не взведён"
    when = rtc.get("alarm_time")
    return f"будильник взведён на {when}" if when else "будильник взведён"


# ------------------------------------------------------- wakeup-устройства

# (префиксы имён, категория, подпись, пояснение, приоритет)
# Чем меньше приоритет, тем вероятнее, что устройство — настоящая причина.
_WAKEUP_RULES = (
    (("PNP0C0C", "LNXPWRBN"), "кнопка", "кнопка питания",
     "нажата кнопка питания", 20),
    (("PNP0C0E",), "кнопка", "кнопка сна",
     "нажата кнопка перевода в сон", 21),
    (("PNP0C0D",), "крышка", "крышка ноутбука",
     "крышку открыли (или закрыли) — типовое пробуждение", 30),
    (("LNXVIDEO",), "крышка", "ACPI-видео (крышка)",
     "событие крышки или видеовыхода", 31),
    (("PNP0C0A",), "батарея", "батарея (фоновое событие)",
     "изменение состояния батареи; обычно сопутствует пробуждению, а не вызывает его", 80),
    (("ACPI0003",), "питание", "разъём питания",
     "подключили или отключили зарядное устройство", 85),
    (("PNP0B00", "RTC"), "таймер", "RTC-будильник",
     "сработал аппаратный будильник", 10),
    (("alarmtimer",), "таймер", "программный таймер",
     "сработал таймер ядра (systemd или приложение)", 10),
    (("PNP0C09",), "контроллер", "встроенный контроллер (EC)",
     "событие EC: клавиатура, крышка или питание", 60),
    (("INTC1051",), "клавиатура", "Intel HID (кнопки, тачпад)",
     "нажата клавиша/кнопка или событие тачпада", 40),
    (("INTC104",), "контроллер", "Intel EC/GPIO",
     "событие встроенного контроллера (клавиатура, крышка, питание)", 61),
    (("INT33A1",), "питание", "Intel Power Engine",
     "служебное событие управления питанием", 70),
    (("HPQ8002", "PNP0303", "serio", "i8042", "atkbd"), "клавиатура",
     "клавиатура PS/2", "нажата клавиша на встроенной клавиатуре", 40),
    (("PNP0F13", "psmouse"), "мышь", "тачпад/мышь PS/2",
     "движение или нажатие на тачпаде", 41),
    (("WACF",), "тачскрин", "дигитайзер Wacom",
     "прикосновение к экрану или перу", 42),
    (("HPQ6001",), "датчик", "датчик защиты HDD (HP)",
     "сработал датчик удара", 75),
    (("LNXTHERM",), "температура", "тепловой датчик",
     "событие температуры", 76),
    (("PNP0C14",), "firmware", "ACPI WMI",
     "служебное событие прошивки", 77),
    (("PNP0A08", "PNP0A03"), "шина", "PCI-шина",
     "служебное событие шины", 78),
    (("xhci", "ehci", "ohci", "usb", "dwc"), "usb", "USB-контроллер",
     "активность USB-устройства: клавиатура, мышь, донгл", 50),
)

_NET_PREFIXES = ("e1000", "r8169", "igc", "igb", "iwlwifi", "iwl", "ath",
                 "mt76", "rtw", "wlan", "wlp", "wlo", "enp", "eno", "eth",
                 "wwan", "ppp", "tun", "tap")

_PCI_RE = re.compile(r"^[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-9a-f]$")
_USB_PORT_RE = re.compile(r"^\d+-\d+(?:\.\d+)*$")
_DEVICE_RE = re.compile(r"^device:[0-9a-f]+$")


def _rule(category, label, hint, rank):
    return {"category": category, "label": label, "hint": hint,
            "rank": rank, "background": rank >= 80}


def _uevent_dict(text):
    info = {}
    for line in text.splitlines():
        if "=" in line:
            key, val = line.split("=", 1)
            info[key.strip()] = val.strip()
    return info


def _pci_uevent(raw):
    """uevent PCI-устройства: из /sys/bus/pci/devices/... или wakeup-узла."""
    base = os.path.join(SYS_PREFIX, "bus", "pci", "devices", raw)
    text = read_file(os.path.join(base, "uevent"))
    if not text:
        wdir = os.path.join(SYS_PREFIX, "class", "wakeup")
        try:
            entries = os.listdir(wdir)
        except OSError:
            entries = []
        for dev in entries:
            node = os.path.join(wdir, dev)
            if read_file(os.path.join(node, "name")) == raw:
                text = read_file(os.path.join(node, "device", "uevent"))
                break
    return _uevent_dict(text)


def _explain_pci(raw):
    info = _pci_uevent(raw)
    driver = info.get("DRIVER", "").lower()
    pci_class = info.get("PCI_CLASS", "").lower().replace("0x", "")
    if driver.startswith(("xhci", "ehci", "ohci")) or pci_class.startswith("0c03"):
        return _rule("usb", "USB-контроллер",
                     "активность USB-устройства: клавиатура, мышь, донгл", 50)
    if pci_class.startswith("0280") or driver.startswith(("iwl", "ath", "mt76", "rtw")):
        return _rule("сеть", "Wi-Fi-адаптер",
                     "сетевой пакет разбудил Wi-Fi (Wake-on-WLAN)", 45)
    if pci_class.startswith("0200") or driver.startswith(("e1000", "r8169", "igc", "igb")):
        return _rule("сеть", "сетевой адаптер",
                     "входящий пакет разбудил Ethernet (Wake-on-LAN)", 45)
    if pci_class.startswith("0403") or driver.startswith("snd"):
        return _rule("звук", "звуковая карта", "служебное событие звуковой карты", 72)
    return _rule("pci", f"PCI-устройство {raw}",
                 "устройство на шине PCI; точную причину ядро не сообщает", 65)


def _explain_wakeup_node(raw):
    """Разрешить имя вида device:1c через текущий /sys/class/wakeup."""
    wdir = os.path.join(SYS_PREFIX, "class", "wakeup")
    try:
        entries = os.listdir(wdir)
    except OSError:
        return None
    for dev in entries:
        node = os.path.join(wdir, dev)
        if read_file(os.path.join(node, "name")) != raw:
            continue
        info = _uevent_dict(read_file(os.path.join(node, "device", "uevent")))
        driver = info.get("DRIVER", "").lower()
        pci_class = info.get("PCI_CLASS", "").lower().replace("0x", "")
        if driver.startswith(("xhci", "ehci", "ohci")) or pci_class.startswith("0c03"):
            return _rule("usb", "USB-контроллер",
                         "активность USB-устройства: клавиатура, мышь, донгл", 50)
        if pci_class.startswith("0280") or driver.startswith(("iwl", "ath", "mt76", "rtw")):
            return _rule("сеть", "Wi-Fi-адаптер",
                         "сетевой пакет разбудил Wi-Fi (Wake-on-WLAN)", 45)
        if pci_class.startswith("0200"):
            return _rule("сеть", "сетевой адаптер",
                         "входящий пакет разбудил Ethernet (Wake-on-LAN)", 45)
        if driver:
            return _rule("acpi", f"ACPI-устройство ({driver})",
                         "служебное ACPI-событие", 66)
        break
    return None


def explain_wakeup(raw):
    """Расшифровать имя wakeup-устройства.

    Возвращает dict: raw, category, label, hint, rank, background.
    """
    name = str(raw or "?")
    low = name.lower()

    if name == "AC":
        return dict(raw=name, **_rule("питание", "разъём питания",
                                      "подключили или отключили зарядное устройство", 85))

    for prefixes, category, label, hint, rank in _WAKEUP_RULES:
        if any(name.startswith(p) for p in prefixes):
            return dict(raw=name, **_rule(category, label, hint, rank))

    if _USB_PORT_RE.match(name):
        product = read_file(os.path.join(SYS_PREFIX, "bus", "usb", "devices", name, "product"))
        label = f"USB-устройство {name}"
        hint = "USB-устройство на этом порту (клавиатура, мышь или донгл)"
        if product:
            label = f"USB-устройство: {product}"
        return dict(raw=name, **_rule("usb-устройство", label, hint, 46))

    if _PCI_RE.match(low):
        return dict(raw=name, **_explain_pci(low))

    if _DEVICE_RE.match(low):
        found = _explain_wakeup_node(name)
        if found:
            return dict(raw=name, **found)

    if any(low.startswith(p) for p in _NET_PREFIXES):
        return dict(raw=name, **_rule("сеть", "сетевой интерфейс",
                                      "сетевой пакет разбудил адаптер (Wake-on-LAN)", 45))

    if name.startswith(("PNP", "ACPI")):
        return dict(raw=name, **_rule("acpi", "ACPI-устройство",
                                      "служебное ACPI-событие", 66))
    if name.startswith(("INT", "LNX")):
        return dict(raw=name, **_rule("acpi", "ACPI-устройство Intel",
                                      "служебное ACPI-событие", 66))
    if low.startswith("rtc"):
        return dict(raw=name, **_rule("таймер", "RTC-будильник",
                                      "сработал аппаратный будильник", 10))
    return dict(raw=name, **_rule("устройство", f"устройство {name}",
                                  "точную причину ядро не сообщает", 90))


def friendly_name(raw):
    """Совместимость со старой версией: короткая подпись устройства."""
    return explain_wakeup(raw)["label"]


def describe_source(src):
    """Строка для события: подпись, пояснение и сырое имя."""
    info = explain_wakeup(src.get("name") or src.get("wakeup") or "?")
    text = f"{info['label']} — {info['hint']} ({info['raw']})"
    if info["background"]:
        text = "фоновое событие: " + text
    return text, info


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
    """Устройства, чей счётчик событий вырос, с расшифровкой."""
    after = snapshot_wakeups()
    deltas = []
    for dev, cnt in sorted(after.items()):
        diff = cnt - before.get(dev, cnt)
        if diff <= 0:
            continue
        raw = read_file(os.path.join(SYS_PREFIX, "class", "wakeup", dev, "name"), dev)
        info = explain_wakeup(raw)
        deltas.append({
            "delta": diff,
            "wakeup": dev,
            "name": raw,
            "meaning": info["label"],
            "category": info["category"],
            "hint": info["hint"],
            "rank": info["rank"],
            "background": info["background"],
        })
    return deltas


# ------------------------------------------------------------------- лог

def append_event(event):
    """Дописать одно JSON-событие в лог (построчно, с блокировкой)."""
    path = log_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
        fcntl.flock(f, fcntl.LOCK_UN)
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


def log_info():
    """(число строк, размер в байтах) для лога."""
    path = log_path()
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            lines = sum(1 for line in f if line.strip())
    except OSError:
        return 0, 0
    return lines, size


def archive_log():
    """Скопировать лог с меткой времени; вернуть путь копии или None."""
    path = log_path()
    if not os.path.exists(path):
        return None
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = f"{path}.{stamp}"
    shutil.copy2(path, dest)
    return dest


def truncate_log():
    path = log_path()
    with open(path, "w"):
        pass
    return path


# ---------------------------------------------------------- отметка очистки

def read_state():
    try:
        with open(state_path()) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def write_state(data):
    path = state_path()
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, mode=0o755, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o644)
    except OSError:
        pass
    return path


def cleared_at():
    value = read_state().get("cleared_at")
    return parse_ts(value) if value else None
