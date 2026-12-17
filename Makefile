.PHONY: check format lint types boundaries test migrate

check: lint types boundaries test

format: ; uv run ruff check --fix . && uv run ruff format .
lint: ; uv run ruff check . && uv run ruff format --check .
types: ; uv run mypy
boundaries: ; uv run lint-imports
test: ; uv run pytest
migrate: ; uv run alembic -n users upgrade head
