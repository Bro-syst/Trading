#!/usr/bin/env bash
set -euo pipefail

poetry run pytest -p no:cacheprovider --cov=app --cov-branch --cov-report=term-missing
poetry run ruff check .
poetry run mypy src/app scripts
poetry check --lock
poetry run alembic heads
