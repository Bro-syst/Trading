# syntax=docker/dockerfile:1.7

FROM python:3.12.11-slim-bookworm@sha256:519591d6871b7bc437060736b9f7456b8731f1499a57e22e6c285135ae657bf7 AS dependencies

ARG POETRY_VERSION=1.8.0
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_CREATE=1 \
    POETRY_VIRTUALENVS_IN_PROJECT=1

WORKDIR /app
RUN python -m pip install "poetry==${POETRY_VERSION}"
COPY backend/pyproject.toml backend/poetry.lock ./
RUN poetry install --only main --no-root --no-ansi

FROM python:3.12.11-slim-bookworm@sha256:519591d6871b7bc437060736b9f7456b8731f1499a57e22e6c285135ae657bf7 AS runtime

ARG OTC_IMAGE_VERSION=0.1.0
LABEL org.opencontainers.image.title="OTC Desk Backend" \
      org.opencontainers.image.version="${OTC_IMAGE_VERSION}"

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd --gid 10001 portal \
    && useradd --uid 10001 --gid portal --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin portal

WORKDIR /app
COPY --from=dependencies --chown=10001:10001 /app/.venv /app/.venv
COPY --chown=10001:10001 backend/src /app/src
COPY --chown=10001:10001 backend/scripts /app/scripts
COPY --chown=10001:10001 backend/alembic /app/alembic
COPY --chown=10001:10001 backend/alembic.ini /app/alembic.ini

USER 10001:10001
EXPOSE 8011
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8011/api/v1/health/readiness', timeout=3).read()"]

ENTRYPOINT []
CMD ["uvicorn", "--app-dir", "src", "app.main:app", "--host", "0.0.0.0", "--port", "8011", "--no-access-log"]
