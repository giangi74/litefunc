FROM python:3.13-slim AS monaco
ADD --checksum=sha256:253af1cef64c21ada6743ab7b6786116fa00e30a0a42107f860e7a745d0ebfde \
    https://registry.npmjs.org/monaco-editor/-/monaco-editor-0.58.0.tgz /tmp/monaco.tgz
RUN mkdir /monaco && tar xzf /tmp/monaco.tgz -C /monaco --no-same-owner --strip-components=1 \
    package/min package/LICENSE package/ThirdPartyNotices.txt

# Docker's seccomp list, as the filters that LiteFunc applies by itself
FROM debian:trixie-slim AS filters
RUN apt-get update && apt-get install -y --no-install-recommends python3-seccomp
COPY docker /docker
RUN mkdir /filters && /usr/bin/python3 -I /docker/filters.py /docker/seccomp.json /filters

FROM python:3.13-slim AS base
RUN apt-get update && apt-get install -y --no-install-recommends bubblewrap && rm -rf /var/lib/apt/lists/*
# this image has no bytecode, and a function cannot save it: every call would compile the standard library again
RUN python -m compileall -q -j 0 /usr/local/lib/python3.*
COPY --from=filters /filters /filters
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never PATH=/app/.venv/bin:$PATH LITEFUNC_FILTERS=/filters
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --no-cache --locked --no-dev --no-install-project
COPY src src
COPY --from=monaco /monaco src/litefunc/static/monaco
RUN uv sync --no-cache --locked --no-dev && python -m compileall -q src/litefunc/adapters
# writable by anyone: the container user can be changed in compose.yaml
RUN install -d -m 777 /environments

FROM base AS test
RUN uv sync --no-cache --locked
COPY CHANGELOG.md LICENSE README.it.md litefunc.nomad.hcl ./
COPY docker docker
COPY docs docs
COPY tests tests
COPY data data
USER 1000:1000
# the browser tests need Google Chrome: they run on the computer
CMD ["pytest", "-q", "-p", "no:cacheprovider", "--ignore=tests/test_browser.py"]

FROM base AS service
# GitHub shows the image next to the repository
LABEL org.opencontainers.image.source=https://github.com/giangi74/litefunc
ENV LITEFUNC_DATA=/data LITEFUNC_ENVIRONMENTS=/environments LITEFUNC_HOST=0.0.0.0
USER 1000:1000
CMD ["litefunc", "serve"]
