# Milestone 4 — The Search Graph: Query Plans, Filters, Broadening and Resumable Searches

Date: 2026-12-14
Status: Draft for approval
Roadmap: [milestone 4](../../roadmap.md)
Builds on: [milestone 3](2026-12-14-milestone-3-ranking-design.md) (#9)
Design: [§2, §8, §12 and §16](2026-12-14-jobler-design.md)

## Intent and the why

After milestone 3, a Search is a single blocking request. The Candidate types keywords, Jobler fetches with exactly those keywords and ranks what comes back. Several things are missing:

- Jobler never searches for related titles the Candidate didn't type.
- The Candidate can't constrain a Search with Filters.
- A Search that finds too few strong Matches just stops.
- Nothing about a Search is remembered: not its queries, not its results, not which Jobs are new.
- A crash halfway through loses the whole run.

Milestone 4 turns the Search into the LangGraph search graph of design §8:

1. The local Qwen plans the queries from the Profile.
2. Jobler fetches, stores and ranks with milestone 3's funnel.
3. If too few Jobs score well, Broadening re-plans and loops.
4. The Search is stored, with its Filters, Query Plans, Matches and New Jobs.

The graph runs in the background, decoupled from any HTTP request, and streams its progress over Server-Sent Events. A Postgres checkpointer saves its state after every node, so an interrupted Search resumes where it stopped without fetching again. The checkpoints are also the Search's audit trail.

LangGraph solves a named problem here: a multi-step loop with an LLM decision in it must be durable, resumable and observable. That is design §9's row for LangGraph. This milestone is the first code that uses it.

## Goals

One capability, one pull request: **a Search plans its own queries from the Profile, honours the Candidate's Filters, broadens until it finds enough strong Matches, streams its progress, and survives a crash.**

- **Query Plan:** a Structured LLM call turns the Profile into titles and keywords, including related titles.
- **Filters**, the full §2 set:
  - country (through Country Scope), workplace, date posted, Source, company, salary and include/exclude keywords, applied in Hybrid Retrieval;
  - minimum Match Score, applied to the result.
- **Job fields** the Filters need: countries, workplace and salary, filled by the Himalayas Source Adapter.
- **Broadening:** fewer than 10 Jobs scoring ≥ 60 sends the Search back to the planner with the queries already tried, for at most 3 attempts.
- **Stored Searches:** the Filters, every attempt's Query Plan, the status and timestamps, and the ranked Matches per Search.
- **New Jobs:** Jobs first seen since the previous completed Search are marked new.
- **Durable execution:**
  - each Search runs as a background task;
  - every node is checkpointed in Postgres;
  - a Search interrupted by a crash, a restart or an unreachable model is marked interrupted and resumes through the API.
- **Progress over SSE:** per node, per Source and per judged Job. The ranked list arrives before the Judge finishes.

## Non-goals

- **More Sources, Deduplication, Company Boards and the 6-hour fetch cache:** milestone 5. Himalayas stays the only Source. The Query Plan is still adapted per Source: each Source receives the queries in its own syntax, and Himalayas' syntax is plain keywords.
- **The Injection Scan:** milestone 5. Job text keeps entering prompts as delimited data, as in milestone 3.
- **The UI:** milestone 8. This milestone delivers the API and the SSE stream that the UI will consume.
- **Saving, unsaving and "not interested":** milestone 6 (Application Tracking).
- **Automatic resume on startup.** See [Durable execution](#durable-execution-and-resume) for why.
- **Currency conversion for the salary Filter.**
- **Several Searches running at once.**

## Anti-goals

- A Search that dies with its HTTP request. Closing the browser tab, or losing the SSE connection, never cancels a Search.
- A resume that fetches again, or judges again, work a checkpoint already holds.
- Two runners advancing the same Search at once.
- A Search left `running` forever after a crash.
- A Filter that silently drops Jobs the Source didn't describe. A Job with no salary is not "below" a salary floor (see [Filters](#filters)).
- LangGraph types leaking into the domain. Node logic is plain async functions over domain types; LangGraph wiring stays in its wrapper module.

## The search graph

```
start → plan_queries → fetch_and_store → rank → judge → enough?
                ▲                                         │ no, attempts < 3
                └──────────────── broaden ◄───────────────┘
                                                          │ yes, or attempts = 3
                                                          ▼
                                                        finish
```

| Node | Does | Writes to state |
|---|---|---|
| `plan_queries` | One Structured LLM call: Profile + Filters → Query Plan. | the attempt's Query Plan |
| `fetch_and_store` | Every Source × every query of the plan, concurrently, within rate limits. Stores open Listings as Jobs and records failed Sources. Expired-Job cleanup runs once, on the first attempt. | stored Job IDs, failed Sources |
| `rank` | Embeds unembedded Jobs, runs Hybrid Retrieval with the Filters, then Reranks into the Shortlist. Emits the ranked list. The keyword arm's phrases are the Profile's plus every title and keyword of the Query Plans tried so far; the meaning arm and Rerank still read the Profile text. | Shortlist Job IDs in order |
| `judge` | The Judge scores each Shortlisted Job, writes each Match to `search_matches` as it lands, and emits it. | Matches |
| `enough?` | Counts strong Matches (score ≥ 60) across every attempt so far. Finishes instead of broadening when no Source the Filters allow lists a workplace the Filters admit, as when the Profile wants no remote work and every Source lists remote jobs only. | — |
| `broaden` | One Structured LLM call: Profile + Filters + every Query Plan tried + the strong-Match count → a wider Query Plan. | the next attempt's Query Plan |
| `finish` | Writes the final ranks to `search_matches` and sets the status to completed. | — |

- **The state is small and serialisable:** the Search ID, the Profile snapshot taken at start, the Filters, the Query Plans, the attempt number, Job IDs, failed Sources and Matches. It holds no Job texts or vectors; nodes read those from the store by ID. This keeps checkpoints small and each node's input explicit.
- **Why the plan feeds retrieval (my call):** if retrieval read only the Profile, a wider plan would only add Jobs to the pool, and the same Profile query would choose the same Shortlist. Broadening would then burn its attempts without raising the strong-Match count.
- **Ranking across attempts:** each attempt's `rank` runs over every live Job, not only the ones that attempt fetched. A later attempt can therefore reshuffle the Shortlist. The result is the union of every attempt's Matches, best score first, one entry per Job.
- **Judging only the unscored:** a Job already judged for the same Profile and Job text answers from the LLM Cache, so a broadened attempt, or a resume, pays only for Jobs that are new to the Judge.
- **Every node is idempotent.** Storing Listings is an upsert, Matches are keyed by Search and Job, and the Judge is cached. A node that re-runs after a crash, between its work and its checkpoint, repeats no visible effect.

## Query Plan

- A Pydantic schema, `QueryPlan`:
  - `titles`: the Profile's title plus related titles, for example "Backend Engineer", "Python Developer" and "API Engineer";
  - `keywords`: key skills.
- **The queries** sent to a Source are built from the plan by code, not by the LLM. Each title becomes a query, and each title with the top keywords becomes another, capped at `JOBLER_MAX_QUERIES_PER_ATTEMPT` (default 5).
- **The Filters' include keywords** are given to the planner as must-haves, and its exclude keywords as terms to avoid.
- **Prompts** are versioned files beside the Judge's: `plan_queries` and `broaden_queries`. The prompt version is part of the LLM Cache key, as always.
- **Broadening** asks for wider titles, fewer keywords and nearby seniority, and shows the plans already tried so the new plan differs. If the new plan's queries are all ones already tried, the loop stops: there is nothing new to fetch.
- **An answer that never validates** (`LlmOutputInvalid`) falls back to a plan made from the Profile alone: its title as the one query. The Search continues, and the event stream says so. During Broadening that fallback repeats a query already tried, so the loop ends as "no new query". That is intended.

## Filters

`Filters` is one frozen Pydantic model, stored with the Search. Every field is optional, and an absent Filter constrains nothing.

| Filter | Shape | Applied in | Rule |
|---|---|---|---|
| `countries` | ISO 3166-1 alpha-2 codes | retrieval | Becomes Country Scope (below). |
| `workplaces` | any of `remote`, `hybrid`, `on_site` | retrieval | A Job's workplace is one of them. |
| `posted_within_days` | 1–365 | retrieval | `posted_at` is within the window. |
| `sources` | Source names | fetch and retrieval | Only these Sources are fetched, and the Job has a Listing from one of them. A name Jobler has no Source for is refused with `422`, since it would fetch nothing. |
| `companies` | names, case-insensitive | retrieval | The Job's company is one of them. |
| `min_salary` | yearly amount + ISO 4217 currency | retrieval | A Job with a yearly salary in that currency passes when its maximum (or its minimum, if no maximum) reaches the amount. A Job with no salary, another currency or a non-yearly salary passes and is labelled unverified. The label is computed when the result is read, not stored. |
| `include_keywords` / `exclude_keywords` | texts | retrieval, and the planner | The Job's title, company, location and plain-text description contain every include keyword and none of the exclude keywords, as whole words, ignoring case. Markup and labels are never matched. |
| `min_match_score` | 0–100 | the result | Matches below it are left out of the Search's result, but still stored. |

**Country Scope:** the `countries` Filter if set, otherwise the Profile's preferred countries, plus remote Jobs as the Profile's remote preference allows.

- **An on-site or hybrid Job** is in scope when its country is in scope. With no `countries` Filter and no preferred countries, no on-site or hybrid Job is in scope.
- **A remote Job, by remote preference (my call):**
  - `anywhere`: in scope when it has no country restriction, or one of its countries is in scope or in the Profile's work-authorised countries;
  - `preferred_countries_only`: in scope when it has no country restriction, or one of its countries is in scope. A worldwide remote Job is open from the preferred countries too;
  - `not_wanted`: out of scope, unless the `workplaces` Filter names `remote`. An explicit Filter on a Search overrides the standing Profile preference.
- **`not_wanted` with Himalayas only** gives an empty result. The Search's result says so: `GET /searches/{id}` and `search_completed` carry `remote_excluded_by_profile: true`, so the UI can explain the empty list rather than show nothing.

Himalayas is remote-only, so today only the remote rules bite. The on-site and hybrid rules are written for milestone 5's Sources and are tested now.

**Why the Filters are applied in retrieval:** they narrow the candidates before Rerank and the Judge, the expensive stages, so the Shortlist is 40 Jobs that already pass. That is design §8 step 5. Both job stores implement them, so the job store contract tests cover every Filter. In Postgres, the meaning arm filters inside its HNSW scan, which keeps walking the index while the Filters reject what it finds, so narrow Filters still fill the arm.

## Job fields

`Listing` and `Job` gain the fields the Filters read, arriving now because a Filter reads each one. This follows the [models spec](2026-12-14-job-discovery-models-design.md#non-goals).

| Field | Type | Himalayas source |
|---|---|---|
| `countries` | tuple of ISO alpha-2 codes; empty means no restriction | `locationRestrictions` (country names) mapped to codes |
| `workplace` | `Workplace` enum: `remote`, `hybrid`, `on_site` | always `remote` |
| `salary` | `Salary(minimum, maximum, currency, is_yearly)` or `None`; amounts are `Decimal` | `minSalary`, `maxSalary`, `currency` |

- **Unknown country names:** a country name that maps to no code is logged and dropped from `countries`, and the Listing is kept. If every name was unknown, the Listing keeps its text `location` and counts as restricted to no known country. It then never passes a country rule except "no restriction". The text `location` field stays, for display and Job text.
- **Name mapping:** the builder picks a maintained ISO 3166 table (for example `pycountry`) over a hand-written list. That is not an AI library, so it needs no §9 row.
- **Salary:** a salary with neither amount is `None`. The builder confirms Himalayas' field names, and whether its salary is annual, against the live API before writing the parser.

## Durable execution and resume

A Search is long: minutes of fetching, embedding, a CPU Rerank and 40 LLM calls. It runs on a laptop that sleeps, restarts and loses Ollama, so these are normal events, not edge cases. The design follows durable-workflow practice:

1. **Run in the background, not in the request.** `POST /searches` creates the Search row, starts the graph as an app-owned asyncio task and returns `202` with the Search ID. The HTTP request, and any SSE client, only observe.
2. **Checkpoint every node.** LangGraph's Postgres checkpointer saves the state after each node, before the next one starts, through a pool that replaces a dropped connection. The thread ID is the Search ID with its start time, so a Search that ever reuses an ID never inherits old checkpoints. The checkpointer's tables are the library's own, created by its setup call at startup and excluded from Alembic's autogenerate.
3. **Retry transient failures in place.** Each node that calls a model or the network has a LangGraph retry policy: 3 attempts with exponential backoff, for unreachable-model and database-connection errors only. A Source failure is not retried here: it is recorded, as in milestone 1.
4. **Stop resumably, never silently.** A node that still fails stops the run. The Search becomes `interrupted` with a reason:
   - `model_unreachable`
   - `store_unreachable`
   - `unexpected` (logged with its traceback; the stored reason carries no Profile or Job text)
5. **Detect orphans.** A `running` Search whose run lock is free has no runner: its process died, or the store failed as it stopped. Startup, and every start and resume, mark it `interrupted` with reason `restarted`, so it never blocks a new Search.
6. **One runner per Search.** The runner takes a Postgres session-level advisory lock on the Search ID for the whole run. A resume that cannot take the lock is refused with `409`. This holds even if a second process is started by mistake, which also makes step 5 safe.
7. **Resume explicitly.** `POST /searches/{id}/resume` re-takes the lock, sets the Search to `running` and continues the graph from its last checkpoint. Completed nodes don't run again, so nothing is fetched again. A Search that stopped before its first checkpoint has nothing to resume from, and is refused with `409`.
8. **Shut down gracefully.** On app shutdown, the lifespan cancels the running task and marks its Search `interrupted` with reason `shutdown`, before closing the database. Uvicorn first waits for open responses, and an event stream never ends by itself, so `make api` bounds that wait (`--timeout-graceful-shutdown`).

**Why not resume automatically at startup?** A resumed Search spends minutes of CPU and GPU. The Candidate may have started the app for something else, or edited their Profile since, and an orphaned Search may have been interrupted by the very fault that is still present. So interrupted Searches are listed, with their reason, and the Candidate decides. A resume keeps the Profile snapshot the Search started with, so its results stay consistent. To search with the edited Profile, the Candidate starts a new Search.

**One Search at a time.** A `POST /searches`, or a resume, while another Search is `running` is refused with `409` and the running Search's ID. The 8 GB GPU and the CPU reranker can't usefully run two at once.

**Search status:** `running` → `completed` · `running` → `interrupted` → (resume) `running`. A `completed` Search is final.

## Progress events (SSE)

The graph's nodes emit domain events through the graph's custom stream. An in-process broker fans them out to every subscriber of that Search. A slow subscriber's queue is bounded: when it is full, the subscriber is dropped, and the Search goes on.

| Event | Data |
|---|---|
| `snapshot` | First event on every connection: status, attempt, Query Plans so far, ranked Jobs and Matches so far. A late or reconnecting client catches up from it. |
| `attempt_started` | attempt number, Query Plan, the queries built from it |
| `source_fetched` | Source, attempt, Listing count |
| `source_failed` | Source, attempt |
| `jobs_ranked` | attempt, the Shortlist in order: each Job's response without a Match yet |
| `job_judged` | Job ID, Match or `null` |
| `broadening` | attempt, strong-Match count, threshold |
| `search_completed` | the final result, as `GET /searches/{id}` returns it |
| `search_interrupted` | reason |

- **The stream ends** after `search_completed` or `search_interrupted`. If a completed Search's result cannot be read to build `search_completed`, the stream ends without it, and the reconnecting client reads the Search afresh.
- **Connecting to a Search that has finished** yields its `snapshot` and its terminal event, then closes.
- **A heartbeat comment** goes out every 15 seconds, so proxies keep the connection open.
- **No event carries Profile text, or text from an exception.**

## Stored data

One Alembic revision, `0004_searches`:

- **`searches`:**
  - `id`, `status`, `interruption_reason` (nullable);
  - `filters` (JSONB);
  - `attempts` (JSONB, one entry per attempt: its Query Plan, queries and whether the plan fell back);
  - `failed_sources` (JSONB, an object keyed by attempt number);
  - `started_at`, `finished_at` (nullable);
  - a partial unique index allowing at most one `running` row, a second guard behind the advisory lock.
- **`search_matches`:**
  - `search_id`, `job_id`, `rank`;
  - `score` (nullable when the answer never validated);
  - `reasons` (JSONB);
  - primary key `(search_id, job_id)`;
  - `job_id` cascades on Job deletion, so retention keeps working.
- **`jobs`:** `countries text[]`, `is_restricted_to_unknown_countries boolean`, `workplace text`, `salary_minimum numeric`, `salary_maximum numeric`, `salary_currency char(3)`, `salary_is_yearly boolean`, and `keyword_text text` (the plain text the keyword Filters search, written by the application because SQL cannot strip HTML the same way), plus the indexes retrieval's Filters need (left to the builder, checked with `EXPLAIN` as in milestone 3). Jobs stored before this revision get their countries and keyword text rebuilt from their stored Listing; their salary was never stored, so it stays unknown until the Job is fetched again.
- **The LangGraph checkpoint tables:** created by the checkpointer's own setup, not by Alembic. `alembic check` ignores them through an `include_object` filter.

**New Jobs:** a Job is new in a Search when its `first_seen_at` is later than the `finished_at` of the latest Search that completed before this one started. Comparing with that Search's start instead would mark every Job it found as new again, since it stores its Jobs after it starts. The first Search marks every Job new. This is computed when the result is read, not stored, so it stays true when Searches are deleted later.

**Where a Search's progress is read from (my call):** the `SearchStore` alone. Query Plans and failed Sources are written as each attempt starts and fetches, and Matches as each is judged. So `GET /searches/{id}` and the `snapshot` for a running or interrupted Search never read LangGraph checkpoints. The checkpoints serve resume and the audit trail only.

A `SearchStore` Protocol has a Postgres implementation and an in-memory implementation, with one contract suite, the pattern of the job store.

## API

| Endpoint | Request | Success | Failures |
|---|---|---|---|
| `POST /searches` | `{"filters": {...}}`; every Filter optional | `202` `{"search_id": ...}` with a `Location` header | `409` no Profile saved · `409` a Search is running (body names it) · `422` invalid Filters, or a `sources` Filter naming a Source Jobler does not search (body lists the known ones) |
| `GET /searches` | | Searches newest first: ID, status, reason, Filters, started/finished times, strong-Match count | |
| `GET /searches/{id}` | | the Search: status, Filters, Query Plans, failed Sources, ranked Jobs, each with its Match and `is_new` | `404` |
| `GET /searches/{id}/events` | | `text/event-stream`, per [Progress events](#progress-events-sse) | `404` |
| `POST /searches/{id}/resume` | | `202` | `404` · `409` completed, already running, or stopped before its first checkpoint |
| `GET /jobs` | | unchanged | |

- **Free-text `keywords` input is gone.** The Query Plan replaces it, and `include_keywords` is how the Candidate insists on a term. No client reads the old shape; the UI is milestone 8.
- **`503` responses leave `POST /searches`:** an unreachable model is now an interrupted Search with reason `model_unreachable`, seen in the stream and in `GET /searches/{id}`.
- **SSE:** the builder uses FastAPI's own SSE support if the installed version has it, otherwise `sse-starlette`. Either way it is imported only by the API package.

## Where the code sits

- **The planner:**
  - `contexts/job_discovery/query_plan.py`: the `QueryPlan` schema and building queries from it;
  - `contexts/job_discovery/query_planner.py`: the Structured LLM planner;
  - their prompts under `contexts/job_discovery/prompts/`.
- **Filters:** `contexts/job_discovery/filters.py` holds `Filters`, `Salary`, `Workplace` and Country Scope.
- **Search storage:** `contexts/job_discovery/search_store.py` for the Protocol and the in-memory store, `postgres_search_store.py` for Postgres.
- **The workflow:** `workflows/search_graph.py` holds the node functions as plain async functions over domain types, plus the `enough?` decision. It does not import LangGraph.
- **The LangGraph wrapper:** `infrastructure/langgraph_runner.py` is the only importer of `langgraph` and `langgraph-checkpoint-postgres`. It wires the nodes into a `StateGraph`, attaches the checkpointer and retry policies, and exposes `start(search_id, ...)`, `resume(search_id)` and the event stream behind a `SearchRunner` Protocol. A fake runner serves the API tests.
- **Retiring code:** `workflows/search.py` and `workflows/ranking.py` keep their reusable steps, called by the nodes. `search_and_rank`, the old blocking entry point, is removed.

The builder may adjust names within the import-linter layers. The import-linter contract for LangGraph names `infrastructure.langgraph_runner` as the only importer.

## Settings

| Setting | Default | Read by |
|---|---|---|
| `JOBLER_STRONG_MATCH_SCORE` | `60` | `enough?` |
| `JOBLER_ENOUGH_STRONG_MATCHES` | `10` | `enough?` |
| `JOBLER_MAX_SEARCH_ATTEMPTS` | `3`, 1–5 | `enough?` |
| `JOBLER_MAX_QUERIES_PER_ATTEMPT` | `5`, 1–20 | building queries |

`.env.example` documents each. The retry policy (3 attempts, exponential backoff), the SSE heartbeat (15 s) and the subscriber queue bound are named constants.

## Domain language

`CONTEXT.md` gains:

- **Strong Match:** a Match whose Match Score reaches the strong threshold (default 60). Broadening counts these.
- **Search attempt:** one pass of plan, fetch, rank and judge within a Search. Broadening starts the next.
- **Interrupted Search:** a Search that stopped before finishing, with a reason, and that the Candidate can resume from its last checkpoint.

The **Search** entry gains its statuses: running, completed, interrupted. The builder adds any other term the code needs.

## Tests

Synthetic Profiles and Listings only. LangGraph runs for real with an in-memory checkpointer in unit tests, and with the Postgres checkpointer in `postgres` tests.

- **Query Plan:**
  - queries built from a plan respect the cap and include titles first;
  - an invalid planner answer falls back to the Profile title;
  - the include and exclude keywords reach the prompt as data.
- **Filters:**
  - each Filter in the job store contract suite, on both stores;
  - Country Scope: each remote preference with unrestricted and restricted remote Jobs, the `workplaces` override of `not_wanted`, on-site and hybrid Jobs, and no preferred countries;
  - salary: a Job without a salary, or in another currency, passes and is labelled unverified.
- **Himalayas adapter:** country-name mapping, unknown names, salary parsing and missing salary, workplace always remote.
- **The graph, against fakes:**
  - enough strong Matches on attempt 1 → no Broadening;
  - too few → Broadening, up to the maximum and no further;
  - Broadening that yields no new query stops the loop;
  - Matches are unioned across attempts, best first, one per Job;
  - a failing Source is recorded, and the Search continues.
- **Durability:**
  - a node raising mid-graph leaves the Search `interrupted`; a resume finishes it, and the fake Source was fetched exactly once;
  - transient errors are retried before interrupting;
  - startup marks a `running` Search `interrupted` / `restarted`;
  - a second resume while the lock is held → `409` (`postgres`);
  - only one `running` Search at a time;
  - shutdown marks the Search `interrupted` / `shutdown`.
- **Events:**
  - the order: `snapshot`, `attempt_started`, `source_fetched`, `jobs_ranked`, then `job_judged` per Job, then `search_completed`;
  - a late subscriber gets a `snapshot` with what came before;
  - a client disconnect does not cancel the Search;
  - no event, and no error detail, echoes Profile or Job text.
- **New Jobs:** the first Search marks all Jobs new; the second marks only Jobs first seen since the first.
- **API:** every row of the endpoint table, with a fake runner.
- **Migration:** `0004` upgrades and downgrades cleanly, and `alembic check` is clean with the checkpoint tables present.
- **One `ollama` test:** the real planner returns a valid Query Plan for a synthetic Profile.

## Constraints

- Python 3.14. The architecture rules, clean code and import-linter layers of `CLAUDE.md` apply.
- Qwen's thinking mode stays off. Every LLM call is typed through the Structured LLM and the LLM Cache.
- **8 GB VRAM:** one Search at a time. The reranker stays on CPU.
- `make check` passes, as identical to CI. CI skips `ollama` and `models` tests; `postgres` tests run against the service container.
- The roadmap row moves as the milestone moves. This branch also carries the pending `.gitignore` change and marks milestone 3 done.
- **Diagrams:** the owner keeps `.archify/` out of this work. The search-graph diagram update is left to the owner.

## Left to the builder

- Exact LangGraph APIs: the `StateGraph` state type, the custom stream writer, `RetryPolicy`, the async Postgres checkpointer and its setup. Check current docs; they move fast.
- Prompt wording for planning and Broadening.
- The SQL shape of each Filter, and the indexes, checked with `EXPLAIN`.
- The broker's queue bound.
- Exact JSON shapes of the event payloads, within the table above.
