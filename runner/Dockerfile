# Build from the repository root: docker build -f runner/Dockerfile .
# Tag and digest: the digest is the multi-arch index, the tag is for humans.
FROM python:3.14-slim@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e

COPY --from=ghcr.io/astral-sh/uv:0.13.16@sha256:492bbd8e3e2c99944a4c1d7b27710e89394d969552b744997797029223094c09 /uv /usr/local/bin/uv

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

# Logged at the start of every run, since the tasks normally use a moving tag.
ARG GIT_SHA=unknown
ENV DLT_RUNNER_GIT_SHA=$GIT_SHA

USER runner
CMD ["python", "-m", "dlt_runner"]
