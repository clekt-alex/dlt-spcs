# Build from the repository root: docker build -f runner/Dockerfile .
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.16 /uv /usr/local/bin/uv

ENV UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    HOME=/home/runner

# /app and everything under it stays owned by root: the runtime user cannot modify the code.
# Only HOME is writable, which is where dlt keeps its local state.
RUN useradd --uid 10001 --create-home --home-dir /home/runner --shell /usr/sbin/nologin runner

WORKDIR /app

# Dependencies first so this layer is reused when only the code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY runner/dlt_runner ./dlt_runner
COPY runner/custom ./custom

USER runner
CMD ["python", "-m", "dlt_runner"]
