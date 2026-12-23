FROM python:3.13-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never PATH=/app/.venv/bin:$PATH
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --no-cache --locked --no-dev --no-install-project
COPY src src
RUN uv sync --no-cache --locked --no-dev
# writable by anyone: the container user can be changed in compose.yaml
RUN install -d -m 777 /environments
ENV UV_CACHE_DIR=/environments/.cache

FROM base AS test
RUN uv sync --no-cache --locked
COPY tests tests
COPY data data
USER 1000:1000
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

FROM base AS service
ENV OPENLAMBDA_DATA=/data OPENLAMBDA_ENVIRONMENTS=/environments OPENLAMBDA_HOST=0.0.0.0
USER 1000:1000
CMD ["openlambda", "serve"]
