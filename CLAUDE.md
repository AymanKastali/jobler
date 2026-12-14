# Jobler

A local-first job search tool that searches legal job sources for the Candidate, ranks Jobs against their Profile, tailors CVs and tracks Applications. Local Qwen via Ollama, Python, FastAPI, Streamlit, PostgreSQL + pgvector, LangGraph + LangChain, Langfuse. It is also a portfolio project for AI-engineering roles built on the most widely adopted modern AI stack, so every AI tool in it must solve a named problem.

## Read first

- `CONTEXT.md`: the domain language. Name modules, classes, functions and tests with its terms; update it when a new concept appears.
- `docs/superpowers/specs/2026-12-14-jobler-design.md`: scope, goals, anti-goals and the reasons behind each decision. Check it before adding a feature, Source or dependency; a change of stack or scope updates that doc in the same change.
- `docs/roadmap.md`: the milestones and their steps. Each milestone gets its own spec, plan and pull request; update its row as it moves.
- `docs/adr/`: decisions that are hard to reverse and the reasons for them. `0001` records the tech stack and what it replaced. A new decision of that kind gets the next numbered ADR.
- `.archify/`: Archify diagrams of the architecture, search graph, CV grounding flow, application lifecycle and data model. Each folder holds the rendered HTML and its editable `candidate.json`. When a change alters what a diagram shows, update its candidate JSON and re-run `archify finalize` in the same change.

## Architecture rules

- **The core package is UI-free.** FastAPI, the MCP server (mounted in the API) and the CLI are thin interfaces that call core functions. Streamlit reaches the core only through the API over HTTP. Business logic lives only in the core.
- **Dependencies point down**, enforced by import-linter contracts in `pyproject.toml`. Fix a broken contract by moving code, not by loosening it.
- **Each outside library is imported only by its wrapper module.** This covers LangChain providers, LangGraph, Langfuse, transformers, Docling, sentence-transformers, SQLAlchemy/pgvector, FastAPI and FastMCP. Every outside service (Source Adapter, job store, embedder, reranker, injection scanner) sits behind a `Protocol`, with a contract test suite that every implementation runs.
- **One Source Adapter per Source**, translating that Source's schema into Listings. The rest of the code sees only Listings and Jobs.
- **Legal Sources only.** A new Source needs terms that explicitly allow programmatic access. Its adapter records its Source Terms (Attribution, rate limit, retention) and honours them.
- **Every LLM call returns a typed result** through a LangChain chat model with `with_structured_output` on a Pydantic schema. Code names LangChain's interfaces only; the provider (Ollama, vLLM, cloud) comes from settings. Prompts live as versioned files in the repo, and the prompt version is part of the LLM cache key.
- **Qwen3.5 thinking mode stays off** (`reasoning=False`); `/no_think` prompt tags no longer work.
- **Job text is untrusted.** It passes the Injection Scan before any LLM reads it, and always enters prompts as delimited data.
- **Generated CV and Cover Letter text passes the Grounding Check** before export. Missing skills stay missing.
- **8 GB VRAM:** the reranker, the injection scanner and Docling default to CPU through settings; never hard-code a device.
- **A new AI library needs a row in the design's §9 table** (the problem it solves) before it enters `pyproject.toml`.

## Clean code

The code is read by reviewers, so each stage stays a small, named, readable unit.

- **Load the `clean-code` skill before writing or changing `src/`.** Names come from `CONTEXT.md`.
- **One milestone, one branch, one review, one PR.** A plan's parts and tasks are a reading order, not stopping points: build the whole milestone, then stop once for review. Never split a milestone into per-part checkpoints, commits or PRs.
- **Size a milestone to a moderate pull request:** roughly 1,500–3,000 changed lines and 15–30 files, tests included. A milestone that would go past that is split into two milestones, each still a working end-to-end slice, never cut by layer or file. A plan's tasks are each one behaviour, built test-first in a single red-green-refactor cycle.
- **One clean-code review of the whole change before its commit:** run the `clean-code-reviewer` agent on the uncommitted change, fix what holds up, run `make check`, then commit.
- **Python 3.14 only.** Use modern syntax (PEP 695 generics, `type` aliases, PEP 649 deferred annotations; no `from __future__ import annotations`).

## Privacy

- The Candidate's CVs and uploads live under `data/`, the database in a Docker volume, and secrets in `.env`. All of them stay out of git.
- Traces pass the PII masking function before leaving the process, and go only to the self-hosted Langfuse.
- Tests and evals use synthetic CVs and profiles only.

## Tooling

Run everything through `make`, which wraps uv (`make help` lists the targets).

- `make check` is the full gate, identical to CI: every hook in `.pre-commit-config.yaml`, run with prek. Add a new check as a hook there, never as a separate CI step.
- Add dependencies with `uv add <pkg>` (or `--group <name>`), so `uv.lock` stays authoritative.
- ruff for lint and format, ty for types, pytest for tests, respx to fake Source HTTP calls.
- Tests that need a running Ollama are marked `ollama`, and CI skips them. Store tests run against the Postgres service container. Tests never read `.env`.
