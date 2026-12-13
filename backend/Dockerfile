FROM python:3.12-slim AS build
WORKDIR /app
ENV UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.11.15 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

FROM python:3.12-slim AS runtime
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/home/vector \
    HAYSTACK_TELEMETRY_ENABLED=False
WORKDIR /app
RUN groupadd --gid 10001 vector \
    && useradd --uid 10001 --gid 10001 --create-home --home-dir /home/vector vector \
    && mkdir -p /var/lib/vector/originals /home/vector/.haystack \
    && chown -R 10001:10001 /var/lib/vector /home/vector
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY alembic ./alembic
COPY skills ./skills
USER 10001:10001
EXPOSE 8000
CMD ["vector-api"]
