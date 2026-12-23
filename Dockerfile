FROM python:3.13-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never PATH=/app/.venv/bin:$PATH
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --no-cache --locked --no-dev --no-install-project
COPY src src
RUN uv sync --no-cache --locked --no-dev
# scrivibile da tutti: l'utente del container si può cambiare in compose.yaml
RUN install -d -m 777 /ambienti
ENV UV_CACHE_DIR=/ambienti/.cache

FROM base AS test
RUN uv sync --no-cache --locked
COPY tests tests
COPY dati dati
USER 1000:1000
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

FROM base AS servizio
ENV OPENLAMBDA_DATI=/dati OPENLAMBDA_AMBIENTI=/ambienti OPENLAMBDA_HOST=0.0.0.0
USER 1000:1000
CMD ["openlambda", "avvia"]
