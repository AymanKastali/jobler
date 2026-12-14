---
status: accepted
date: 2026-12-14
---

# Run every service in Docker Compose, Ollama included

Until now only Postgres and Langfuse ran in Compose. The API ran on the host with `make api`, the migrations with `make migrate`, and Ollama was a host install the Candidate set up and fed models by hand (ADR 0001). A newcomer needed uv, Python 3.14, Ollama and three commands in the right order. The owner wants the whole project dockerized, so a fresh clone runs with one command.

## Decision

- `compose.yaml` runs everything: Postgres, a one-shot `migrate` service, Ollama on the NVIDIA GPU with a one-shot `ollama-models` pull, the API, the Langfuse stack, and vLLM as before under its profile. `make up` builds and starts it and waits for health.
- The API and the migrations run on one image built by a two-stage `Dockerfile` on uv's official pattern: locked dependencies in a cached layer, a non-editable install, a slim runtime with no uv, dev tools or CUDA, a non-root user and a `/health` healthcheck.
- Model weights live in named volumes (`ollama_models`, `model_cache`), not image layers. The Candidate's files stay in the bind-mounted, git-ignored `data/`.
- `.env` drives Compose. Ollama sits in the `ollama` profile, on through `COMPOSE_PROFILES=ollama` in `.env.example`, so a Candidate with Ollama on the host can switch it off and point the API at `host.docker.internal`.
- Host development stays: `make api`, `make migrate` and `make check` run on the host against the Compose services.

## Consequences

- The host needs the NVIDIA Container Toolkit for Ollama in a container. This is one package, but it is a new prerequisite.
- The first `make up` downloads about 7 GB of Ollama models and 2 GB of reranker weights into volumes. Later starts reuse them.
- An Ollama already on the host must stop before the Compose one starts: the two would fight over port 11434 and the 8 GB of VRAM.
- The API never migrates on its own start. The `migrate` service runs before it, so a schema change still shows as its own step.
