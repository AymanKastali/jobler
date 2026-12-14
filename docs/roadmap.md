# Jobler — Roadmap

The milestones that build [the design](superpowers/specs/2026-12-14-jobler-design.md), in the order of its §17. Each milestone is a thin slice that works end to end, and one pull request.

## How a milestone moves

Every milestone gets its own spec, its own plan and its own pull request, in that order:

1. **Spec** in `docs/superpowers/specs/YYYY-MM-DD-<milestone>-design.md`: what the milestone builds and why, settled in a brainstorm.
2. **Plan** in `docs/superpowers/plans/YYYY-MM-DD-<milestone>.md`: the test-first tasks that build the spec.
3. **Pull request** from a fresh branch off `main`, carrying the spec, the plan and the code, reviewed before each commit and merged once CI passes.

A milestone is a working capability a reviewer judges as a whole, never a single type or file. It adds only what it uses: a field, a setting or a type that nothing in the milestone reads waits for the milestone that reads it.

A milestone's row is updated as it moves: link the spec and the plan when they are written, the pull request when it opens, and mark it done when it merges.

**Status:** `todo` → `spec` → `plan` → `building` → `done`

## Milestone 1 — One Source, end to end

A Search fetches Listings from one Source, stores them as Jobs in Postgres and returns them through the API. No LLM yet: this slice proves the architecture rules (layers, wrapper modules, Protocols with contract tests, Source Terms) that every later milestone follows.

| Status | Spec | Plan | PR |
|---|---|---|---|
| done | [models](superpowers/specs/2026-12-14-job-discovery-models-design.md), [milestone 1](superpowers/specs/2026-12-14-milestone-1-one-source-end-to-end-design.md) | [models](superpowers/plans/2026-12-14-job-discovery-models.md), [milestone 1](superpowers/plans/2026-12-14-milestone-1-one-source-end-to-end.md) | [#4](https://github.com/AymanKastali/jobler/pull/4) (models), [#5](https://github.com/AymanKastali/jobler/pull/5) (fetch), [#6](https://github.com/AymanKastali/jobler/pull/6) (store), [#7](https://github.com/AymanKastali/jobler/pull/7) (search and API) |

## Milestone 2 — Profile from the Original CV

The Candidate uploads a PDF or DOCX CV. Docling reads it, the local Qwen extracts a Profile Draft through the Structured LLM and the LLM Cache, and the Candidate saves an edited Profile through the API.

| Status | Spec | Plan | PR |
|---|---|---|---|
| done | [milestone 2](superpowers/specs/2026-12-14-milestone-2-profile-from-the-original-cv-design.md) | [milestone 2](superpowers/plans/2026-12-14-milestone-2-profile-from-the-original-cv.md) | [#8](https://github.com/AymanKastali/jobler/pull/8) |

## Later milestones

| # | Milestone | Design |
|---|---|---|
| 3 | Ranking: Hybrid Retrieval, Rerank and the Judge | §8, §9 |
| 4 | The search graph: Query Plan, Broadening, resumable Searches | §8 |
| 5 | The remaining Sources, Deduplication and the Injection Scan | §7, §10a |
| 6 | Application Tracking | §2, §12 |
| 7 | CV Studio: Tailored CVs, Cover Letters, the Grounding Check and PDF export | §10 |
| 8 | The Streamlit UI and the MCP server | §13, §14 |
| 9 | Evals and red-teaming | §11 |
