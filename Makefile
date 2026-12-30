# RedHarvest — convenience targets. On Windows use run.ps1 instead.
PYTHON ?= python3
VENV   ?= .venv
PY     := $(VENV)/bin/python

.PHONY: setup run collect test clean build exe-test

setup:
	$(PYTHON) -m venv $(VENV)
	$(PY) -m pip install --quiet --disable-pip-version-check -r requirements.txt

run:
	./run.sh serve

collect:
	./run.sh collect

test:
	./run.sh scripts/smoke_test.py

clean:
	rm -rf data/redharvest.db data/reports/*.json data/exports/*.json data/cache/*.json

build:
	./build.sh

exe-test:
	$(PY) scripts/exe_smoke_test.py dist/RedHarvest
