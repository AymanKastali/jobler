---
status: accepted
date: 2026-12-14
---

# Use the most widely adopted AI stack, not the lightest one

Jobler has one user and could run on SQLite with no Docker. It is also a portfolio project for AI-engineering roles, so the owner chose the tools most AI engineers use in 2026 over the lightest tools that would do the job. Each tool still has to solve a named problem (design §9).

## The stack

| Concern | Chosen | Instead of | Why |
|---|---|---|---|
| Workflows | LangGraph: search graph and tailoring graph, Postgres checkpointer, `interrupt` | LangGraph for the search loop only | Most-downloaded agent framework. Checkpoints make runs resumable, and `interrupt` gives the Candidate-review pause. |
| LLM calls | LangChain chat models (`init_chat_model` + `with_structured_output`) | PydanticAI | Larger ecosystem, native in LangGraph and Langfuse, provider from settings. One LLM library, not two. |
| Model serving | Ollama by default, vLLM as a Compose profile | Ollama only | vLLM is the production standard; both speak the OpenAI-compatible API. |
| Storage and retrieval | PostgreSQL + pgvector + Postgres full-text search, Alembic | SQLite + sqlite-vec + FTS5 | pgvector is the most-used vector store among agent builders, and one database holds app data, vectors and checkpoints. |
| Document parsing | Docling | pymupdf4llm + MarkItDown | Open-source standard (LF AI & Data), reads PDF and DOCX, MIT licence (removes the AGPL problem). |
| Reranker | bge-reranker-v2-m3, with Qwen3-Reranker-0.6B as the eval challenger | Qwen3-Reranker-0.6B | Proven on the owner's laptop in Archon. |
| Tracing and annotation | Langfuse, self-hosted | Arize Phoenix | Most-adopted open-source LLM observability; also gives datasets, experiments and the annotation queue for Match Ratings. |
| Evals | DeepEval (pytest) + promptfoo red-teaming | DeepEval only | The common pairing; promptfoo proves the injection guardrail holds. |
| Guardrails | Prompt-injection classifier (ProtectAI DeBERTa v3 v2 via transformers), PII masking of traces | none | Job descriptions are untrusted web text sent to the LLM; the CV must not leak into traces. |
| API | FastAPI with SSE, FastMCP mounted in it; Streamlit as an HTTP client | Streamlit calling the core directly | Standard Python AI backend; a future frontend replaces Streamlit only. |
| Prompt optimisation | DSPy GEPA (stretch goal) | none | Tunes the Judge prompt against the owner's Match Ratings. |
| Running it | Docker Compose (Postgres, Langfuse, API, UI, and Ollama on the GPU since ADR 0002) | `uv sync` + `streamlit run` | The stack above needs services; Compose keeps setup to a few commands. |
| Engineering | Archon's setup: prek hooks as the single gate, import-linter, bandit, coverage gate, respx, structlog | uv + ruff + ty + pytest only | Enforces the architecture rules instead of only documenting them. |

## Considered and rejected

- **LiteLLM:** `init_chat_model` already gives provider switching, and LiteLLM had a PyPI supply-chain compromise in March 2026 (25+ CVEs that year).
- **LangSmith:** self-hosting is Enterprise-only.
- **Qdrant:** a strong choice and already used in Archon; pgvector shows a different tool and keeps one database.
- **LLM Guard:** the first choice for the injection scan, dropped on 2026-12-14. Its last release (May 2025) requires Python below 3.13 and pins transformers 4.51, which conflicts with sentence-transformers. Jobler runs the classifier model its scanner used, directly through transformers.

## Consequences

- Setup needs Docker. The anti-goal "no Docker for the basic app" was dropped.
- Machines without a GPU, or with less VRAM, need smaller models set in `.env`.
- LangChain, LangGraph and Langfuse change their APIs quickly. Each sits behind a wrapper module (import-linter), so an upgrade touches one place.
