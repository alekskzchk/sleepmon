# sleepmon — логирование сна/пробуждений Linux

Утилита пишет в JSONL-лог:
- **засыпание** — время, было ли подключено ЗУ (`/sys/class/power_supply`), заряд батареи, состояние RTC-будильника, снимок wakeup-счётчиков ядра;
- **пробуждение** — время, длительность сна, состояние ЗУ, **источник пробуждения** (дельта `/sys/class/wakeup/*/event_count` + детект сработавшего RTC-будильника / программного таймера `alarmtimer`).

Только stdlib Python 3. Фоновых демонов нет: systemd сам вызывает хук `system-sleep`.

## Установка (на хосте, с правами root)

```sh
git clone https://github.com/<ваш-логин>/sleepmon.git
cd sleepmon
sudo make install      # или: sudo ./install.sh
./selftest.sh          # проверка без реального засыпания (фейковый sysfs)
sleepmon status        # текущее питание/ЗУ/RTC-будильник
```

Переменные `PREFIX`, `HOOK_DIR`, `LOG` можно переопределить:
`sudo make install PREFIX=/usr HOOK_DIR=/etc/systemd/system-sleep LOG=/var/log/sleep.jsonl`

## Проверка на реальном цикле

```sh
sudo systemctl suspend        # усыпить; затем разбудить кнопкой питания
sleepmon show                 # посмотреть цикл SLEEP -> WAKE и источник
sleepmon stats                # статистика источников пробуждений
```

## Использование

```
sleepmon pre|post     вызывается systemd-хуком (не вызывать вручную без нужды)
sleepmon simulate     смоделировать цикл сон->пробуждение
sleepmon show [N]     последние N событий
sleepmon stats        агрегированная статистика
sleepmon status       текущее питание/ЗУ/RTC-будильник
```

Переменные окружения: `SLEEPMON_LOG` (по умолчанию `/var/log/sleepmon.jsonl`), `SLEEPMON_SYS_PREFIX`, `SLEEPMON_RTC_PROC` — для тестов.

## Удаление

```sh
sudo make uninstall   # или: sudo ./uninstall.sh (спросит, удалить ли лог)
```

## Публикация на GitHub

```sh
# 1. Создайте пустой репозиторий sleepmon на github.com (без README).
# 2. Затем:
git remote add origin git@github.com:<ваш-логин>/sleepmon.git
git push -u origin main
```

## Лицензия

MIT — см. [LICENSE](LICENSE).


- Точность источника пробуждения зависит от ядра/ACPI: иногда счётчики не меняются — тогда источник «неизвестен» (см. также `journalctl -b | grep -i wake`).
- «Процесс-будильник» пробуждения по таймеру: само ядро процесс не называет; детект фиксирует сам факт таймерного пробуждения (RTC/alarmtimer). Кто взвёл будильник — смотрите `systemctl list-timers` и `journalctl`.
