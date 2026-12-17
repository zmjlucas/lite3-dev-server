PYTHON ?= python3

.PHONY: help studio check syntax syntax-device test sdk-check

help:
	@echo "make studio        Build and start Lite3 Studio for local development"
	@echo "make check         Run syntax checks and offline tests"
	@echo "make test          Run the local unit tests"
	@echo "make sdk-check     Build and validate the installed SDK (install .[dev] first)"

studio:
	$(PYTHON) scripts/run_desktop.py

check: syntax test

syntax:
	$(PYTHON) -B scripts/check.py --syntax-only --shell

# Python 3.13+ no longer documents support for the Python 3.6 grammar.
# CI runs this check with Python 3.8.
syntax-device:
	$(PYTHON) -B scripts/check.py --device-syntax

test:
	$(PYTHON) -B scripts/test_core.py

sdk-check:
	$(PYTHON) -B scripts/check_distribution.py
