# Dockerize the whole project

Date: 2026-12-14
Status: Approved by the owner ("do it now")
Roadmap: [Dockerize the whole project](../../roadmap.md), before milestone 5
Design: [§5, §9, §15 and §16](2026-12-14-jobler-design.md)
Decision: [ADR 0002](../../adr/0002-every-service-in-docker-compose.md)

## Intent and the why

Today only the backing services run in Docker: Postgres and the Langfuse stack. The API runs on the host through `make api`, migrations through `make migrate`, and Ollama is a host install the Candidate sets up by hand. A newcomer needs uv, Python 3.14, a host Ollama and three commands in the right order before the first Search.

The owner wants the whole project dockerized properly: one `docker compose up` from a fresh clone brings up everything Jobler runs on, including the model server, built the way production Python and AI services are built. It is also a portfolio project, so the container setup should be the one a reviewer expects to see.

## Goals

1. **One command.** `cp .env.example .env`, then `make up` (`docker compose up --build --detach --wait`) starts Postgres, runs the migrations, starts Ollama on the GPU, pulls the two models, starts the API and the Langfuse stack.
2. **A production-grade API image.** A multi-stage build on uv's official pattern: dependencies in their own cached layer, a non-editable install, no uv, compilers or dev tools in the runtime image, a non-root user, a CPU-only PyTorch, exec-form command, a healthcheck.
3. **Ollama in Compose on the NVIDIA GPU**, with its models in a named volume and pulled by a one-shot service, so nothing is installed on the host but Docker and the NVIDIA Container Toolkit.
4. **`.env` drives it all.** Compose reads `.env` for interpolation (ports, passwords, model names, profiles); the API container gets Jobler's settings from the same file. Values that differ inside the Compose network (database host, Ollama host) are set by Compose, so one `.env` serves both the containers and host development.
5. **Host development still works.** `make install`, `make api`, `make migrate` and `make check` keep working against the Compose services, as design §5 promises.

## Non-goals

- **The Streamlit UI service.** The UI does not exist yet; the Streamlit milestone adds its `ui` service on the same image.
- **Hot reload inside the container.** Fast edit-run loops stay on the host with `make api` (uvicorn `--reload`). A `develop.watch` setup would need a second, dev-dependency image for no gain over the host loop.
- **Publishing images to a registry, Kubernetes, TLS or a reverse proxy.** Jobler is local-first with one user; every port stays on `127.0.0.1`.
- **Building the image in CI.** CI keeps running `make check` only; the image build is verified locally (see Verification).

## Anti-goals

- A runtime image that ships CUDA libraries, compilers, uv or the dev dependency groups.
- Secrets baked into an image layer, or `.env` copied into the build context.
- The API migrating the schema on start-up. A schema change stays a visible step (milestone 1 spec): the one-shot `migrate` service runs it and the API waits for it.
- A Compose file that works only with the owner's machine-specific paths or UIDs hard-coded.

## Constraints

- Python 3.14, uv 0.13 (`uv.lock` is authoritative), FastAPI served by uvicorn through the `create_app` factory.
- 8 GB VRAM: Ollama holds the chat model and the embedder; Docling and the reranker stay on CPU (settings default).
- `torch` and `torchvision` already resolve from the PyTorch CPU index (`[tool.uv.sources]`), so the image needs no change there.
- The NVIDIA Container Toolkit is a host prerequisite for a GPU in any container. It is one package; the README says how to install it.
- An open SSE stream never ends by itself: the container keeps uvicorn's `--timeout-graceful-shutdown`, and Compose's stop grace period is longer than it.
- Ports may be taken on the owner's machine (8000 already is): every published port is a `.env` variable.

## The design

### Services (`compose.yaml`)

The file is renamed from `docker-compose.yml` to `compose.yaml`, the name the Compose specification prefers.

| Service | Image | Role | Starts after |
|---|---|---|---|
| `postgres` | `pgvector/pgvector` (pinned, as today) | Jobler's and Langfuse's databases | — |
| `migrate` | the Jobler image | one-shot `alembic upgrade head`, then exits 0 | `postgres` healthy |
| `ollama` | `ollama/ollama` (pinned) | chat model and embedder on the GPU | — |
| `ollama-models` | `ollama/ollama` (pinned) | one-shot `ollama pull` of `JOBLER_LLM_MODEL` and `JOBLER_EMBEDDING_MODEL` | `ollama` healthy |
| `api` | the Jobler image | `uvicorn jobler.interfaces.api.app:create_app --factory` on `0.0.0.0:8000` | `migrate` and `ollama-models` completed, `postgres` healthy |
| Langfuse stack | unchanged | tracing (the tracing milestone wires it) | — |
| `vllm` | unchanged, `vllm` profile | opt-in model server | — |

- `ollama` and `ollama-models` sit in the `ollama` profile, switched on by `COMPOSE_PROFILES=ollama` in `.env.example`. A Candidate who keeps Ollama on the host removes that profile and points the API at `http://host.docker.internal:11434` (the `api` service maps `host.docker.internal` to the host gateway). The API's `depends_on` on them is `required: false`, so it starts in either setup.
- The API reaches Ollama as `ollama:11434` on the Compose network. Ollama also publishes `127.0.0.1:${OLLAMA_PORT}` so host development (`make api`) reaches it at `localhost:11434`; a host Ollama must be stopped first, as it would also hold the port and the VRAM.
- Ollama's environment sets only `OLLAMA_NO_CLOUD=1`, so the CV never leaves the machine. The context length already goes with every request (`JOBLER_LLM_CONTEXT_TOKENS`), and Ollama's defaults for keep-alive and loaded models fit the chat model and the embedder in 8 GB.
- The GPU is reserved with `deploy.resources.reservations.devices` (driver `nvidia`, capability `gpu`), the same form the `vllm` service already uses.

### Volumes

| Volume | Mounted in | Holds |
|---|---|---|
| `postgres_data` | `postgres` | as today |
| `ollama_models` | `ollama`, `ollama-models` at `/root/.ollama` | pulled Ollama models (~7 GB) |
| `model_cache` | `api` at `/home/jobler/.cache` | Hugging Face downloads: the reranker (~2 GB) and Docling's layout models, fetched once on first use |
| `./data` bind mount | `api` at `/app/data` | the Candidate's Original CVs, in the same git-ignored `data/` folder host development uses |

Model weights go in volumes, not image layers: the image stays small and rebuilds fast, a model change needs no rebuild, and the 2 GB reranker isn't re-downloaded per build.

### The Jobler image (`Dockerfile`)

Two stages, following uv's official Docker guide and its `uv-docker-example` multistage file:

1. **`build`** on `python:<3.14 patch>-slim-trixie`, with the pinned `uv` binary copied in from `ghcr.io/astral-sh/uv:<uv version>` (uv's documented alternative to its own base images, so both stages share one exact Python):
   - `UV_COMPILE_BYTECODE=1`, `UV_LINK_MODE=copy`, `UV_PYTHON_DOWNLOADS=0`, `UV_NO_DEV=1`.
   - `uv sync --locked --no-install-project --no-editable` with a cache mount and bind mounts of `uv.lock` and `pyproject.toml`: the dependency layer is rebuilt only when they change.
   - Copy the source, then `uv sync --locked --no-editable` installs Jobler itself into `/app/.venv`.
2. **`runtime`** on `python:<same 3.14 patch>-slim-trixie` (the builder's base, so the venv's interpreter path matches):
   - a non-root `jobler` user, its UID a build argument defaulting to 1000 so the `data/` bind mount is writable by the host user;
   - only `/app/.venv`, `alembic.ini` and `migrations/` are copied in;
   - `PATH=/app/.venv/bin:$PATH`, `PYTHONUNBUFFERED=1`; Hugging Face and Torch keep their default cache under `/home/jobler/.cache`, where the `model_cache` volume mounts;
   - `EXPOSE 8000`, a `HEALTHCHECK` calling `GET /health` with the standard library, uvicorn options (host, port, graceful-shutdown timeout) set once as `UVICORN_*` variables that the healthcheck also reads, exec-form `CMD`. No `--proxy-headers`: nothing sits in front of the API.

Base images are pinned by version tag; Dependabot gains the `docker` ecosystem so the `Dockerfile` pins get the same weekly updates as `compose.yaml`.

A whitelist `.dockerignore` sends only `pyproject.toml`, `uv.lock`, `README.md`, `LICENSE`, `src/`, `migrations/` and `alembic.ini` to the build, so `.env`, `data/`, `.venv/` and the caches never reach the daemon.

### `GET /health`

A liveness endpoint returning `{"status": "ok"}` once the lifespan has built every service. Both the image `HEALTHCHECK` and `docker compose up --wait` use it. It checks nothing deeper: a dead database or Ollama shows up as a failed Search with its own error, not as a restart loop.

### `.env` and settings

- Compose reads `.env` from the project directory for interpolation. `.env.example` gains:
  - `COMPOSE_PROFILES=ollama`;
  - `LLM_BASE_URL_IN_DOCKER` and `EMBEDDING_BASE_URL_IN_DOCKER`, both `http://ollama:11434` (how the API container reaches its model servers; `http://host.docker.internal:11434` for a host Ollama, `http://vllm:8000/v1` for vLLM);
  - `API_PORT=8000` and `OLLAMA_PORT=11434` (the published ports);
  - `CONTAINER_UID=1000` (the image's `JOBLER_UID` build argument; outside the `JOBLER_` prefix because it is not a Jobler setting).
- The `api` service loads `.env` with `env_file` (`required: false`), so every `JOBLER_*` setting the Candidate tunes reaches the container; `migrate` needs only the database URL. The `environment:` then overrides the four values that differ inside the network, because `environment` takes precedence over `env_file`:
  - `JOBLER_DATABASE_URL` → `postgres:5432`, with `POSTGRES_PASSWORD`;
  - `JOBLER_LLM_BASE_URL` and `JOBLER_EMBEDDING_BASE_URL` → the two `*_IN_DOCKER` URLs;
  - `JOBLER_DATA_DIR` → `/app/data`.
- `Settings` is unchanged: it already reads `JOBLER_*` from the environment first, and the image has no `.env` file.

### Makefile and docs

- `make up` creates `data/` (so Docker does not create the bind-mount folder as root), builds and starts the default stack and waits for health; `make services` does the same without the API container, for host development; `make build` rebuilds the image; `make down` and `make logs` cover every profile, since `--profile` replaces `COMPOSE_PROFILES` rather than adding to it.
- `make api` (host, hot reload) and `make migrate` (host) stay for development; `make api` takes `API_PORT` from the shell, and `make services` leaves its port free.
- `README.md`: prerequisites become Docker with Compose and the NVIDIA Container Toolkit; the quick start is `cp .env.example .env` and `make up`; host development is its own section.
- Design §5, §9, §15 and §16 and ADR 0001's row say Ollama runs in Compose by default; ADR 0002 records the move and its reasons.
- `.archify/`: the architecture diagram shows Ollama on the host and needs its candidate JSON updated and re-finalized.

## Verification

- `make check` passes (the `/health` test included).
- `docker build` succeeds; the runtime image has no `uv`, no `gcc` and no `nvidia` CUDA libraries (`pip list` shows `torch` with `+cpu`); `id` in the container is not root.
- `docker compose config` renders with only `.env.example` copied to `.env`.
- With the Ollama profile off and both `*_BASE_URL_IN_DOCKER` URLs pointing at the host Ollama: `make up` brings `migrate` to exit 0 and `api` to healthy; `GET /health`, `GET /jobs` and `GET /profile` answer through the published port; the prompts ship inside the installed package.
- With the NVIDIA Container Toolkit installed: `ollama` sees the GPU (`nvidia-smi` in the container) and `ollama-models` completes.

## Left to the builder

- Exact image pins (current patch versions at build time).
- Healthcheck intervals and start periods (the API loads Docling and the reranker before it is healthy).
- Comment wording in `compose.yaml`, `.env.example` and the `Dockerfile`.
