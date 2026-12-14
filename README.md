# Jobler

[![CI](https://github.com/AymanKastali/jobler/actions/workflows/ci.yml/badge.svg)](https://github.com/AymanKastali/jobler/actions/workflows/ci.yml)
![Python 3.14](https://img.shields.io/badge/python-3.14-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**A local-first job search tool that searches for you.** Job boards wait for you to browse. Jobler goes to legal job sources, gathers the jobs that fit your title, skills and experience, ranks them by how well they fit, explains each match, then helps you tailor your CV and track your applications. It runs a local Qwen model through Ollama, so your CV and your data stay on your machine.

> **Status: design done, development environment ready, no features yet.** The [design](docs/superpowers/specs/2026-12-14-jobler-design.md) describes what is being built and why. None of the features under "What it will do" exist yet.

## What it will do

- **Profile from your CV.** Upload a PDF or DOCX (or type it in) and Jobler extracts your title, skills, experience, seniority, languages and location preferences. Every field stays editable.
- **Search on demand.** One click searches every enabled source, including related titles you didn't type, and broadens the query when it finds too few strong matches.
- **Match scores with reasons.** Each job gets a 0–100 score with matched skills, missing skills, seniority fit and location fit.
- **Filters.** Country, remote / hybrid / on-site, minimum score, date posted, source, company, salary and keywords.
- **Application tracking.** saved → applied → interviewing → offer / rejected (or withdrawn), with a dated history.
- **Tailored CVs and cover letters** for a chosen job, exported to ATS-friendly PDF. Every claim passes a **grounding check** against your original CV: Jobler never invents skills, employers or dates, and anything it can't back is flagged for you to accept or remove.
- **API and MCP server.** A FastAPI backend serves the Streamlit UI, and an MCP server lets Claude or other assistants use Jobler.

## How a search works

1. **Plan:** the LLM turns your profile into titles and keywords for each source.
2. **Fetch:** every enabled source is queried concurrently, within its rate limits.
3. **Merge:** listings of the same opening from different sources become one job.
4. **Scan:** each job description is checked for prompt injection before any LLM reads it.
5. **Rank:** hybrid retrieval (Postgres full-text search plus pgvector embeddings), then a cross-encoder reranker.
6. **Judge:** the LLM scores the top 40 against your profile, with reasons.
7. **Broaden** the query and repeat, up to 3 attempts, if too few jobs score well.

The search is a LangGraph graph with a Postgres checkpointer, so an interrupted search resumes where it stopped. Results stream to the UI as they arrive.

Diagrams (open the HTML files in a browser): [system architecture](.archify/architecture-jobler-system-20261214/system-architecture.html) · [search loop](.archify/workflow-search-loop-20261214/search-loop.html) · [CV tailoring and grounding](.archify/dataflow-cv-grounding-20261214/cv-tailoring-grounding.html) · [application lifecycle](.archify/lifecycle-application-status-20261214/application-lifecycle.html) · [data model](.archify/erd-data-model-20261214/data-model.html)

## Job sources

Only sources whose terms allow programmatic access. Jobler does not scrape LinkedIn, Indeed, Glassdoor or any site that forbids it.

| Source | Coverage |
|---|---|
| Adzuna | About 19 countries (US, UK, much of Europe, India, Brazil, Australia…) |
| Greenhouse, Lever and Ashby company boards | Worldwide, from about 9,900 companies |
| Himalayas, Remotive, RemoteOK, We Work Remotely | Remote jobs |
| Jooble | About 67 countries, including the UAE (snippets only) |

**Coverage gaps:** the Gulf and MENA, Africa outside South Africa, most of Latin America outside Brazil and Mexico, and East Asia rely on Jooble snippets and company boards. Jobs posted only on LinkedIn or Indeed are out of reach.

## Tech stack

Jobler uses the most widely adopted AI-engineering stack of 2026, and each tool solves a named problem ([ADR 0001](docs/adr/0001-most-widely-adopted-ai-stack.md) records what each one replaced and why).

| Concern | Tools |
|---|---|
| LLM and embeddings | Qwen3.5 9B and qwen3-embedding via Ollama; vLLM optional |
| Workflows | LangGraph, LangChain structured output |
| Storage and retrieval | PostgreSQL 18, pgvector, full-text search |
| Reranking | bge-reranker-v2-m3 (sentence-transformers, CPU) |
| Documents | Docling (CV parsing), Typst (PDF export) |
| Guardrails | ProtectAI DeBERTa prompt-injection classifier, PII masking of traces |
| Observability | Langfuse, self-hosted |
| Evals | DeepEval, promptfoo red-teaming |
| Interfaces | FastAPI, FastMCP, Streamlit |
| Engineering | Python 3.14, uv, ruff, ty, pytest, import-linter, bandit, prek, Docker Compose |

## Running it

You need Docker with Compose and, for Ollama on the GPU, the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).

```bash
cp .env.example .env # then fill in the passwords and keys
make up              # build and start everything, and wait until it is healthy
```

`make up` starts Postgres, runs the migrations, starts Ollama on the GPU and pulls its two models, then starts the API on <http://localhost:8000> and Langfuse on <http://localhost:3000>. The first start downloads about 9 GB of models into Docker volumes; later starts reuse them. Your CVs stay in the git-ignored `data/` folder.

- A port is taken: set `API_PORT`, `OLLAMA_PORT` or `LANGFUSE_PORT` in `.env`.
- Ollama already on the host: empty `COMPOSE_PROFILES` in `.env` and set both `*_BASE_URL_IN_DOCKER` to `http://host.docker.internal:11434`. Never run both, since they share the 8 GB GPU.
- `make up-vllm` also starts a vLLM server (needs more than 8 GB of VRAM).

## Development setup

You also need [uv](https://docs.astral.sh/uv/). The code runs on the host with hot reload, against the services in Docker.

```bash
make install  # Python 3.14, every dependency group and the git hooks
make services # every service but the API container
make api      # the API with auto-reload (make migrate after a new migration)
```

| Target | What it does |
|---|---|
| `make check` | Every hook in `.pre-commit-config.yaml`, exactly what CI runs |
| `make lint` / `make format` | Check, or fix, formatting and lint |
| `make typecheck` | Type-check with ty |
| `make test` | Unit tests with an 80% coverage gate |
| `make audit` | Scan the locked dependencies for known vulnerabilities |
| `make up` / `make build` | Build and start the whole stack, or only rebuild the Jobler image |
| `make down` / `make logs` | Stop the services, or follow their logs |

`make help` lists them all.

### One gate, run everywhere

The hooks in [`.pre-commit-config.yaml`](.pre-commit-config.yaml) are the single source of truth. They run on every commit (ruff, ty, bandit, import-linter, secret detection, workflow linting) and push (tests, dependency audit), and CI runs the same hooks through `make check`. A new check is added as a hook, never as a separate CI step.

## Repository layout

```text
src/jobler/       the core package (UI-free) and its interfaces
tests/            unit, contract and store tests (none yet)
docs/             the design and the architecture decision records
.archify/         diagrams: rendered HTML and their editable JSON
Dockerfile        the Jobler image (API and migrations)
compose.yaml      every service, started with make up
docker/           service setup for Docker Compose
CONTEXT.md        the domain language used in code, tests and docs
```

## Privacy

Your CVs live under `data/`, the database in a Docker volume and your secrets in `.env`; all three are kept out of git. Traces go only to the self-hosted Langfuse, after PII masking. Tests use synthetic CVs only.

## Licence

[MIT](LICENSE). The company board list will come from the LastRound AI ATS Directory, licensed CC BY 4.0.
