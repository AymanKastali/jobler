# syntax=docker/dockerfile:1
# The Jobler image: the API and the schema migrations on one Python environment.
# Two stages, after uv's Docker guide (https://docs.astral.sh/uv/guides/integration/docker/):
# `build` resolves the locked dependencies with uv; `runtime` holds only the virtual environment,
# so uv, the dev dependency groups and the build cache never ship. Both stages use the same Python
# image, so the environment's interpreter path is identical in each.

FROM docker.io/library/python:3.14.11-slim-trixie AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /bin/uv

# Bytecode compiled at build time starts the app faster; copy mode because the uv cache is a mount;
# the image's own Python, never a downloaded one; no dev dependency groups.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_NO_DEV=1

WORKDIR /app

# The dependencies get their own layer, rebuilt only when uv.lock or pyproject.toml change.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-editable

COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-editable


FROM docker.io/library/python:3.14.11-slim-trixie AS runtime

# The user's UID matches the host user's, so the bind-mounted data/ folder stays writable by both.
ARG JOBLER_UID=1000

RUN groupadd --gid "${JOBLER_UID}" jobler \
    && useradd --uid "${JOBLER_UID}" --gid jobler --create-home --home-dir /home/jobler jobler \
    && mkdir --parents /home/jobler/.cache /app/data \
    && chown jobler:jobler /home/jobler/.cache /app/data

# The environment and the migrations stay owned by root: the app reads them, never writes them.
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini /app/
COPY migrations /app/migrations

# uvicorn reads its options from UVICORN_* variables. An open event stream never ends by itself:
# after the graceful-shutdown timeout uvicorn closes the streams, and the running Search is marked
# interrupted with reason shutdown. compose.yaml's stop_grace_period must stay longer than it.
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    UVICORN_HOST=0.0.0.0 \
    UVICORN_PORT=8000 \
    UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN=5

WORKDIR /app
USER jobler

EXPOSE ${UVICORN_PORT}

# The first start downloads the reranker (about 2 GB) before the API answers, hence the long
# start period; a success inside it marks the container healthy at once.
HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=10m --start-interval=5s \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ['UVICORN_PORT']}/health\")"]

CMD ["uvicorn", "jobler.interfaces.api.app:create_app", "--factory"]
