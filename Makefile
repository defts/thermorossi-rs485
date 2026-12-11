# Every gate CI runs, runnable locally. `make` runs the fast ones; `make esphome` compiles the
# ESPHome example, downloading its toolchain the first time.

UV := uv run --locked
CXX ?= g++
BUILD := .build

.PHONY: all lint types test cpp-test esphome clean
all: lint types test cpp-test

lint:
	$(UV) ruff check
	$(UV) ruff format --check

types:
	$(UV) mypy

test:
	$(UV) coverage run -m pytest
	$(UV) coverage report

COMPONENT := esphome/components/thermorossi_rs485
ESPHOME := uvx esphome@2026.11.3

cpp-test:
	mkdir -p $(BUILD)
	$(CXX) -std=c++17 -Wall -Wextra -Wpedantic -Werror -I$(COMPONENT) esphome/tests/test_core.cpp \
		$(COMPONENT)/modbus.cpp $(COMPONENT)/stove.cpp $(COMPONENT)/module.cpp -o $(BUILD)/test_core
	$(BUILD)/test_core

# The example built outside the source tree, with throwaway secrets: a key drawn at the first
# build, so that none is in the repository.
esphome:
	mkdir -p $(BUILD)/esphome
	cp esphome/thermorossi-rs485.yaml $(BUILD)/esphome/
	ln -sfn $(CURDIR)/esphome/components $(BUILD)/esphome/components
	test -f $(BUILD)/esphome/secrets.yaml || \
		printf 'api_encryption_key: "%s"\nwifi_ssid: throwaway\nwifi_password: throwaway\n' \
		"$$(openssl rand -base64 32)" > $(BUILD)/esphome/secrets.yaml
	$(ESPHOME) compile $(BUILD)/esphome/thermorossi-rs485.yaml

clean:
	rm -rf $(BUILD) dist esphome/.esphome
