PREFIX   ?= /usr/local
HOOK_DIR ?= /usr/lib/systemd/system-sleep
LOG      ?= /var/log/sleepmon.jsonl
STATE_DIR ?= /var/lib/sleepmon

.PHONY: install uninstall test status show summary stats clear

install:
	./install.sh

uninstall:
	./uninstall.sh

test:
	./selftest.sh

status:
	./sleepmon status

show:
	./sleepmon show

summary:
	./sleepmon

stats:
	./sleepmon stats

clear:
	./sleepmon clear
