FROM python:3.13-slim AS monaco
ADD --checksum=sha256:253af1cef64c21ada6743ab7b6786116fa00e30a0a42107f860e7a745d0ebfde \
    https://registry.npmjs.org/monaco-editor/-/monaco-editor-0.58.0.tgz /tmp/monaco.tgz
RUN mkdir /monaco && tar xzf /tmp/monaco.tgz -C /monaco --no-same-owner --strip-components=1 \
    package/min package/LICENSE package/ThirdPartyNotices.txt

FROM python:3.13-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never PATH=/app/.venv/bin:$PATH
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --no-cache --locked --no-dev --no-install-project
COPY src src
COPY --from=monaco /monaco src/openlambda/static/monaco
RUN uv sync --no-cache --locked --no-dev
# writable by anyone: the container user can be changed in compose.yaml
RUN install -d -m 777 /environments
ENV UV_CACHE_DIR=/environments/.cache

FROM base AS test
RUN uv sync --no-cache --locked
COPY tests tests
COPY data data
USER 1000:1000
# the browser tests need Google Chrome: they run on the computer
CMD ["pytest", "-q", "-p", "no:cacheprovider", "--ignore=tests/test_browser.py"]

FROM base AS service
ENV OPENLAMBDA_DATA=/data OPENLAMBDA_ENVIRONMENTS=/environments OPENLAMBDA_HOST=0.0.0.0
USER 1000:1000
CMD ["openlambda", "serve"]
