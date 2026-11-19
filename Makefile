PREFIX   ?= /usr/local
HOOK_DIR ?= /usr/lib/systemd/system-sleep
LOG      ?= /var/log/sleepmon.jsonl

.PHONY: install uninstall test status show stats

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

stats:
	./sleepmon stats
