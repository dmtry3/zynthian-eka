# Тонкая обёртка: сборка и установка делаются скриптами в scripts/.
.PHONY: all install uninstall test clean

all:
	./scripts/build.sh

# На Zynthian: sudo make install (собирает и ставит ссылки)
install:
	./scripts/install.sh

uninstall:
	./scripts/uninstall.sh

# Public native LV2/Worker/State tests plus retained widget/native-publisher checks.
test:
	python3 ../../tools/check-roll-engine.py

clean:
	rm -rf build build_test dist
