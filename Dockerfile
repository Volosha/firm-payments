FROM python:3.14-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.11.18 /uv /bin/
WORKDIR /srv
ENV PATH="/srv/.venv/bin:$PATH" UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY alembic.ini ./
COPY migrations migrations
COPY app app

FROM base AS test
RUN uv sync --frozen
COPY tests tests
CMD ["pytest"]

FROM base AS api
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
