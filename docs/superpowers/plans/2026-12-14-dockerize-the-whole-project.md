# Dockerize the whole project — Plan

Spec: [Dockerize the whole project](../specs/2026-12-14-dockerize-the-whole-project-design.md)

The tasks are a reading order; the change is reviewed and committed once, as one pull request.

## Task 1 — `GET /health` (test first)

1. Red: in `tests/interfaces/api/test_health_routes.py`, `GET /health` on an app with only the health router answers 200 with `{"status": "ok"}`; `test_app.py` expects `/health` among the served paths.
2. Green: `src/jobler/interfaces/api/health_routes.py` with `health_router`, included in `create_app`.

## Task 2 — The Jobler image

1. `.dockerignore` as a whitelist.
2. `Dockerfile`: `build` stage on the Python image with the pinned uv binary (cached dependency layer, non-editable install), `runtime` stage on the matching `python:*-slim-trixie`, non-root `jobler` user with a `JOBLER_UID` build argument, `UVICORN_*` options, healthcheck, exec-form uvicorn command.
3. Verify: `docker build`; inside it, `id`, no `uv`/`gcc`, `torch` is `+cpu`, prompts are installed.

## Task 3 — Compose

1. `git mv docker-compose.yml compose.yaml`.
2. Add `migrate`, `api`, `ollama`, `ollama-models`; the `ollama_models` and `model_cache` volumes; the `data/` bind mount; `env_file` plus network overrides.
3. Verify: `docker compose config --quiet` with `.env.example` as `.env`.

## Task 4 — `.env`, Makefile, Dependabot

1. `.env.example`: `COMPOSE_PROFILES`, the two `*_BASE_URL_IN_DOCKER` URLs, `API_PORT`, `OLLAMA_PORT`, `CONTAINER_UID`; comments name `compose.yaml`.
2. Makefile: a `data` prerequisite, `up` builds and waits, `services` (all but the API), `build`; `down` and `logs` cover every profile.
3. Dependabot: the `docker` ecosystem.

## Task 5 — Docs

README quick start and host development; design §5, §9, §15, §16; ADR 0001 row and ADR 0002; roadmap row; comments that name `docker-compose.yml`.

## Task 6 — End to end

`make up` with the host Ollama (profile off): `migrate` exits 0, `api` healthy, `/health`, `/jobs`, `/profile` answer. Then review, `make check`, commit.
