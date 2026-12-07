# The specification's section 12 commands, for a host with make and a POSIX shell.
#
# The same ten names, running the same commands, are in tasks.ps1 for Windows
# (Stage 10, approval A11 option (c)); tests/benchmarks/test_task_parity.py keeps
# the two in step. make is not installed on the Windows host this was written
# on, so running this file is UNVERIFIED until a host with make runs it.
#
# Extra arguments go in ARGS, for example: make test ARGS="-k ssrf".

ARGS ?=

.PHONY: help setup lint typecheck test test-nocrawl e2e bench run migrate package

help:
	@echo "setup         uv sync --all-extras (from the committed uv.lock)"
	@echo "lint          ruff check"
	@echo "typecheck     mypy --strict over src, scripts, tests, migrations and benchmarks"
	@echo "test          pytest (live/browser/camoufox deselected)"
	@echo "test-nocrawl  pytest -m nocrawl - the scope harness"
	@echo "e2e           pytest tests/e2e, the browser E2E included"
	@echo "bench         python -m benchmarks - the fixture-only benchmark harness"
	@echo "run           uvicorn, bound to 127.0.0.1, no reload"
	@echo "migrate       alembic upgrade head"
	@echo "package       uv build - wheel and sdist into dist/"

setup:
	uv sync --all-extras

lint:
	uv run ruff check $(ARGS) .

typecheck:
	uv run mypy --strict src scripts tests migrations benchmarks

test:
	uv run pytest $(ARGS)

test-nocrawl:
	uv run pytest -m nocrawl -v $(ARGS)

# "browser or not browser" names the browser marker, so tests/conftest.py does
# not deselect the Chromium dashboard workflow.
e2e:
	uv run pytest tests/e2e -m 'browser or not browser' -v $(ARGS)

bench:
	uv run python -m benchmarks $(ARGS)

run:
	uv run uvicorn robots_intel.interfaces.api.app:create_app --factory --host 127.0.0.1 --port 8000 $(ARGS)

migrate:
	uv run alembic upgrade head

package:
	uv build $(ARGS)
