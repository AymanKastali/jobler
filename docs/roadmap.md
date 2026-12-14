# Jobler — Roadmap

The milestones that build [the design](superpowers/specs/2026-12-14-jobler-design.md), in the order of its §17. Each milestone is a thin slice that works end to end; each step inside it is one pull request.

## How a step moves

Every step gets its own spec, its own plan and its own pull request, in that order:

1. **Spec** in `docs/superpowers/specs/YYYY-MM-DD-<step>-design.md`: what the step builds and why, settled in a brainstorm.
2. **Plan** in `docs/superpowers/plans/YYYY-MM-DD-<step>.md`: the test-first tasks that build the spec.
3. **Pull request** from a fresh branch off `main`, carrying the spec, the plan and the code, reviewed before each commit and merged once CI passes.

A step is one real task: a working capability a reviewer judges as a whole, such as fetching from a Source or storing Jobs, never a single type or file. A step adds only what its milestone uses: a field, a setting or a type that nothing in the milestone reads waits for the step that reads it.

A step's row is updated as it moves: link the spec and the plan when they are written, the pull request when it opens, and mark it done when it merges. A milestone's steps are written out when the milestone starts, not before.

**Status:** `todo` → `spec` → `plan` → `building` → `done`

## Milestone 1 — One Source, end to end

A Search fetches Listings from one Source, stores them as Jobs in Postgres and returns them through the API. No LLM yet: this slice proves the architecture rules (layers, wrapper modules, Protocols with contract tests, Source Terms) that every later milestone follows.

| # | Step | Status | Spec | Plan | PR |
|---|---|---|---|---|---|
| 1.1 | Fetch from Himalayas: the Listing and Job models, Source Terms, the Source Adapter Protocol with its contract test suite, and the Himalayas adapter | spec | [spec](superpowers/specs/2026-12-14-job-discovery-models-design.md) | [plan](superpowers/plans/2026-12-14-job-discovery-models.md) | |
| 1.2 | Store Jobs: Postgres with pgvector, Alembic migrations, the job store behind its Protocol with contract tests, a Postgres service in CI | todo | | | |
| 1.3 | Search end to end: the API endpoint fetches from Himalayas, stores the Jobs and returns them | todo | | | |

## Later milestones

Their steps are written out when each one starts.

| # | Milestone | Design |
|---|---|---|
| 2 | Profile from the Original CV (Docling extraction, editable Profile) | §2, §9 |
| 3 | Ranking: Hybrid Retrieval, Rerank and the Judge | §8, §9 |
| 4 | The search graph: Query Plan, Broadening, resumable Searches | §8 |
| 5 | The remaining Sources, Deduplication and the Injection Scan | §7, §10a |
| 6 | Application Tracking | §2, §12 |
| 7 | CV Studio: Tailored CVs, Cover Letters, the Grounding Check and PDF export | §10 |
| 8 | The Streamlit UI and the MCP server | §13, §14 |
| 9 | Evals and red-teaming | §11 |
