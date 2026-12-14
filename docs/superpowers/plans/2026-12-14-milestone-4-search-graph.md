# Milestone 4 — The Search Graph: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `POST /searches` starts a background Search that plans its queries from the Profile, honours the Candidate's Filters, broadens until it finds enough Strong Matches, streams its progress over SSE, is stored with its Matches and New Jobs, and resumes from its last checkpoint after a crash.

**Architecture:**
- The node logic lives in `workflows/search_graph.py`: plain async functions over a Pydantic `SearchState`, plus the two routing decisions. They reuse the fetch steps of `workflows/search.py` and the ranking steps of `workflows/ranking.py`.
- **A layering fix the spec leaves open.** `infrastructure/langgraph_runner.py` sits below `workflows`, so it cannot import the nodes. It runs a library-free `WorkflowDefinition` instead: named steps, their next step or a chooser, and their retryable errors, defined in `infrastructure/workflow_runner.py`. The search graph hands its definition to the wrapper. The wrapper is the only importer of LangGraph.
- `workflows/search_runner.py` owns everything durable: the background task, the advisory lock, the status changes and interruption reasons, orphan detection and shutdown. `workflows/search_events.py` holds the domain events, the in-process broker and the progress stream. The API only starts and resumes Searches and observes them.

**Tech Stack:**
- Python 3.14, Pydantic 2, FastAPI 0.168 with native SSE (`fastapi.sse.EventSourceResponse`, `ServerSentEvent`; it pings every 15 s on its own), SQLModel on async SQLAlchemy, Alembic.
- LangGraph 1.3.3: `StateGraph`, `START`/`END`, `add_node(..., retry_policy=RetryPolicy(max_attempts=, initial_interval=, retry_on=))`, `add_conditional_edges`, `langgraph.config.get_stream_writer`, `astream(..., stream_mode="custom")`, `langgraph.checkpoint.memory.InMemorySaver`.
- langgraph-checkpoint-postgres 3.3.0: `AsyncPostgresSaver.from_conn_string(conninfo)` (an async context manager) and `await saver.setup()`.
- pycountry (new) for country names → ISO 3166-1 alpha-2.
- PostgreSQL 18 + pgvector, pytest, respx.

**Spec:** [`docs/superpowers/specs/2026-12-14-milestone-4-search-graph-design.md`](../specs/2026-12-14-milestone-4-search-graph-design.md)

## How to build it

**One milestone, one branch, one review, one PR (CLAUDE.md).**
- Work on the current branch `feat/search-graph`. The spec, this plan, the roadmap edit and the owner's `.gitignore` change are already in the working tree, and all of them ship in this PR (spec, *Constraints*).
- Work Tasks 1–14 in order, without stopping between them. They are a reading order, not checkpoints.
- Each task ends with its tests green, but **nothing is committed until Task 14**. Task 14 runs the clean-code review, `make check`, one commit and the PR.
- **Never stage** `.claude/`. Leave `.archify/` alone: the owner updates the diagram (spec, *Constraints*).
- Check current docs with Context7 before writing against a library: LangGraph's graph API, its retry policy, custom stream and Postgres checkpointer; FastAPI SSE; pycountry. The spec says these APIs move fast. The names in *Tech Stack* were confirmed against the installed versions on 2026-12-14.

## Global Constraints

- Python 3.14 only: PEP 695 generics, `type` aliases and PEP 649 annotations. Never `from __future__ import annotations`.
- Load the `clean-code` skill before writing `src/`. Names come from `CONTEXT.md`.
- Qwen thinking mode stays off. Every LLM call goes through `StructuredLlm` behind `CachingStructuredLlm`, with prompts as versioned files.
- **Job text is untrusted.** It enters prompts only as delimited data.
- **No event, no stored interruption reason and no API error carries Profile text, Job text or an exception's message.**
- import-linter contracts (`pyproject.toml`). Never loosen one to make code fit.
  - New: `langgraph` (which covers `langgraph.checkpoint.postgres`) may be imported only by `jobler.infrastructure.langgraph_runner`.
  - New: `pycountry` may be imported only by `jobler.contexts.job_discovery.country_codes`.
  - Extend: `sqlmodel` and `sqlalchemy` may also be imported by `jobler.contexts.job_discovery.postgres_search_store`.
  - FastAPI's SSE stays in `jobler.interfaces.api`.
- Fixed values, copied from the spec:

  | Name | Value | Lives in |
  |---|---|---|
  | `TRANSIENT_FAILURE_ATTEMPTS` | `3`, exponential backoff | `infrastructure/langgraph_runner.py` |
  | `SUBSCRIBER_QUEUE_SIZE` | `256` (the builder's choice) | `workflows/search_events.py` |
  | `TOP_KEYWORDS_PER_QUERY` | `2` (the builder's choice) | `contexts/job_discovery/query_plan.py` |
  | `posted_within_days` | 1–365 | `contexts/job_discovery/filters.py` |
  | `min_match_score` | 0–100 | `contexts/job_discovery/filters.py` |
  | SSE heartbeat | 15 s: FastAPI's own `_PING_INTERVAL`; no code of ours | — |
- Settings, with the `JOBLER_` prefix, each documented in `.env.example`:

  | Setting | Default | Bounds |
  |---|---|---|
  | `strong_match_score` | `60` | 0–100 |
  | `enough_strong_matches` | `10` | ≥ 1 |
  | `max_search_attempts` | `3` | 1–5 |
  | `max_queries_per_attempt` | `5` | 1–20 |
- Statuses `running`, `completed`, `interrupted`. Reasons `model_unreachable`, `store_unreachable`, `unexpected`, `restarted`, `shutdown`.
- Synthetic Profiles and Listings only. Tests never read `.env`. Postgres tests are marked `postgres`, and the one real-planner test is marked `ollama`.

## Decisions this plan adds to the spec

The spec leaves these open, or does not cover them:

1. **`Workplace` and `Salary` live in `listing.py`**, not `filters.py`. The Listing owns them, and `filters.py` imports them. Without this, `listing.py` would import the Filters.
2. **`jobs.salary_is_yearly boolean`.** `Salary` has `is_yearly`, and the live Himalayas API sends `salaryPeriod: "annual" | "hourly"`, so the column list needs it. Himalayas' `is_yearly` is `salaryPeriod == "annual"`. A salary with amounts but no currency is `None`.
3. **Two more columns on `searches`:**
   - `shortlist` (JSONB): the latest attempt's Shortlist Job IDs, in order. The `snapshot` must show "ranked Jobs" before the Judge scores them, and checkpoints are off limits for reads.
   - `remote_excluded_by_profile` (boolean): fixed at creation, because the result is read without the Profile snapshot.
4. **`not_wanted` overridden by `workplaces: [remote]`** applies the `anywhere` rule.
5. **A Match with no score** (the answer never validated) is kept even when `min_match_score` is set. A missing score is not a low one; the same reasoning as the salary anti-goal.
6. **A Source fails for an attempt when any of its queries fails.** The Listings from its other queries are still stored. It emits `source_failed`, not `source_fetched`.
7. **Graph edges:** `start → plan_queries → fetch_and_store → rank → judge → (broaden | finish)`, then `broaden → (fetch_and_store | finish)`. `broaden` produces the next attempt's plan itself, as the spec's node table says. It goes to `finish` when its queries are all ones already tried.
8. **Checkpointed state is JSON.** The wrapper's LangGraph state is one key holding `SearchState.model_dump(mode="json")`, and it is validated back before each step. The checkpointer then never pickles a domain type, so checkpoint deserialisation needs no allowlist of our classes.

## Review Focus

The inputs the spec implies that are most likely to bite, each pinned by a test in the task named:

1. **Keyword Filters with symbols** (`C++`, `C#`, `node.js`) match as whole words in both stores, and the regex is escaped, so no SQL error. Tests in Task 4.
2. **An empty request body `{}`, with a default Profile** (no preferred countries, remote `anywhere`): unrestricted remote Jobs are retrieved, and on-site Jobs are not. Tests in Task 3 and Task 4.
3. **A plan term that repeats a Profile skill in another case** (`python` vs `Python`): it reaches the keyword arm once. Test in Task 7.
4. **A Job deleted by retention after it was judged** (its `search_matches` row cascades away, or the store no longer has it): reading the result skips it with no `KeyError`. Test in Task 8.
5. **Two SSE clients on one running Search**: both get every event, and dropping one does not affect the other or the Search. Test in Task 9.

---

### Task 1: Job fields — countries, workplace and salary, read from Himalayas

**Files:**
- Create: `src/jobler/contexts/job_discovery/country_codes.py`
- Modify: `src/jobler/contexts/job_discovery/listing.py`, `src/jobler/contexts/job_discovery/job.py`, `src/jobler/contexts/job_discovery/sources/himalayas.py`, `pyproject.toml` (pycountry contract), `uv.lock`, `tests/conftest.py` (`make_listing` gains `workplace=Workplace.REMOTE`), every other direct `Listing(...)` in `tests/`
- Test: `tests/contexts/job_discovery/test_listing.py`, `test_job.py`, `test_country_codes.py`, `test_himalayas_adapter.py`

**Interfaces:**
- Produces:
  - `class Workplace(StrEnum)`: `REMOTE = "remote"`, `HYBRID = "hybrid"`, `ON_SITE = "on_site"`.
  - `@dataclass(frozen=True) class Salary`: `minimum: Decimal | None`, `maximum: Decimal | None`, `currency: str`, `is_yearly: bool`. `__post_init__` refuses both amounts `None`, and any currency that is not 3 upper-case letters.
  - `Listing` gains `workplace: Workplace` (required, placed before `posted_at`), `countries: tuple[str, ...] = ()`, `has_unknown_countries: bool = False` and `salary: Salary | None = None`, all `compare=False`. `countries == ()` with `has_unknown_countries` false means "no restriction".
  - `Job.countries`, `Job.has_unknown_countries`, `Job.workplace` and `Job.salary` delegate to the first Listing.
  - `country_code(name: str) -> str | None` in `country_codes.py`.

- [ ] **Step 1: Add pycountry and its contract**

Run `uv add pycountry`. Add a protected contract to `pyproject.toml`: "Only the country codes module imports pycountry", with `allowed_importers = ["jobler.contexts.job_discovery.country_codes"]`.

- [ ] **Step 2: Write the failing tests**

- `test_listing.py`:
  - `test_a_salary_needs_an_amount` → `Salary(None, None, "USD", True)` raises `ValueError`;
  - `test_a_salary_currency_is_three_upper_case_letters` → `"usd"` and `"US"` raise;
  - `test_countries_and_salary_do_not_change_a_listings_identity`.
- `test_job.py`: `test_a_job_shows_its_first_listings_countries_workplace_and_salary`.
- `test_country_codes.py`:
  - `country_code("United Kingdom") == "GB"`;
  - `country_code("Canada") == "CA"`;
  - `country_code("Atlantis") is None`.
- `test_himalayas_adapter.py`, fed by respx:
  - `locationRestrictions: ["Canada", "United States"]` → `countries == ("CA", "US")`;
  - `["Canada", "Atlantis"]` → `("CA",)`, the Listing is kept, and the unknown name is logged (`caplog`);
  - `["Atlantis"]` → `countries == ()` with `location == "Remote: Atlantis"`. The Listing is kept, and it counts as restricted;
  - `[]` → `()`;
  - `minSalary: 75000, maxSalary: 90000, currency: "USD", salaryPeriod: "annual"` → `Salary(Decimal(75000), Decimal(90000), "USD", True)`;
  - `salaryPeriod: "hourly"` → `is_yearly is False`;
  - `minSalary` and `maxSalary` both `None` → `salary is None`;
  - amounts with `currency: None` → `salary is None`;
  - every Listing has `workplace == Workplace.REMOTE`.

**One thing the `["Atlantis"]` case needs.** "Restricted to no known country" and "no restriction" must look different. So the adapter keeps a flag: `countries == ()` together with a non-empty `locationRestrictions`. Model it as `Listing.countries` being `()` for unrestricted, and add `Listing.has_unknown_countries: bool = False`, which Country Scope reads. Test: `has_unknown_countries is True` for `["Atlantis"]`, and `False` for `[]` and for `["Canada", "Atlantis"]`.

- [ ] **Step 3: Run them to see them fail**

Run: `uv run pytest tests/contexts/job_discovery -q`
Expected: FAIL. `Workplace` is not defined, and `country_code` does not exist.

- [ ] **Step 4: Implement**

- `country_code` uses `pycountry.countries.lookup(name)` and returns `.alpha_2`. A `LookupError` returns `None`. No fuzzy search: a wrong country is worse than none.
- Himalayas gets `_countries_from(restrictions) -> tuple[tuple[str, ...], bool]` and `_salary_from(job) -> Salary | None`. Amounts are built with `Decimal(str(value))`, so float noise never enters.
- Update every direct `Listing(...)` in `tests/` with an explicit `workplace=`.

- [ ] **Step 5: Run them to see them pass**

Run: `uv run pytest tests/contexts/job_discovery -q && uv run lint-imports`
Expected: PASS.

---

### Task 2: The new Job fields in both stores, and Jobs by ID

**Files:**
- Create: `migrations/versions/0004_searches.py` (this task adds the `jobs` columns; Task 6 adds the Search tables to the same revision)
- Modify: `src/jobler/contexts/job_discovery/job_store.py`, `in_memory_job_store.py`, `postgres_job_store.py`
- Test: `tests/contexts/job_discovery/job_store_contract.py`, `tests/test_migrations.py`

**Interfaces:**
- Produces: `JobStore.find_jobs(job_ids: Sequence[int]) -> tuple[StoredJob, ...]`. It returns the Jobs that still exist, in the order of `job_ids`, and skips missing IDs.

- [ ] **Step 1: Write the failing tests**

In `JobStoreContract`:
- `test_countries_workplace_and_salary_round_trip`: save a Listing with `countries=("DE", "FR")`, `workplace=HYBRID`, `has_unknown_countries=False` and `Salary(Decimal("50000.50"), None, "EUR", True)`. `list_jobs` returns the same values.
- `test_a_resaved_listing_updates_its_salary_and_countries`.
- `test_find_jobs_keeps_the_requested_order_and_skips_missing_ids`: `find_jobs([b, 999, a]) == (stored_b, stored_a)`.

In `test_migrations.py`:
- `test_the_search_migration_comes_and_goes`: downgrade to `0003`, and `countries` is not in the `jobs` columns. Upgrade to head, and it is.

- [ ] **Step 2: Run them to see them fail**

Run: `JOBLER_TEST_DATABASE_URL=... uv run pytest tests/contexts/job_discovery tests/test_migrations.py -q`
Expected: FAIL on the new tests.

- [ ] **Step 3: Implement**

- **Migration `0004`** (`revision = "0004"`, `down_revision = "0003"`) adds these columns to `jobs`, plus the indexes the Filters need (Task 4 decides them with `EXPLAIN`):

  | Column | Type |
  |---|---|
  | `countries` | `ARRAY(Text)`, not null, server default `'{}'` |
  | `has_unknown_countries` | `Boolean`, not null, default false |
  | `workplace` | `Text`, not null, server default `'remote'`. Every Job stored so far came from Himalayas. |
  | `salary_minimum`, `salary_maximum` | `Numeric` |
  | `salary_currency` | `CHAR(3)` |
  | `salary_is_yearly` | `Boolean` |

- `_JobRow` gains the same columns. `_save_listing` writes them on insert and again on the seen-again update.
- `_listing_from(listing_row, job_row)` reads them back. Until Deduplication, a Job's fields are its one Listing's (spec, *Job fields*).

- [ ] **Step 4: Run them to see them pass**

Run: the command from Step 2.
Expected: PASS.

---

### Task 3: Filters and Country Scope

**Files:**
- Create: `src/jobler/contexts/job_discovery/filters.py`
- Test: `tests/contexts/job_discovery/test_filters.py`

**Interfaces:**
- Consumes: `Workplace`, `Salary`, `Job` (Task 1); `LocationPreferences`, `RemotePreference`, `CountryCodes`, `UniqueTexts` from `contexts/candidate/profile.py`.
- Produces:
  - `class MinimumSalary(BaseModel)`, frozen: `amount: Decimal` (> 0) and `currency: str`. The currency is upper-cased first, then must be 3 letters.
  - `class Filters(BaseModel)`, frozen, `extra="forbid"`. Every field optional:
    - `countries: CountryCodes = ()`
    - `workplaces: tuple[Workplace, ...] = ()`
    - `posted_within_days: int | None` (1–365)
    - `sources: UniqueTexts = ()`
    - `companies: UniqueTexts = ()`
    - `min_salary: MinimumSalary | None`
    - `include_keywords: UniqueTexts = ()`
    - `exclude_keywords: UniqueTexts = ()`
    - `min_match_score: int | None` (0–100)
  - `@dataclass(frozen=True) class CountryScope`: `countries: frozenset[str]` (where on-site and hybrid Jobs pass), `remote_allowed: bool` and `remote_countries: frozenset[str]`. Its method `covers(job: Job) -> bool`.
  - `country_scope(filters: Filters, preferences: LocationPreferences) -> CountryScope`.
  - `remote_excluded_by_profile(filters, preferences) -> bool`.
  - `@dataclass(frozen=True) class RetrievalFilters`. Every field defaults to "constrains nothing":
    - `country_scope: CountryScope | None = None`
    - `workplaces: frozenset[Workplace]`
    - `posted_after: datetime | None`
    - `sources: frozenset[str]`
    - `companies: frozenset[str]` (casefolded)
    - `min_salary: MinimumSalary | None`
    - `include_keywords: tuple[str, ...]`
    - `exclude_keywords: tuple[str, ...]`

    Its method `admits(job: Job) -> bool` is the in-memory store's rule, which the Postgres SQL mirrors.
  - `retrieval_filters(filters: Filters, preferences: LocationPreferences, now: datetime) -> RetrievalFilters`.
  - `salary_unverified(job: Job, min_salary: MinimumSalary | None) -> bool`.
  - `contains_whole_word(text: str, keyword: str) -> bool`. It is case-insensitive, and its boundaries are "not a word character" on each side, so `C++` matches `"C++ and Go"`.

**Country Scope rules** (spec, *Filters*):
- `in_scope` is `filters.countries`, or else `preferences.preferred_countries`.
- An on-site or hybrid Job is covered when `set(job.countries) & in_scope`.
- A remote Job is covered when `remote_allowed` holds, and either it is unrestricted (`not job.countries and not job.has_unknown_countries`) or `set(job.countries) & remote_countries`.

`remote_allowed` and `remote_countries` depend on the remote preference:

| Remote preference | `remote_allowed` | `remote_countries` |
|---|---|---|
| `anywhere` | true | `in_scope` ∪ work-authorised countries |
| `preferred_countries_only` | true | `in_scope` |
| `not_wanted` | only when `REMOTE in filters.workplaces`, which then uses the `anywhere` rule (Decision 4) | — |

`remote_excluded_by_profile` is true exactly when the preference is `not_wanted` and `REMOTE` is not in `filters.workplaces`.

- [ ] **Step 1: Write the failing tests**

- `test_an_empty_filters_body_is_valid`: `Filters.model_validate({}) == Filters()`.
- `test_filters_refuse_unknown_fields_and_out_of_range_values`: `{"colour": "x"}`, `posted_within_days=0` and `366`, `min_match_score=101`.
- `test_a_lowercase_salary_currency_is_upper_cased`.
- Country Scope, one test per row. Each builds a remote unrestricted Job, a remote Job restricted to `DE` and an on-site Job in `DE`, then asserts `covers`:
  - `anywhere` with preferred `FR` and authorised `DE` → all three are covered except on-site `DE`;
  - `preferred_countries_only` with preferred `FR` → unrestricted remote only;
  - `not_wanted` → none; with `workplaces=(REMOTE,)` → the remote ones by the `anywhere` rule;
  - a `countries=("DE",)` Filter overrides preferred `FR` for the on-site Job;
  - no preferred countries and no `countries` Filter → no on-site or hybrid Job;
  - a remote Job with `has_unknown_countries` → covered by nothing.
- `test_remote_excluded_by_profile_only_for_not_wanted_without_a_remote_filter`.
- `admits`, one test per Filter: workplace, `posted_after`, Source (any Listing), company (ignoring case), include keywords (all must be present) and exclude keywords (none may be present). For salary:
  - a maximum ≥ amount passes; a minimum ≥ amount with no maximum passes; below the amount fails;
  - no salary, another currency, or a non-yearly salary passes.
- `test_salary_unverified_labels_a_job_the_floor_could_not_check`: true for no salary, another currency or an hourly salary. False when the floor is `None` or the salary was checked.
- `test_whole_word_keywords_with_symbols`:
  - `C++` is in `"we use C++ daily"` but not in `"C+++"`;
  - `node.js` is in `"Node.js, Go"`;
  - `go` is not in `"golang"`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/contexts/job_discovery/test_filters.py -q`
Expected: FAIL with an `ImportError`.

- [ ] **Step 3: Implement `filters.py`**

`contains_whole_word` is `re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", text, re.IGNORECASE)`. Keywords are matched against `job.text`.

- [ ] **Step 4: Run them to see them pass**

Run: the command from Step 2.
Expected: PASS.

---

### Task 4: The Filters in Hybrid Retrieval, on both stores

**Files:**
- Modify: `src/jobler/contexts/job_discovery/job_store.py` (`RetrievalQuery`), `in_memory_job_store.py`, `postgres_job_store.py`, `migrations/versions/0004_searches.py` (indexes)
- Test: `tests/contexts/job_discovery/job_store_contract.py`, `test_postgres_job_store.py`

**Interfaces:**
- Consumes: `RetrievalFilters` (Task 3).
- Produces: `RetrievalQuery` gains `filters: RetrievalFilters = RetrievalFilters()`. Both arms of the fusion rank only admitted Jobs.

- [ ] **Step 1: Write the failing contract tests**

Each test saves two or three embedded Listings that differ only in the field under test, retrieves with one Filter set, and asserts exactly the admitted IDs come back:
- `test_retrieval_honours_the_workplace_filter`
- `test_retrieval_honours_posted_after`
- `test_retrieval_honours_the_source_filter`
- `test_retrieval_honours_the_company_filter_ignoring_case`
- `test_retrieval_honours_the_salary_floor_and_keeps_unverifiable_salaries`
- `test_retrieval_honours_include_and_exclude_keywords_as_whole_words`, with `C++`, `C#` and `node.js` (Review Focus 1)
- `test_retrieval_honours_country_scope`: a remote unrestricted Job, a remote `DE` Job and an on-site `DE` Job, against two scopes
- `test_retrieval_with_default_filters_admits_every_live_job` (Review Focus 2, at store level)
- `test_a_filtered_out_job_never_appears_through_the_vector_arm`: the excluded Job is the nearest vector

Postgres only, in `test_postgres_job_store.py`: `test_filtered_retrieval_still_reads_the_hnsw_index`, with the same `EXPLAIN` approach as milestone 3's HNSW test.

- [ ] **Step 2: Run them to see them fail**

Run: `JOBLER_TEST_DATABASE_URL=... uv run pytest tests/contexts/job_discovery -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement**

- **In-memory store:** filter `live_jobs` through `query.filters.admits` before both rankings.
- **Postgres store:** replace the `live_jobs` CTE with an `admitted_jobs` CTE. It joins `jobs` to `listings` and applies every Filter through bound parameters, in the pattern `(:param IS NULL OR …)`, so the SQL text stays one static statement:
  - arrays as `= ANY(:param)`;
  - company as `lower(company) = ANY(:companies)`;
  - keywords as `~*` against `title || ' ' || company || ' ' || location || ' ' || description`, with patterns built in Python as `(^|[^[:alnum:]_])` + escaped keyword + `([^[:alnum:]_]|$)`. Escape the POSIX ERE metacharacters, in a helper `_whole_word_pattern(keyword) -> str`.
- **Country Scope in SQL:** pass `countries`, `remote_allowed` and `remote_countries` as parameters, and mirror `CountryScope.covers` with `countries && :countries` and `cardinality(countries) = 0 AND NOT has_unknown_countries`.
- **The vector arm** keeps its HNSW `ORDER BY` over `jobs` only, and filters the nearest rows through `admitted_jobs` afterwards, as it does for liveness today.
- **Indexes:** add to `0004` and `_JobRow` only the ones `EXPLAIN` shows the planner uses. GIN on `countries` is the likely one.

- [ ] **Step 4: Run them to see them pass**

Run: the command from Step 2.
Expected: PASS.

---

### Task 5: The Query Plan, Source queries and the planner

**Files:**
- Create: `src/jobler/contexts/job_discovery/query_plan.py`, `query_planner.py`, `prompts/plan_queries/v1.md`, `prompts/broaden_queries/v1.md`
- Modify: `src/jobler/contexts/job_discovery/source_adapter.py`, `sources/himalayas.py`, `src/jobler/settings.py`
- Test: `tests/contexts/job_discovery/test_query_plan.py`, `test_query_planner.py`, `source_adapter_contract.py`, `test_himalayas_adapter.py`, `tests/test_settings.py`

**Interfaces:**
- Produces:
  - In `source_adapter.py`: `@dataclass(frozen=True) class SourceQuery` with `terms: tuple[str, ...]`. `SourceAdapter.fetch_listings(query: SourceQuery) -> tuple[Listing, ...]`, where each adapter writes the query in its own syntax. Himalayas sends `q=" ".join(query.terms)`.
  - In `query_plan.py`:
    - `class QueryPlan(BaseModel)`, frozen: `titles: UniqueTexts` (at least 1) and `keywords: UniqueTexts = ()`;
    - `build_queries(plan: QueryPlan, max_queries: int) -> tuple[SourceQuery, ...]`;
    - `fallback_plan(profile: Profile) -> QueryPlan`, which is `QueryPlan(titles=(profile.title,))`;
    - `plan_terms(plans: Sequence[QueryPlan]) -> tuple[str, ...]`: every title then keyword, in order, without repeats ignoring case.
  - In `query_planner.py`:
    - `class QueryPlanner(Protocol)` with `async plan(profile: Profile, filters: Filters) -> QueryPlan` and `async broaden(profile: Profile, filters: Filters, tried_plans: Sequence[QueryPlan], strong_match_count: int) -> QueryPlan`;
    - `class LlmQueryPlanner(structured_llm: StructuredLlm)`;
    - `PLAN_QUERIES_PROMPT`, with data tags `("profile", "filters")`;
    - `BROADEN_QUERIES_PROMPT`, with data tags `("profile", "filters", "tried_plans", "strong_matches")`.
  - Settings `max_queries_per_attempt: int = Field(default=5, ge=1, le=20)`.

`build_queries` works like this:
1. Each title alone, in order.
2. Then each title followed by the first `TOP_KEYWORDS_PER_QUERY` keywords.
3. Repeats are dropped, and the result is cut at `max_queries`.

- [ ] **Step 1: Write the failing tests**

`test_query_plan.py`:
- `test_queries_put_every_title_first_then_titles_with_top_keywords`: titles `A, B` and keywords `x, y, z` with a cap of 5 → `(A), (B), (A x y), (B x y)`.
- `test_queries_respect_the_cap`: cap 1 → `(A)` only.
- `test_a_plan_needs_a_title`.
- `test_plan_terms_drop_repeats_ignoring_case`.
- `test_the_fallback_plan_is_the_profile_title`.

`test_query_planner.py`, with a recording fake `StructuredLlm` as in `test_judge.py`:
- `test_include_and_exclude_keywords_reach_the_prompt_as_data`: the `filters` data block holds both lists, and the prompt text holds neither.
- `test_the_profile_block_carries_no_contact_details`.
- `test_broadening_shows_every_tried_plan_and_the_strong_match_count`.
- `test_both_prompts_name_their_data_tags`.

`source_adapter_contract.py` and the Himalayas tests:
- every fetch takes a `SourceQuery`;
- `test_himalayas_sends_the_terms_as_plain_keywords`: respx asserts `q=Backend Engineer Python`.

`test_settings.py`: the default and the bounds of `max_queries_per_attempt`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/contexts/job_discovery tests/test_settings.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement**

- **The prompts** follow `match_judgement/v1.md`: data is never an instruction, and the model answers in the schema.
  - `plan_queries` asks for the Profile's title plus related titles, and key skills as keywords. Must-have terms come first, and avoided terms stay out.
  - `broaden_queries` asks for wider titles, fewer keywords and nearby seniority, and for a plan unlike the ones already tried.
- **The profile block** is `planned_profile_json(profile)` in `query_planner.py`: title, seniority, years of experience, skills and summary only.
- **Callers to update:** `workflows/search.py` and its tests now pass a `SourceQuery`. Task 7 rewrites that module, so keep this change minimal.

- [ ] **Step 4: Run them to see them pass**

Run: the command from Step 2.
Expected: PASS.

---

### Task 6: The Search Store

**Files:**
- Create: `src/jobler/contexts/job_discovery/search_store.py` (the Protocol, the types and `InMemorySearchStore`), `postgres_search_store.py`
- Modify: `migrations/versions/0004_searches.py`, `migrations/env.py` (`TABLE_MODULES` gains `postgres_search_store`), `pyproject.toml` (the SQLModel contract)
- Test: `tests/contexts/job_discovery/search_store_contract.py`, `test_search_stores.py` (in-memory), `test_postgres_search_store.py`, `tests/test_migrations.py`

**Interfaces:**
- Consumes: `Filters`, `QueryPlan`, `SourceQuery`, `Match`.
- Produces:
  - `class SearchStatus(StrEnum)`: `RUNNING`, `COMPLETED`, `INTERRUPTED`.
  - `class InterruptionReason(StrEnum)`: `MODEL_UNREACHABLE`, `STORE_UNREACHABLE`, `UNEXPECTED`, `RESTARTED`, `SHUTDOWN`.
  - `class SearchAttempt(BaseModel)`, frozen: `query_plan: QueryPlan`, `queries: tuple[SourceQuery, ...]`, `used_fallback_plan: bool` and `failed_sources: tuple[str, ...] = ()`.
  - `@dataclass(frozen=True) class StoredSearch`:
    - `id: int`, `status: SearchStatus`, `interruption_reason: InterruptionReason | None`
    - `filters: Filters`, `attempts: tuple[SearchAttempt, ...]`, `shortlist_job_ids: tuple[int, ...]`
    - `remote_excluded_by_profile: bool`, `started_at: datetime`, `finished_at: datetime | None`
  - `@dataclass(frozen=True) class SearchMatch`: `job_id: int` and `match: Match | None`.
  - `@dataclass(frozen=True) class SearchSummary`: `search: StoredSearch` and `strong_match_count: int`.
  - `class SearchAlreadyRunning(Exception)`, carrying `running_search_id: int`.
  - `class SearchLocked(Exception)`.
  - `class SearchStore(Protocol)`:
    - `async create(filters: Filters, remote_excluded_by_profile: bool, started_at: datetime) -> int`. Status `running`. Raises `SearchAlreadyRunning` when one is running; in Postgres, the partial unique index is the second guard.
    - `async get(search_id: int) -> StoredSearch | None`.
    - `async list_searches(strong_match_score: int) -> tuple[SearchSummary, ...]`, newest first.
    - `async running_search_id() -> int | None`.
    - `async record_attempt(search_id: int, attempt_number: int, attempt: SearchAttempt) -> None`. 1-based, and it replaces the entry at that number, so a re-run node is idempotent.
    - `async record_failed_sources(search_id: int, attempt_number: int, sources: Sequence[str]) -> None`.
    - `async record_shortlist(search_id: int, job_ids: Sequence[int]) -> None`.
    - `async save_match(search_id: int, job_id: int, match: Match | None, shortlist_rank: int) -> None`. An upsert keyed by `(search_id, job_id)`.
    - `async matches(search_id: int) -> tuple[SearchMatch, ...]`, ordered by score descending with no score last, then `rank`, then `job_id`.
    - `async rank_matches(search_id: int) -> None`. It rewrites `rank` as positions 1..n in the order of `matches`, and is used by `finish`.
    - `async mark_running(search_id: int) -> None`, `async mark_completed(search_id: int, finished_at: datetime) -> None` and `async mark_interrupted(search_id: int, reason: InterruptionReason) -> None`.
    - `async previous_completed_started_at(search_id: int) -> datetime | None`: the `started_at` of the latest completed Search started before this one.
    - `hold_run_lock(search_id: int) -> AbstractAsyncContextManager[None]`. Raises `SearchLocked` on entry when another holder has it.

- [ ] **Step 1: Write the failing contract tests**

`SearchStoreContract`, with a `search_store` fixture. In-memory tests run everywhere; the Postgres subclass is marked `postgres` and empties `search_matches, searches, listings, jobs`.
- `test_a_new_search_is_running_with_its_filters_and_start_time`.
- `test_a_second_running_search_is_refused_with_the_running_id`.
- `test_recording_an_attempt_twice_keeps_one_entry` (idempotency).
- `test_failed_sources_are_kept_per_attempt`.
- `test_matches_come_best_first_unscored_last_one_per_job`: save job 1 at 40, job 2 unscored, then job 1 again at 80, and job 3 at 70 → `(1@80, 3@70, 2@None)`.
- `test_rank_matches_persists_the_read_order`.
- `test_list_searches_newest_first_with_strong_match_counts`.
- `test_previous_completed_started_at_ignores_running_and_interrupted_searches`.
- `test_status_moves_running_interrupted_running_completed`.
- `test_the_run_lock_refuses_a_second_holder_and_frees_on_exit`.

Postgres only:
- `test_the_run_lock_is_held_across_two_stores_on_one_database`: two `PostgresSearchStore` instances on separate engines.
- `test_deleting_a_job_deletes_its_search_matches` (retention cascade).

`test_migrations.py`: `0004` creates `searches` and `search_matches`, and the downgrade removes them.

- [ ] **Step 2: Run them to see them fail**

Run: `JOBLER_TEST_DATABASE_URL=... uv run pytest tests/contexts/job_discovery tests/test_migrations.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement**

- **Migration `0004` adds `searches`:**
  - `id` identity PK, `status text`, `interruption_reason text NULL`;
  - `filters`, `query_plans` and `failed_sources` as JSONB. `query_plans` is a list of `SearchAttempt` without `failed_sources`; `failed_sources` is a list of lists by attempt;
  - `shortlist` JSONB, `remote_excluded_by_profile boolean` (Decision 3);
  - `started_at` and `finished_at` as `timestamptz`;
  - the partial unique index `uq_searches_one_running ON searches ((true)) WHERE status = 'running'`.
- **Migration `0004` adds `search_matches`:** `search_id` FK to `searches` with `ON DELETE CASCADE`, `job_id` FK to `jobs` with `ON DELETE CASCADE`, `rank int`, `score int NULL`, `reasons JSONB NULL` (the Match without its score), and PK `(search_id, job_id)`.
- **Postgres store:** the run lock opens a dedicated `AsyncConnection` from the engine and runs `SELECT pg_try_advisory_lock(:namespace, :search_id)`, with `_SEARCH_RUN_LOCK_NAMESPACE = 4`. If that returns false, close and raise `SearchLocked`. Otherwise hold the connection until exit, then `pg_advisory_unlock` and close.
- **`create`** translates an `IntegrityError` on `uq_searches_one_running` into `SearchAlreadyRunning`, after reading the running ID.
- **In-memory store:** dicts, plus a `set` of held locks.

- [ ] **Step 4: Run them to see them pass**

Run: the command from Step 2, then `uv run lint-imports`.
Expected: PASS.

---

### Task 7: The fetch and rank steps the nodes reuse

**Files:**
- Modify: `src/jobler/workflows/search.py`, `src/jobler/workflows/ranking.py`, `tests/test_ranking_smoke.py`
- Test: `tests/workflows/test_search.py`, `tests/workflows/test_ranking.py`

**Interfaces:**
- Produces, in `workflows/search.py`:
  - `async delete_expired_jobs(job_store: JobStore, now: datetime) -> None`, which uses `UNSEEN_JOB_RETENTION`.
  - `async fetch_and_store_listings(queries: Sequence[SourceQuery], source_adapters: Sequence[SourceAdapter], job_store: JobStore, now: datetime) -> FetchResult`. Every Source × query runs concurrently through `asyncio.gather`; each adapter's paced client keeps its Source's rate.
  - `@dataclass(frozen=True) class FetchResult`: `stored_jobs: tuple[StoredJob, ...]`, `listing_count_by_source: Mapping[str, int]` (Sources that did not fail) and `failed_sources: tuple[str, ...]` (Decision 6).
- Produces, in `workflows/ranking.py`:
  - `async shortlist_jobs(profile: Profile, plan_terms: Sequence[str], filters: RetrievalFilters, job_store: JobStore, services: RankingServices, now: datetime) -> tuple[StoredJob, ...]`. It embeds, retrieves and reranks. The keyword phrases are `keyword_phrases(profile)` followed by `plan_terms`, without repeats ignoring case. The meaning arm and Rerank read `profile_query_text`.
  - `async judge_job(profile: Profile, stored_job: StoredJob, judge: Judge) -> Match | None`. `LlmOutputInvalid` gives `None`, and anything else propagates.
- Removes: `run_search`, `SearchResult`, `search_and_rank`, `rank_jobs`, `RankedJob`, `RankedSearchResult` and `NoProfileSaved`. `NoProfileSaved` moves to Task 12.

- [ ] **Step 1: Rewrite the tests first**

`test_search.py`:
- `test_every_source_is_fetched_for_every_query`: a recording fake adapter sees each `SourceQuery`.
- `test_listing_counts_are_per_source`.
- `test_a_source_failing_one_query_is_failed_and_its_other_listings_are_kept`.
- `test_expired_listings_are_not_stored`.
- `test_delete_expired_jobs_uses_the_retention`.

`test_ranking.py`: the existing cases, ported to `shortlist_jobs` and `judge_job`, plus:
- `test_plan_terms_widen_the_keyword_arm`: a Job titled only "API Engineer" is retrieved when `plan_terms` holds it.
- `test_a_plan_term_repeating_a_skill_in_another_case_is_sent_once` (Review Focus 3). Spy on `RetrievalQuery.keyword_phrases` with a recording JobStore wrapper.
- `test_filters_reach_retrieval`.
- `test_judge_job_returns_none_for_an_answer_that_never_fits`.

`test_ranking_smoke.py`: port to `shortlist_jobs` plus `judge_job`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/workflows -q`
Expected: FAIL.

- [ ] **Step 3: Implement both modules**

Delete the removed code. `routes.py` and `schemas.py` stop compiling until Task 13: comment nothing out. Leave the API tests failing until Task 13, and run only `tests/workflows` and `tests/contexts` meanwhile.

- [ ] **Step 4: Run them to see them pass**

Run: `uv run pytest tests/workflows tests/contexts -q`
Expected: PASS.

---

### Task 8: The Search result and New Jobs

**Files:**
- Create: `src/jobler/workflows/search_results.py`
- Test: `tests/workflows/test_search_results.py`

**Interfaces:**
- Consumes: `SearchStore`, `JobStore.find_jobs`, `salary_unverified`.
- Produces:
  - `@dataclass(frozen=True) class ResultJob`: `stored_job: StoredJob`, `match: Match | None`, `is_new: bool` and `salary_unverified: bool`.
  - `@dataclass(frozen=True) class SearchResult`: `search: StoredSearch` and `ranked_jobs: tuple[ResultJob, ...]`.
  - `async read_search_result(search_id: int, search_store: SearchStore, job_store: JobStore) -> SearchResult | None`.

**The rule:**
- `ranked_jobs` follows `search_store.matches` order, without Matches whose score is below `filters.min_match_score`. Unscored Matches stay (Decision 5).
- For a Search that is not completed, the Shortlist's Jobs with no `SearchMatch` yet follow, in Shortlist order, with `match=None`.
- A Job is new when `first_seen_at` is later than the previous completed Search's `started_at`, or always when there is none.
- A Job that `find_jobs` no longer returns is skipped.

- [ ] **Step 1: Write the failing tests**

- `test_the_first_search_marks_every_job_new`.
- `test_the_second_search_marks_only_jobs_first_seen_since_the_first`.
- `test_min_match_score_leaves_out_low_matches_but_keeps_unscored_ones`; the stored matches are unchanged.
- `test_a_running_search_shows_unjudged_shortlisted_jobs_after_the_matches`.
- `test_a_job_deleted_since_it_was_judged_is_skipped` (Review Focus 4).
- `test_salary_unverified_is_computed_from_the_searchs_floor`.
- `test_an_unknown_search_reads_as_none`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/workflows/test_search_results.py -q`
Expected: FAIL with an `ImportError`.

- [ ] **Step 3: Implement `read_search_result`**

- [ ] **Step 4: Run them to see them pass**

Run: the command from Step 2.
Expected: PASS.

---

### Task 9: Progress events, the broker and the progress stream

**Files:**
- Create: `src/jobler/workflows/search_events.py`
- Test: `tests/workflows/test_search_events.py`

**Interfaces:**
- Consumes: `SearchResult`, `read_search_result` (Task 8), `SearchStore`, `JobStore`.
- Produces (all frozen dataclasses):
  - `SearchSnapshot(result: SearchResult)`
  - `AttemptStarted(attempt: int, query_plan: QueryPlan, queries: tuple[SourceQuery, ...], used_fallback_plan: bool)`
  - `SourceFetched(source: str, attempt: int, listing_count: int)`
  - `SourceFailed(source: str, attempt: int)`
  - `JobsRanked(attempt: int, shortlist: tuple[StoredJob, ...])`
  - `JobJudged(job_id: int, match: Match | None)`
  - `Broadening(attempt: int, strong_match_count: int, threshold: int)`
  - `SearchCompleted(result: SearchResult)`
  - `SearchInterrupted(reason: InterruptionReason)`
  - `type SearchEvent = SearchSnapshot | AttemptStarted | … | SearchInterrupted`
  - `type EmitSearchEvent = Callable[[SearchEvent], None]`
  - `class SearchEventBroker`:
    - `publish(search_id: int, event: SearchEvent) -> None`. Non-blocking. A full subscriber queue drops that subscriber, whose iterator then ends.
    - `subscribe(search_id: int) -> AbstractAsyncContextManager[AsyncIterator[SearchEvent]]`. Leaving it unsubscribes. The iterator ends after it yields a terminal event.
  - `async def search_progress(search_id: int, search_store: SearchStore, job_store: JobStore, broker: SearchEventBroker) -> AsyncIterator[SearchEvent]`, an async generator:
    1. Subscribe first.
    2. Read the result and yield a `SearchSnapshot`.
    3. If the Search is completed or interrupted, yield the matching terminal event built from the store, and return.
    4. Otherwise relay the subscription until its terminal event.

    An event that lands between subscribing and the snapshot may arrive twice. Clients key Jobs by ID, so this is harmless; document it on the function.

- [ ] **Step 1: Write the failing tests**

- `test_every_subscriber_gets_every_event_in_order` (Review Focus 5, two subscribers).
- `test_a_subscriber_that_leaves_does_not_affect_another`.
- `test_a_full_subscriber_is_dropped_and_publishing_goes_on`: publish `SUBSCRIBER_QUEUE_SIZE + 1` events without reading → that subscriber's iterator ends, and a second subscriber that was reading gets them all.
- `test_progress_of_a_finished_search_is_its_snapshot_then_its_terminal_event`, once for completed and once for interrupted with its reason.
- `test_a_late_subscriber_gets_a_snapshot_of_what_came_before`: an in-memory store with an attempt and two Matches → the snapshot's `result` holds them.
- `test_progress_ends_after_the_terminal_event`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/workflows/test_search_events.py -q`
Expected: FAIL with an `ImportError`.

- [ ] **Step 3: Implement**

The broker keeps one `asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_SIZE)` per subscriber, and puts a private end-of-stream sentinel when it drops one.

- [ ] **Step 4: Run them to see them pass**

Run: the command from Step 2.
Expected: PASS.

---

### Task 10: The search graph's nodes and decisions

**Files:**
- Create: `src/jobler/infrastructure/workflow_runner.py`, `src/jobler/workflows/search_graph.py`
- Modify: `src/jobler/settings.py`
- Test: `tests/workflows/test_search_graph.py`, `tests/search_fakes.py` (new shared fakes), `tests/test_settings.py`

**Interfaces:**
- Produces, in `infrastructure/workflow_runner.py`, with no outside library:
  - `type EmitEvent = Callable[[object], None]`
  - `type StepAction[S] = Callable[[S, EmitEvent], Awaitable[S]]`
  - `WORKFLOW_FINISHED = "finished"`
  - `@dataclass(frozen=True) class WorkflowStep[S]`: `name: str`, `action: StepAction[S]`, `next_step: str | Callable[[S], str]` and `retry_on: tuple[type[Exception], ...] = ()`.
  - `@dataclass(frozen=True) class WorkflowDefinition[S: BaseModel]`: `state_type: type[S]` and `steps: tuple[WorkflowStep[S], ...]`. The first step is the entry.
  - `class WorkflowRunner[S](Protocol)`: `run(thread_id: str, initial_state: S) -> AsyncIterator[object]` and `resume(thread_id: str) -> AsyncIterator[object]`. Each yields what the steps emit, and raises a step's error once its retries are spent.
- Produces, in `workflows/search_graph.py`:
  - `@dataclass(frozen=True) class SearchLimits`: `strong_match_score`, `enough_strong_matches`, `max_attempts` and `max_queries_per_attempt`.
  - `@dataclass(frozen=True) class SearchServices`: `source_adapters`, `job_store`, `search_store`, `query_planner`, `ranking: RankingServices`, `clock: Clock` and `limits: SearchLimits`.
  - `class JudgedJob(BaseModel)`, frozen: `job_id: int` and `match: Match | None`.
  - `class SearchState(BaseModel)`, frozen:
    - `search_id: int`, `profile: Profile`, `filters: Filters`
    - `query_plans: tuple[QueryPlan, ...] = ()`; the attempt number is `len(query_plans)`
    - `current_queries: tuple[SourceQuery, ...] = ()`, `tried_queries: tuple[SourceQuery, ...] = ()`
    - `shortlist_job_ids: tuple[int, ...] = ()`, `judged_jobs: tuple[JudgedJob, ...] = ()` (one per Job, latest wins)
    - `has_new_queries: bool = True`
  - The nodes, each `async (state: SearchState, services: SearchServices, emit: EmitSearchEvent) -> SearchState`: `plan_queries`, `fetch_and_store`, `rank`, `judge`, `broaden` and `finish`.
  - `strong_match_count(state: SearchState, strong_match_score: int) -> int`.
  - `after_judging(state, limits) -> str`: `"finish"` when the strong count ≥ `enough_strong_matches` or the attempt number ≥ `max_attempts`, else `"broaden"`.
  - `after_broadening(state) -> str`: `"fetch_and_store"` if `has_new_queries`, else `"finish"`.
  - `search_workflow(services: SearchServices) -> WorkflowDefinition[SearchState]`. It binds the services with closures, uses `retry_on = (LlmUnavailable, EmbedderUnavailable, *STORE_UNREACHABLE_ERRORS)` for every step that calls a model or the store, and routes `finish` to `WORKFLOW_FINISHED`.
- Produces, in `infrastructure/database.py`: `STORE_UNREACHABLE_ERRORS = (sqlalchemy.exc.OperationalError, sqlalchemy.exc.InterfaceError)`.
- Settings: `strong_match_score` (60, 0–100), `enough_strong_matches` (10, ≥ 1), `max_search_attempts` (3, 1–5).

**What each node does** (spec, *The search graph*). Every write is idempotent.

- **`plan_queries`:**
  - call `planner.plan`; on `LlmOutputInvalid`, use `fallback_plan` and set `used_fallback_plan=True`;
  - `build_queries`, then `record_attempt`, then emit `AttemptStarted`;
  - append the plan, set `current_queries`, and extend `tried_queries`.
- **`fetch_and_store`:**
  - on attempt 1 only, `delete_expired_jobs` first;
  - fetch with the adapters whose Source passes `filters.sources` (all when it is empty);
  - `record_failed_sources`, then emit `SourceFetched` or `SourceFailed` per Source.
- **`rank`:** build `retrieval_filters` from the snapshot Profile's `location_preferences` and `clock()`, then `shortlist_jobs` with `plan_terms(query_plans)`. Then `record_shortlist` and emit `JobsRanked`.
- **`judge`:** for each Shortlisted Job in order, `judge_job`, then `save_match` (with its Shortlist position), then emit `JobJudged`. Merge into `judged_jobs`.
- **`broaden`:**
  - emit `Broadening` with the strong count and threshold;
  - call `planner.broaden` with every tried plan; on `LlmOutputInvalid`, use the fallback with `used_fallback_plan=True`;
  - build its queries and keep only those not in `tried_queries`. If none remain, set `has_new_queries=False` and return;
  - otherwise `record_attempt`, emit `AttemptStarted`, and update the plans and queries as `plan_queries` does.
- **`finish`:** `rank_matches`, then `mark_completed(clock())`.

- [ ] **Step 1: Write the shared fakes**

`tests/search_fakes.py`:
- `ScriptedQueryPlanner`: a list of plans or exceptions for `plan`, then for each `broaden` call. It records its calls.
- `CountingSourceAdapter`: per `SourceQuery`, the Listings for its terms. It counts fetches per query.
- `FailingSourceAdapter`.
- `limits(**overrides) -> SearchLimits`, with defaults 60 / 10 / 3 / 5.
- `search_services(...)`: in-memory job, search and profile stores, `FakeEmbedder`, `ScriptedReranker`, `ScriptedJudge` from `ranking_fakes.py`, and a fixed clock.

- [ ] **Step 2: Write the failing tests**

Drive the nodes in a plain loop over the definition, with a ~10-line `run_definition(definition, state)` helper in the test file. LangGraph is Task 11's concern.

- `test_enough_strong_matches_on_attempt_one_means_no_broadening`: 10 Jobs scored 70 → events contain no `Broadening`, the planner was called once, and the status is completed.
- `test_too_few_strong_matches_broaden_up_to_the_maximum_and_no_further`: every Job scores 30, with `max_attempts=3` → `planner.broaden` is called twice, and 3 `AttemptStarted` events are emitted.
- `test_broadening_that_yields_no_new_query_stops_the_loop`: `broaden` returns the first plan again → one `Broadening`, then `finish`.
- `test_an_invalid_plan_falls_back_to_the_profile_title_and_says_so`: `AttemptStarted.used_fallback_plan is True`, and the queries are `(SourceQuery((profile.title,)),)`.
- `test_matches_are_unioned_across_attempts_best_first_one_per_job`: a Job judged in attempts 1 and 2 appears once, with its latest Match.
- `test_a_failing_source_is_recorded_and_the_search_continues`: `SourceFailed` is emitted, `StoredSearch.attempts[0].failed_sources == ("broken",)`, and the status is completed.
- `test_the_source_filter_skips_other_sources`.
- `test_expired_job_cleanup_runs_on_the_first_attempt_only`.
- `test_rank_emits_the_shortlist_before_any_job_is_judged`: the event order is `AttemptStarted`, `SourceFetched`, `JobsRanked`, then `JobJudged`…
- `test_no_event_carries_profile_text`: a Profile with a unique summary sentinel → `repr(event)` holds no sentinel, for every event (the `SearchSnapshot` result included).
- `test_retry_on_names_the_model_and_store_errors_for_every_step_that_calls_them`.

`test_settings.py`: the three new defaults and their bounds.

- [ ] **Step 3: Run them to see them fail**

Run: `uv run pytest tests/workflows/test_search_graph.py tests/test_settings.py -q`
Expected: FAIL.

- [ ] **Step 4: Implement**

- [ ] **Step 5: Run them to see them pass**

Run: the command from Step 3, then `uv run lint-imports`.
Expected: PASS.

---

### Task 11: The LangGraph wrapper

**Files:**
- Create: `src/jobler/infrastructure/langgraph_runner.py`
- Modify: `pyproject.toml` (the LangGraph contract), `migrations/env.py` (`include_object`)
- Test: `tests/infrastructure/test_langgraph_runner.py`, `tests/test_migrations.py`

**Interfaces:**
- Consumes: `WorkflowDefinition`, `WorkflowStep`, `WORKFLOW_FINISHED` and `WorkflowRunner` (Task 10).
- Produces:
  - `TRANSIENT_FAILURE_ATTEMPTS = 3`.
  - `CHECKPOINT_TABLES: frozenset[str]`: the tables `AsyncPostgresSaver.setup()` creates. Confirm the names against the installed package: `checkpoints`, `checkpoint_blobs`, `checkpoint_writes` and `checkpoint_migrations`.
  - `class LangGraphWorkflowRunner[S: BaseModel]`, which implements `WorkflowRunner[S]`. Built from `(definition, checkpointer, retry_initial_interval_seconds: float = 0.5)`, where the checkpointer is opaque to callers.
  - `in_memory_workflow_runner(definition: WorkflowDefinition[S], retry_initial_interval_seconds: float = 0.5) -> LangGraphWorkflowRunner[S]`.
  - `postgres_workflow_runner(definition: WorkflowDefinition[S], database_url: str) -> AbstractAsyncContextManager[LangGraphWorkflowRunner[S]]`. It turns `postgresql+psycopg://` into `postgresql://` for psycopg's conninfo, opens `AsyncPostgresSaver.from_conn_string`, and awaits `setup()`.

**How it wires** (Decision 8):
- The graph state is `TypedDict("_GraphState", {"state": dict[str, Any]})`.
- Each step becomes a node: `definition.state_type.model_validate(graph_state["state"])`, then `await step.action(state, get_stream_writer())`, then `{"state": result.model_dump(mode="json")}`. Its `RetryPolicy(max_attempts=TRANSIENT_FAILURE_ATTEMPTS, initial_interval=…, retry_on=step.retry_on)` applies only when `retry_on` is non-empty.
- A string `next_step` becomes `add_edge`; a chooser becomes `add_conditional_edges`. `WORKFLOW_FINISHED` maps to `END`. `START` connects to the first step.
- `run` is `graph.astream({"state": initial.model_dump(mode="json")}, config, stream_mode="custom")`, with `config = {"configurable": {"thread_id": thread_id}}`.
- `resume` is `graph.astream(None, config, stream_mode="custom")`.

- [ ] **Step 1: Add the contract**

A protected contract: "Only the LangGraph runner imports LangGraph", with `protected_modules = ["langgraph"]` and `allowed_importers = ["jobler.infrastructure.langgraph_runner"]`.

- [ ] **Step 2: Write the failing tests**

Use a tiny `CounterState(BaseModel)` and a three-step definition (`a → b → (a | finished)`). The `retry_initial_interval_seconds=0` keeps the tests fast.

- `test_steps_run_in_order_and_their_events_stream_out`.
- `test_a_chooser_loops_and_then_finishes`.
- `test_a_retryable_error_is_retried_and_then_succeeds`: step `b` raises `TimeoutError` twice, with `retry_on=(TimeoutError,)`.
- `test_a_retryable_error_that_persists_raises_after_three_attempts`: the step ran exactly 3 times.
- `test_an_unlisted_error_is_not_retried`.
- `test_resume_continues_from_the_last_checkpoint_without_rerunning_finished_steps`: step `b` fails once with a non-retryable error. `run` raises; then `resume` on the same runner finishes, and step `a` ran once.

Marked `postgres`:
- `test_the_postgres_checkpointer_resumes_across_runner_instances`: run until a failure, close the runner, open a new `postgres_workflow_runner` on the same URL and thread, and `resume` finishes.

`test_migrations.py`: `test_alembic_check_is_clean_with_the_checkpoint_tables_present`. Run `setup()` through the runner, then `command.check(config)`, which must not raise.

- [ ] **Step 3: Run them to see them fail**

Run: `JOBLER_TEST_DATABASE_URL=... uv run pytest tests/infrastructure/test_langgraph_runner.py tests/test_migrations.py -q`
Expected: FAIL.

- [ ] **Step 4: Implement the runner and the `include_object` filter**

`migrations/env.py` gets `include_object(object, name, type_, reflected, compare_to)`. It returns `False` for a reflected table, or an index on one, whose table name is in `CHECKPOINT_TABLES`. Pass it to `context.configure`.

- [ ] **Step 5: Run them to see them pass**

Run: the command from Step 3, then `uv run lint-imports`.
Expected: PASS.

---

### Task 12: The background runner: start, resume, interruption, orphans and shutdown

**Files:**
- Create: `src/jobler/workflows/search_runner.py`
- Test: `tests/workflows/test_search_runner.py`, `tests/workflows/test_search_runner_postgres.py`

**Interfaces:**
- Consumes: `search_workflow`, `SearchState` and `SearchServices` (Task 10); `WorkflowRunner` (Task 10); `in_memory_workflow_runner` (tests only); `SearchStore` and its exceptions (Task 6); `SearchEventBroker` (Task 9); `read_search_result` (Task 8); `remote_excluded_by_profile` (Task 3); `ProfileStore`.
- Produces:
  - `class NoProfileSaved(Exception)`, `class SearchNotFound(Exception)` and `class SearchAlreadyCompleted(Exception)`.
  - `class SearchRunner(Protocol)`:
    - `async start(filters: Filters) -> int`;
    - `async resume(search_id: int) -> None`;
    - `async interrupt_orphans() -> None`;
    - `async shutdown() -> None`.
  - `class BackgroundSearchRunner`, which implements it. Built from `(workflow_runner: WorkflowRunner[SearchState], services: SearchServices, profile_store: ProfileStore, broker: SearchEventBroker)`.
  - `interruption_reason_for(error: Exception) -> InterruptionReason`:
    - `LlmUnavailable` or `EmbedderUnavailable` → `MODEL_UNREACHABLE`;
    - `STORE_UNREACHABLE_ERRORS` → `STORE_UNREACHABLE`;
    - anything else → `UNEXPECTED`.

**The flows:**
- **`start`:**
  1. Load the Profile, or raise `NoProfileSaved`.
  2. If `running_search_id()` names one, raise `SearchAlreadyRunning`.
  3. `create`.
  4. Take the run lock into an `AsyncExitStack` **before** returning.
  5. Spawn the task with `workflow_runner.run(str(search_id), SearchState(...))`.
  6. Return the ID.
- **`resume`:**
  1. `get`, or raise `SearchNotFound`.
  2. A completed Search raises `SearchAlreadyCompleted`.
  3. A Search running elsewhere raises `SearchAlreadyRunning`.
  4. Take the lock, which may raise `SearchLocked`.
  5. `mark_running`, then spawn the task with `workflow_runner.resume(...)`.
- **The task:**
  - relay each yielded event to `broker.publish`;
  - at the end, publish `SearchCompleted(read_search_result(...))`;
  - on `CancelledError`: `mark_interrupted(SHUTDOWN)`, publish `SearchInterrupted`, re-raise;
  - on any other exception: `_logger.exception("Search %s stopped", search_id)` (the traceback goes to the log only), `mark_interrupted(interruption_reason_for(error))`, then publish `SearchInterrupted`;
  - `finally`, close the exit stack, which frees the lock.

  Keep the task in `self._running_task`. One Search at a time.
- **`interrupt_orphans`:** for the `running_search_id()`, try `hold_run_lock`. If it is free, `mark_interrupted(RESTARTED)`. If `SearchLocked`, leave it: another live process owns it.
- **`shutdown`:** cancel `_running_task` and await it, suppressing `CancelledError`.

- [ ] **Step 1: Write the failing tests**

All use the real in-memory LangGraph runner (`retry_initial_interval_seconds=0`), the fakes from `tests/search_fakes.py`, and a helper `await wait_until_finished(runner)`, which awaits the running task.

- `test_start_without_a_profile_is_refused`.
- `test_a_second_start_while_one_runs_is_refused_with_the_running_id`. The first Search blocks on a judge that awaits an `asyncio.Event`.
- `test_a_node_that_keeps_failing_leaves_the_search_interrupted_and_a_resume_finishes_it`:
  1. The judge raises `LlmUnavailable` on every call.
  2. The Search becomes `interrupted` with `model_unreachable`, and a `SearchInterrupted` is published.
  3. Fix the judge, then `resume`. The Search is completed, and `CountingSourceAdapter` fetched each query **exactly once**.
- `test_transient_errors_are_retried_before_interrupting`: the judge raises `LlmUnavailable` twice, then answers → completed.
- `test_an_unexpected_error_interrupts_with_reason_unexpected_and_logs_no_profile_text`: `caplog` holds the traceback but not the Profile's summary sentinel.
- `test_a_store_outage_interrupts_with_reason_store_unreachable`: a fake raises `sqlalchemy.exc.OperationalError("stmt", {}, Exception())`. Build it in a test helper; tests may import SQLAlchemy.
- `test_startup_marks_a_running_search_interrupted_restarted`.
- `test_resume_of_a_completed_search_is_refused`.
- `test_resume_of_an_unknown_search_is_refused`.
- `test_shutdown_marks_the_running_search_interrupted_shutdown`.
- `test_a_client_disconnect_does_not_cancel_the_search`: open `search_progress`, read the snapshot, close the generator (`aclose()`), and the Search still completes.
- `test_progress_streams_snapshot_attempt_source_ranked_judged_completed_in_order`: subscribe before the judge's gate opens, then open it. The event types arrive in this order: `SearchSnapshot`, `AttemptStarted`, `SourceFetched`, `JobsRanked`, `JobJudged`×n, `SearchCompleted`.

`test_search_runner_postgres.py`, marked `postgres`, with real Postgres stores and `postgres_workflow_runner`:
- `test_a_second_resume_while_the_lock_is_held_is_refused`: hold `hold_run_lock(id)` from a second store instance, and `resume` raises `SearchLocked`.
- `test_an_interrupted_search_resumes_from_the_postgres_checkpoint_without_fetching_again`.
- `test_startup_leaves_a_search_alone_whose_lock_another_process_holds`.

- [ ] **Step 2: Run them to see them fail**

Run: `JOBLER_TEST_DATABASE_URL=... uv run pytest tests/workflows/test_search_runner*.py -q`
Expected: FAIL with an `ImportError`.

- [ ] **Step 3: Implement `search_runner.py`**

- [ ] **Step 4: Run them to see them pass**

Run: the command from Step 2.
Expected: PASS.

---

### Task 13: The API and the composition root

**Files:**
- Create: `src/jobler/interfaces/api/search_routes.py`, `src/jobler/interfaces/api/search_event_payloads.py`
- Modify: `routes.py` (only `/jobs` stays), `schemas.py`, `dependencies.py`, `app.py`
- Test: `tests/interfaces/api/test_search_routes.py`, `test_routes.py` (keep the `/jobs` tests, drop the old Search tests), `test_app.py`

**Interfaces:**
- Consumes: `SearchRunner` and its exceptions; `SearchStore`; `JobStore`; `SearchEventBroker`; `search_progress`; `read_search_result`; `Settings.strong_match_score`.
- Produces, in `schemas.py`:
  - `StartSearchRequest(filters: Filters = Filters())`
  - `SearchStartedResponse(search_id: int)`
  - `SearchSummaryResponse`: id, status, reason, filters, `started_at`, `finished_at` and `strong_match_count`
  - `ResultJobResponse(job: JobResponse, match: Match | None, is_new: bool, salary_unverified: bool)`
  - `SearchResultResponse`: id, status, reason, filters, `attempts: list[SearchAttempt]`, `ranked_jobs: list[ResultJobResponse]`, `remote_excluded_by_profile`, `started_at` and `finished_at`

  `JobResponse` gains `countries`, `workplace` and `salary`.
- Produces, in `search_event_payloads.py`: `server_sent_event(event: SearchEvent) -> ServerSentEvent`.
  - It uses `event=` with the spec's names: `snapshot`, `attempt_started`, `source_fetched`, `source_failed`, `jobs_ranked`, `job_judged`, `broadening`, `search_completed` and `search_interrupted`.
  - `data=` is a small Pydantic model or dict. `jobs_ranked` carries `list[JobResponse]`, and both `snapshot` and `search_completed` carry a `SearchResultResponse`.
  - It is a `match` statement with one case per event type.
- Dependencies: `get_search_runner`, `get_search_store` and `get_search_event_broker`.

**Endpoints** (spec, *API*):

| Endpoint | Success | Failures |
|---|---|---|
| `POST /searches` | `202 {"search_id"}`, `Location: /searches/{id}` | `NoProfileSaved` → 409 · `SearchAlreadyRunning` → 409 with `detail = {"message": …, "running_search_id": n}` · invalid Filters → 422 through the existing echo-free handler |
| `GET /searches` | summaries | |
| `GET /searches/{id}` | the result | `404` |
| `GET /searches/{id}/events` | `response_class=EventSourceResponse`; the handler is an async generator yielding `server_sent_event(e)` for `e` in `search_progress(...)`. It checks the Search exists first, so it can answer `404`. | `404` |
| `POST /searches/{id}/resume` | `202` | `SearchNotFound` → 404 · `SearchAlreadyCompleted`, `SearchAlreadyRunning` or `SearchLocked` → 409 |

**The composition root** (`_build_services`):
- build `PostgresSearchStore`, `LlmQueryPlanner(caching_structured_llm)`, `SearchLimits` from settings, `SearchServices` and `SearchEventBroker`;
- then `async with postgres_workflow_runner(search_workflow(services), settings.database_url) as workflow_runner:`, and inside it:
  1. build `BackgroundSearchRunner`;
  2. `await runner.interrupt_orphans()`;
  3. put the runner, store and broker on `app.state`;
  4. `yield`;
  5. `await runner.shutdown()`;
- then close the models and dispose the engine, as today.

- [ ] **Step 1: Write the failing tests**

Use a `FakeSearchRunner`: it records calls and raises scripted exceptions. Pair it with an `InMemorySearchStore` pre-filled through its methods, an `InMemoryJobStore` and a real broker.

- One test per row of the table above. Check that `POST` with `{}` passes `Filters()`, and that `POST` with `{"filters": {"colour": 1}}` gives 422 without echoing input.
- `test_get_search_carries_is_new_salary_unverified_and_remote_excluded_by_profile`.
- `test_events_of_a_completed_search_are_snapshot_then_search_completed`: read with `TestClient.stream`, and parse the `event:` lines.
- `test_events_of_a_running_search_relay_what_the_broker_publishes`: publish from the test after connecting, then end with `SearchInterrupted`.
- `test_no_error_detail_echoes_profile_or_job_text`.
- `test_app.py`: the app starts and stops with fakes patched in, as today, and shutdown calls `runner.shutdown()`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/interfaces -q`
Expected: FAIL.

- [ ] **Step 3: Implement the routes, payloads, schemas, dependencies and lifespan**

- [ ] **Step 4: Run the whole suite**

Run: `JOBLER_TEST_DATABASE_URL=... make test`
Expected: PASS, with coverage at or above the gate.

---

### Task 14: The planner smoke test, docs, review and the pull request

**Files:**
- Create: `tests/test_query_planner_smoke.py`
- Modify: `CONTEXT.md`, `.env.example`, `docs/roadmap.md`, `docs/superpowers/specs/2026-12-14-jobler-design.md` (only where this milestone changed it: the search response shape and the Filters' home)

- [ ] **Step 1: Write the `ollama` smoke test**

`pytestmark = pytest.mark.ollama`, built from `Settings(_env_file=None)` like `test_profile_smoke.py`. Use a synthetic Profile: Senior Backend Engineer, with Python, FastAPI and PostgreSQL.

`test_the_real_planner_returns_a_valid_query_plan`: `plan` returns a `QueryPlan` whose `titles` include one with "Backend" or "Python" (case-insensitive), and `build_queries(plan, 5)` is non-empty.

Run: `make test-local` (with Ollama running).
Expected: PASS. Then start the API and run one real Search end to end:

```bash
make up && make migrate && make api
curl -X POST localhost:8000/searches -d '{}' -H 'content-type: application/json'
curl -N localhost:8000/searches/1/events
```

Note the attempts taken and the time to `search_completed`, for the PR. Then kill the API mid-judge, restart it, check `GET /searches/1` shows `interrupted` / `restarted`, `POST /searches/1/resume`, and confirm no `source_fetched` event repeats.

- [ ] **Step 2: Update the docs**

- **`CONTEXT.md`:**
  - add **Strong Match**, **Search attempt** and **Interrupted Search** (spec, *Domain language*);
  - give the **Search** entry its statuses (running, completed, interrupted);
  - change **New Job** to "first seen since the previous completed Search";
  - add **Workplace**.
- **`.env.example`:** the four new settings, each with a one-line comment as its neighbours have.
- **`docs/roadmap.md`:** milestone 4 status `building`, with this plan linked.

- [ ] **Step 3: Review before committing**

Dispatch the `clean-code-reviewer` agent on the whole uncommitted change. Fix what holds up, then:

Run: `make check`
Expected: every hook passes, coverage at or above the gate, and import-linter clean.

- [ ] **Step 4: Commit, push and open the PR**

```bash
git add src tests migrations pyproject.toml uv.lock .env.example .gitignore CONTEXT.md docs
git status --short   # .claude/ and .archify/ must not be staged
git commit -m "feat: plan, filter, broaden and resume Searches with the LangGraph search graph

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push -u origin feat/search-graph
```

- Open the PR with the `pr` skill's template, with `**Affected:**` as the label of its last section.
- The body carries the end-to-end timing, the attempts taken, and the resume check from Step 1, and ends with `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
- Link the PR in the roadmap row in a follow-up commit on the branch, then stop once CI passes.
- The merge follows the branch flow when the owner says to merge.
