# Build from the repo root, because uv.lock lives there:
#   docker build -f app/Dockerfile -t platform-app:dev .

# --- Stage 1: install dependencies (needs uv) ---
FROM python:3.13-slim-bookworm AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv

# Compile to bytecode now so the container starts faster, copy files instead of
# hard-linking from the cache, and use the image's Python rather than another one.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /srv

# Only the dependency files, so this slow layer is rebuilt only when they change.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

# --- Stage 2: the image that runs (no uv, no build cache) ---
FROM python:3.13-slim-bookworm
RUN useradd --system --no-create-home --uid 10001 app

WORKDIR /srv
COPY --from=builder /srv/.venv ./.venv
# Make the code readable by the non-root user below, whatever its permissions are
# on the machine that builds the image.
COPY --chmod=755 app ./app
# The migrations, so the same image can run them (the migrate service in Compose).
COPY --chmod=755 alembic.ini ./
COPY --chmod=755 migrations ./migrations

# PYTHONUNBUFFERED sends logs out immediately, so none are lost in a crash.
ENV PATH="/srv/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

USER app
EXPOSE 8000

# 0.0.0.0 accepts connections from outside the container; 127.0.0.1 would not.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
