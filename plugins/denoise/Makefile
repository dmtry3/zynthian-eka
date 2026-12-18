# Тонкая обёртка: сборка, установка и тесты делаются скриптами в scripts/.
.PHONY: all install uninstall test clean

all:
	./scripts/build.sh

install:
	./scripts/install.sh

uninstall:
	./scripts/uninstall.sh

test:
	./scripts/test.sh

clean:
	rm -rf build build_test dist
